"""Tests for freeze.py: the content hash over the test split's cases, their specs
and the toggle checks (#374, ADR-0022).

Two tests read this repository's own harness, and name none of its helpers: they
must pass whichever helpers the toggle checks have. Three more hold its benchmark to
what #389 froze: the counts, the specs and the hashes. No test writes a hash file here.

Run: uv run pytest bench/harness/test_freeze.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

import freeze
import manifest
import roster
from test_run_inputs import Bench

HARNESS = manifest.REPO_ROOT / "bench" / "harness"
TEST_CASE = "conduit-bug-003"
# A harness whose checks import one helper at the top, and that one another only
# inside a function, which imports the first again.
FILES = {
    "toggle_checks.py": "import json\n\nimport first\n",
    "first.py": "def wait():\n    from second import QUIET\n\n    return QUIET\n",
    "second.py": "import first\n\nQUIET = 1\n",
    "toggle.py": "import flags\n",
    "checks.Dockerfile": "# COPY nothing.txt \\\nFROM scratch\nCOPY pins.txt /tmp/pins.txt\n",
    "pins.txt": "playwright==1.63.0\n",
}


def add_harness(root: Path) -> Path:
    """A harness of `FILES` in the throwaway repository at `root`."""
    harness = root / "bench" / "harness"
    harness.mkdir(parents=True)
    for name, text in FILES.items():
        (harness / name).write_text(text)
    return harness


class FreezeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.bench = Bench(self)
        self.bench.specs["gamma"] = dict(self.bench.specs["beta"])
        self.bench.save()
        self.harness = add_harness(self.bench.root)

    def hash(self) -> str:
        return freeze.content_hash(self.bench.root)

    def change(self, name: str) -> None:
        path = self.harness / name
        path.write_text(path.read_text() + "\n")

    def refused(self) -> str:
        with self.assertRaises(ValueError) as raised:
            self.hash()
        self.assertIs(type(raised.exception), ValueError)
        return str(raised.exception)


class CoverageTests(FreezeTestCase):
    def test_the_hash_changes_with_everything_that_decides_the_test_split(self) -> None:
        def reworded() -> None:
            self.bench.cases[TEST_CASE]["summary"] = "Another summary"
            self.bench.save()

        spec = self.bench.qa() / "alpha.spec.md"
        changes: dict[str, Callable[[], object]] = {
            "a test case's row": reworded,
            "its spec file": lambda: spec.write_text(spec.read_text() + "\nMore.\n"),
            "the checks": lambda: self.change("toggle_checks.py"),
            "a helper": lambda: self.change("first.py"),
            "a helper's helper, imported in a function": lambda: self.change(
                "second.py"
            ),
            "the Dockerfile": lambda: self.change("checks.Dockerfile"),
            "a file it copies": lambda: self.change("pins.txt"),
        }
        for name, change in changes.items():
            with self.subTest(name):
                before = self.hash()
                change()
                self.assertNotEqual(self.hash(), before)

    def test_the_hash_ignores_what_cannot_change_a_test_cases_answer(self) -> None:
        def dev_row() -> None:
            self.bench.cases["conduit-bug-002"]["summary"] = "Another summary"
            self.bench.save()

        gamma = self.bench.qa() / "gamma.spec.md"
        compiled = self.bench.qa() / ".compiled" / "alpha.json"
        changes: dict[str, Callable[[], object]] = {
            "a dev case's row": dev_row,
            "a dev-only spec": lambda: gamma.write_text(gamma.read_text() + "\nMore\n"),
            "toggle.py": lambda: self.change("toggle.py"),
            "a compiled script": lambda: compiled.write_text("{}"),
        }
        before = self.hash()
        for name, change in changes.items():
            with self.subTest(name):
                change()
                self.assertEqual(self.hash(), before)

    def test_a_case_that_joins_the_test_split_changes_the_hash(self) -> None:
        before = self.hash()
        self.bench.cases["conduit-bug-002"]["split"] = "test"
        self.bench.save()
        self.assertNotEqual(self.hash(), before)

    def test_every_apps_test_cases_are_in_it(self) -> None:
        self.bench.add_medusa()
        self.bench.cases["medusa-bug-001"]["split"] = "test"
        self.bench.save()
        before = self.hash()
        spec = self.bench.qa("medusa") / "alpha.spec.md"
        spec.write_text(spec.read_text() + "\nMore.\n")
        self.assertNotEqual(self.hash(), before)


class WalkTests(FreezeTestCase):
    def test_the_files_are_found_by_following_the_imports(self) -> None:
        found = {name for name in FILES if name != "toggle.py"}
        self.assertEqual(set(freeze.check_files(self.harness)), found)

    def test_an_import_that_the_walk_cannot_follow_is_refused(self) -> None:
        (self.harness / "folder").mkdir()
        (self.harness / "native.py").write_text("")
        (self.harness / "native.abi3.so").write_text("")
        lines = {
            "a folder": "import folder",
            "a file in a folder": "from folder.inner import x",
            "a module that a binary would shadow": "import native",
            "a relative import": "from . import second",
            "importlib": "import importlib.util",
            "a name from importlib": "from importlib import import_module",
            "runpy": "import runpy",
            "__import__": "__import__('second')",
            "exec": "exec('import second')",
            "eval": "eval('1')",
            "open": "open('second.py')",
            "a renamed open": "from io import open as load",
            "a path's open": "json.Path('second.py').open()",
            "read_text": "json.Path('second.py').read_text()",
            "read_bytes": "json.Path('second.py').read_bytes()",
            "source that does not parse": "import (",
        }
        for name, line in lines.items():
            with self.subTest(name):
                (self.harness / "second.py").write_text(f"def f():\n    {line}\n")
                self.assertIn("bench/harness/second.py", self.refused())
        (self.harness / "second.py").write_text(FILES["second.py"])
        self.assertEqual(len(self.hash()), 64)

    def test_a_copied_source_that_is_not_one_plain_file_is_refused(self) -> None:
        (self.harness / "folder").mkdir()
        lines = {
            "a missing file": "COPY missing.txt /tmp/",
            "a folder": "COPY folder /tmp/",
            "the whole context": "COPY . /tmp/",
            "a pattern": "COPY *.txt /tmp/",
            "a path out of the folder": "COPY ../harness/pins.txt /tmp/",
            "two sources": "COPY pins.txt toggle.py /tmp/",
            "a flag": "COPY --from=other pins.txt /tmp/",
            "a list": 'COPY ["pins.txt", "/tmp/"]',
            "a line that goes on": "COPY pins.txt \\\n  toggle.py /tmp/",
            "an address": "ADD http://127.0.0.1/pins.txt /tmp/",
            "lower case": "add missing.txt /tmp/",
        }
        for name, line in lines.items():
            with self.subTest(name):
                (self.harness / "checks.Dockerfile").write_text(f"FROM x\n{line}\n")
                self.assertIn("bench/harness/checks.Dockerfile", self.refused())

    def test_an_added_file_is_covered_as_a_copied_one_is(self) -> None:
        (self.harness / "checks.Dockerfile").write_text("ADD toggle.py /tmp/\n")
        self.assertIn("toggle.py", freeze.check_files(self.harness))


class RealHarnessTests(unittest.TestCase):
    def listed(self, folder: Path) -> tuple[int, str]:
        """How `toggle_checks.py --list` ends in `folder`, and what it prints."""
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        ended = subprocess.run(
            [sys.executable, "toggle_checks.py", "--list"],
            cwd=folder,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return ended.returncode, ended.stdout

    def isolated(self, names: set[str]) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as folder:
            for name in names:
                shutil.copy(HARNESS / name, folder)
            return self.listed(Path(folder))

    def test_the_checks_run_with_only_the_files_the_walk_found(self) -> None:
        found = set(freeze.check_files(HARNESS))
        code, printed = self.listed(HARNESS)
        self.assertEqual(code, 0)
        self.assertIn("conduit-bug-001", json.loads(printed))
        self.assertEqual(self.isolated(found), (code, printed))
        helpers = {name for name in found if name.endswith(".py")}
        helpers -= {"toggle_checks.py"}
        self.assertTrue(helpers)
        for name in sorted(helpers):
            with self.subTest(name):
                self.assertNotEqual(self.isolated(found - {name}), (code, printed))

    def test_the_command_prints_this_repositorys_hash_and_nothing_else(self) -> None:
        shown = StringIO()
        with redirect_stdout(shown):
            self.assertEqual(freeze.main([]), 0)
        self.assertRegex(shown.getvalue(), r"\A[0-9a-f]{64}\n\Z")


class FrozenBenchmarkTests(unittest.TestCase):
    """This repository's committed benchmark, as #389 froze it (TESTING.md §5)."""

    def setUp(self) -> None:
        self.root = manifest.REPO_ROOT
        self.roster = roster.parse((self.root / roster.ROSTER).read_text())

    def test_the_manifest_has_the_frozen_counts_and_exactly_the_rosters_cases(
        self,
    ) -> None:
        cases = manifest.load(self.root).cases
        counts = Counter((case.split, case.kind) for case in cases.values())
        frozen = {
            ("dev", "bug"): 20,
            ("dev", "benign"): 6,
            ("test", "bug"): 40,
            ("test", "benign"): 14,
        }
        self.assertEqual(dict(counts), frozen)
        self.assertEqual(set(cases), set(self.roster.cases))

    def test_the_spec_files_are_exactly_the_rosters_specs_and_twins(self) -> None:
        planned = {str(app): set(rows) for app, rows in self.roster.specs.items()}
        self.assertGreaterEqual(sum(len(names) for names in planned.values()), 30)
        for twin in self.roster.twin_specs:
            planned[twin.app].add(twin.id)
        self.assertEqual(roster.written_specs(self.root), planned)

    def test_the_committed_hashes_are_the_ones_the_files_give(self) -> None:
        rows = json.loads((self.root / manifest.MANIFEST).read_text())
        splits = (manifest.split_hash(rows), roster.split_hash(self.roster))
        hashes = {
            freeze.CONTENT_HASH: (freeze.content_hash(self.root),),
            manifest.SPLIT_HASH: splits,
            roster.SPLIT_HASH: splits,
        }
        for path, computed in hashes.items():
            for value in computed:
                with self.subTest(str(path)):
                    self.assertEqual((self.root / path).read_text(), f"{value}\n")


class CommandTests(FreezeTestCase):
    def test_a_refusal_goes_to_stderr_alone(self) -> None:
        (self.harness / "second.py").write_text("import runpy\n")
        printed, errors = StringIO(), StringIO()
        with redirect_stdout(printed), redirect_stderr(errors):
            code = freeze.main(["--root", str(self.bench.root)])
        self.assertEqual((code, printed.getvalue()), (1, ""))
        self.assertIn("bench/harness/second.py", errors.getvalue())

    def test_the_committed_hashes_are_read_as_they_are_and_none_is_null(self) -> None:
        root = self.bench.root
        self.assertEqual(freeze.committed(root), {"split": None, "content": None})
        (root / manifest.SPLIT_HASH).write_text("a" * 64 + "\n")
        (root / freeze.CONTENT_HASH).write_text(self.hash() + "\n")
        self.assertEqual(
            freeze.committed(root), {"split": "a" * 64, "content": self.hash()}
        )
        self.assertEqual(str(freeze.CONTENT_HASH), "bench/manifest.v1.content.sha256")
