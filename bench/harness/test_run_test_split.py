"""Tests for `run.py --split test`: the guard that lets each app's test split run
once (#374, ADR-0022).

Every run here is of a throwaway Git repository with a manifest, specs and toggle
checks of its own, never of this repository's. Git is real. Docker, the runs, the
model client and the machine are faked, as in test_run.py.

Run: uv run pytest bench/harness/test_run_test_split.py
"""

import asyncio
import json
import os
import shutil
import signal
import subprocess
import tempfile
import unittest
from collections.abc import Callable, Iterator
from contextlib import chdir, contextmanager, redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NoReturn, cast
from unittest.mock import patch

import flags
import freeze
import langsmith
import manifest
import pilot_report
import results
import resume
import run
import run_report
import starts
from aqa_runner.anthropic_client import KEY_VARIABLE
from machine import Machine, ReadMachine
from starts import STARTS
from test_freeze import add_harness
from test_pilot import case
from test_pilot_replay import ACCOUNT, BINDING, SECRET
from test_run import (
    HEALED,
    KEY,
    MACHINE,
    PRICED,
    End,
    FakeRuns,
    KeyedDocker,
    ScriptedClient,
)
from test_run_inputs import Bench
from test_starts import Repo

REASON = "Power cut at 14:00"
RECORD = STARTS / "v1.conduit.1.json"
# What is said of every fault in the content hash that a command states.
UNSTATED = (
    "--split test: --content-hash: must be the first 12 to 64 characters of the hash "
    "in bench/manifest.v1.content.sha256, to say which frozen benchmark you mean, so "
    "that a dev command with one word changed can't start the test split"
)


class GuardedBench(Bench):
    """A committed `Bench` with a second app, `shop`, a harness and both freeze
    hashes. Each app has one test-split bug on `alpha`; Conduit has a benign one."""

    def __init__(self, test: unittest.TestCase) -> None:
        super().__init__(test)
        self.repo = Repo(test)
        self.root = self.repo.root
        self.config["models"] = PRICED
        os.environ[KEY_VARIABLE] = KEY
        shop = replace(flags.STACKS["conduit"], default_project="shop-bench")
        test.enterContext(patch.dict(flags.STACKS, {"shop": shop}))
        # A router switches LangSmith's tracing off for the whole process.
        test.addCleanup(langsmith.configure, enabled=None, client=None)
        other = case("bug", "shp1", "test", spec="alpha", expect=[0])
        self.cases["shop-bug-001"] = other | {"app": "shop", "family": "shop-shp1"}
        self.cases["conduit-benign-002"] = case("benign", "tst2", "test", spec="beta")
        add_harness(self.root)
        self.freeze()

    def save(self) -> None:
        super().save()
        self.save_project("shop")

    def freeze(self) -> None:
        """Write both hash files for what the fields hold, and commit it all."""
        self.save()
        data = json.loads((self.root / manifest.MANIFEST).read_text())
        self.write(manifest.SPLIT_HASH, manifest.split_hash(data) + "\n")
        self.content_hash = freeze.content_hash(self.root)
        self.write(freeze.CONTENT_HASH, self.content_hash + "\n")
        self.repo.commit()

    def write(self, name: Path, text: str) -> None:
        (self.root / name).write_text(text)


class GuardTestCase(unittest.TestCase):
    """Commands typed at the root of `bench`'s repository. `code` stands in for where
    their code was loaded from, which here is really this repository."""

    # Whether each `--split test` command states the content hash (#540).
    states_the_hash = True

    def setUp(self) -> None:
        self.bench = GuardedBench(self)
        self.root, self.repo = self.bench.root, self.bench.repo
        self.machine: ReadMachine = lambda: MACHINE
        self.code = {place: self.root / place for place in starts.running()}
        self.enterContext(patch("starts.running", lambda: self.code))
        self.modules = {place: self.root / place for place in starts.modules()}
        self.enterContext(patch("starts.modules", lambda: self.modules))
        self.enterContext(patch("sys.argv", ["bench/harness/run.py"]))
        # Nothing here has to outlive a power cut, and asking the drive takes a while.
        self.enterContext(patch("starts.fcntl", SimpleNamespace()))
        self.enterContext(chdir(self.root))
        self.fresh("first")

    def fresh(self, name: str) -> None:
        """A new `--out`, on a stack and a model nothing has touched."""
        self.out = self.root / ".scratch" / name
        self.docker, self.client = KeyedDocker(), ScriptedClient()
        self.runs = FakeRuns(self.docker, self.client, self.out)

    def command(
        self, *extra: str, app: str = "conduit", split: str = "test"
    ) -> tuple[int, str]:
        argv = ["--root", ".", app, "--split", split, "--max-usd", "5"]
        argv += ["--out", str(self.out.relative_to(self.root))]
        if split == "test" and self.states_the_hash:
            argv += ["--content-hash", self.bench.content_hash[:12]]
        argv += extra
        shown = StringIO()
        with redirect_stdout(shown), redirect_stderr(shown):
            code = run.main(
                argv,
                self.docker,
                None,
                self.client,
                self.runs,
                machine=self.machine,
            )
        return code, shown.getvalue()

    def records(self) -> list[str]:
        folder = self.root / STARTS
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []

    def ran(self, *extra: str, app: str = "conduit") -> Any:
        """The report of a command that completes."""
        code, shown = self.command(*extra, app=app)
        self.assertEqual(code, 0, shown)
        return json.loads((self.out / "report.json").read_text())

    def refused(self, *extra: str, app: str = "conduit", split: str = "test") -> str:
        """The one line a refusal prints, once nothing was touched."""
        before = self.records()
        code, shown = self.command(*extra, app=app, split=split)
        self.assertEqual((code, self.docker.calls, self.runs.seen), (2, [], []), shown)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.records(), before)
        self.assertNotIn("fake-", shown)
        return shown.removeprefix("error: ").strip()

    def plan(self) -> Any:
        return json.loads((self.out / "plan.json").read_text())

    def written(self, *folders: Path) -> tuple[Any, str]:
        """The results file of the runs in `folders`, and its Markdown."""
        path = results.write(self.root, folders)
        return json.loads(path.read_text()), path.with_suffix(".md").read_text()


class RunTests(GuardTestCase):
    def test_a_test_split_run_switches_its_own_cases_and_leaves_its_record(
        self,
    ) -> None:
        report = self.ran()
        ups = [env["BENCH_FLAGS"] for _, env in self.docker.up_calls()]
        self.assertEqual(ups, ["", "tst2", "tst1", ""])
        self.assertEqual(
            report["cases"]["selected"], ["conduit-benign-002", "conduit-bug-003"]
        )
        self.assertTrue(report["source_unchanged"])
        (record,) = starts.records(self.root)
        plan = json.loads((self.out / "plan.json").read_text())
        self.assertEqual(record.plan, run_report.plan_hash(plan))
        self.assertEqual(
            starts.record_of(run_report.plan_of(report), (record,)), record
        )
        self.assertEqual(
            (record.name, record.commit, record.reason),
            ("v1.conduit.1.json", plan["commit"], None),
        )
        self.assertEqual(
            plan["freeze"],
            {
                "split": (self.root / manifest.SPLIT_HASH).read_text().strip(),
                "content": freeze.content_hash(self.root),
            },
        )
        self.assertLessEqual(record.started_at, report["ended_at"])

    def test_a_dev_run_needs_no_freeze_and_leaves_no_record(self) -> None:
        (self.root / freeze.CONTENT_HASH).unlink()
        self.repo.commit()
        code, _ = self.command(split="dev")
        ups = [env["BENCH_FLAGS"] for _, env in self.docker.up_calls()]
        self.assertEqual((code, self.records()), (0, []))
        self.assertFalse({"tst1", "tst2", "shp1"} & set(ups))

    def test_two_apps_share_a_commit_one_after_the_other(self) -> None:
        first, folder = self.ran(), self.out
        self.assertIn(
            STARTS.as_posix(), self.repo.git("status", "--porcelain", "-uall")
        )
        self.fresh("second")
        second = self.ran(app="shop")
        self.assertEqual(first["commit"], second["commit"])
        self.assertTrue(second["source_unchanged"])
        self.assertEqual(self.records(), ["v1.conduit.1.json", "v1.shop.1.json"])
        found, _ = self.written(folder, self.out)
        self.assertEqual(found["apps"]["given"], ["conduit", "shop"])

    def test_another_apps_record_can_appear_in_the_middle_of_a_run(self) -> None:
        self.ran()
        (record,) = starts.records(self.root)
        folder = self.out
        (self.root / STARTS / record.name).unlink()
        self.fresh("second")

        def appears(flag: str) -> None:
            if flag == "shp1":
                starts.claim(self.root, record)

        self.docker.on_up = appears
        report = self.ran(app="shop")
        self.assertEqual((report["source_unchanged"], report["stops"]), (True, []))
        self.assertIn(record, starts.records(self.root))
        found, _ = self.written(folder, self.out)
        self.assertEqual([each["app"] for each in found["starts"]], ["conduit", "shop"])

    def test_a_results_file_shows_both_runs_of_an_app_and_the_reason(self) -> None:
        self.ran()
        self.fresh("again")
        self.ran("--rerun-reason", REASON)
        again = self.out
        self.fresh("shop")
        self.ran(app="shop")
        found, text = self.written(again, self.out)
        shown = [each.model_dump() for each in starts.records(self.root)]
        self.assertEqual(found["starts"], shown)
        self.assertEqual([each["reason"] for each in shown], [None, REASON, None])
        self.assertEqual(found["runs"]["conduit"]["start"], 2)
        rows = [line for line in text.splitlines() if line.startswith("| conduit | ")]
        first, second = (line for line in rows if "Z | `" in line)
        self.assertTrue(first.endswith("| no | none |"), first)
        self.assertTrue(second.endswith("| yes | Power cut at 14\\:00 |"), second)

    def test_a_change_in_the_middle_of_a_run_still_stops_it(self) -> None:
        def edited(flag: str) -> None:
            if flag == "":
                (self.root / STARTS / "notes.txt").write_text("fake")

        self.docker.on_up = edited
        code, _ = self.command()
        report = json.loads((self.out / "report.json").read_text())
        self.assertEqual((code, report["source_unchanged"]), (3, False))
        self.assertEqual([each["why"] for each in report["stops"]], ["source_changed"])


class RefusalTests(GuardTestCase):
    """Each refusal, and the same command without its fault."""

    def fault(self, change: Callable[[], object], undo: Callable[[], object]) -> str:
        """What the command says after `change`, once it runs again after `undo`."""
        change()
        self.repo.commit()
        said = self.refused()
        undo()
        self.repo.commit()
        self.ran()
        return said

    def test_code_that_is_loaded_from_another_checkout(self) -> None:
        """It comes before all else, so nothing of the other checkout is read."""
        (self.root / "notes.txt").write_text("fake-notes")
        nested = self.root / ".worktrees" / "other"
        for place in starts.running():
            for elsewhere in (Path("/nowhere"), nested):
                with (
                    self.subTest(place, elsewhere=elsewhere),
                    patch.dict(self.code, {place: elsewhere / place}),
                ):
                    said = self.refused("--case", "conduit-bug-003")
                    self.assertRegex(said, f"^--split test: {place}: .*--root")
        (self.root / "notes.txt").unlink()
        self.assertRegex(self.refused("--root", "elsewhere"), ": bench/harness: ")
        with patch.dict(self.code, dict.fromkeys(self.code, nested)):
            self.assertEqual(self.command(split="dev")[0], 0)
        self.fresh("second")
        self.ran()

    def test_a_script_or_a_harness_module_that_is_a_copy(self) -> None:
        """It comes before a dirty tree too, so nothing of `--root` is read first."""
        notes = self.root / "notes.txt"
        notes.write_text("fake-notes")
        link = self.root / ".scratch" / "run.py"
        link.parent.mkdir()
        link.symlink_to("/nowhere/bench/harness/run.py")
        for script in ("../run.py", "bench/run.py", ".scratch/run.py", "-c"):
            with self.subTest(script), patch("sys.argv", [script]):
                said = self.refused()
                self.assertRegex(
                    said, "^--split test: bench/harness/run.py: .*--root, so the commit"
                )
        place = Path("bench/harness/metrics.py")
        copies = (Path("/nowhere") / place, self.root / "metrics.py")
        for file in (*copies, self.root / place.with_name("other.py"), None):
            with (
                self.subTest(place, file=file),
                patch.dict(self.modules, {place: file}),
            ):
                said = self.refused()
                self.assertRegex(said, f"^--split test: {place}: .*--root, so")
        notes.unlink()
        # The same file, however its path is spelled.
        with patch("sys.argv", ["bench/../bench/harness/run.py"]):
            self.ran()

    def test_an_absolute_path_in_the_command(self) -> None:
        """The command is published as it was typed."""
        for option in ("--out", "--root"):
            with self.subTest(option):
                said = self.refused(option, str(self.root))
                self.assertRegex(said, f"^--split test: {option}: must be a relative")
                self.assertNotIn(str(self.root), said)
        with (
            self.subTest("the script"),
            patch("sys.argv", [str(self.root / "bench/harness/run.py")]),
        ):
            said = self.refused()
            self.assertRegex(said, "^--split test: run.py: must be a relative")
            self.assertNotIn(str(self.root), said)
        self.ran()

    def test_the_exact_words_of_each_admission_refusal(self) -> None:
        package = Path("packages/runner/src/aqa_runner")
        module, script = (
            Path("bench/harness") / each for each in ("metrics.py", "run.py")
        )
        elsewhere = Path("/nowhere")
        faults: dict[Path, Any] = {
            package: patch.dict(self.code, {package: elsewhere / package}),
            module: patch.dict(self.modules, {module: elsewhere / module}),
            script: patch("sys.argv", ["bench/run.py"]),
        }
        for place, fault in faults.items():
            with self.subTest(place), fault:
                self.assertEqual(
                    self.refused(),
                    f"--split test: {place}: the code that runs isn't that of --root, "
                    "so the commit in the report wouldn't be the one that made the "
                    "numbers",
                )
        for option, argv, extra in (
            ("run.py", str(self.root / script), ()),
            ("--root", str(script), ("--root", str(self.root))),
            ("--out", str(script), ("--out", str(self.root / "out"))),
        ):
            with self.subTest(option), patch("sys.argv", [argv]):
                self.assertEqual(
                    self.refused(*extra),
                    f"--split test: {option}: must be a relative path, since the "
                    "command is published as typed",
                )

    def test_a_narrowed_run(self) -> None:
        for option in (("--case", "conduit-bug-003"), ("--spec", "alpha")):
            with self.subTest(option):
                self.assertRegex(
                    self.refused(*option), "^--split test: --case and --spec"
                )
        self.ran()

    def test_a_dirty_tree(self) -> None:
        notes = self.root / "notes.txt"
        notes.write_text("fake-notes")
        said = self.refused()
        self.assertRegex(said, "^--split test: .*uncommitted changes")
        notes.unlink()
        self.ran()

    def test_an_output_that_holds_the_records(self) -> None:
        self.out = self.root / "bench" / "results"
        self.assertRegex(self.refused(), "^--split test: --out: ")

    def test_an_output_in_place_of_a_tracked_path(self) -> None:
        """The tree check leaves `--out` out, so what it replaced wouldn't show."""
        page = self.root / "docs" / "guide" / "page.txt"
        page.parent.mkdir(parents=True)
        page.write_text("fake-page")
        self.repo.commit()
        for out in (page, page.parent, page.parent.parent):
            with self.subTest(out.name):
                if out.is_dir():
                    shutil.rmtree(out)
                else:
                    out.unlink()
                self.out = out
                self.assertRegex(self.refused(), "^--split test: --out: .*Git tracks")
        self.repo.git("checkout", "--", "docs")
        self.fresh("first")
        self.ran()

    def test_a_change_that_git_was_told_not_to_show(self) -> None:
        config = self.bench.qa() / "config.yaml"
        right = config.read_text()
        for told in ("skip-worktree", "assume-unchanged"):
            with self.subTest(told):
                self.repo.git("update-index", f"--{told}", "--", str(config))
                config.write_text(right + "\n# fake-edit\n")
                self.assertEqual(self.repo.git("status", "--porcelain"), "")
                name = config.relative_to(self.root).as_posix()
                self.assertRegex(self.refused(), f"^--split test: {name}: .*{told}")
                config.write_text(right)
                self.repo.git("update-index", f"--no-{told}", "--", str(config))
        self.ran()

    def test_a_committed_record_that_is_gone_from_the_disk(self) -> None:
        self.ran()
        self.repo.commit()
        path = self.root / STARTS / "v1.conduit.1.json"
        kept = path.read_bytes()
        self.repo.git("update-index", "--skip-worktree", "--", str(path))
        path.unlink()
        self.assertEqual(self.repo.git("status", "--porcelain"), "")
        self.fresh("second")
        for app in ("conduit", "shop"):
            said = self.refused(app=app)
            self.assertRegex(said, "^--split test: HEAD: .*v1.conduit.1.json")
        path.write_bytes(kept)
        self.repo.git("update-index", "--no-skip-worktree", "--", str(path))
        self.ran(app="shop")

    def test_a_record_that_only_another_ref_holds(self) -> None:
        self.ran()
        first = self.repo.git("rev-parse", "HEAD").strip()
        self.repo.git("checkout", "-q", "-b", "other")
        ran = self.repo.commit()
        self.repo.git("checkout", "-q", "--detach", first)
        self.repo.git("branch", "-q", "-D", "other")
        self.fresh("second")
        for ref in ("refs/heads/other", "refs/remotes/origin/other", "refs/tags/v0"):
            with self.subTest(ref):
                self.repo.git("update-ref", ref, ran)
                for app in ("conduit", "shop"):
                    said = self.refused(app=app)
                    self.assertRegex(said, f"^--split test: {ref}: .*merge")
                self.repo.git("update-ref", "-d", ref)
        self.repo.git("update-ref", "refs/heads/other", ran)
        self.repo.git("merge", "-q", "other")
        self.assertIn("conduit: ran before", self.refused())
        self.ran("--rerun-reason", REASON)

    def test_another_record_of_the_same_name_on_another_ref(self) -> None:
        self.ran()
        first = self.repo.git("rev-parse", "HEAD").strip()
        self.repo.git("checkout", "-q", "-b", "other")
        self.repo.commit()
        self.repo.git("checkout", "-q", "--detach", first)
        ours = starts.next_record(self.plan(), (), datetime(2026, 12, 24, tzinfo=UTC))
        starts.claim(self.root, ours)
        self.repo.commit()
        self.fresh("second")
        said = self.refused("--rerun-reason", REASON)
        self.assertRegex(said, "^--split test: refs/heads/other: ")

    def test_a_snapshot_that_a_tool_keeps_is_no_other_run(self) -> None:
        """Codex keeps the working tree under a ref of its own, uncommitted records
        included, and Conduit's must not stop the shop's run."""
        self.ran()
        head = self.repo.git("rev-parse", "HEAD").strip()
        snapshot = self.repo.commit()
        self.repo.git("reset", "-q", "--soft", head)
        self.repo.git("reset", "-q")
        self.repo.git("update-ref", "refs/codex/turn", f"{snapshot}^{{tree}}")
        self.fresh("second")
        self.ran(app="shop")

    def test_a_hash_file_that_is_not_committed(self) -> None:
        exclude = self.root / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        for name in (manifest.SPLIT_HASH, freeze.CONTENT_HASH):
            with self.subTest(name.name):
                exclude.write_text(f"/{name}\n")
                self.repo.git("rm", "-q", "--cached", "--", str(name))
                self.repo.commit()
                self.assertEqual(self.repo.git("status", "--porcelain"), "")
                self.assertEqual(self.refused(), f"--split test: {name}: not committed")
                exclude.write_text("")
                self.repo.commit()
        self.ran()

    def test_a_split_hash_that_is_missing_or_another_manifests(self) -> None:
        path = self.root / manifest.SPLIT_HASH
        right = path.read_text()
        changes: dict[str, Callable[[], object]] = {
            "missing": path.unlink,
            "another": lambda: path.write_text("0" * 64 + "\n"),
        }
        for name, change in changes.items():
            with self.subTest(name):
                change()
                self.repo.commit()
                said = self.refused()
                self.assertIn(f"--split test: {manifest.SPLIT_HASH}", said)
                self.assertNotIn(right[:12], said)
                path.write_text(right)
        self.repo.commit()
        self.ran()

    def test_a_content_hash_that_is_missing_or_does_not_match(self) -> None:
        path = self.root / freeze.CONTENT_HASH
        right = path.read_text()
        changes: dict[str, Callable[[], object]] = {
            "missing": path.unlink,
            "another": lambda: path.write_text("0" * 64 + "\n"),
        }
        for name, change in changes.items():
            with self.subTest(name):
                change()
                self.repo.commit()
                said = self.refused()
                self.assertIn(f"--split test: {freeze.CONTENT_HASH}", said)
                path.write_text(right)
        self.repo.commit()
        self.ran()

    def test_a_hash_file_that_is_not_text(self) -> None:
        for name in (manifest.SPLIT_HASH, freeze.CONTENT_HASH):
            with self.subTest(name.name):
                path = self.root / name
                right = path.read_bytes()
                path.write_bytes(b"\xfffake-hash")
                self.repo.commit()
                self.assertEqual(self.refused(), "--split test: UnicodeDecodeError")
                path.write_bytes(right)
        self.repo.commit()
        self.ran()

    def test_a_test_cases_spec_that_was_edited_after_the_freeze(self) -> None:
        spec = self.bench.qa() / "alpha.spec.md"
        text = spec.read_text()
        said = self.fault(
            lambda: spec.write_text(text + "\nMore.\n"), lambda: spec.write_text(text)
        )
        self.assertIn(f"--split test: {freeze.CONTENT_HASH}", said)

    def test_a_helper_that_the_content_hash_cannot_follow(self) -> None:
        helper = self.root / "bench" / "harness" / "first.py"
        text = helper.read_text()
        said = self.fault(
            lambda: helper.write_text("import runpy\n"), lambda: helper.write_text(text)
        )
        self.assertRegex(said, "^--split test: bench/harness/first.py")

    def test_an_app_with_no_test_split_case(self) -> None:
        self.bench.cases["shop-bug-001"]["split"] = "dev"
        self.bench.freeze()
        said = self.refused(app="shop")
        self.assertEqual(said, "--split test: shop: no test-split case")
        self.assertIn("nosuchapp: no test", self.refused(app="nosuchapp"))
        self.ran()

    def test_the_same_app_twice_with_its_record_uncommitted_then_committed(
        self,
    ) -> None:
        self.ran()
        for name in ("uncommitted", "committed"):
            with self.subTest(name):
                self.fresh(name)
                said = self.refused()
                self.assertRegex(said, "^--split test: conduit: ran before")
                self.repo.commit()
        self.fresh("again")
        report = self.ran("--rerun-reason", REASON)
        self.assertEqual(report["rerun_reason"], REASON)
        first, second = starts.records(self.root)
        self.assertEqual((first.reason, second.reason), (None, REASON))
        self.assertEqual((first.number, second.number), (1, 2))

    def test_a_reason_on_a_first_run_or_a_dev_run(self) -> None:
        said = self.refused("--rerun-reason", REASON)
        self.assertRegex(said, "^--split test: --rerun-reason: ")
        said = self.refused("--rerun-reason", REASON, split="dev")
        self.assertRegex(said, "^--rerun-reason: .*--split test")

    def test_a_reason_that_is_not_one_short_printable_line(self) -> None:
        self.ran()
        reasons = {
            "empty": "",
            "too long": "x" * 201,
            "a space first": " fake-reason",
            "a space last": "fake-reason ",
            "two lines": "fake-reason\nmore",
            "a control character": "fake-reason\x1b[31m",
            "a no-break space": "fake-\u00a0reason",
        }
        for name, reason in reasons.items():
            with self.subTest(name):
                self.fresh("bad")
                said = self.refused("--rerun-reason", reason)
                self.assertRegex(
                    said, "^--split test: --rerun-reason: must be 1 to 200"
                )
        self.fresh("good")
        self.ran("--rerun-reason", "x" * 200)

    def test_the_same_reason_twice_from_the_same_source(self) -> None:
        self.ran()
        self.fresh("second")
        self.ran("--rerun-reason", REASON)
        self.fresh("third")
        said = self.refused("--rerun-reason", REASON)
        self.assertRegex(said, "^--split test: --rerun-reason: an earlier run")
        # From another commit it is another run.
        self.repo.commit()
        self.ran("--rerun-reason", REASON)
        self.assertEqual(len(self.records()), 3)

    def test_a_folder_of_records_that_cannot_be_trusted(self) -> None:
        folder = self.root / STARTS
        folder.mkdir(parents=True)
        for name in ("notes.txt", "v1.conduit.2.json"):
            with self.subTest(name):
                path = folder / name
                path.write_text("fake")
                self.repo.commit()
                self.assertIn(f"--split test: {STARTS / name}", self.refused())
                path.unlink()
        self.repo.commit()
        self.ran()

    def test_a_record_that_was_deleted_and_committed_leaves_a_gap(self) -> None:
        self.ran()
        self.fresh("second")
        self.ran("--rerun-reason", REASON)
        (self.root / STARTS / "v1.conduit.1.json").unlink()
        self.repo.commit()
        self.fresh("third")
        for app in ("conduit", "shop"):
            said = self.refused("--rerun-reason", REASON, app=app)
            self.assertRegex(said, "^--split test: .*conduit on v1 is missing")

    def test_a_partial_record_stops_nothing(self) -> None:
        (self.root / STARTS).mkdir(parents=True)
        (self.root / STARTS / "v1.conduit.1.json.0.partial").write_text("half")
        self.assertTrue(self.ran()["source_unchanged"])

    def test_a_machine_whose_browser_does_not_start(self) -> None:
        def broken() -> NoReturn:
            raise ValueError("Chromium didn't start")

        for split in ("test", "dev"):
            with self.subTest(split), patch.object(self, "machine", broken):
                self.assertEqual(self.refused(split=split), "Chromium didn't start")
        self.ran()

    def test_a_test_secret_that_the_provider_key_holds(self) -> None:
        self.bench.config["secrets"] = BINDING
        self.bench.specs["alpha"]["preconditions"]["account"] = ACCOUNT
        self.bench.freeze()
        os.environ |= dict.fromkeys(SECRET, KEY)
        code, shown = self.command()
        self.assertEqual((code, self.docker.calls, self.runs.seen), (12, [], []))
        self.assertRegex(shown, rf"^error: AQA_SECRET_\*: .*{KEY_VARIABLE}")
        self.assertNotIn(KEY, shown)
        self.assertEqual((self.out.exists(), self.records()), (False, []))
        os.environ |= SECRET
        self.ran()

    def test_the_refusals_every_run_has(self) -> None:
        self.out.mkdir(parents=True)
        code, shown = self.command()
        self.assertEqual((code, self.docker.calls, self.records()), (2, [], []))
        self.assertIn(".scratch/first: exists", shown)
        self.fresh("cheap")
        self.assertIn("--max-usd", self.refused("--max-usd", "0.1"))


class ContentHashTests(GuardTestCase):
    """A test-split command says which frozen benchmark it means (#540)."""

    def test_a_dev_command_with_one_word_changed(self) -> None:
        """Whether or not the tree is clean, it says what the option is for."""
        with patch.object(self, "states_the_hash", False):
            self.assertEqual(self.refused(), UNSTATED)
            self.assertRegex(self.refused("--spec", "alpha"), ": --case and --spec: ")
            self.assertRegex(self.refused("--overlay", ""), ": --overlay: ")
            notes = self.root / "notes.txt"
            notes.write_text("fake-notes")
            self.assertEqual(self.refused(), UNSTATED)
            notes.unlink()
        self.ran()

    def test_a_value_of_another_form(self) -> None:
        """It is found before the tree is read, so a dirty one changes nothing."""
        right = self.bench.content_hash
        values = {
            "empty": "",
            "11 characters": right[:11],
            "upper case": "ABCDEF" + right[:12],
            "65 characters": right + "0",
            "a newline at the end": right[:12] + "\n",
        }
        for tree in ("clean", "dirty"):
            for name, value in values.items():
                with self.subTest(name, tree=tree):
                    self.assertEqual(self.refused("--content-hash", value), UNSTATED)
            (self.root / "notes.txt").write_text("fake-notes")

    def test_a_value_that_is_not_the_start_of_the_hash(self) -> None:
        right = self.bench.content_hash
        split = (self.root / manifest.SPLIT_HASH).read_text()
        other = "1" if right.endswith("0") else "0"
        values = {
            "zeros": "0" * 12,
            "the split hash's": split[:12],
            "the middle of it": right[26:38],
            "its last character changed": right[:63] + other,
        }
        for name, value in values.items():
            for app in ("conduit", "shop", "nosuchapp"):
                with self.subTest(name, app=app):
                    said = self.refused("--content-hash", value, app=app)
                    self.assertEqual(said, UNSTATED)
                    self.assertNotIn(value, said)
                    self.assertNotIn(right[:12], said)

    def test_a_wrong_value_passes_over_no_fault_of_the_file(self) -> None:
        name = freeze.CONTENT_HASH
        path, exclude = self.root / name, self.root / ".git/info/exclude"
        exclude.parent.mkdir(exist_ok=True)

        def missing() -> None:
            path.unlink()

        def ignored() -> None:
            exclude.write_text(f"/{name}\n")
            self.repo.git("rm", "-q", "--cached", "--", str(name))

        def stale() -> None:
            path.write_text("0" * 64 + "\n")

        faults: dict[Callable[[], None], str] = {
            missing: "not committed",
            ignored: "not committed",
            stale: "missing, or not the hash of the test cases, their specs and the "
            "toggle checks (freeze.py prints it)",
        }
        for fault, says in faults.items():
            with self.subTest(fault.__name__):
                fault()
                self.repo.commit()
                said = self.refused("--content-hash", "0" * 12)
                self.assertEqual(said, f"--split test: {name}: {says}")
                exclude.write_text("")
                self.bench.freeze()
        self.ran()

    def test_the_right_value_at_its_least_and_its_full_length(self) -> None:
        for app, length in (("conduit", 12), ("shop", 64)):
            with self.subTest(app, length=length):
                self.fresh(app)
                value = self.bench.content_hash[:length]
                report = self.ran("--content-hash", value, app=app)
                self.assertTrue(report["completed"])
                self.assertIn(f"v1.{app}.1.json", self.records())
                (typed,) = report["commands"]
                self.assertIn(f" --content-hash {value}", typed)
                plan = (self.out / "plan.json").read_text()
                self.assertNotRegex(plan, "content.hash")

    def test_a_dev_run_refuses_it(self) -> None:
        for value in (self.bench.content_hash[:12], ""):
            with self.subTest(value=value):
                self.assertEqual(
                    self.refused("--content-hash", value, split="dev"),
                    "--content-hash: only with --split test",
                )


class ElsewhereTestCase(GuardTestCase):
    """Start records that this checkout's disk doesn't have."""

    def stash(self, *how: str) -> None:
        self.repo.git("stash", "push", "-q", *how)

    @contextmanager
    def failing(self, *command: str) -> Iterator[None]:
        """Git with one command that fails."""
        real = subprocess.run

        def run(asked: list[str], **kwargs: Any) -> Any:
            fails = tuple(asked[1 : 1 + len(command)]) == command
            return real(["git", "no-such-command"] if fails else asked, **kwargs)

        with patch("subprocess.run", run):
            yield

    @contextmanager
    def missing(self, name: str) -> Iterator[None]:
        """Git without the object that it calls `name`."""
        found = self.repo.git("rev-parse", name).strip()
        path = self.repo.root / ".git" / "objects" / found[:2] / found[2:]
        kept = path.rename(path.with_suffix(".kept"))
        try:
            yield
        finally:
            kept.rename(path)

    def beside(self) -> Path:
        """An empty folder outside the repository."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name).resolve()

    def worktree(self) -> Path:
        """A linked worktree at HEAD."""
        path = self.beside() / "linked"
        self.repo.git("worktree", "add", "-q", "--detach", str(path))
        return path

    def sent(self, to: Path) -> Path:
        """The first run's record, taken from this checkout to the one at `to`."""
        (to / STARTS).mkdir(parents=True, exist_ok=True)
        return (self.root / RECORD).rename(to / RECORD)

    def at(self, checkout: Path) -> None:
        """Type the commands from now on at the root of another checkout."""
        self.root = checkout
        self.code = {place: checkout / place for place in self.code}
        self.modules = {place: checkout / place for place in self.modules}
        self.enterContext(chdir(checkout))
        self.fresh("there")


class StashTests(ElsewhereTestCase):
    def test_a_record_that_only_a_stash_holds_refuses_every_app(self) -> None:
        self.ran()
        self.stash("-u")
        self.fresh("second")
        for app, extra in (
            ("conduit", ()),
            ("shop", ()),
            ("conduit", ("--rerun-reason", REASON)),
        ):
            with self.subTest(app, extra=extra):
                said = self.refused(*extra, app=app)
                self.assertRegex(
                    said, r"^--split test: stash@\{0\}: .*so bring it back"
                )
                self.assertIn(str(RECORD), said)
                self.assertNotIn("drop", said)
        self.repo.git("stash", "pop", "-q")
        self.assertRegex(self.refused(), "^--split test: conduit: ran before")
        self.ran(app="shop")

    def test_every_tree_of_every_entry_is_read(self) -> None:
        record, exclude = self.root / RECORD, self.root / ".git/info/exclude"
        exclude.parent.mkdir(exist_ok=True)

        def under_a_newer_one() -> None:
            self.stash("-u")
            (self.root / "notes.txt").write_text("unrelated")
            self.stash("-u")

        def staged() -> None:
            self.repo.git("add", "--", str(record))
            self.stash()

        def staged_then_deleted() -> None:
            self.repo.git("add", "--", str(record))
            record.unlink()
            self.stash()

        def ignored() -> None:
            exclude.write_text(f"/{RECORD}\n")
            self.stash("-a")
            exclude.write_text("")

        def with_an_emptied_log() -> None:
            self.stash("-u")
            self.repo.git("reflog", "expire", "--expire=now", "--all")
            self.assertEqual(self.repo.git("stash", "list"), "")

        cases: dict[Callable[[], None], int] = {
            under_a_newer_one: 1,
            staged: 0,
            staged_then_deleted: 0,
            ignored: 0,
            with_an_emptied_log: 0,
        }
        for hide, number in cases.items():
            with self.subTest(hide.__name__):
                self.fresh(hide.__name__)
                self.ran()
                hide()
                self.fresh("second")
                self.assertEqual(self.repo.git("status", "--porcelain"), "")
                said = self.refused()
                self.assertIn(f"--split test: stash@{{{number}}}: ", said)
                self.assertIn(str(RECORD), said)
                self.repo.git("stash", "clear")

    def test_a_committed_record_that_was_changed_and_then_stashed(self) -> None:
        """The change is in the entry's own tree alone, or in its index alone."""
        self.ran()
        self.repo.commit()
        record = self.root / RECORD
        kept = record.read_bytes()
        for tree, other in (("stash@{0}", "stash@{0}^2"), ("stash@{0}^2", "stash@{0}")):
            with self.subTest(tree):
                record.write_text("fake-record")
                if tree == "stash@{0}^2":
                    self.repo.git("add", "--", str(record))
                    record.write_bytes(kept)
                self.stash()
                show = self.repo.git("show", f"{tree}:{RECORD}")
                self.assertEqual(show, "fake-record")
                show = self.repo.git("show", f"{other}:{RECORD}")
                self.assertEqual(show.encode(), kept)
                self.fresh("second")
                for app in ("conduit", "shop"):
                    said = self.refused(app=app)
                    self.assertRegex(said, r"^--split test: stash@\{0\}: .*byte for")
                self.repo.git("stash", "clear")

    def test_a_stash_is_seen_from_every_worktree(self) -> None:
        self.ran()
        self.stash("-u")
        (self.root / "notes.txt").write_text("unrelated")
        self.stash("-u")
        self.at(self.worktree())
        self.assertIn("--split test: stash@{1}: ", self.refused())
        with self.missing("stash@{1}"):
            self.assertRegex(self.refused(), "^--split test: refs/stash: ")

    def test_a_stash_that_refuses_nothing(self) -> None:
        config, partial = self.bench.qa() / "config.yaml", f"{RECORD}.0.partial"
        other = self.root / "notes.txt"

        def edited() -> None:
            config.write_text(config.read_text() + "\n# An edit\n")

        def tracked() -> None:
            edited()
            self.stash()

        def untracked() -> None:
            edited()
            other.write_text("unrelated")
            self.stash("-u")

        def half_a_record() -> None:
            (self.root / STARTS).mkdir(parents=True, exist_ok=True)
            (self.root / partial).write_text("half")
            self.stash("-a")
            listed = ("ls-tree", "-r", "--name-only", "stash@{0}^3", str(STARTS))
            self.assertEqual(self.repo.git(*listed), f"{partial}\n")

        def in_another_worktree() -> None:
            linked = self.worktree()
            (linked / "notes.txt").write_text("unrelated")
            self.repo.git("-C", str(linked), "stash", "push", "-q", "-u")

        for made in (tracked, untracked, half_a_record, in_another_worktree):
            with self.subTest(made.__name__):
                made()
                self.fresh(made.__name__)
                self.ran()
                shutil.rmtree(self.root / STARTS)

    def test_a_stash_whose_record_is_still_here_refuses_nothing(self) -> None:
        self.ran()
        self.stash("-u")
        self.repo.git("stash", "apply", "-q")
        self.fresh("second")
        self.assertRegex(self.refused(), "^--split test: conduit: ran before")
        self.ran(app="shop")

    def test_a_stash_that_git_cannot_read_ends_the_command(self) -> None:
        (self.root / "notes.txt").write_text("unrelated")
        self.stash("-u")
        (self.root / "notes.txt").write_text("unrelated too")
        self.stash("-u")
        for name in ("stash@{0}", "stash@{0}^3", "stash@{1}^2", "stash@{1}^3"):
            with self.subTest(name), self.missing(name):
                self.assertEqual(self.refused(), "CalledProcessError")
        for command in ("for-each-ref", "rev-list"):
            with self.subTest(command), self.failing(command):
                self.assertEqual(self.refused(), "CalledProcessError")
        # Git's own list leaves this one out and says nothing.
        with self.subTest("an older entry"), self.missing("stash@{1}"):
            self.assertRegex(self.refused(), "^--split test: refs/stash: ")
        log = self.root / ".git/logs/refs/stash"
        log.chmod(0)
        self.assertEqual(self.refused(), "PermissionError")
        log.chmod(0o600)
        self.ran()

    def test_a_ref_and_a_log_that_do_not_agree(self) -> None:
        """Git then lists fewer entries than there are, or none, and still exits 0."""
        (self.root / "notes.txt").write_text("unrelated")
        self.stash("-u")
        self.ran()
        self.stash("-u")
        ref, log = self.root / ".git/refs/stash", self.root / ".git/logs/refs/stash"
        named, lines = ref.read_bytes(), log.read_bytes()
        cases: dict[str, Callable[[], object]] = {
            "a missing ref": ref.unlink,
            "an empty ref": lambda: ref.write_bytes(b""),
            "a ref that holds no commit": lambda: ref.write_bytes(b"fake\n"),
            "a log without its newest line": lambda: log.write_bytes(
                lines[: lines.index(b"\n") + 1]
            ),
            "a log without its last newline": lambda: log.write_bytes(lines[:-1]),
        }
        for number, (name, damage) in enumerate(cases.items()):
            with self.subTest(name):
                damage()
                self.fresh(str(number))
                self.assertEqual(
                    self.refused(),
                    "--split test: refs/stash: Git can't read all of its entries",
                )
            ref.write_bytes(named)
            log.write_bytes(lines)
        self.fresh("last")
        self.assertIn("--split test: stash@{0}: ", self.refused())

    def test_a_stash_that_was_dropped_cleared_or_packed_refuses_nothing(self) -> None:
        def dropped(*names: str) -> Callable[[], None]:
            def drop() -> None:
                for name in names:
                    self.repo.git("stash", "drop", "-q", name)

            return drop

        def popped() -> None:
            self.repo.git("stash", "pop", "-q")
            (self.root / "notes.txt").unlink()

        def expired() -> None:
            self.repo.git("reflog", "expire", "--expire=now", "--all")

        def expired_then_cleared() -> None:
            expired()
            self.repo.git("stash", "clear")

        cases: dict[str, Callable[[], object]] = {
            "the newest dropped": dropped("stash@{0}"),
            "the oldest dropped": dropped("stash@{1}"),
            "both dropped": dropped("stash@{0}", "stash@{0}"),
            "cleared": lambda: self.repo.git("stash", "clear"),
            "popped": popped,
            "packed": lambda: self.repo.git("pack-refs", "--all"),
            "an expired log": expired,
            "an expired log, then cleared": expired_then_cleared,
        }
        for number, (name, change) in enumerate(cases.items()):
            with self.subTest(name):
                for text in ("older", "newer"):
                    (self.root / "notes.txt").write_text(text)
                    self.stash("-u")
                change()
                self.fresh(str(number))
                self.ran()
                shutil.rmtree(self.root / STARTS)
                self.repo.git("stash", "clear")

    def test_the_refusal_gives_the_command_that_brings_the_record_back(self) -> None:
        self.ran()
        self.stash("-u")
        (self.root / "notes.txt").write_text("unrelated")
        self.stash("-u")
        self.fresh("second")
        said = self.refused()
        self.assertRegex(said, r"\(git stash apply stash@\{1\}\)$")
        command = said.rpartition("(git ")[2].removesuffix(")")
        self.repo.git(*command.split())
        self.assertRegex(self.refused(), "^--split test: conduit: ran before")
        self.ran(app="shop")


class WorktreeTests(ElsewhereTestCase):
    def test_a_record_that_only_another_worktree_holds_refuses_every_app(self) -> None:
        self.ran()
        linked = self.worktree()
        record = self.sent(linked)
        self.fresh("second")
        for app, extra in (
            ("conduit", ()),
            ("shop", ()),
            ("conduit", ("--rerun-reason", REASON)),
        ):
            with self.subTest(app, extra=extra):
                said = self.refused(*extra, app=app)
                self.assertRegex(said, f"^--split test: worktree {linked}: .*{RECORD}")
        # Another record of the same name is no better.
        (self.root / RECORD).write_bytes(record.read_bytes().replace(b"T", b"t"))
        self.repo.commit()
        self.assertRegex(self.refused(), f"worktree {linked}: .*byte for byte")
        shutil.copy(record, self.root / RECORD)
        self.repo.commit()
        self.assertRegex(self.refused(), "^--split test: conduit: ran before")
        self.ran(app="shop")

    def test_a_record_that_only_the_main_checkout_holds(self) -> None:
        self.ran()
        main, linked = self.root, self.worktree()
        self.at(linked)
        for bare in ("false", "true"):
            # Git then calls the main checkout bare, and its files are still there.
            self.repo.git("config", "core.bare", bare)
            for app in ("conduit", "shop"):
                with self.subTest(app, bare=bare):
                    said = self.refused(app=app)
                    self.assertRegex(
                        said, f"^--split test: worktree {main}: .*{RECORD}"
                    )
        self.repo.git("config", "core.bare", "false")
        (linked / STARTS).mkdir(parents=True)
        shutil.copy(main / RECORD, linked / RECORD)
        self.assertRegex(self.refused(), "^--split test: conduit: ran before")
        self.ran(app="shop")

    def test_a_worktree_that_was_moved_with_a_link_in_its_place(self) -> None:
        self.ran()
        linked = self.worktree()
        self.sent(linked)
        linked.symlink_to(linked.rename(linked.with_name("moved")))
        self.fresh("second")
        self.assertRegex(self.refused(), f"worktree {linked}: .*{RECORD}")

    def test_a_folder_there_that_cannot_be_read(self) -> None:
        linked = self.worktree()
        folder = linked / STARTS
        kept, real = folder.with_name("kept"), folder.with_name("real")
        real.mkdir(parents=True)
        folder.mkdir()
        (folder / RECORD.name).write_text("fake-record")

        def a_link() -> None:
            folder.rename(kept)
            folder.symlink_to(real)

        def a_file() -> None:
            folder.rename(kept)
            folder.write_text("fake-file")

        def back() -> None:
            folder.unlink()
            kept.rename(folder)

        def closed(path: Path) -> tuple[Callable[[], object], Callable[[], object]]:
            mode = path.stat().st_mode
            return lambda: path.chmod(0), lambda: path.chmod(mode)

        cases: dict[str, tuple[Callable[[], object], Callable[[], object], Path]] = {
            "a link": (a_link, back, STARTS),
            "a file": (a_file, back, STARTS),
            "a closed folder": (*closed(folder), STARTS),
            "a closed worktree": (*closed(linked), STARTS),
            "a worktree in a closed folder": (*closed(linked.parent), STARTS),
            "a closed record": (*closed(folder / RECORD.name), RECORD),
        }
        for name, (change, undo, place) in cases.items():
            with self.subTest(name):
                change()
                listed = self.repo.git("worktree", "list", "--porcelain")
                self.assertEqual("prunable" in listed, "worktree" in name)
                said = self.refused()
                undo()
                self.assertRegex(
                    said, f"^--split test: worktree {linked}: its {place} "
                )
                self.assertIn("can't be read", said)
        (folder / RECORD.name).unlink()
        (folder / "more").mkdir()
        self.assertRegex(self.refused(), f"worktree {linked}: its {STARTS}/more can't")
        (folder / "more").rmdir()
        self.ran()

    def test_a_worktree_that_refuses_nothing(self) -> None:
        def plain() -> None:
            self.assertFalse((self.worktree() / STARTS).exists())

        def gone() -> None:
            shutil.rmtree(self.worktree())
            self.assertIn("\nprunable ", self.repo.git(*listed))

        def gone_and_locked() -> None:
            linked = self.worktree()
            self.repo.git("worktree", "lock", str(linked))
            shutil.rmtree(linked.parent)

        def with_half_a_record() -> None:
            linked = self.worktree()
            (linked / STARTS).mkdir(parents=True)
            (linked / f"{RECORD}.0.partial").write_text("half")

        listed = ("worktree", "list", "--porcelain")
        for made in (plain, gone, gone_and_locked, with_half_a_record):
            with self.subTest(made.__name__):
                made()
                self.fresh(made.__name__)
                self.ran()
                shutil.rmtree(self.root / STARTS)

    def test_a_worktree_with_the_same_records_refuses_nothing(self) -> None:
        self.ran()
        linked = self.worktree()
        shutil.copytree(self.root / STARTS, linked / STARTS)
        self.fresh("second")
        self.ran(app="shop")

    def test_a_worktree_of_a_bare_repository(self) -> None:
        bare, linked = self.beside() / "bare.git", self.beside() / "linked"
        self.repo.git("clone", "-q", "--bare", str(self.root), str(bare))
        self.repo.git("--git-dir", str(bare), "worktree", "add", "-q", str(linked))
        listed = self.repo.git("-C", str(linked), "worktree", "list", "--porcelain")
        self.assertIn(f"worktree {bare}\nbare\n", listed)
        self.at(linked)
        self.ran()

    def test_this_checkouts_own_entry_refuses_nothing(self) -> None:
        self.at(self.worktree())
        self.ran()
        for number, root in enumerate(("bench/..", "../linked", ".")):
            with self.subTest(root):
                self.fresh(str(number))
                self.ran("--root", root, "--rerun-reason", f"Again {number}")
        # What is wrong here is this checkout's, not another worktree's.
        (self.root / STARTS / "more").mkdir()
        self.fresh("last")
        self.assertRegex(self.refused(), f"^--split test: {STARTS}/more: not a start")

    def test_a_worktree_list_that_fails_ends_the_command(self) -> None:
        with self.failing("worktree", "list"):
            self.assertEqual(self.refused(), "CalledProcessError")
        self.ran()


class EverywhereTests(ElsewhereTestCase):
    """A record in a stash and another in a worktree, at once."""

    def setUp(self) -> None:
        super().setUp()
        self.linked = self.worktree()
        self.ran()
        self.fresh("second")
        self.ran(app="shop")
        self.sent(self.linked)
        self.stash("-u")
        self.fresh("third")

    def test_a_refusal_changes_no_stash_no_ref_and_no_worktree(self) -> None:
        def state() -> list[object]:
            commands = (
                ("stash", "list"),
                ("for-each-ref",),
                ("worktree", "list", "--porcelain"),
                ("-C", str(self.linked), "status", "--porcelain", "-uall"),
            )
            files = sorted(self.linked.rglob("*"))
            return [
                *(self.repo.git(*command) for command in commands),
                *((path, path.lstat().st_mtime_ns) for path in files),
                (self.linked / RECORD).read_bytes(),
            ]

        before = state()
        self.assertIn("stash@{0}: ", self.refused())
        self.assertEqual(state(), before)
        self.repo.git("stash", "apply", "-q")
        before = state()
        self.assertIn(f"worktree {self.linked}: ", self.refused())
        self.assertEqual(state(), before)

    def test_a_dev_run_asks_git_about_neither(self) -> None:
        real, place = subprocess.run, Path("bench/harness/metrics.py")
        with (
            patch.dict(self.modules, {place: Path("/nowhere") / place}),
            patch("subprocess.run", side_effect=real) as asked,
        ):
            code, shown = self.command(split="dev")
        self.assertEqual(code, 0, shown)
        commands = {call.args[0][1] for call in asked.call_args_list}
        self.assertIn("status", commands)
        self.assertFalse(
            commands & {"for-each-ref", "rev-list", "ls-tree", "worktree"}, commands
        )


class StoppedTestCase(ElsewhereTestCase):
    """A run that stopped in the third of its six runs."""

    def setUp(self) -> None:
        super().setUp()
        self.stopped()

    def stopped(self, *extra: str) -> None:
        """A Ctrl-C in the third of the run's six runs, which is a repair."""
        cut = End(spends=("0.03",), error=asyncio.CancelledError())
        self.runs.ends = {("tst2", "alpha"): [cut]}
        code, shown = self.command(*extra)
        self.assertEqual((code, len(self.runs.seen)), (130, 3), shown)
        self.runs.ends["tst2", "beta"] = [HEALED]

    def files(self) -> dict[Path, bytes]:
        """Every file of `--out`."""
        paths = (path for path in self.out.rglob("*") if path.is_file())
        return {path: path.read_bytes() for path in paths}

    def state(self) -> dict[Path, bytes]:
        """Every file of `--out` and every start record."""
        records = (self.root / STARTS).rglob("*")
        return self.files() | {path: path.read_bytes() for path in records}

    def not_resumed(
        self, *extra: str, app: str = "conduit", split: str = "test"
    ) -> str:
        """What a refused resume prints, with nothing touched."""
        before = self.state()
        self.docker.calls.clear()
        self.runs.seen.clear()
        code, shown = self.command("--resume", *extra, app=app, split=split)
        self.assertEqual((code, self.docker.calls, self.runs.seen), (2, [], []), shown)
        self.assertEqual(self.state(), before)
        return shown.removeprefix("error: ").strip()


class ResumeTests(StoppedTestCase):
    """A stopped run goes on under the start record it has (#430)."""

    def test_a_resumed_run_is_one_run_with_one_start_record(self) -> None:
        kept = {path.name: path.read_bytes() for path in (self.root / STARTS).iterdir()}
        self.assertEqual(list(kept), [RECORD.name])
        during: list[dict[str, bytes]] = []

        def seen(_flags: str) -> None:
            found = (self.root / STARTS).iterdir()
            during.append({path.name: path.read_bytes() for path in found})

        self.docker.on_up = seen
        self.runs.seen.clear()
        report = self.ran("--resume")
        self.assertEqual(self.runs.seen[0], ("tst2", "alpha"))
        self.assertEqual(len(self.runs.seen), 4)
        self.assertEqual(during, [kept] * len(during))
        self.assertGreater(len(during), 1)
        seen("")
        self.assertEqual(during[-1], kept)
        self.assertTrue(report["source_unchanged"])
        conduit = self.out
        self.fresh("shop")
        self.ran(app="shop")
        found, text = self.written(conduit, self.out)
        self.assertEqual([each["app"] for each in found["starts"]], ["conduit", "shop"])
        self.assertEqual(found["runs"]["conduit"]["start"], 1)
        rows = [line for line in text.splitlines() if line.startswith("| conduit | ")]
        self.assertEqual(len([line for line in rows if "Z | `" in line]), 1)

    def test_a_resume_states_the_content_hash_too(self) -> None:
        """At any length: the run is the same one (#540)."""
        with patch.object(self, "states_the_hash", False):
            self.assertEqual(self.not_resumed(), UNSTATED)
        self.assertEqual(self.not_resumed("--content-hash", "0" * 12), UNSTATED)
        before = self.records()
        value = self.bench.content_hash[:20]
        report = self.ran("--resume", "--content-hash", value)
        self.assertTrue(report["completed"])
        self.assertEqual((self.records(), before), ([RECORD.name], [RECORD.name]))

    def test_a_run_with_a_reason_goes_on_under_its_own_record(self) -> None:
        self.fresh("second")
        self.stopped("--rerun-reason", REASON)
        self.assertEqual(self.plan()["rerun_reason"], REASON)
        before = self.records()
        report = self.ran("--resume")
        self.assertEqual((report["rerun_reason"], self.records()), (REASON, before))
        self.assertEqual(len(before), 2)
        found = starts.record_of(run_report.plan_of(report), starts.records(self.root))
        self.assertEqual(cast(Any, found).number, 2)

    def test_only_the_newest_start_of_an_app_goes_on(self) -> None:
        older, runs = self.out, self.runs
        self.fresh("newer")
        self.stopped("--rerun-reason", REASON)
        newer, self.out = self.out, older
        self.assertRegex(
            self.not_resumed(), "^--split test: --resume: conduit: .*started again"
        )
        self.out = newer
        self.ran("--resume")
        self.out, self.runs = older, runs
        self.assertRegex(self.not_resumed(), "^--split test: --resume: conduit: ")

    def test_a_start_that_appears_while_a_resume_is_admitted_ends_it(self) -> None:
        """After the guard has read the records, and after the last file is read."""
        plan, read = self.plan(), resume.read

        def again(reason: str) -> None:
            other, earlier = plan | {"rerun_reason": reason}, starts.records(self.root)
            starts.claim(
                self.root, starts.next_record(other, earlier, datetime.now(UTC))
            )

        def on_reading_the_machine() -> Machine:
            again("First")
            return MACHINE

        def on_reading_the_files(*args: Any) -> resume.Stopped:
            found = read(*args)
            again("Second")
            return found

        moments: dict[str, Any] = {
            "the machine": patch.object(self, "machine", on_reading_the_machine),
            "the files": patch("run.resume.read", on_reading_the_files),
        }
        for name, moment in moments.items():
            with self.subTest(name):
                shutil.rmtree(self.root / STARTS)
                starts.claim(self.root, starts.next_record(plan, (), datetime.now(UTC)))
                before = self.files()
                self.docker.calls.clear()
                with moment:
                    code, shown = self.command("--resume")
                self.assertEqual((code, self.docker.calls), (2, []), shown)
                self.assertRegex(shown, "--resume: conduit: .*started again")
                self.assertEqual(self.files(), before)
                self.assertEqual(len(self.records()), 2)

    def test_another_apps_start_stops_nothing(self) -> None:
        conduit, runs, docker = self.out, self.runs, self.docker
        self.fresh("shop")
        self.ran(app="shop")
        self.out, self.runs, self.docker = conduit, runs, docker
        self.ran("--resume")

    def test_a_plan_with_no_start_record_is_no_run(self) -> None:
        self.fresh("cut")
        with (
            patch("starts.os.link", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.command("--rerun-reason", REASON)
        self.assertTrue((self.out / "plan.json").exists())
        said = self.not_resumed()
        self.assertRegex(said, "^--split test: --resume: conduit: no start record")

    def test_a_changed_source_ends_the_run(self) -> None:
        self.fresh("moved")

        def edited(flag: str) -> None:
            if flag == "":
                (self.root / "notes.txt").write_text("fake")

        self.docker.on_up = edited
        code, _ = self.command("--rerun-reason", REASON)
        self.assertEqual(code, 3)
        (self.root / "notes.txt").unlink()
        said = self.not_resumed()
        report = self.out.relative_to(self.root) / "report.json"
        self.assertRegex(said, f"^{report}: source_unchanged: ")

    def test_another_split_or_reason_is_another_run(self) -> None:
        path = self.out.relative_to(self.root) / "plan.json"
        plan = path.read_text()
        path.write_text(json.dumps(json.loads(plan) | {"rerun_reason": REASON}))
        # The reason is taken from the plan here, so it's the record that tells.
        said = self.not_resumed()
        self.assertRegex(said, "^--split test: --resume: conduit: no start record")
        path.write_text(plan)
        self.repo.commit()
        self.assertRegex(self.not_resumed(split="dev"), f"^{path}: cases, .*split, ")
        self.fresh("dev")
        self.runs.ends = {("", "alpha"): [End(error=asyncio.CancelledError())]}
        self.assertEqual(self.command(split="dev")[0], 130)
        path = self.out.relative_to(self.root) / "plan.json"
        self.assertRegex(self.not_resumed(), f"^{path}: cases, .*split")

    def test_a_test_secret_that_the_provider_key_holds(self) -> None:
        self.bench.config["secrets"] = BINDING
        self.bench.specs["alpha"]["preconditions"]["account"] = ACCOUNT
        self.bench.freeze()
        os.environ |= SECRET
        self.fresh("again")
        self.stopped("--rerun-reason", REASON)
        before = self.state()
        os.environ |= dict.fromkeys(SECRET, KEY)
        self.docker.calls.clear()
        code, shown = self.command("--resume")
        self.assertEqual((code, self.docker.calls), (12, []), shown)
        self.assertRegex(shown, rf"^error: AQA_SECRET_\*: .*{KEY_VARIABLE}")
        self.assertNotIn(KEY, shown)
        self.assertEqual(self.state(), before)

    def test_after_a_commit_it_is_another_run(self) -> None:
        """Even one of the start records alone."""
        self.repo.commit()
        said = self.not_resumed()
        plan = self.out.relative_to(self.root) / "plan.json"
        self.assertRegex(said, f"^{plan}: commit, tree: ")

    def test_each_refusal_of_the_guard_comes_first(self) -> None:
        """The first nine, on an `--out` that could go on."""
        elsewhere = dict.fromkeys(self.code, Path("/nowhere"))
        with patch.dict(self.code, elsewhere):
            self.assertRegex(self.not_resumed(), ": .*--root, so the commit")
        for option in ("--out", "--root"):
            said = self.not_resumed(option, str(self.root))
            self.assertRegex(said, f"^--split test: {option}: must be a relative")
        said = self.not_resumed("--spec", "alpha")
        self.assertRegex(said, "^--split test: --case and --spec")
        notes = self.root / "notes.txt"
        notes.write_text("fake")
        self.assertRegex(self.not_resumed(), "^--split test: .*uncommitted changes")
        notes.unlink()
        self.repo.git("update-index", "--skip-worktree", "--", ".gitignore")
        self.assertRegex(self.not_resumed(), r"^--split test: \.gitignore: .*skip-work")
        self.repo.git("update-index", "--no-skip-worktree", "--", ".gitignore")
        self.assertRegex(self.not_resumed(app="nosuchapp"), "nosuchapp: no test-split")
        for name in (manifest.SPLIT_HASH, freeze.CONTENT_HASH):
            path = self.root / name
            right = path.read_text()
            path.write_text("0" * 64 + "\n")
            self.repo.commit()
            self.assertRegex(self.not_resumed(), f"^--split test: {name}: ")
            path.write_text(right)

    def test_a_record_that_is_elsewhere_refuses_a_resume_too(self) -> None:
        self.stash("-u")
        self.assertRegex(self.not_resumed(), r"^--split test: stash@\{0\}: ")
        self.repo.git("stash", "pop", "-q")
        linked = self.worktree()
        self.sent(linked)
        self.assertRegex(self.not_resumed(), f"^--split test: worktree {linked}: ")
        (linked / RECORD).rename(self.root / RECORD)
        self.ran("--resume")


class NewerRecordTests(StoppedTestCase):
    """An `--out` that lost its last runs isn't taken for a killed command's: the app's
    own run records still have them (#430)."""

    def setUp(self) -> None:
        super().setUp()
        self.kept = self.bench.qa() / ".aqa" / "runs"
        # As a kill leaves it: only the files of `runs/` say how far the run got.
        (self.out / "report.json").unlink()
        self.ids = [
            json.loads(path.read_text())["run_id"]
            for path in sorted((self.out / "runs").glob("*.started.json"))
        ]
        self.assertEqual(self.ids, sorted(path.name for path in self.kept.iterdir()))

    def lost(self, *names: str) -> None:
        for name in names:
            (self.out / "runs" / name).unlink()

    def names(self, run_id: str) -> None:
        """The resume is refused, and says which run it doesn't know."""
        record = self.kept.relative_to(self.root) / run_id
        said = self.not_resumed()
        self.assertEqual(said, f"{record}: a newer run than the last in {self.at_out}")

    @property
    def at_out(self) -> Path:
        return self.out.relative_to(self.root) / "runs"

    def record(self, run_id: str) -> Path:
        """A run record of something else that ran on the app."""
        path = self.kept / run_id
        path.mkdir()
        (path / "run.json").write_text("{}")
        return path

    def test_a_copy_that_lost_its_last_runs(self) -> None:
        whole = self.out
        for count in (2, 1, 0):
            with self.subTest(runs=count):
                self.out = whole.with_name(f"part-{count}")
                (self.out / "runs").mkdir(parents=True)
                shutil.copytree(whole / "commands", self.out / "commands")
                shutil.copy(whole / "plan.json", self.out)
                for number in range(1, count + 1):
                    for name in (f"{number:04}.json", f"{number:04}.started.json"):
                        shutil.copy(whole / "runs" / name, self.out / "runs")
                self.names(self.ids[count])
        self.out = whole
        self.ran("--resume")

    def test_receipts_and_a_start_mark_that_were_deleted_from_the_end(self) -> None:
        self.lost("0003.started.json")
        self.names(self.ids[2])
        self.lost("0002.json", "0002.started.json")
        self.names(self.ids[1])

    def test_a_copy_once_the_original_went_on(self) -> None:
        original, copy = self.out, self.out.with_name("copy")
        shutil.copytree(original, copy)
        self.ran("--resume")
        self.out = copy
        newer = sorted(path.name for path in self.kept.iterdir())[3]
        self.names(newer)

    def test_a_run_that_only_made_its_record_did_nothing(self) -> None:
        """A kill just before the start mark leaves the record empty."""
        (self.kept / "f0000000-0000-7000-8000-000000000000").mkdir()
        self.ran("--resume")

    def test_before_the_first_run_the_start_record_says_when(self) -> None:
        died = flags.FlagError("fake")
        shutil.rmtree(self.kept)
        self.fresh("early")
        with patch("run.flags.build", side_effect=died):
            code, _ = self.command("--rerun-reason", REASON)
        self.assertEqual((code, list((self.out / "runs").iterdir())), (3, []))
        self.kept.mkdir()
        # A run ID starts with its time in milliseconds.
        record = starts.records(self.root)[-1]
        began = int(datetime.fromisoformat(record.started_at).timestamp() * 1000)
        for when, refused in ((began - 1, False), (began, True)):
            with self.subTest(refused=refused):
                stamp = f"{when:012x}"
                other = f"{stamp[:8]}-{stamp[8:]}-7000-8000-000000000000"
                self.record(other)
                if refused:
                    self.names(other)
        shutil.rmtree(self.kept / other)
        self.ran("--resume")

    def test_what_else_can_be_among_the_records(self) -> None:
        for name in (".DS_Store", "notes", "z" * 36):
            self.record(name)
        newer = "f0000000-0000-7000-8000-000000000000"
        with self.subTest("another run on the app"):
            other = self.record(newer)
            self.names(newer)
            shutil.rmtree(other)
        with self.subTest("a link"):
            other.symlink_to(self.root)
            self.names(newer)
            other.unlink()
        with self.subTest("a file"):
            other.write_text("fake")
            self.names(newer)
            other.unlink()
        self.ran("--resume")

    def test_records_that_are_not_this_runs(self) -> None:
        """In another checkout, or once they were deleted, nothing says how far the
        run got."""
        place = self.kept.relative_to(self.root)
        moved = self.kept.with_name("moved")
        # A receipt for each run, so that no costs are read.
        self.lost("0003.started.json")
        shutil.rmtree(self.kept / self.ids[2])
        self.kept.rename(moved)
        missing = f"{place / self.ids[1]}: missing, and it's the last run's in "
        with self.subTest("no folder"):
            self.assertEqual(self.not_resumed(), f"{missing}{self.at_out}")
        with self.subTest("an empty folder"):
            self.kept.mkdir()
            self.assertEqual(self.not_resumed(), f"{missing}{self.at_out}")
            self.kept.rmdir()
        with self.subTest("a link"):
            self.kept.symlink_to(moved)
            self.assertEqual(self.not_resumed(), f"{place}: not a plain folder")
            self.kept.unlink()
        moved.rename(self.kept)
        self.ran("--resume")

    def test_a_dev_run_is_not_judged_by_them(self) -> None:
        self.repo.commit()
        self.fresh("dev")
        cut = End(error=asyncio.CancelledError())
        self.runs.ends = {("", "beta"): [cut]}
        self.assertEqual(self.command(split="dev")[0], 130)
        self.record("f0000000-0000-7000-8000-000000000000")
        code, shown = self.command("--resume", split="dev")
        self.assertEqual(code, 0, shown)


class ClaimTests(GuardTestCase):
    def test_a_rival_record_that_appears_during_admission_wins(self) -> None:
        """The guard has read the records, and this command thinks it is the first."""
        rival = b""

        def beaten() -> Machine:
            nonlocal rival
            other = json.loads((self.root / ".scratch" / "plan.json").read_text())
            starts.claim(self.root, starts.next_record(other, (), datetime.now(UTC)))
            rival = (self.root / STARTS / "v1.conduit.1.json").read_bytes()
            return MACHINE

        self.ran()
        (self.out / "plan.json").rename(self.root / ".scratch" / "plan.json")
        (self.root / STARTS / "v1.conduit.1.json").unlink()
        self.fresh("beaten")
        with patch.object(self, "machine", beaten):
            code, shown = self.command()
        self.assertEqual((code, self.docker.calls, self.out.exists()), (2, [], False))
        self.assertIn(f"--split test: {STARTS}/v1.conduit.1.json", shown)
        self.assertEqual(self.records(), ["v1.conduit.1.json"])
        kept = (self.root / STARTS / "v1.conduit.1.json").read_bytes()
        self.assertEqual(kept, rival)

    def test_a_plan_or_a_record_that_cannot_be_written_leaves_no_output(self) -> None:
        full = OSError("fake-full")
        for split in ("test", "dev"):
            with (
                self.subTest(split),
                patch("run.write_once", side_effect=full),
            ):
                self.assertEqual(self.refused(split=split), "OSError")
        with patch("starts.os.link", side_effect=full):
            self.assertRegex(self.refused(), "^--split test: .*couldn't be written")
        self.ran()

    def test_an_output_that_another_command_just_made_is_left_alone(self) -> None:
        def made() -> Machine:
            self.out.mkdir(parents=True)
            (self.out / "theirs").write_text("kept")
            return MACHINE

        with patch.object(self, "machine", made):
            code, _ = self.command()
        self.assertEqual((code, self.docker.calls, self.records()), (2, [], []))
        self.assertEqual([path.name for path in self.out.iterdir()], ["theirs"])

    def test_the_plan_is_written_before_the_record_is_in_place(self) -> None:
        order: list[str] = []
        write, claim = pilot_report.write_once, starts.claim

        def writes(path: Path, document: Any) -> None:
            order.append(path.name)
            write(path, document)

        def claims(root: Path, record: starts.StartRecord) -> None:
            order.append(record.name)
            claim(root, record)

        with patch("run.write_once", writes), patch("run.starts.claim", claims):
            self.ran()
        self.assertEqual(order[:3], ["0001.json", "plan.json", "v1.conduit.1.json"])


class InterruptTests(GuardTestCase):
    def test_an_interrupt_during_admission_is_no_run(self) -> None:
        def cut() -> NoReturn:
            raise KeyboardInterrupt

        with patch.object(self, "machine", cut), self.assertRaises(KeyboardInterrupt):
            self.command()
        self.assertEqual((self.records(), self.docker.calls), ([], []))
        self.fresh("next")
        self.ran()

    def test_an_interrupt_just_before_the_record_is_no_run(self) -> None:
        with (
            patch("starts.os.link", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.command()
        self.assertEqual((self.records(), self.docker.calls), ([], []))
        self.fresh("next")
        self.ran()

    def test_an_interrupt_during_the_first_docker_call_is_a_run(self) -> None:
        def cut(*_: object, **__: object) -> NoReturn:
            signal.raise_signal(signal.SIGINT)
            raise flags.FlagError("fake-died")

        with patch.object(self.docker, "compose", cut):
            code, _ = self.command()
        self.assertEqual((code, self.records()), (130, ["v1.conduit.1.json"]))
        self.fresh("next")
        self.assertRegex(self.refused(), "conduit: ran before")
        self.ran("--rerun-reason", REASON)
        self.assertEqual(cast(Any, starts.records(self.root)[1]).reason, REASON)
