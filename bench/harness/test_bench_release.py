"""Tests for bench_release.py: Benchmark v1's release, made from Git and checked, and the
recipe in bench/README.md that runs its published commands again (#399, ADR-0036).

Every repository, results file and start record here is made up and thrown away, and
their numbers measure nothing. Git is real. No Docker, no browser and no provider key.

Run: uv run pytest bench/harness/test_bench_release.py
"""

import shlex
import tempfile
import unittest
from pathlib import Path

import manifest
import starts
from test_run_test_split import GuardedBench
from test_starts import record

README = manifest.REPO_ROOT / "bench" / "README.md"
REASON = "Made up for a test"
APPS = ("conduit", "shop")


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
