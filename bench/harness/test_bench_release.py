"""Tests for bench_release.py: Benchmark v1's release, made from Git and checked, and the
recipe in bench/README.md that runs its published commands again (#399, ADR-0036).

Every repository, results file and start record here is made up and thrown away, and
their numbers measure nothing. Git is real. No Docker, no browser and no provider key.

Run: uv run pytest bench/harness/test_bench_release.py
"""

import hashlib
import json
import re
import shlex
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

import bench_release
import manifest
import roster
import starts
from results_table import _machine, file_name
from test_comparison import dev
from test_results import ResultsTestCase
from test_results_table import document, repeated
from test_run_test_split import GuardedBench
from test_starts import Repo, record

README = manifest.REPO_ROOT / "bench" / "README.md"
REASON = "Made up for a test"
APPS = ("conduit", "shop")
FOLDER = Path("bench/results")
COMPARISON = f"{FOLDER}/comparison-{'c' * 12}.md"
# Made-up files in the places of the five frozen ones, in the release's order.
CASES, SPLIT, CONTENT = '{"made up": "cases"}\n', "1" * 64, "2" * 64
FROZEN = {
    "bench/manifest.v1.json": CASES,
    "bench/manifest.v1.split.sha256": f"{SPLIT}\n",
    "bench/manifest.v1.content.sha256": f"{CONTENT}\n",
    "bench/roster.v1.json": '{"made up": "roster"}\n',
    "bench/roster.v1.split.sha256": f"{SPLIT}\n",
}
# A row of the release's table: a file's name, its place and its commit.
LISTED = re.compile(r"^\| `([^`]+)` \| `([^`]+)` \| `([0-9a-f]+)` \|$", re.MULTILINE)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def section() -> str:
    """The *Benchmark v1* section of bench/README.md."""
    return README.read_text().partition("\n## Benchmark v1\n")[2].partition("\n## ")[0]


def unmerged(ref: str) -> str:
    return f"{ref}: it has a start record that HEAD doesn't, so merge it first"


class RecipeTests(unittest.TestCase):
    """The clone line of bench/README.md, against the guard that `run.py --split test`
    asks, in clones of an origin whose `main` has a start record of each app."""

    def setUp(self) -> None:
        self.bench = GuardedBench(self)
        self.origin = self.bench.repo
        self.origin.git("branch", "-M", "main")
        runs = self.origin.git("rev-parse", "HEAD").strip()
        self.origin.git("tag", "bench-v1")
        folder = self.origin.root / starts.STARTS
        folder.mkdir(parents=True)
        for app in APPS:
            found = record(runs, app)
            (folder / found.name).write_bytes(found.content)
        self.records = self.origin.commit()
        self.origin.git("tag", "v0.1.0")

    def clone(self, *args: str) -> Path:
        """A clone of the origin, made with `git clone` and `args`."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name).resolve() / "clone"
        self.origin.git("clone", *args, f"file://{self.origin.root}", str(folder))
        return folder

    def recipe(self) -> list[str]:
        """What the section's one clone line has between `git clone` and the address."""
        lines = section().splitlines()
        (line,) = (each for each in lines if each.startswith("git clone "))
        *args, address = shlex.split(line)[2:]
        self.assertEqual(
            address, "https://github.com/norbertesekiel47/agentic-qa-platform.git"
        )
        return args

    def git(self, clone: Path, *args: str) -> None:
        self.origin.git("-C", str(clone), *args)

    def asked(self, clone: Path, app: str, reason: str | None = None) -> int:
        """How many earlier runs of `app` the guard finds when it lets one start."""
        out = clone / ".scratch" / "out"
        stated = self.bench.content_hash[:12]
        return len(starts.guard(clone, out, app, reason, content_hash=stated))

    def refused(self, clone: Path, app: str, reason: str | None = None) -> str:
        with self.assertRaises(ValueError) as raised:
            self.asked(clone, app, reason)
        return str(raised.exception)

    def test_in_the_recipes_clone_each_app_starts_as_a_first_run(self) -> None:
        clone = self.clone(*self.recipe())
        for app in APPS:
            with self.subTest(app):
                self.assertEqual(self.asked(clone, app), 0)
                self.assertEqual(
                    self.refused(clone, app, REASON),
                    f"--rerun-reason: {app} hasn't run before",
                )

    def test_an_ordinary_clone_is_refused_at_the_tag_and_asked_for_a_reason_later(
        self,
    ) -> None:
        clone = self.clone()
        self.git(clone, "checkout", "-q", "bench-v1")
        for app in APPS:
            self.assertEqual(self.refused(clone, app), unmerged("refs/heads/main"))
        self.git(clone, "checkout", "-q", self.records)
        for app in APPS:
            with self.subTest(app):
                self.assertEqual(
                    self.refused(clone, app),
                    f"{app}: ran before, so it needs a --rerun-reason",
                )
                self.assertEqual(self.asked(clone, app, REASON), 1)

    def test_without_the_one_branch_or_with_every_tag_the_clone_is_refused(
        self,
    ) -> None:
        recipe = self.recipe()
        recipe.remove("--single-branch")
        said = self.refused(self.clone(*recipe), "conduit")
        ref = said.partition(":")[0]
        self.assertEqual(said, unmerged(ref))
        self.assertTrue(ref.startswith("refs/remotes/origin/"), ref)
        clone = self.clone(*self.recipe())
        self.git(clone, "fetch", "-q")
        self.assertEqual(self.asked(clone, "conduit"), 0)
        self.git(clone, "fetch", "-q", "--tags")
        said = self.refused(clone, "conduit")
        self.assertEqual(said, unmerged("refs/tags/v0.1.0"))


def release(*argv: str) -> tuple[int, str]:
    shown = StringIO()
    with redirect_stdout(shown), redirect_stderr(shown):
        code = bench_release.main(argv)
    return code, shown.getvalue()


class ReleaseTestCase(unittest.TestCase):
    """A made-up repository with three commits: the freeze, the runs, which has the five
    frozen files, `self.dev` and `COMPARISON`, and the results, which adds `self.test`."""

    def setUp(self) -> None:
        self.repo = Repo(self)
        self.root = self.repo.root
        self.freeze = self.repo.head
        (self.root / FOLDER).mkdir(parents=True)
        for place, text in FROZEN.items():
            self.put(place, text)
        self.dev = self.publish(dev())
        self.put(COMPARISON, "Made up: a comparison\n")
        self.runs = self.repo.commit()
        self.test = self.publish(self.results())
        self.at = self.repo.commit()
        self.out = self.root / ".scratch" / "release"

    def put(self, place: str, text: str) -> None:
        (self.root / place).write_text(text)

    def results(self) -> Any:
        """A made-up test-split file of the runs' commit: `shop` ran twice, first at an
        earlier commit, and `conduit` was resumed once. Each has a flake run."""
        held = repeated() | {"commit": self.runs}
        held["manifest"]["hash"] = f"sha256:{sha256(CASES)}"
        held["freeze"] = {"split": SPLIT, "content": CONTENT}
        command = "bench/harness/run.py conduit --split test"
        ours = document()["runs"]["shop"] | {"start": 1}
        ours["commands"] = [command, f"{command} --resume"]
        ours["stops"] = [{"after_run": 3, "why": "interrupted"}]
        held["runs"]["conduit"] = ours
        flaked = ["bench/harness/flake.py conduit --out .scratch/y"]
        other = held["flake_runs"]["shop"] | {"commands": flaked}
        held["flake_runs"]["conduit"] = other
        held["starts"].append(held["starts"][0] | {"app": "conduit"})
        for each in held["starts"]:
            each["commit"] = self.runs
        held["starts"][0]["commit"] = self.freeze
        return held

    def publish(self, held: Any, name: str | None = None) -> str:
        """The place of `held`, once it and some Markdown beside it are on disk, under
        its own name or `name`."""
        place = f"{FOLDER}/{name or file_name(held)}.json"
        self.put(place, held if isinstance(held, str) else json.dumps(held))
        self.put(place.replace(".json", ".md"), f"Made up: beside {place}\n")
        return place

    def make(self, *places: str, freeze: str | None = None) -> tuple[int, str]:
        argv = ("make", *places, f"--freeze={freeze or self.freeze}")
        return release(*argv, "--out", str(self.out), "--root", str(self.root))

    def made(self, *places: str) -> str:
        """The text of the release of `places`, or of every file, once it is made."""
        code, shown = self.make(*(places or (self.test, self.dev, COMPARISON)))
        self.assertEqual((code, shown), (0, f"{self.out}\n"))
        return (self.out / "release.md").read_bytes().decode()

    def files(self) -> dict[str, bytes]:
        folder = self.out / "files"
        return {path.name: path.read_bytes() for path in folder.iterdir()}


MACHINE = _machine(document()["runs"]["shop"]["machine"])


def layout(freeze: str, runs: str, at: str, shas: list[str]) -> str:
    """The whole text for `ReleaseTestCase`'s files, whose sha256s are `shas`, so a
    changed word or a lost blank line shows."""
    test, other = f"2026-12-23-{runs[:12]}-test", f"2026-12-23-{'c' * 12}-dev"
    return f"""This is the benchmark behind the tool's first published numbers: open-source web apps with planted bugs and harmless changes, the right answer for each, and what the tool answered. The numbers are in the results files below, each with its interval, and every miss is listed there. None is repeated here.

## Commits

- **The tag `bench-v1`** has to name `{runs}`. The runs of the test split that these results count were made at that commit, and *Runs of the test split* below has the commit of every start. In a clone that has the tag, `git rev-parse 'bench-v1^{{commit}}'` prints it.
- **The benchmark was frozen** at `{freeze}`, an earlier commit.
- **The results files** were read at `{at}`. The tag's own tree doesn't have the test split's.

## What was frozen

- Version: `v1`
- Case list: `sha256:{shas[0]}`
- Split: `{SPLIT}`
- Test cases, their specs and their checks: `{CONTENT}`

## Files

| File | In the repository | At commit |
|---|---|---|
| `manifest.v1.json` | `bench/manifest.v1.json` | `{runs}` |
| `manifest.v1.split.sha256` | `bench/manifest.v1.split.sha256` | `{runs}` |
| `manifest.v1.content.sha256` | `bench/manifest.v1.content.sha256` | `{runs}` |
| `roster.v1.json` | `bench/roster.v1.json` | `{runs}` |
| `roster.v1.split.sha256` | `bench/roster.v1.split.sha256` | `{runs}` |
| `{test}.json` | `bench/results/{test}.json` | `{at}` |
| `{test}.md` | `bench/results/{test}.md` | `{at}` |
| `{other}.json` | `bench/results/{other}.json` | `{at}` |
| `{other}.md` | `bench/results/{other}.md` | `{at}` |
| `comparison-cccccccccccc.md` | `bench/results/comparison-cccccccccccc.md` | `{at}` |

```text
{shas[0]}  manifest.v1.json
{shas[1]}  manifest.v1.split.sha256
{shas[2]}  manifest.v1.content.sha256
{shas[3]}  roster.v1.json
{shas[4]}  roster.v1.split.sha256
{shas[5]}  {test}.json
{shas[6]}  {test}.md
{shas[7]}  {other}.json
{shas[8]}  {other}.md
{shas[9]}  comparison-cccccccccccc.md
```

To check the files alone, save the lines above as `hashes.txt` beside them and run `shasum -a 256 -c hashes.txt`. To compare one with Git, run `git show <commit>:<place> | shasum -a 256` in an ordinary clone. [bench/README.md](https://github.com/norbertesekiel47/agentic-qa-platform/blob/{at}/bench/README.md#benchmark-v1) has a command that compares this text and the files with what Git gives. It takes the freeze commit from this text, so TESTING.md §5 is what confirms that one.

## Runs of the test split

The test split is meant to be run once for each app. Every start is listed, finished or not.

```text
shop, run 1, started 2026-12-21T09:00:00Z, commit {freeze}, in these results: no, reason for running again: none
shop, run 2, started 2026-12-22T09:00:00Z, commit {runs}, in these results: yes, reason for running again: Power cut
conduit, run 1, started 2026-12-21T09:00:00Z, commit {runs}, in these results: yes, reason for running again: none
```

## Commands

### shop

Test split, on {MACHINE}:

```bash
uv run python bench/harness/run.py shop --split test
```

Repeated replays, on {MACHINE}:

```bash
uv run python bench/harness/flake.py shop --out .scratch/x
```

### conduit

Test split, on {MACHINE}:

```bash
uv run python bench/harness/run.py conduit --split test
uv run python bench/harness/run.py conduit --split test --resume
```

Repeated replays, on {MACHINE}:

```bash
uv run python bench/harness/flake.py conduit --out .scratch/y
```

## Run it yourself

```bash
git clone --single-branch --branch bench-v1 https://github.com/norbertesekiel47/agentic-qa-platform.git
cd agentic-qa-platform
uv sync --locked
uv run playwright install --with-deps --only-shell chromium
```

- **Clone exactly like this.** An ordinary clone also has `main`, which holds the records of our runs, so the test split is refused there: "it has a start record that HEAD doesn't, so merge it first". Don't merge. Make the clone above, and don't run `git fetch --tags` in it, since a later tag can hold those records too. A source archive won't do, because the commands read the commit from Git.
- **You need** Docker, your own provider key and each app's test password. [bench/README.md](https://github.com/norbertesekiel47/agentic-qa-platform/blob/{at}/bench/README.md#benchmark-run) names the variables and says where the passwords are.
- **Type the commands as they stand,** from the clone's root, both apps in the same clone, one after the other. Commit nothing until both have finished.
- **A command with `--resume`** went on with a run that had stopped. The app's first command does the whole run, so use the others only if yours stops.
- **Leave out `--rerun-reason` and its text,** unless the guard says that the app ran before. The tag itself then holds the record of an earlier run.
- **The test split costs you money.** It calls a paid model, up to about the `--max-usd` in the command. The repeated replays call none.
- **Your numbers will differ.** A model doesn't answer the same way twice, and replay times depend on the machine.

## When this test set is spent

The v1 test set is spent once its results influence a design decision. A later number measured on it would no longer be a fair test, so the next release gets a new test set, v2 (TESTING.md §5, ADR-0015).
"""


HEADINGS = [
    *("## Commits", "## What was frozen", "## Files", "## Runs of the test split"),
    *("## Commands", "### shop", "### conduit", "## Run it yourself"),
    "## When this test set is spent",
]


def apart(text: str) -> tuple[list[str], list[str]]:
    """The lines of `text` outside its fences and those inside, as Markdown reads them:
    a fence ends only at a line of as many backticks, or more, and nothing else."""
    outside: list[str] = []
    inside: list[str] = []
    marks = ""
    for line in text.split("\n"):
        ticks = line[: len(line) - len(line.lstrip("`"))]
        if marks:
            closes = len(ticks) >= len(marks) and ticks == line.rstrip()
            inside += [] if closes else [line]
            marks = "" if closes else marks
        elif len(ticks) >= 3:
            marks = ticks
        else:
            outside.append(line)
    return outside, inside


def leaves(held: Any) -> Iterator[tuple[Any, Any]]:
    """Each object or list below `held`, with the key of each number that it has,
    written as a number or as an amount of money."""
    keys = list(held) if isinstance(held, dict) else list(range(len(held)))
    for key in keys:
        value = held[key]
        if isinstance(value, dict | list):
            yield from leaves(value)
        elif re.fullmatch(r"[0-9.]+", str(value)):
            yield held, key


class MakeTests(ReleaseTestCase):
    def test_the_text_follows_the_layout(self) -> None:
        text = self.made()
        tables = (place.replace(".json", ".md") for place in (self.test, self.dev))
        ours, others = zip((self.test, self.dev), tables, strict=True)
        places = [*FROZEN, *ours, *others, COMPARISON]
        shas = [sha256((self.root / place).read_text()) for place in places]
        self.maxDiff = None
        self.assertEqual(text, layout(self.freeze, self.runs, self.at, shas))
        self.assertEqual(
            sorted(path.name for path in self.out.iterdir()), ["files", "release.md"]
        )
        # The clone block is the README's, and both links lead to a section there.
        block = text.partition("## Run it yourself\n\n")[2].partition("\n\n")[0]
        self.assertIn(f"\n\n{block}\n\n", section())
        for heading in ("Benchmark v1", "Benchmark run"):
            self.assertIn(f"\n## {heading}\n", README.read_text())

    def test_each_file_is_the_one_that_git_has(self) -> None:
        on_disk = [*FROZEN, self.test, self.test.replace(".json", ".md"), COMPARISON]
        for place in on_disk:
            self.put(place, "Made up: edited on disk\n")
        text, files = self.made(), self.files()
        listed = LISTED.findall(text)
        self.assertEqual(sorted(name for name, _, _ in listed), sorted(files))
        for name, place, commit in listed:
            with self.subTest(name):
                self.assertEqual(commit, self.runs if place in FROZEN else self.at)
                held = self.repo.git("show", f"{commit}:{place}")
                self.assertEqual((files[name].decode(), name), (held, Path(place).name))
                self.assertIn(f"{sha256(held)}  {name}", apart(text)[1])

    def test_the_later_files_order_and_one_named_twice_change_nothing(self) -> None:
        first, files = self.made(), self.files()
        self.out = self.out.with_name("again")
        again = self.made(self.test, COMPARISON, self.dev, COMPARISON, self.dev)
        self.assertEqual((again, self.files()), (first, files))

    def test_the_test_splits_file_is_enough(self) -> None:
        self.assertNotIn("dev", self.made(self.test))
        self.assertEqual(len(self.files()), 7)

    def test_no_figure_of_the_results_file_is_in_the_text(self) -> None:
        """Each figure is a number of its own here, which nothing else has."""
        held = self.results()
        kept = {name: held[name] for name in ("figures", "misses", "repeated")}
        money = [(run, "spent_usd") for run in held["runs"].values()]
        figures = []
        for at, (parent, key) in enumerate([*leaves(kept), *money], 910_000_000_001):
            parent[key] = str(at) if isinstance(parent[key], str) else at
            figures.append(str(at))
        self.publish(held)
        self.repo.commit()
        text = self.made()
        published = self.files()[Path(self.test).name].decode()
        self.assertGreater(len(figures), 50)
        for figure in figures:
            self.assertIn(figure, published)
            self.assertNotIn(figure, text)

    def test_without_flake_runs_no_repeated_replays_are_named(self) -> None:
        held = self.results() | {"figures": document()["figures"]}
        del held["flake_runs"]
        self.publish(held)
        self.repo.commit()
        text = self.made()
        self.assertNotIn("Repeated replays", text)
        self.assertEqual(text.count("Test split, on "), 2)

    def test_what_a_command_or_a_reason_holds_cannot_end_its_fence(self) -> None:
        typed = "``` ````` <b> | [x](http://y) @name ## Files `"
        held = self.results()
        command = f"bench/harness/run.py shop --split test --rerun-reason '{typed}'"
        held["runs"]["shop"]["commands"] = [command]
        held["flake_runs"]["shop"]["commands"] = [command]
        held["starts"][1]["reason"] = typed
        self.publish(held)
        self.repo.commit()
        text = self.made()
        outside, inside = apart(text)
        headings = [line for line in outside if line.startswith("#")]
        self.assertEqual(headings, HEADINGS)
        self.assertEqual(inside.count(f"uv run python {command}"), 2)
        (start,) = (line for line in inside if line.startswith("shop, run 2"))
        self.assertTrue(start.endswith(f"running again: {typed}"), start)
        self.assertNotIn(typed, "\n".join(outside))
        self.assertEqual(text.count("\n``````bash\nuv run python"), 2)

    def test_a_machines_or_an_apps_text_stays_on_its_line(self) -> None:
        held = self.results()
        held["runs"]["conduit"]["machine"]["os"] = "`x`\n## Files"
        for runs in (held["runs"], held["flake_runs"]):
            runs["`x`\n## Files"] = runs.pop("conduit")
        held["starts"].pop()
        self.publish(held)
        self.repo.commit()
        headings = [line for line in apart(self.made())[0] if line.startswith("#")]
        shown = r"### \`x\`\u000a\#\# Files"
        self.assertEqual(
            headings, [shown if each == "### conduit" else each for each in HEADINGS]
        )

    def test_a_machine_value_that_a_later_ticket_adds_is_not_refused(self) -> None:
        """#549 adds whole numbers and nulls, which `_machine` prints once it does, and a
        processor's name can have an `@` that mentions nobody."""
        held = self.results()
        machine = held["runs"]["shop"]["machine"]
        machine |= {"processor": "Made-up CPU @ 2.60GHz", "logical_processors": 8}
        machine |= {"memory_gib": None, "os": "Made up @ 1.0"}
        self.publish(held)
        self.repo.commit()
        self.assertIn(f"Test split, on {_machine(machine)}:\n", self.made())


class RefusalTests(ReleaseTestCase):
    """Each refusal in its own words, with nothing written. Every made-up value that is
    wrong has `fake` in it, or is compared whole with what is said."""

    def refuses(self, said: str, *places: str, freeze: str | None = None) -> None:
        code, shown = self.make(*(places or (self.test,)), freeze=freeze)
        self.assertEqual((code, shown), (2, f"error: {said}\n"))
        self.assertNotIn("fake", shown)
        self.assertFalse(self.out.exists())

    def changed(self, place: str, text: str | None) -> None:
        """Another runs' commit, where the file at `place` holds `text` or is gone, and
        a test split's file of it."""
        self.put(place, text or "")
        if text is None:
            (self.root / place).unlink()
        self.runs = self.repo.commit()
        self.test = self.publish(self.results())
        self.repo.commit()

    def test_a_place_of_another_shape(self) -> None:
        said = (
            "not bench/results/NAME.json with a name that `write` gives, nor "
            "bench/results/comparison-SHA.md"
        )
        for typed in (
            "bench/results/fake.json",
            f"./{self.dev}",
            f"{FOLDER}/../results/{Path(self.dev).name}",
            str(self.root / self.dev),
            self.dev.replace(".json", ".md"),
            f"{self.dev}\n",
            f"{FOLDER}/comparison-fake.md",
            COMPARISON.replace(".md", ".json"),
            "",
        ):
            with self.subTest(typed):
                self.refuses(f"file 3: {said}", self.test, self.dev, typed)

    def test_the_first_file_is_the_test_splits_and_no_later_one_is(self) -> None:
        ablation = self.test.replace("-test", "-test-tree-only")
        said = "the first file has to be a test split's, without an overlay"
        for first in (self.dev, COMPARISON, ablation):
            with self.subTest(first):
                self.refuses(f"{first}: {said}", first, self.dev)
        said = "only the first file can be of the test split"
        for later in (self.test, ablation):
            with self.subTest(later):
                self.refuses(f"{later}: {said}", self.test, self.dev, later)

    def test_a_freeze_that_is_no_commit_in_full(self) -> None:
        said = (
            "--freeze: must be a full commit ID, 40 or 64 lowercase hexadecimal digits"
        )
        full = self.freeze
        for typed in (
            *("HEAD", "main", "fake", "-fake", "A" * 40),
            *(full[:39], f"{full}0", f"{full}^", f"{full}\n"),
        ):
            # Its shape is judged before Git sees it.
            no_git = patch("subprocess.run", side_effect=AssertionError)
            with self.subTest(typed), no_git:
                self.refuses(said, freeze=typed)
        self.repo.git("tag", "-a", "fake-tag", "-m", "x")
        tag = self.repo.git("rev-parse", "fake-tag").strip()
        blob = self.repo.git("rev-parse", f"HEAD:{COMPARISON}").strip()
        # A 64-digit name that isn't an ID here could still be a branch's.
        self.repo.git("branch", "e" * 64)
        for name in ("d" * 40, "d" * 64, tag, blob, "e" * 64):
            with self.subTest(name):
                self.refuses("--freeze: Git has no such commit", freeze=name)

    def test_an_out_that_exists(self) -> None:
        self.out.parent.mkdir()
        self.out.symlink_to("nowhere")
        said = (2, "error: --out: exists\n")
        self.assertEqual(self.make(self.test), said)
        self.out.unlink()
        self.out.mkdir()
        self.assertEqual(self.make(self.test), said)
        self.assertEqual([*self.out.iterdir()], [])

    def test_a_file_that_git_does_not_have(self) -> None:
        said = "Git has no such file at the results files' commit, which is HEAD for `make`"
        for place in (self.test, self.test.replace(".json", ".md"), COMPARISON):
            with self.subTest(place):
                self.repo.git("rm", "-q", "--cached", "--", place)
                self.repo.git("commit", "-q", "-m", "x")
                self.assertTrue((self.root / place).exists())
                self.refuses(f"{place}: {said}", self.test, COMPARISON)
                self.repo.commit()

    def test_a_head_without_a_commit(self) -> None:
        self.repo.git("symbolic-ref", "HEAD", "refs/heads/fake")
        self.refuses("HEAD: Git has no such commit")

    def test_a_file_that_is_no_results_file_or_not_what_its_name_says(self) -> None:
        good, later = self.results(), dev()
        unfit = later | {"runs": []}
        flaked = good | {"flake_runs": {"fake": good["flake_runs"]["shop"]}}
        moved = dev()
        moved["runs"]["shop"]["source_unchanged"] = False
        kept = "source_unchanged: false, so no commit has these numbers"
        name = "not the name that its contents give"
        for place, held, said in (
            (self.test, "fake", "not a results file"),
            (self.test, "[" * 1_000_000, "not a results file"),
            (self.test, flaked, "not a results file"),
            (self.test, good | {"date": "2026-12-24"}, name),
            (self.test, later, name),
            (self.dev, unfit, "not a results file"),
            (self.dev, good, name),
            (self.dev, moved, kept),
        ):
            with self.subTest(place, said=said):
                self.publish(held, Path(place).stem)
                self.repo.commit()
                self.refuses(f"{place}: {said}", self.test, self.dev)
                self.publish(good if place == self.test else later)

    def test_a_runs_commit_that_git_lacks_or_that_the_freeze_is_not_before(
        self,
    ) -> None:
        said = "commit: --freeze isn't an earlier commit in its history"
        self.refuses(f"{self.test}: {said}", freeze=self.at)
        self.refuses(f"{self.test}: {said}", freeze=self.runs)
        for commit in ("c" * 40, f"{self.runs[:12]} fake", self.runs[:12]):
            with self.subTest(commit):
                place = self.publish(self.results() | {"commit": commit})
                self.repo.commit()
                self.refuses(f"{place}: commit: Git has no such commit", place)

    def test_a_runs_commit_that_the_results_do_not_come_after(self) -> None:
        """The tag would publish a commit that nobody merged."""
        self.repo.git("checkout", "-q", "-b", "side", self.runs)
        self.put("unmerged", "Made up\n")
        self.runs = self.repo.commit()
        self.repo.git("checkout", "-q", self.at)
        place = self.publish(self.results())
        self.repo.commit()
        said = "commit: not in the history of the results files' commit"
        self.refuses(f"{place}: {said}", place)

    def test_a_frozen_file_that_is_gone_or_holds_no_hash(self) -> None:
        for place, text in FROZEN.items():
            with self.subTest(place, gone=True):
                self.changed(place, None)
                self.refuses(f"{place}: Git has no such file at the runs' commit")
            self.put(place, text)
        for place in (each for each in FROZEN if each.endswith("sha256")):
            for text in ("fake\n", "", f"{SPLIT}\n{SPLIT}\n", "A" * 64, f"{SPLIT}0"):
                with self.subTest(place, text=text):
                    self.changed(place, text)
                    self.refuses(f"{place}: doesn't hold exactly one sha256")
            self.put(place, FROZEN[place])
        self.changed("bench/roster.v1.split.sha256", f"{CONTENT}\n")
        said = "not the hash that bench/manifest.v1.split.sha256 holds"
        self.refuses(f"bench/roster.v1.split.sha256: {said}")

    def test_a_test_file_that_is_not_of_what_was_frozen(self) -> None:
        for key, change in {
            "freeze": {"freeze": {"split": SPLIT, "content": "fake"}},
            "manifest.version": {
                "manifest": self.results()["manifest"] | {"version": "v2"}
            },
            "manifest.hash": {"manifest": {"version": "v1", "hash": sha256(CASES)}},
        }.items():
            with self.subTest(key):
                self.publish(self.results() | change)
                self.repo.commit()
                self.refuses(f"{self.test}: {key}: not what the frozen files give")

    def test_a_test_file_that_the_text_could_not_show_as_it_is(self) -> None:
        lines = "commands: each has to be one line of printable characters"
        reason, text = "a\nfake", "machine: not text"
        for path, wrong, said in (
            (("starts", 1, "reason"), reason, "starts: not a start record"),
            (("starts", 0, "fake"), 1, "starts: not a start record"),
            (("runs", "shop", "commands", 0), "fake\n## Files", lines),
            (("runs", "conduit", "commands", 1), ["fake"], lines),
            (("runs", "conduit", "commands", 1), "", lines),
            (("flake_runs", "shop", "commands", 0), "fake\u202e", lines),
            (("flake_runs", "shop", "commands"), "x", lines),
            (("flake_runs", "shop", "commands"), [], lines),
            (("runs", "shop", "machine", "os"), ["fake"], text),
            (("flake_runs", "conduit", "machine", "chromium"), {"fake": 1}, text),
        ):
            with self.subTest(path, wrong=wrong):
                held = self.results()
                parent = held
                for key in path[:-1]:
                    parent = parent[key]
                parent[path[-1]] = wrong
                self.publish(held)
                self.repo.commit()
                self.refuses(f"{self.test}: {said}")

    def test_a_command_that_no_run_recorded(self) -> None:
        """Each is one line that prints, and the text says to type it as it stands."""
        said = "commands: not as run.py or flake.py records one"
        script = "bench/harness/run.py"
        for kind, command in (
            ("runs", f"{script} shop; fake"),
            ("runs", f"{script} shop && fake"),
            ("runs", f"{script} shop > fake"),
            ("runs", f'{script} "$(fake)"'),
            ("runs", f"{script} `fake`"),
            ("runs", f"{script} $FAKE"),
            ("runs", f"{script} shop # fake"),
            ("runs", f"{script} 'fake"),
            ("runs", f"{script}  shop"),
            ("runs", "  "),
            ("runs", "-c 'import fake'"),
            ("runs", "'-cimport fake#/run.py'"),
            ("flake_runs", "-m fake"),
            ("flake_runs", "bench/harness/fake.py shop"),
        ):
            with self.subTest(kind, command=command):
                held = self.results()
                held[kind]["shop"]["commands"] = [command]
                self.publish(held)
                self.repo.commit()
                self.refuses(f"{self.test}: {said}")

    def test_an_apps_name_or_a_machine_that_would_mention_someone(self) -> None:
        """GitHub makes a mention of an escaped `@name` too."""
        said = "an app's name or a machine: it would mention someone"
        named, flaked, app = (self.results() for _ in range(3))
        named["runs"]["conduit"]["machine"]["os"] = "Made up @fake-name"
        flaked["flake_runs"]["shop"]["machine"]["chromium"] = "149 (@1fake)"
        for runs in (app["runs"], app["flake_runs"]):
            runs["@fake-name"] = runs.pop("conduit")
        app["starts"].pop()
        for where, held in {"run": named, "flake run": flaked, "app": app}.items():
            with self.subTest(where):
                self.publish(held)
                self.repo.commit()
                self.refuses(f"{self.test}: {said}")

    def test_what_is_wrong_is_said_in_this_order(self) -> None:
        """Every fault at once, and then each put right in turn."""
        self.changed("bench/roster.v1.split.sha256", f"{CONTENT}\n")
        beside = self.test.replace(".json", ".md")
        held = self.results()
        held["runs"]["shop"] |= {"source_unchanged": False, "commands": ["fake\n"]}
        held["freeze"]["split"] = "fake"
        self.publish(held)
        (self.root / beside).unlink()
        late = self.repo.commit()
        self.out.mkdir(parents=True)

        def said(*places: str, freeze: str) -> str:
            code, shown = self.make(*places, freeze=freeze)
            self.assertEqual(code, 2)
            return shown.removeprefix(f"error: {self.test}: ").strip()

        self.assertIn("file 2: ", said(self.dev, "fake", freeze="fake"))
        self.assertIn("the first file", said(self.dev, self.test, freeze="fake"))
        self.assertIn("--freeze: must", said(self.test, freeze="fake"))
        self.assertIn("--out: exists", said(self.test, freeze=late))
        self.out.rmdir()
        self.assertIn(f"{beside}: Git", said(self.test, freeze=late))
        self.publish(held)
        self.repo.commit()
        self.assertIn("source_unchanged", said(self.test, freeze=late))
        held["runs"]["shop"]["source_unchanged"] = True
        self.publish(held)
        self.repo.commit()
        self.assertIn("commit: --freeze", said(self.test, freeze=late))
        self.assertIn("split.sha256: not the", said(self.test, freeze=self.freeze))
        self.changed("bench/roster.v1.split.sha256", f"{SPLIT}\n")
        held |= {"commit": self.runs}
        self.publish(held)
        self.repo.commit()
        self.assertIn("freeze: not what", said(self.test, freeze=self.freeze))
        held["freeze"]["split"] = SPLIT
        self.publish(held)
        self.repo.commit()
        self.assertIn("commands: each", said(self.test, freeze=self.freeze))
        self.assertFalse(self.out.exists())

    def test_a_disk_that_fills_leaves_no_half_release(self) -> None:
        real = Path.write_bytes

        def full(path: Path, data: bytes) -> int:
            if path.name == "release.md":
                raise OSError(28, "fake-full", str(path))
            return real(path, data)

        with patch.object(Path, "write_bytes", full):
            self.refuses("OSError")


RIGHT = ["release.md and files/: OK, each is what Git gives"]
WRONG = "release.md: not the text that `make` gives"


class CheckTests(ReleaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.text = self.made()

    def check(self, root: Path | None = None) -> tuple[int, list[str]]:
        code, shown = release("check", str(self.out), f"--root={root or self.root}")
        return code, shown.splitlines()

    def reads(self, text: str, root: Path | None = None) -> tuple[int, list[str]]:
        """What `check` says once the release's text is `text`."""
        (self.out / "release.md").write_bytes(text.encode())
        return self.check(root)

    def test_what_make_wrote_is_right_however_its_lines_end(self) -> None:
        text = self.text
        for name, same in {
            "as it was written": text,
            "another line ending": text.replace("\n", "\r\n"),
            "no newline at the end": text.removesuffix("\n"),
            "two at the end": f"{text}\n",
            "two of the other kind": f"{text}\r\n\r\n",
        }.items():
            with self.subTest(name):
                self.assertEqual(self.reads(same), (0, RIGHT))

    def test_git_alone_says_what_is_right(self) -> None:
        """Not the disk, and not a later commit."""
        for place in (self.test, *FROZEN):
            self.put(place, "Made up: edited later\n")
        self.assertEqual(self.check(), (0, RIGHT))
        self.repo.commit()
        self.assertEqual(self.check(), (0, RIGHT))

    def test_each_difference_in_a_file_is_named(self) -> None:
        folder = self.out / "files"
        for name, raw in self.files().items():
            with self.subTest(name):
                (folder / name).write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
                said = f"files/{name}: not what Git has"
                self.assertEqual(self.check(), (1, [said]))
                (folder / name).unlink()
                self.assertEqual(self.check(), (1, [f"files/{name}: missing"]))
                (folder / name).write_bytes(raw)
        (folder / "extra.txt").write_text("fake-text")
        (folder / "a\x1b[31m").write_text("fake-text")
        (folder / "roster.v1.json").unlink()
        (folder / "roster.v1.json").mkdir()
        self.assertEqual(
            self.reads(self.text.replace("harmless", "fake-word")),
            (
                1,
                [
                    r"'files/a\x1b[31m': doesn't belong to the release",
                    "files/extra.txt: doesn't belong to the release",
                    "files/roster.v1.json: not what Git has",
                    WRONG,
                ],
            ),
        )

    def test_without_its_files_each_is_missing(self) -> None:
        names = sorted(self.files())
        (self.out / "files").rename(self.out / "elsewhere")
        said = [f"files/{each}: missing" for each in names]
        self.assertEqual(self.check(), (1, said))

    def test_any_other_difference_in_the_text_counts(self) -> None:
        digest = sha256(FROZEN["bench/roster.v1.json"])
        changed = f"{int(digest[0], 16) ^ 1:x}{digest[1:]}"
        for name, (old, new) in {
            "a digit of a hash": (digest, changed),
            "a word": ("Don't merge.", "Do merge."),
            "a command": ("--split test --resume", "--split test --resume "),
            "a reason": ("Power cut", "Power cuts"),
            "a file's name": ("| `roster.v1.json` |", "| `roster.json` |"),
            "a blank line": ("\n\n## Files", "\n\n\n## Files"),
            "a line above it all": ("This is the", "\nThis is the"),
            "a byte that is no text": ("None is repeated", "None is \udcff repeated"),
        }.items():
            with self.subTest(name):
                text = self.text.replace(old, new, 1)
                self.assertNotEqual(text, self.text)
                raw = text.encode(errors="surrogateescape")
                (self.out / "release.md").write_bytes(raw)
                self.assertEqual(self.check(), (1, [WRONG]))

    def test_what_it_cannot_compare(self) -> None:
        silent = "release.md: doesn't say what it was made from"
        refused = "release.md: `make` would refuse what it was made from"
        (frozen,) = re.findall(r"- \*\*The benchmark was frozen.*\n", self.text)
        shape = (
            "not bench/results/NAME.json with a name that `write` gives, nor "
            "bench/results/comparison-SHA.md"
        )
        first = "the first file has to be a test split's, without an overlay"
        no_rows = re.sub(r"(?m)^\| `.*\n", "", self.text)
        nobody, text = "d" * 40, self.text
        for name, (changed, said) in {
            "nothing in it": ("", silent),
            "no freeze commit": (text.replace(frozen, ""), silent),
            "two of them": (text.replace(frozen, frozen * 2), silent),
            "no whole commit": (text.replace(self.at, "fake"), silent),
            "no files": (no_rows, silent),
            "another freeze commit": (
                text.replace(self.freeze, nobody),
                f"{refused}: --freeze: Git has no such commit",
            ),
            "another results commit": (
                text.replace(self.at, nobody),
                f"{refused}: the results files' commit: Git has no such commit",
            ),
            "no test split's file": (
                text.replace(Path(self.test).stem, Path(self.dev).stem),
                f"{refused}: {self.dev}: {first}",
            ),
            "a place of another shape": (
                text.replace(f"`{self.dev}`", "`bench/results/../fake.json`"),
                f"{refused}: file 2: {shape}",
            ),
        }.items():
            with self.subTest(name):
                self.assertEqual(self.reads(changed), (2, [f"error: {said}"]))
        with self.subTest("a clone without the commits"):
            shallow = self.out.with_name("clone")
            here = f"file://{self.root}"
            self.repo.git("clone", "-q", "--depth=1", here, str(shallow))
            said = f"error: {refused}: --freeze: Git has no such commit"
            self.assertEqual(self.reads(text, shallow), (2, [said]))
        (self.out / "release.md").unlink()
        self.assertEqual(self.check(), (2, ["error: release.md: no such file"]))


class WrittenTests(ResultsTestCase):
    def test_what_write_gives_can_be_released_and_checked(self) -> None:
        """Faked runs of both apps, `conduit`'s the second of two, each with a flake
        run, and the file that `results.py write` makes of them."""
        frozen = self.repo.git("rev-parse", "HEAD").strip()
        self.bench.write(roster.ROSTER, "{}\n")
        split = (self.root / manifest.SPLIT_HASH).read_text()
        self.bench.write(roster.SPLIT_HASH, split)
        runs = self.repo.commit()
        self.finish(split="test")
        self.fresh("again")
        self.ran("--rerun-reason", REASON)
        folders = self.out, self.finish("shop", split="test")
        flakes = self.flaked(), self.flaked("shop")
        found = self.written(*folders, flakes=flakes)
        self.repo.commit()
        (place,) = (path for path in self.files() if path.suffix == ".json")
        out = self.root / ".scratch" / "release"
        typed = ("make", f"{FOLDER}/{place.name}", f"--freeze={frozen}", f"--out={out}")
        self.assertEqual(release(*typed, "--root=."), (0, f"{out}\n"))
        self.assertEqual(release("check", str(out), "--root=.")[0], 0)
        lines = (out / "release.md").read_text().splitlines()
        self.assertEqual(
            [line for line in lines if ", started " in line],
            [
                f"{each['app']}, run {each['number']}, started {each['started_at']}, "
                f"commit {runs}, in these results: {shown}, reason for running again: "
                f"{reason}"
                for each, shown, reason in zip(
                    found["starts"],
                    ("no", "yes", "yes"),
                    ("none", REASON, "none"),
                    strict=True,
                )
            ],
        )
        commands = [
            f"uv run python {command}"
            for app in APPS
            for kind in ("runs", "flake_runs")
            for command in found[kind][app]["commands"]
        ]
        self.assertEqual(
            [line for line in lines if line.startswith("uv run python ")], commands
        )
        self.assertEqual(len(commands), 4)
