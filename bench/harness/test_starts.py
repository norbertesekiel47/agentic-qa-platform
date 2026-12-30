"""Tests for starts.py: the test split's start records, its clean-tree check and
which record a plan belongs to (#374, ADR-0022).

Git is real, in throwaway repositories that have this one's .gitignore.

Run: uv run pytest bench/harness/test_starts.py
"""

import errno
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from itertools import islice, product, takewhile
from pathlib import Path
from types import SimpleNamespace
from typing import IO, Any, Final, Literal, NamedTuple, cast
from unittest.mock import patch

import freeze
import manifest
import run_report
import starts
from starts import STARTS, StartRecord

HARNESS = Path(__file__).parent
REF, LOG = Path(".git/refs/stash"), Path(".git/logs/refs/stash")
PACKED = Path(".git/packed-refs")
UNREAD = "refs/stash: Git can't read all of its entries"
# A branch with a start record that HEAD lacks, and what is said of it.
OTHER = "refs/heads/other"
UNMERGED = f"{OTHER}: it has a start record that HEAD doesn't, so merge it first"
TOOL = "refs/tool/keep"
# What the guard says next, once it has nothing to say about records elsewhere.
NOTHING = f"{manifest.SPLIT_HASH}: not committed"
# The content hash that each call states. All of them end before it is compared.
STATED = "0" * 12
PLAN: dict[str, Any] = {
    "commit": "c" * 40,
    "hashes": {"manifest": "sha256:m"},
    "machine": {"os": "Fake 1.0"},
    "money": {"max_usd": "5", "planned_runs": 8},
    "rerun_reason": None,
}


# What bench/README.md, *Repairing the stash list*, says to type, in its order.
TYPED: Final = {
    "read bytes": "export LC_ALL=C",
    "make a copy": "mkdir -p .scratch && mkdir <copy>",
    "copy the ref": "cp .git/refs/stash <copy>/ref",
    "copy the log": "cp .git/logs/refs/stash <copy>/log",
    "copy the packed refs": "cp .git/packed-refs <copy>/packed-refs",
    "copy the records": "cp -R bench/results/starts <copy>/starts",
    "show the unreadable": (
        "grep -avE '^[0-9a-f]{40} [0-9a-f]{40} [^>]*> [0-9]+ [+-][0-9]{4}' "
        "<copy>/log | cat -v"
    ),
    "clean the log": (
        "grep -aE '^[0-9a-f]{40} [0-9a-f]{40} [^>]*> [0-9]+ [+-][0-9]{4}' "
        "<copy>/log > .git/logs/refs/stash"
    ),
    "the ref's own": "git rev-list --no-walk --min-parents=2 refs/stash",
    "the first column's": (
        "awk '{old[$1]; new[$2]} END {for (id in old) if (!(id in new) && "
        "id !~ /^0+$/) print id}' .git/logs/refs/stash"
    ),
    "the dangling": (
        "git fsck --no-progress | sed -n 's/^dangling commit //p' | "
        "git log --reverse --no-walk --stdin --format='%H %cI %s' | "
        "grep -aE '^[^ ]+ [^ ]+ (WIP on|On|untracked files on|index on) ' | cat -v"
    ),
    "a part's records": "git ls-tree -r --name-only <commit> bench/results/starts/",
    "make the folder": "mkdir -p bench/results/starts",
    "is it here": "git show <commit>:<path> | cmp - <path>",
    "keep the other": "mv <path> <copy>/",
    "bring one back": "git show <commit>:<path> > <path>",
    "is it an entry": (
        "git -c core.commitGraph=false rev-list --no-walk --min-parents=2 <commit>"
    ),
    "the last line's": "tail -n 1 .git/logs/refs/stash | cut -d ' ' -f 2",
    "delete the ref": "rm .git/refs/stash",
    "delete the packed ref": "sed -i.bak '/ refs\\/stash$/d' .git/packed-refs",
    "store it": "git stash store <commit>",
    "what is listed": "git rev-list -g refs/stash",
    "what is in the log": "cut -d ' ' -f 2 .git/logs/refs/stash",
    "find the records": (
        "git cat-file --batch-all-objects "
        "--batch-check='%(objecttype) %(objectsize) %(objectname)' | "
        "awk '$1 == \"blob\" && $2 < 4000 {print $3}' | "
        'while read -r id; do git cat-file blob "$id" | '
        'grep -q \'^  "started_at": "\' && echo "$id"; done'
    ),
    "show a record": "git cat-file blob <id> | tee <copy>/<id>",
    "put it in place": "mkdir -p bench/results/starts && cp -n <copy>/<id> <path>",
    "is it in place": "cmp <copy>/<id> <path>",
    "move an empty object": "mv .git/objects/<object> <copy>/",
    "take its line out": (
        "sed '/^[0-9a-f]* <commit> /d' .git/logs/refs/stash > <copy>/left && "
        "cp <copy>/left .git/logs/refs/stash"
    ),
}


class Repo:
    """A throwaway Git repository with one commit."""

    def __init__(self, test: unittest.TestCase) -> None:
        directory = tempfile.TemporaryDirectory()
        test.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.git("init", "-q")
        # A stash made in the caller's own repository would be the maintainer's.
        top = self.git("rev-parse", "--show-toplevel").strip()
        test.assertEqual(top, str(self.root))
        shutil.copy(manifest.REPO_ROOT / ".gitignore", self.root)
        self.head = self.commit()

    @property
    def env(self) -> dict[str, str]:
        """The environment without the caller's Git variables or settings."""
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        return env | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

    def git(self, *args: str) -> str:
        """Git without the caller's variables or settings."""
        who = ("-c", "user.name=fake", "-c", "user.email=fake@example.invalid")
        command = ["git", *who, *args]
        return subprocess.check_output(command, cwd=self.root, env=self.env, text=True)

    def shell(self, *lines: str) -> list[str]:
        """What a shell prints for `lines`, whether or not one fails."""
        who = {"NAME": "fake", "EMAIL": "fake@example.invalid"}
        env = self.env | {f"GIT_COMMITTER_{key}": value for key, value in who.items()}
        command = ["sh", "-c", "\n".join(lines)]
        done = subprocess.run(
            command, cwd=self.root, env=env, capture_output=True, check=False
        )
        return done.stdout.decode(errors="replace").splitlines()

    def commit(self) -> str:
        """Commit every file: the new HEAD."""
        self.git("add", "--", ".")
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        return self.git("rev-parse", "HEAD").strip()


def record(commit: str, app: str = "conduit", number: int = 1) -> StartRecord:
    return StartRecord(
        app=app,
        manifest="v1",
        number=number,
        commit=commit,
        plan="sha256:" + "a" * 64,
        reason=None if number == 1 else "Power cut",
        started_at="2026-12-23T10:00:00Z",
    )


class StartsTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Repo(self)
        self.root, self.folder = self.repo.root, self.repo.root / STARTS

    def put(
        self, found: StartRecord, name: str | None = None, root: Path | None = None
    ) -> Path:
        """`found`, as the command writes it, under its own name or `name`, in this
        checkout or the one at `root`."""
        folder = (root or self.root) / STARTS
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (name or found.name)
        path.write_bytes(found.content)
        return path

    def head(self, app: str = "conduit", number: int = 1) -> StartRecord:
        return record(self.repo.head, app, number)

    def dirty(self, out: str = ".scratch/out") -> bool:
        return starts.read_source(self.root, self.root / out).dirty


class SourceTests(StartsTestCase):
    def test_records_of_runs_at_head_leave_the_tree_clean(self) -> None:
        self.assertFalse(self.dirty())
        self.put(self.head())
        self.put(self.head("shop"))
        self.put(self.head("shop", 2))
        self.assertFalse(self.dirty())
        commit, tree, _ = starts.read_source(self.root, self.root / "out")
        found = self.repo.git("rev-parse", "HEAD", "HEAD^{tree}").split()
        self.assertEqual([commit, tree], found)

    def test_anything_else_in_the_folder_makes_the_tree_dirty(self) -> None:
        ours = self.head()
        text = ours.content.decode()
        document = json.loads(text)

        def written(content: str, name: str = ours.name) -> Callable[[], object]:
            return lambda: (self.folder / name).write_text(content)

        def dumped(**changes: object) -> Callable[[], object]:
            changed = {k: v for k, v in (document | changes).items() if v != "gone"}
            return written(json.dumps(changed, indent=2, sort_keys=True) + "\n")

        def linked() -> None:
            (self.root / ".scratch").mkdir()
            (self.root / ".scratch" / ours.name).write_text(text)
            (self.folder / ours.name).symlink_to(self.root / ".scratch" / ours.name)

        def copied(place: str) -> Callable[[], object]:
            """The record in its place, and a copy of it in `place`."""

            def both() -> None:
                self.put(ours)
                (self.folder / place).mkdir(exist_ok=True)
                (self.folder / place / ours.name).write_text(text)

            return both

        cases: dict[str, Callable[[], object]] = {
            "another file": written("notes", "notes.txt"),
            "an extra key": dumped(note="fake"),
            "a missing key": dumped(reason="gone"),
            "a key given twice": written(text.replace("{", '{\n  "number": 1,', 1)),
            "other whitespace": written(json.dumps(document, sort_keys=True) + "\n"),
            "no last newline": written(text.rstrip()),
            "another app's name": written(text, "v1.shop.1.json"),
            "another number's name": written(text, "v1.conduit.2.json"),
            "another version's name": written(text, "v2.conduit.1.json"),
            "another commit": dumped(commit="d" * 40),
            "another schema version": dumped(schema_version=2),
            "a number that is a boolean": dumped(number=True),
            "a time that never was": dumped(started_at="2026-13-23T10:00:00Z"),
            "a time that has another name": dumped(started_at="2026-12-23T24:00:00Z"),
            "a time in another zone": dumped(started_at="0001-01-01T00:00:00+23:59"),
            "a reason with a line break": dumped(reason="a\nb"),
            "not JSON": written("fake"),
            "a link": linked,
            "a copy one folder below": copied("more"),
            "a copy one folder above": copied(".."),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.folder.mkdir(parents=True)
                change()
                self.assertTrue(self.dirty())
                shutil.rmtree(self.root / "bench")
                shutil.rmtree(self.root / ".scratch", ignore_errors=True)
                self.assertFalse(self.dirty())

    def test_a_record_reached_through_a_linked_folder_is_dirty(self) -> None:
        for place in (STARTS, STARTS.parent):
            with self.subTest(place.name):
                elsewhere = self.root / ".scratch" / "elsewhere"
                inner = elsewhere / STARTS.relative_to(place)
                inner.mkdir(parents=True)
                (inner / self.head().name).write_bytes(self.head().content)
                (self.root / place).parent.mkdir(parents=True)
                (self.root / place).symlink_to(elsewhere)
                self.assertTrue(self.dirty())
                shutil.rmtree(self.root / "bench")
                shutil.rmtree(self.root / ".scratch")

    def test_a_tracked_record_that_is_edited_deleted_or_staged_is_dirty(self) -> None:
        path = self.put(self.head())
        self.repo.git("add", "--", str(path))
        self.assertTrue(self.dirty(), "staged")
        self.repo.head = self.repo.commit()
        self.assertFalse(self.dirty())
        # Byte for byte a record of a run at HEAD, but no longer what was committed.
        path.write_bytes(self.head().content)
        self.assertTrue(self.dirty(), "edited")
        path.unlink()
        self.assertTrue(self.dirty(), "deleted")

    def test_any_other_change_is_dirty_and_the_output_is_not(self) -> None:
        self.put(self.head())
        (self.root / "out").mkdir()
        (self.root / "out" / "plan.json").write_text("{}")
        self.assertFalse(self.dirty("out"))
        self.assertTrue(self.dirty())

    def test_an_output_that_would_hide_the_records_is_refused(self) -> None:
        """Git would leave a deleted record out of the status it prints."""
        self.put(self.head())
        self.repo.head = self.repo.commit()
        outs = [STARTS, STARTS / "out", STARTS.parent, Path("bench/x/../results")]
        # On a disk that ignores case, the same folders, there or not.
        outs += [Path("bench/results/STARTS/out"), Path("BENCH/Results")]
        for gone in (False, True):
            if gone:
                shutil.rmtree(self.root / "bench")
            for out in outs:
                with (
                    self.subTest(out, gone=gone),
                    self.assertRaisesRegex(ValueError, "^--out: "),
                ):
                    self.dirty(str(out))

    def test_an_output_beside_the_records_is_not_refused_for_them(self) -> None:
        self.put(self.head())
        self.repo.head = self.repo.commit()
        for out in ("bench/results/out", "bench/results/starts2", ".gitignore/out"):
            with self.subTest(out):
                self.assertFalse(self.dirty(out))

    def test_each_reading_asks_git_for_one_status(self) -> None:
        """A record that appears between two could look like a change."""
        asked: list[str] = []
        real = subprocess.check_output

        def noting(command: list[str], **kwargs: Any) -> Any:
            asked.append(command[1])
            return real(command, **kwargs)

        with patch("starts.subprocess.check_output", noting):
            self.dirty()
        self.assertEqual(asked, ["status", "rev-parse"])

    def test_an_inherited_git_dir_is_ignored(self) -> None:
        with patch.dict(os.environ, {"GIT_DIR": "/nowhere"}):
            self.assertFalse(self.dirty())


class RunningTests(unittest.TestCase):
    def test_the_code_that_runs_is_found_where_it_was_loaded_from(self) -> None:
        packages = (
            Path("packages/runner/src/aqa_runner"),
            Path("packages/core/src/aqa_core"),
        )
        places = (Path("bench/harness"), *packages)
        self.assertEqual(
            starts.running(), {place: manifest.REPO_ROOT / place for place in places}
        )

    def test_a_copied_module_is_found_where_it_was_loaded_from(self) -> None:
        """The copy comes first on the path of a process that only imports. Then the
        module has no file at all."""
        place = "bench/harness/metrics.py"
        script = (
            "import sys, types, pathlib, starts\n"
            f"place = pathlib.Path({place!r})\n"
            "others = {k: v for k, v in starts.modules().items() if k != place}\n"
            f"root = pathlib.Path({str(manifest.REPO_ROOT)!r})\n"
            "assert others and others == {k: root / k for k in others}, others\n"
            "print(starts.modules()[place])\n"
            "sys.modules['metrics'] = types.ModuleType('metrics')\n"
            "print(starts.modules()[place])\n"
        )
        with tempfile.TemporaryDirectory() as name:
            copy = Path(name).resolve() / "metrics.py"
            shutil.copy(manifest.REPO_ROOT / place, copy)
            found = subprocess.check_output(
                [sys.executable, "-c", script],
                cwd=copy.parent,
                env=os.environ | {"PYTHONPATH": str(HARNESS)},
                text=True,
            )
        self.assertEqual(found.splitlines(), [str(copy), "None"])

    def test_this_repositorys_own_command_is_admitted(self) -> None:
        """Every module that `run.py` loads, in a process that starts no run."""
        script = (
            "import sys, pathlib\n"
            "sys.path.insert(0, 'bench/harness')\n"
            "sys.argv = ['bench/harness/run.py']\n"
            "import run, starts\n"
            "typed = {'run.py': pathlib.Path(sys.argv[0])}\n"
            "starts.admit(pathlib.Path('.'), 'run.py', typed)\n"
            "print(*sorted(path.stem for path in starts.modules()))\n"
        )
        command = [sys.executable, "-c", script]
        found = subprocess.check_output(command, cwd=manifest.REPO_ROOT, text=True)
        self.assertLessEqual({"flags", "metrics", "run", "starts"}, set(found.split()))

    def test_this_repositorys_own_flake_command_is_admitted(self) -> None:
        """Every module that `flake.py` loads, in a process that starts no run."""
        script = (
            "import sys, pathlib\n"
            "sys.path.insert(0, 'bench/harness')\n"
            "sys.argv = ['bench/harness/flake.py']\n"
            "import flake, starts\n"
            "typed = {'flake.py': pathlib.Path(sys.argv[0])}\n"
            "starts.admit(pathlib.Path('.'), 'flake.py', typed)\n"
            "print(*sorted(path.stem for path in starts.modules()))\n"
        )
        command = [sys.executable, "-c", script]
        found = subprocess.check_output(command, cwd=manifest.REPO_ROOT, text=True)
        self.assertLessEqual({"flake", "metrics", "run", "starts"}, set(found.split()))


class ElsewhereTestCase(StartsTestCase):
    """`guard` looks elsewhere for records before it looks for the hash files, which
    these repositories don't have."""

    def fresh(self) -> None:
        """Another repository, for the next of a test's cases."""
        super().setUp()

    def said(self) -> str:
        out = self.root / ".scratch/out"
        with self.assertRaises(ValueError) as raised:
            starts.guard(self.root, out, "conduit", None, content_hash=STATED)
        return str(raised.exception)

    def hide(self, *how: str) -> str:
        """The stash entry that holds the app's record, which leaves the disk."""
        self.put(self.head())
        self.repo.git("stash", "push", "-q", "-u", *how)
        return self.entry()

    def other(self, text: str) -> str:
        """A stash entry with no record in it."""
        (self.root / "notes.txt").write_text(text)
        self.repo.git("stash", "push", "-q", "-u")
        return self.entry()

    def worktree(self) -> Path:
        """A linked worktree at HEAD, outside the repository."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name).resolve() / "linked"
        self.repo.git("worktree", "add", "-q", "--detach", str(path))
        return path

    def entry(self) -> str:
        return self.repo.git("rev-parse", "refs/stash").strip()

    def lines(self) -> list[bytes]:
        """The log's, each with its newline."""
        return (self.root / LOG).read_bytes().splitlines(keepends=True)

    def left(self, ref: bytes | None, log: bytes | None) -> None:
        """What a power cut leaves of the stash's two files, None for no file."""
        for name, content in ((REF, ref), (LOG, log)):
            if content is None:
                (self.root / name).unlink()
            else:
                (self.root / name).write_bytes(content)

    def back_at(self, entry: str, log: bytes) -> None:
        """The loose ref is lost, so Git reads an older one from `packed-refs`."""
        (self.root / PACKED).write_text(f"{entry} refs/stash\n")
        self.left(None, log)


class ElsewhereTests(ElsewhereTestCase):
    def test_a_stashed_record_is_compared_in_a_sha256_repository_too(self) -> None:
        inner = ".scratch/inner"
        self.repo.git("init", "-q", "--object-format=sha256", inner)
        self.repo.root = self.root = self.root / inner
        self.folder = self.root / STARTS
        self.repo.head = self.repo.commit()
        path = self.put(self.head())
        self.repo.git("stash", "push", "-q", "-u")
        self.assertIn("stash@{0}: ", self.said())
        self.repo.git("stash", "apply", "-q")
        self.assertIn("not committed", self.said())
        path.write_text("fake")
        self.assertIn("stash@{0}: ", self.said())

    def test_git_is_asked_as_often_for_five_records_as_for_one(self) -> None:
        real, counts = subprocess.run, []
        for last in (1, 5):
            for number in range(1, last + 1):
                self.put(self.head(number=number))
            self.repo.git("stash", "push", "-q", "-u")
            for restored in (False, True):
                if restored:
                    self.repo.git("stash", "pop", "-q")
                    self.repo.git("stash", "push", "-q", "-u")
                    self.repo.git("stash", "apply", "-q")
                with patch("subprocess.run", side_effect=real) as asked:
                    said = self.said()
                self.assertEqual("stash@{0}: " in said, not restored, said)
                counts.append(asked.call_count)
            self.repo.git("stash", "clear")
        self.assertEqual(counts[:2], counts[2:])


class HiddenTests(ElsewhereTestCase):
    def test_what_a_clean_status_hides_is_refused_in_its_order(self) -> None:
        """A marked file, a hash file that isn't committed, the split's before the
        content's, and an `--out` in place of a tracked path."""
        out = self.root / "docs"
        out.mkdir()
        (out / "page.txt").write_text("fake-page")
        self.repo.commit()
        shutil.rmtree(out)

        def said() -> str:
            with self.assertRaises(ValueError) as raised:
                starts.guard(self.root, out, "conduit", None, content_hash=STATED)
            return str(raised.exception)

        for told in ("skip-worktree", "assume-unchanged"):
            self.repo.git("update-index", f"--{told}", "--", ".gitignore")
            self.assertEqual(
                said(),
                ".gitignore: Git was told not to show its changes (skip-worktree or "
                "assume-unchanged)",
            )
            self.repo.git("update-index", f"--no-{told}", "--", ".gitignore")
        for path in (manifest.SPLIT_HASH, freeze.CONTENT_HASH):
            self.assertEqual(said(), f"{path}: not committed")
            (self.root / path).parent.mkdir(exist_ok=True)
            (self.root / path).write_text("fake-hash\n")
            self.repo.git("add", "--", str(path))
            self.repo.git("commit", "-q", "-m", "x")
        self.assertEqual(
            said(), "--out: a path that Git tracks, or a folder with such a file"
        )


class DamagedStashTests(ElsewhereTestCase):
    """What a power cut can leave of the stash that hides the app's only record."""

    def test_a_list_that_lost_an_entry_is_refused(self) -> None:
        nuls = b"\0" * 41
        cases: dict[str, tuple[bytes | None, bytes | None]] = {
            "an empty ref, an empty log": (b"", b""),
            "an empty ref, no log": (b"", None),
            "a ref of NULs, an empty log": (nuls, b""),
            "a ref of NULs, no log": (nuls, None),
            "no ref, a log of NULs": (None, nuls * 4),
        }
        for name, (ref, log) in cases.items():
            with self.subTest(name):
                self.fresh()
                self.hide()
                self.assertIn("stash@{0}: ", self.said())
                self.left(ref, log)
                self.assertEqual(self.said(), UNREAD)
        with self.subTest("an older ref, no last newline"):
            self.fresh()
            older = self.other("older")
            self.hide()
            self.back_at(older, b"".join(self.lines())[:-1])
            self.assertEqual(self.said(), UNREAD)

    def test_what_still_passes(self) -> None:
        """The cases that bench/README.md, *What the guard can't see*, names."""

        def an_emptied_log() -> None:
            self.other("newer")
            (self.root / LOG).write_bytes(b"")

        def no_ref(log: bytes | None) -> Callable[[], None]:
            return lambda: self.left(None, log)

        def an_older_ref() -> None:
            first, _ = self.lines()
            self.back_at(first.split()[1].decode(), first)

        def two_lines_in_one() -> None:
            self.other("newer")
            first, *rest = self.lines()
            (self.root / LOG).write_bytes(first.rstrip(b"\n") + b"".join(rest))

        def a_new_stash_over_a_lost_line() -> None:
            (self.root / LOG).write_bytes(self.lines()[0])
            self.other("newer")

        def a_line_taken_out() -> None:
            self.other("newer")
            first, _, last = self.lines()
            (self.root / LOG).write_bytes(first + last)

        def by_hand(name: str) -> Callable[[], None]:
            def written() -> None:
                path = self.root / ".git" / name
                path.parent.mkdir(exist_ok=True)
                path.write_text(f"{self.entry()}\n")

            return written

        # And whether `git fsck` still names the commit of the record's entry.
        cases: dict[str, tuple[Callable[[], object], bool]] = {
            "a dropped entry": (lambda: self.repo.git("stash", "drop", "-q"), True),
            "no ref, an empty log": (no_ref(b""), True),
            "no ref, no log": (no_ref(None), True),
            "an emptied log": (an_emptied_log, True),
            "an older ref, no newest line": (an_older_ref, True),
            "two lines in one": (two_lines_in_one, False),
            "a new stash over a lost line": (a_new_stash_over_a_lost_line, False),
            "a line taken out": (a_line_taken_out, False),
            "a graft file": (by_hand("info/grafts"), False),
            "a shallow file": (by_hand("shallow"), False),
        }
        for name, (change, named) in cases.items():
            with self.subTest(name):
                self.fresh()
                self.other("older")
                record = self.hide()
                self.assertIn("stash@{0}: ", self.said())
                change()
                self.assertEqual(self.said(), NOTHING)
                found = self.repo.git("fsck", "--no-progress")
                self.assertEqual(f"dangling commit {record}\n" in found, named)


class AutostashTests(ElsewhereTestCase):
    def test_a_rebases_autostash_is_not_seen_until_it_ends(self) -> None:
        """Another case that the README names. No stash entry holds the record."""
        path = self.put(self.head())
        self.repo.git("add", "--", str(path))
        stop = ("-c", "sequence.editor=echo break >")
        self.repo.git(*stop, "rebase", "-q", "-i", "--autostash", "HEAD")
        self.assertFalse(path.exists())
        self.assertEqual(self.said(), NOTHING)
        self.repo.git("rebase", "--continue")
        self.assertEqual(path.read_bytes(), self.head().content)


class Torn(NamedTuple):
    """What a power cut left of the branch `other` beside its emptied file: `last` of
    the last line of its log, which puts `back` the tip, the record's own commit, an
    older one or none. There are `later` commits on top of the record's. The branch
    `moved` away and back, the tip's `tree` is empty, or a `tool`'s ref names the tip."""

    last: Callable[[bytes], bytes]
    later: int = 0
    moved: bool = False
    tree: bool = False
    tool: bool = False
    back: Literal["tip", "record", "older"] | None = None


class BrokenRefTests(ElsewhereTestCase):
    """A file among Git's refs that Git leaves out of its own list, with a warning at
    most: what a power cut can make of a branch's, and any other."""

    def unread(self, ref: str) -> str:
        return (
            f"{ref}: this file isn't a ref that Git can read, so put it right first "
            "(bench/README.md says how)"
        )

    def branch(self, *, packed: bool = False) -> tuple[Path, str]:
        """The file and the commit of a branch that has a start record and HEAD
        doesn't. With `packed`, `packed-refs` has an older line for it."""
        self.fresh()
        self.repo.git("branch", "other")
        if packed:
            self.repo.git("pack-refs", "--all")
        self.repo.git("checkout", "-q", "other")
        self.put(self.head())
        commit = self.repo.commit()
        self.repo.git("checkout", "-q", "-")
        self.assertEqual(self.said(), UNMERGED)
        return self.root / ".git" / OTHER, commit

    def test_a_damaged_branch_is_refused_until_it_is_put_right(self) -> None:
        """The way out is the one of bench/README.md, *The test split*, refusal 5."""
        cases: dict[str, Callable[[bytes], bytes]] = {
            "empty": lambda _: b"",
            "all NULs": lambda whole: b"\0" * len(whole),
            "cut short": lambda whole: whole[:20],
        }
        for packed in (False, True):
            for name, left in cases.items():
                with self.subTest(name, packed=packed):
                    file, commit = self.branch(packed=packed)
                    file.write_bytes(left(file.read_bytes()))
                    self.assertEqual(self.said(), self.unread(OTHER))
                    log = (self.root / ".git/logs" / OTHER).read_text()
                    last = log.splitlines()[-1].split()[1]
                    self.assertEqual(last, commit)
                    file.unlink()
                    self.repo.git("update-ref", OTHER, last)
                    self.assertEqual(self.said(), UNMERGED)

    def test_the_look_finds_the_record_whatever_leads_to_it(self) -> None:
        """Step 9's first command, typed before the damaged file is deleted, as the
        same bullet says. Without it, the guard passes unless the log has the commit."""

        def nuls(line: bytes) -> bytes:
            return b"\0" * len(line)

        look = TYPED["find the records"]
        self.assertIn(look, (manifest.REPO_ROOT / "bench/README.md").read_text())
        cases = {
            "the last line whole": Torn(lambda line: line, back="tip"),
            "the last line lost": Torn(lambda _: b"", back="older"),
            "a last line of NULs": Torn(nuls),
            "lost, a later commit on top": Torn(lambda _: b"", 1, back="record"),
            "NULs, a later commit on top": Torn(nuls, 1),
            "lost, moved away and back": Torn(lambda _: b"", moved=True, back="older"),
            "the later commit's root tree empty": Torn(nuls, 1, tree=True),
            "a ref of another kind": Torn(nuls, tool=True),
        }
        for (name, torn), short in product(cases.items(), (False, True)):
            with self.subTest(name, short=short):
                file, record = self.branch()
                path = f"{STARTS.as_posix()}/{self.head().name}"
                blob = self.repo.git("rev-parse", f"{record}:{path}").strip()
                tip = self.tears(torn, record, short=short)
                # It is the state that its name says.
                self.assertEqual(self.said(), self.unread(OTHER))
                heads = (self.root / ".git/logs/HEAD").read_text()
                self.assertEqual([record in heads, tip in heads], [not short] * 2)
                log = (self.root / ".git/logs" / OTHER).read_bytes()
                named = torn.back == "tip" or torn.later > 0 or torn.moved
                self.assertEqual(record.encode() in log, named)
                last = log.splitlines()[-1]
                back = last.decode().split(" ")[1] if last.strip(b"\0") else None
                commits = {"tip": tip, "record": record, "older": self.repo.head}
                self.assertEqual(back, torn.back and commits[torn.back])
                leads = f"git for-each-ref --format='%(refname)' --contains {record}"
                self.assertEqual(self.repo.shell(leads), [TOOL] * torn.tool)
                whole = self.repo.shell(f"git cat-file -t {tip}^{{tree}}")
                self.assertEqual(whole, ["tree"] * (not torn.tree))

                self.assertEqual(self.repo.shell(look), [blob])
                file.unlink()
                if back is not None:
                    self.repo.git("update-ref", OTHER, back)
                kept = torn.back in ("tip", "record")
                self.assertEqual(self.said(), UNMERGED if kept else NOTHING)

    def tears(self, torn: Torn, record: str, *, short: bool) -> str:
        """The tip of the branch, once `torn` is what is left of it. With `short`,
        `HEAD`'s log ends before the record's commit."""
        tip = record
        for _ in range(torn.later):
            self.repo.git("checkout", "-q", "other")
            (self.root / "later.txt").write_text("fake")
            tip = self.repo.commit()
            self.repo.git("checkout", "-q", "-")
        for commit in (self.repo.head, tip) if torn.moved else ():
            self.repo.git("update-ref", OTHER, commit)
        if torn.tool:
            self.repo.git("update-ref", TOOL, tip)
        tree = self.repo.git("rev-parse", f"{tip}^{{tree}}").strip()
        log, heads = (self.root / ".git/logs" / ref for ref in (OTHER, "HEAD"))
        *lines, last = log.read_bytes().splitlines(keepends=True)
        log.write_bytes(b"".join([*lines, torn.last(last)]))
        if short:
            lines = heads.read_bytes().splitlines(keepends=True)
            before = takewhile(lambda line: record.encode() not in line, lines)
            heads.write_bytes(b"".join(before))
        if torn.tree:
            place = self.root / ".git/objects" / tree[:2] / tree[2:]
            place.unlink()
            place.write_bytes(b"")
        (self.root / ".git" / OTHER).write_bytes(b"")
        return tip

    def test_the_largest_record_is_under_the_looks_limit(self) -> None:
        most = {"reason": "\U0001f600" * starts.MAX_REASON, "commit": "c" * 64}
        largest = self.head(number=999).model_copy(update=most)
        (limit,) = re.findall(r"\$2 < (\d+) ", TYPED["find the records"])
        self.assertLess(len(largest.content), int(limit))

    def test_a_damaged_branch_that_is_checked_out_ends_the_command(self) -> None:
        """There is no HEAD then. The way out is the same."""
        file, commit = self.branch()
        self.repo.git("checkout", "-q", "other")
        file.write_bytes(b"")
        out = self.root / ".scratch/out"
        with self.assertRaises(subprocess.CalledProcessError):
            starts.guard(self.root, out, "conduit", None, content_hash=STATED)
        file.unlink()
        self.repo.git("update-ref", OTHER, commit)
        self.assertEqual(self.said(), NOTHING)

    def test_a_checked_out_branch_with_no_commit_left_costs_no_file(self) -> None:
        """The bullet's own command. A plain `git checkout` refuses a changed file."""
        file, _ = self.branch()
        self.repo.git("branch", "-M", "main")
        self.repo.git("checkout", "-q", "other")
        (self.root / ".gitignore").write_text("fake")
        self.repo.commit()
        file.unlink()
        text = (manifest.REPO_ROOT / "bench/README.md").read_text()
        (off,) = re.findall(r"`(git symbolic-ref [^`]*)`", text)
        self.repo.shell("git checkout main", off)
        self.assertEqual(self.repo.git("rev-parse", "HEAD").strip(), self.repo.head)
        self.assertEqual((self.root / ".gitignore").read_text(), "fake")
        path = self.folder / self.head().name
        self.assertEqual(path.read_bytes(), self.head().content)

    def test_a_tag_and_a_remote_tracking_branch_are_put_right_by_a_fetch(self) -> None:
        """A tag has no log. The branch has an older line in `packed-refs`, and
        `origin/HEAD` names it, so Git leaves that out as well."""
        origin, self.repo = self.repo, Repo(self)
        self.root = self.repo.root
        self.repo.git("remote", "add", "origin", str(origin.root))
        self.repo.git("fetch", "-q")
        self.repo.git("pack-refs", "--all")
        self.put(self.head(), root=origin.root)
        commit = origin.commit()
        origin.git("tag", "v1")
        self.repo.git("fetch", "-q")
        name = origin.git("branch", "--show-current").strip()
        self.repo.git("remote", "set-head", "origin", name)
        for ref in (f"refs/remotes/origin/{name}", "refs/tags/v1"):
            with self.subTest(ref):
                file = self.root / ".git" / ref
                file.write_bytes(b"")
                self.assertEqual(self.said(), self.unread(ref))
                file.unlink()
                self.repo.git("fetch", "-q", "--tags")
                self.assertEqual(self.repo.git("rev-parse", ref).strip(), commit)
                self.assertRegex(self.said(), "^refs/remotes/.* so merge it first$")

    def test_it_is_refused_from_a_linked_worktree_too(self) -> None:
        file, _ = self.branch()
        self.root = self.worktree()
        file.write_bytes(b"")
        self.assertEqual(self.said(), self.unread(OTHER))
        file.unlink()
        self.assertEqual(self.said(), NOTHING)

    def test_any_other_file_there_is_refused_by_its_name(self) -> None:
        gone = "ref: refs/remotes/origin/gone\n"
        for name, (content, shown) in {
            "tags/v1": ("", "refs/tags/v1"),
            "heads/other.lock": ("", "refs/heads/other.lock"),
            "heads/.DS_Store": ("fake", "refs/heads/.DS_Store"),
            "remotes/origin/HEAD": (gone, "refs/remotes/origin/HEAD"),
            "heads/two/deep": ("", "refs/heads/two/deep"),
            "heads/whole 2": (f"{self.repo.head}\n", "'refs/heads/whole 2'"),
            "heads/x\u009b2J": ("", r"'refs/heads/x\x9b2J'"),
        }.items():
            with self.subTest(shown):
                file = self.root / ".git/refs" / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(content)
                self.assertEqual(self.said(), self.unread(shown))
                file.unlink()
                # A folder that this leaves empty is no ref and no file.
                self.assertEqual(self.said(), NOTHING)

    def test_one_behind_a_linked_folder_is_refused(self) -> None:
        """Git follows the link, and leaves the file out as it does any other."""
        elsewhere = self.root / ".scratch/elsewhere"
        elsewhere.mkdir(parents=True)
        (elsewhere / "whole").write_text(f"{self.repo.head}\n")
        (self.root / ".git/refs/heads/linked").symlink_to(elsewhere)
        self.assertEqual(self.said(), NOTHING)
        (elsewhere / "broken").write_bytes(b"")
        self.assertEqual(self.said(), self.unread("refs/heads/linked/broken"))

    def test_it_comes_after_heads_own_records_and_before_any_refs(self) -> None:
        self.branch()
        (self.root / ".git/refs/tags/v1").write_bytes(b"")
        self.assertEqual(self.said(), self.unread("refs/tags/v1"))
        path = self.put(self.head("shop"))
        self.repo.commit()
        path.unlink()
        self.assertRegex(self.said(), "^HEAD: its start record ")

    def test_what_still_passes(self) -> None:
        """The lost branches that bench/README.md, *What the guard can't see*, names."""
        for packed in (False, True):
            with self.subTest("the file is gone", packed=packed):
                file, _ = self.branch(packed=packed)
                file.unlink()
                self.assertEqual(self.said(), NOTHING)
        with self.subTest("an emptied packed-refs"):
            self.branch()
            self.repo.git("pack-refs", "--all")
            # HEAD's own branch has a file again.
            self.repo.commit()
            self.assertEqual(self.said(), UNMERGED)
            (self.root / PACKED).write_bytes(b"")
            self.assertEqual(self.said(), NOTHING)

    def test_a_damaged_reftable_still_passes_from_a_linked_worktree(self) -> None:
        """The README names this too. `refs/heads` is then a file and no folder."""
        inner = ".scratch/inner"
        self.repo.git("init", "-q", "--ref-format=reftable", inner)
        self.repo.root = self.root = self.root / inner
        self.repo.head = self.repo.commit()
        self.repo.git("checkout", "-q", "-b", "other")
        self.put(self.head(), root=self.root)
        self.repo.commit()
        self.repo.git("checkout", "-q", "-")
        tables = self.root / ".git/reftable/tables.list"
        self.root = self.worktree()
        self.assertEqual(self.said(), UNMERGED)
        tables.write_bytes(b"")
        self.assertEqual(self.said(), NOTHING)


class Damage(NamedTuple):
    """What is left of a stash's log and ref, the ref whole unless it is given. The
    record's entry has `older` entries below it and `newer` ones above, and one more
    was `dropped` before them all."""

    log: Callable[[list[bytes]], list[bytes]]
    ref: Literal["whole", "packed"] | bytes | None = "whole"
    older: int = 1
    newer: int = 0
    dropped: bool = False
    message: tuple[str, ...] = ()


class Lost(NamedTuple):
    """An entry that holds the record and whose own commit is missing. `error` is what
    `git fsck` then says of the commit. The entry's line in the log and the ref are
    there unless they are lost too. `rival` is another record of that name on disk.
    With `tree` its commit of untracked files is missing too, which leaves their tree."""

    error: str | None
    older: int = 0
    newer: int = 0
    empty: bool = False
    line: bool = True
    ref: bool = True
    rival: bool = False
    tree: bool = False


class RepairTests(ElsewhereTestCase):
    """The README's steps, typed where the list is damaged, with the guard as judge."""

    def setUp(self) -> None:
        super().setUp()
        self.copies = 0
        text = (manifest.REPO_ROOT / "bench/README.md").read_text()
        steps = text.partition("\n**Repairing the stash list.**")[2]
        steps = steps.partition("\n**A start record** ")[0]
        blocks = re.findall(r"```bash\n(.*?)\n *```", steps, re.DOTALL)
        lines = [line.strip() for block in blocks for line in block.splitlines()]
        self.assertEqual(lines, list(TYPED.values()))

    def types(self, step: str, **names: str) -> list[str]:
        """What the command of a step prints. `<copy>` is the last one that was made,
        unless `names` has another."""
        command = TYPED[step]
        for name, value in ({"copy": self.copy} | names).items():
            command = command.replace(f"<{name}>", value)
        # `cmp` says some differences on stderr, and `cp` its errors, which a terminal
        # shows too.
        both = ("is it here", "is it in place", "copy the records")
        seen = " 2>&1" if step in both else ""
        return self.repo.shell(TYPED["read bytes"], command + seen)

    @property
    def copy(self) -> str:
        return f".scratch/stash-{self.copies}"

    def cleans(self) -> None:
        """Steps 2 and 3."""
        self.copies += 1
        for step in ("make a copy", "copy the ref", "copy the log"):
            self.types(step)
        self.types("copy the packed refs")
        self.types("copy the records")
        if (self.root / LOG).exists():
            before, shown = self.lines(), self.types("show the unreadable")
            self.types("clean the log")
            self.assertEqual(len(shown) + len(self.lines()), len(before))

    def notes(self) -> list[str]:
        """Steps 4 to 6: the commits to store, each once."""
        found = [*self.types("the ref's own"), *self.types("the first column's")]
        for line in self.types("the dangling"):
            commit, _, subject = line.split(" ", 2)
            if subject.startswith(("untracked files on ", "index on ")):
                self.brings_back(commit)
            else:
                found.append(commit)
        ones = dict.fromkeys(found)
        left = [one for one in ones if self.types("is it an entry", commit=one)]
        return left or self.types("the last line's")

    def brings_back(self, part: str) -> None:
        """Every start record in a part of a lost entry that isn't here."""
        for path in self.types("a part's records", commit=part):
            self.types("make the folder")
            if self.types("is it here", commit=part, path=path):
                self.types("keep the other", path=path)
                self.types("bring one back", commit=part, path=path)

    def stores(self) -> Iterator[None]:
        """Steps 4 to 8, stopping after each command that changes the ref."""
        noted = self.notes()
        for step in ("delete the ref", "delete the packed ref"):
            self.types(step)
            yield
        for one in noted:
            self.types("store it", commit=one)
            yield
        wanted = {*noted, *self.types("what is in the log")}
        self.assertLessEqual(wanted, set(self.types("what is listed")))

    def looks(self) -> None:
        """Step 9, for each record that it finds. A name that is taken stays so."""
        for one in self.types("find the records"):
            shown = "\n".join(self.types("show a record", id=one))
            found = StartRecord.model_validate_json(shown)
            path = (STARTS / found.name).as_posix()
            place = self.root / path
            wanted = place.read_bytes() if place.exists() else found.content
            self.types("put it in place", id=one, path=path)
            self.assertEqual(place.read_bytes(), wanted)
            other = self.types("is it in place", id=one, path=path)
            self.assertEqual(other == [], wanted == found.content)

    def repairs(self) -> Iterator[None]:
        """Every step, stopping also once the log is clean."""
        self.cleans()
        yield
        yield from self.stores()

    def damaged(self, damage: Damage) -> tuple[list[str], str]:
        """A stash that the guard can't read: its entries, and the record's."""
        self.fresh()
        if damage.dropped:
            self.other("dropped")
            self.repo.git("stash", "drop", "-q")
        entries = [self.other(f"older {number}") for number in range(damage.older)]
        record = self.hide(*damage.message)
        entries.append(record)
        entries += [self.other(f"newer {number}") for number in range(damage.newer)]
        log = b"".join(damage.log(self.lines()))
        if damage.ref == "packed":
            self.back_at(entries[0], log)
        elif damage.ref == "whole":
            self.left((self.root / REF).read_bytes(), log)
        else:
            self.left(damage.ref, log)
        self.assertEqual(self.said(), UNREAD)
        return entries, record

    def whole_again(self, entries: list[str], record: str) -> None:
        """No entry is lost, the guard names the record's, and that one brings the
        record back."""
        listed = self.repo.git("rev-list", "-g", "refs/stash").split()
        self.assertLessEqual(set(entries), set(listed))
        named = f"stash@{{{listed.index(record)}}}: its start record "
        self.assertRegex(self.said(), f"^{re.escape(named)}")
        self.repo.git("stash", "apply", "-q", record)
        self.back()

    def back(self) -> None:
        """The record is on disk, and the guard has nothing to say about the stash."""
        path = self.folder / self.head().name
        self.assertEqual(path.read_bytes(), self.head().content)
        self.assertEqual(self.said(), NOTHING)

    def test_the_steps_keep_every_entry(self) -> None:
        def nuls(line: bytes) -> bytes:
            return b"\0" * len(line)

        cases = {
            "no ref": Damage(lambda lines: lines, ref=None),
            "no newest line": Damage(lambda lines: lines[:-1]),
            "neither": Damage(lambda lines: lines[:-1], ref=None),
            "neither, and a message": Damage(
                lambda lines: lines[:-1], ref=None, message=("-m", "fake")
            ),
            "both empty": Damage(lambda _: [], ref=b"", older=0),
            "a last line of NULs": Damage(lambda lines: [*lines[:-1], nuls(lines[-1])]),
            "a last line cut in its ID": Damage(
                lambda lines: [*lines[:-1], lines[-1][:60]]
            ),
            "no ref, a last line cut in its message": Damage(
                # Inside the last character's two bytes, which macOS's `cut` refuses.
                lambda lines: [*lines[:-1], lines[-1][:-2]],
                ref=None,
                message=("-m", "fak\u00e9"),
            ),
            "an older ref, no last newline": Damage(
                lambda lines: [*lines[:-1], lines[-1][:-1]], ref="packed"
            ),
            "the record's line of NULs": Damage(
                lambda lines: [lines[0], nuls(lines[1])[1:] + b"\n", lines[2]], newer=1
            ),
            "one that runs into the next": Damage(
                lambda lines: [lines[0], nuls(lines[1]), *lines[2:]], newer=2
            ),
        }
        for name, damage in cases.items():
            with self.subTest(name):
                entries, record = self.damaged(damage)
                for _ in self.repairs():
                    pass
                self.whole_again(entries, record)

    def test_steps_that_were_stopped_begin_again(self) -> None:
        """One entry is found by the ref, one by the line after its own, and the
        record's, like a dropped one, by `git fsck` alone."""
        damage = Damage(
            lambda lines: [lines[0], b"\0" * len(lines[1]), *lines[2:]],
            newer=2,
            dropped=True,
        )
        # A list can look whole in between, so nothing may be started then.
        for name, changes, said in (
            ("the log is clean", 1, NOTHING),
            ("the ref is gone", 3, UNREAD),
            ("one entry is stored", 4, NOTHING),
        ):
            with self.subTest(name):
                entries, record = self.damaged(damage)
                self.assertEqual(len(list(islice(self.repairs(), changes))), changes)
                self.assertEqual(self.said(), said)
                for _ in self.repairs():
                    pass
                self.whole_again(entries, record)

    def test_the_refs_own_entry_is_stored_before_a_dropped_one(self) -> None:
        """So whatever stops the steps next, the one that was surely lost is back."""
        damage = Damage(lambda lines: lines[:-1], dropped=True)
        entries, record = self.damaged(damage)
        self.assertEqual(sum(1 for _ in islice(self.repairs(), 4)), 4)
        self.assertEqual(self.entry(), record)
        self.whole_again(entries, record)

    def test_an_entry_whose_own_commit_is_lost_gives_its_record_back(self) -> None:
        reflog, pointer = "invalid reflog entry", "invalid sha1 pointer"
        cases = {
            "the only entry": Lost(reflog),
            "an empty object": Lost(reflog, older=1, empty=True),
            "under a newer one": Lost(reflog, older=1, newer=1),
            "its line too": Lost(pointer, older=1, line=False),
            "its line and the ref too": Lost(None, older=1, line=False, ref=False),
            "the ref too, under a newer one": Lost(reflog, newer=1, ref=False),
            "another record here": Lost(reflog, rival=True),
        }
        for name, lost in cases.items():
            with self.subTest(name):
                others, record = self.loses(lost)
                self.cleans()
                if lost.empty:
                    place = f"{record[:2]}/{record[2:]}"
                    self.types("move an empty object", object=place)
                    self.assertFalse((self.root / ".git/objects" / place).exists())
                found = self.repo.shell("LC_ALL=C git fsck --no-progress 2>&1")
                if lost.error is None:
                    self.assertNotIn(record, "".join(found))
                else:
                    self.assertIn(f"error: refs/stash: {lost.error} {record}", found)
                    self.types("take its line out", commit=record)
                for _ in self.stores():
                    pass
                self.assertLessEqual(set(others), set(self.types("what is listed")))
                self.back()
                if lost.rival:
                    kept = f".scratch/stash-{self.copies}/{self.rival.name}"
                    self.assertEqual(
                        (self.root / kept).read_bytes(), self.rival.content
                    )

    def test_a_record_that_only_a_tree_still_holds_comes_back(self) -> None:
        """Steps 1 to 8 don't find it, and the guard passes all the same. Step 9 finds
        it alone, and not a small file that quotes the command."""
        cases = {
            "the ref and the line whole": Lost("invalid reflog entry", older=1),
            "the line lost": Lost("invalid sha1 pointer", older=1, line=False),
            "both lost": Lost(None, older=1, line=False, ref=False),
        }
        for name, lost in cases.items():
            with self.subTest(name):
                others, record = self.loses(lost._replace(tree=True))
                quote = self.root / ".scratch/quote"
                quote.parent.mkdir()
                quote.write_text(TYPED["find the records"])
                self.repo.git("hash-object", "-w", str(quote))
                self.cleans()
                found = self.repo.shell("LC_ALL=C git fsck --no-progress 2>&1")
                if lost.error is not None:
                    self.assertIn(f"error: refs/stash: {lost.error} {record}", found)
                if lost.line:
                    self.types("take its line out", commit=record)
                for _ in self.stores():
                    pass
                self.assertEqual(set(self.types("what is listed")), set(others))
                self.assertFalse((self.folder / self.head().name).exists())
                self.assertEqual(self.said(), NOTHING)
                self.assertEqual(len(self.types("find the records")), 1)
                self.looks()
                self.back()

    def test_a_lost_commit_that_a_commit_graph_holds_is_no_entry(self) -> None:
        """Git can answer from the graph, without the commit."""
        whole, lost = self.other("fake"), self.hide()
        self.repo.git("commit-graph", "write", "--reachable")
        graph = self.root / ".git/objects/info/commit-graph"
        self.assertIn(bytes.fromhex(lost), graph.read_bytes())
        self.destroys(lost)
        ones = (whole, lost, f"{whole}^2")
        shown = [self.types("is it an entry", commit=one) for one in ones]
        self.assertEqual(shown, [[whole], [], []])

    def test_a_leftover_partial_is_not_a_record_that_is_here(self) -> None:
        """Step 9's `git hash-object`, which is typed from its sentence."""
        text = (manifest.REPO_ROOT / "bench/README.md").read_text()
        (here,) = re.findall(r"`(git hash-object [^`]*)`", text)
        path = self.put(self.head())
        self.repo.git("hash-object", "-w", str(path))
        path.rename(path.with_name(f"{path.name}.fake{starts.PARTIAL}"))
        lost = self.types("find the records")
        self.assertEqual([len(lost), self.repo.shell(here)], [1, []])
        self.cleans()
        self.looks()
        self.back()
        self.assertEqual(self.repo.shell(here), lost)

    def test_no_record_is_written_over_for_good(self) -> None:
        """Each lost entry holds a record of its own, all of one name, and one more is
        on disk. Step 4 moves each that it finds here to one place in the copy, so of
        four it keeps three."""
        for lost in (2, 3):
            with self.subTest(lost):
                self.fresh()
                records = [
                    self.head().model_copy(update={"plan": "sha256:" + each * 64})
                    for each in "abcd"[: lost + 1]
                ]
                for each in records[:-1]:
                    self.put(each)
                    self.repo.git("stash", "push", "-q", "-u")
                self.put(records[-1])
                entries = self.repo.git("rev-list", "-g", "refs/stash").split()
                self.assertEqual(len(entries), lost)
                for entry in entries:
                    self.destroys(entry)
                self.cleans()
                for entry in entries:
                    self.types("take its line out", commit=entry)
                for _ in self.stores():
                    pass
                wanted = {each.content for each in records}
                self.assertEqual(len(wanted & self.kept()), 3)
                self.looks()
                self.assertLessEqual(wanted, self.kept())
                self.assertEqual(self.said(), NOTHING)

    def test_a_mistyped_copy_costs_no_record(self) -> None:
        """Step 2's error names it, unlike the one when there is no folder of records.
        Mistyped in `mv` alone, the record that was here is still in the copy."""
        wrong = ".scratch/stahs-1"
        (none,) = self.types("copy the records")
        self.assertIn(str(STARTS), none)
        self.assertNotIn(self.copy, none)
        self.loses(Lost("invalid reflog entry", rival=True))
        self.cleans()
        (said,) = self.types("copy the records", copy=wrong)
        self.assertIn(wrong, said)
        (part,) = (
            line.split()[0]
            for line in self.types("the dangling")
            if " untracked files on " in line
        )
        path = (STARTS / self.rival.name).as_posix()
        self.types("keep the other", path=path, copy=wrong)
        self.types("bring one back", commit=part, path=path)
        self.assertEqual((self.root / path).read_bytes(), self.head().content)
        kept = self.root / self.copy / "starts" / self.rival.name
        self.assertEqual(kept.read_bytes(), self.rival.content)

    def kept(self) -> set[bytes]:
        """What the files hold that are in the folder of records or in the copy."""
        places = (self.folder, self.root / self.copy)
        files = (each for place in places for each in place.rglob("*"))
        return {each.read_bytes() for each in files if each.is_file()}

    def destroys(self, commit: str) -> None:
        (self.root / ".git/objects" / commit[:2] / commit[2:]).unlink()

    @property
    def rival(self) -> StartRecord:
        """Another start's record, under the name of the one that is lost."""
        return self.head().model_copy(update={"plan": "sha256:" + "b" * 64})

    def loses(self, lost: Lost) -> tuple[list[str], str]:
        """A stash whose record's entry lost its own commit, which the guard refuses:
        the other entries, and the lost one."""
        self.fresh()
        others = [self.other("older") for _ in range(lost.older)]
        record = self.hide()
        others += [self.other("newer") for _ in range(lost.newer)]
        lines = self.lines()
        self.assertEqual(len(lines), lost.older + 1 + lost.newer)
        if not lost.line:
            (self.root / LOG).write_bytes(b"".join(lines[: lost.older]))
        if not lost.ref:
            (self.root / REF).unlink()
        if lost.tree:
            self.destroys(self.repo.git("rev-parse", f"{record}^3").strip())
        gone = self.root / ".git/objects" / record[:2] / record[2:]
        gone.unlink()
        if lost.empty:
            gone.write_bytes(b"")
        if lost.rival:
            self.put(self.rival)
        out = self.root / ".scratch/out"
        with self.assertRaises((ValueError, subprocess.CalledProcessError)) as raised:
            starts.guard(self.root, out, "conduit", None, content_hash=STATED)
        if lost.newer or not lost.ref:
            self.assertEqual(str(raised.exception), UNREAD)
        else:
            self.assertIn("for-each-ref", str(raised.exception))
        return others, record


class ReplacedObjectTests(ElsewhereTestCase):
    """`git replace` has Git read another object in the place of one, without a word."""

    def test_a_replaced_stash_entry_hides_no_record(self) -> None:
        entry = self.hide()
        self.repo.git("replace", entry, "HEAD")
        self.assertRegex(self.said(), r"^stash@\{0\}: its start record ")

    def test_a_replaced_commit_of_another_branch_hides_no_record(self) -> None:
        self.repo.git("checkout", "-q", "-b", "other")
        self.put(self.head())
        commit = self.repo.commit()
        self.repo.git("checkout", "-q", "-")
        self.repo.git("replace", commit, "HEAD")
        self.assertRegex(self.said(), "^refs/heads/other: it has a start record ")


class NameTests(ElsewhereTestCase):
    """A name can hold what a terminal obeys, so only a plain one is printed as it is."""

    NAME = "x\x1b[2J\ny.json"

    def shows(self, said: str, start: str) -> None:
        self.assertTrue(said.startswith(start), ascii(said))
        self.assertIn(r"'bench/results/starts/x\x1b[2J\ny.json'", said)
        self.assertTrue(said.isprintable(), ascii(said))

    def test_a_name_in_this_checkout_is_escaped(self) -> None:
        self.put(self.head(), self.NAME)
        with self.assertRaises(ValueError) as raised:
            starts.records(self.root)
        self.shows(str(raised.exception), "'bench/results/starts/")

    def test_a_name_in_head_is_escaped(self) -> None:
        path = self.put(self.head(), self.NAME)
        self.repo.commit()
        path.unlink()
        self.shows(self.said(), "HEAD: its start record '")

    def test_a_branchs_name_is_escaped(self) -> None:
        """Git refuses ASCII's control characters in one. This is a C1 control
        character, which some terminals obey as they do ESC and `[`."""
        self.repo.git("checkout", "-q", "-b", "x\u009b2J")
        self.put(self.head())
        self.repo.commit()
        self.repo.git("checkout", "-q", "-")
        said = "it has a start record that HEAD doesn't, so merge it first"
        self.assertEqual(self.said(), rf"'refs/heads/x\x9b2J': {said}")

    def test_a_branch_whose_name_reads_as_two_lines_hides_no_record(self) -> None:
        """`str.splitlines` ends a line at U+0085 too, which Git allows in a name.
        Each half of this one is a branch without a record."""
        self.repo.git("branch", "-M", "main")
        self.repo.git("checkout", "-q", "-b", "main\u0085refs/heads/main")
        self.put(self.head())
        self.repo.commit()
        self.repo.git("checkout", "-q", "main")
        said = "it has a start record that HEAD doesn't, so merge it first"
        name = r"'refs/heads/main\x85refs/heads/main'"
        self.assertEqual(self.said(), f"{name}: {said}")

    def test_a_name_in_a_stash_entry_is_escaped(self) -> None:
        self.put(self.head(), self.NAME)
        self.repo.git("stash", "push", "-q", "-u")
        self.shows(self.said(), "stash@{0}: its start record '")

    def test_a_name_in_another_worktree_is_escaped(self) -> None:
        linked = self.worktree()
        path = self.put(self.head(), self.NAME, linked)
        self.shows(self.said(), f"worktree {linked}: its start record '")
        path.write_text("fake")
        self.shows(self.said(), f"worktree {linked}: '")
        path.unlink()
        path.mkdir()
        self.shows(self.said(), f"worktree {linked}: its '")

    def test_only_ascii_letters_digits_and_four_signs_are_plain(self) -> None:
        for name, shown in {
            "v1.conduit.1.json": "bench/results/starts/v1.conduit.1.json",
            "a_b-C.0": "bench/results/starts/a_b-C.0",
            "a b": "'bench/results/starts/a b'",
            "a;b": "'bench/results/starts/a;b'",
            "it's": '"bench/results/starts/it\'s"',
            "\u202ex": r"'bench/results/starts/\u202ex'",
            "e\u0301": r"'bench/results/starts/e\u0301'",
        }.items():
            with self.subTest(shown):
                path = self.put(self.head("shop"), name)
                with self.assertRaises(ValueError) as raised:
                    starts.records(self.root)
                self.assertEqual(str(raised.exception), f"{shown}: not a start record")
                path.unlink()


class StrayFileTests(ElsewhereTestCase):
    """A file in another worktree's folder of start records that is no record."""

    def setUp(self) -> None:
        super().setUp()
        self.linked = self.worktree()

    def refused(self, content: bytes, name: str) -> str:
        """What is said of the file `name` there, which stays as it is."""
        path = self.linked / STARTS / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        said = self.said()
        self.assertEqual(path.read_bytes(), content)
        self.assertEqual(list(path.parent.iterdir()), [path])
        path.unlink()
        self.assertRegex(said, f"^worktree {self.linked}: ")
        self.assertIn(f"{STARTS}/{name}", said)
        return said

    def test_a_file_that_no_record_could_be_is_one_to_delete(self) -> None:
        for name in (
            ".DS_Store",
            "notes.txt",
            "v1.conduit.0.json",
            "v1.conduit.1.JSON",
        ):
            with self.subTest(name):
                said = self.refused(b"fake", name)
                self.assertIn("holds nothing but start records", said)
                self.assertIn("this file can be deleted there", said)
                self.assertNotIn("its start record", said)

    def test_a_file_that_may_be_the_only_copy_of_a_record_is_not(self) -> None:
        whole = self.head().content
        document = json.dumps(self.head().model_dump()).encode()
        for name, content in (
            ("v1.conduit.1.json", whole),
            ("v1.conduit.1.json", b"fake"),
            ("v12.a0.120.json", b""),
            ("copy.json", whole),
            (".DS_Store", whole),
            ("copy.txt", document),
        ):
            with self.subTest(name, content=content[:4]):
                said = self.refused(content, name)
                self.assertNotIn("delete", said)
                self.assertRegex(said, ": its start record .* so bring it here first$")


class RecordsTests(StartsTestCase):
    def test_every_record_is_read_in_order_committed_or_not(self) -> None:
        self.assertEqual(starts.records(self.root), ())
        written = [self.head(number=n) for n in range(1, 12)]
        for each in written[:3]:
            self.put(each)
        self.repo.commit()
        for each in [*written[3:], self.head("shop")]:
            self.put(each)
        (self.folder / "v1.shop.2.json.0.partial").write_text("half a rec")
        self.assertEqual(starts.records(self.root), (*written, self.head("shop")))

    def test_a_folder_with_anything_else_in_it_is_refused_by_the_files_name(
        self,
    ) -> None:
        self.put(self.head())
        for name in ("notes.txt", "v1.shop.2.json"):
            with self.subTest(name):
                path = self.put(self.head("shop"), name)
                with self.assertRaisesRegex(ValueError, name):
                    starts.records(self.root)
                path.unlink()
        (self.folder / "more").mkdir()
        with self.assertRaisesRegex(ValueError, "starts/more"):
            starts.records(self.root)

    def test_a_missing_number_is_refused(self) -> None:
        for numbers in ((2,), (1, 3)):
            with self.subTest(numbers):
                for number in numbers:
                    self.put(self.head(number=number))
                self.put(self.head("shop"))
                with self.assertRaisesRegex(ValueError, "conduit.*missing"):
                    starts.records(self.root)
                shutil.rmtree(self.folder)

    def test_a_folder_behind_a_link_or_that_is_a_file_is_refused(self) -> None:
        (self.root / "real").mkdir()
        self.folder.parent.mkdir(parents=True)
        self.folder.symlink_to(self.root / "real")
        with self.assertRaisesRegex(ValueError, "bench/results/starts"):
            starts.records(self.root)
        self.folder.unlink()
        self.folder.write_text("")
        with self.assertRaisesRegex(ValueError, "bench/results/starts"):
            starts.records(self.root)


class ClaimTests(StartsTestCase):
    def test_a_record_in_place_reads_back_and_leaves_the_tree_clean(self) -> None:
        starts.claim(self.root, self.head())
        self.assertEqual(starts.records(self.root), (self.head(),))
        self.assertEqual(
            [path.name for path in self.folder.iterdir()], ["v1.conduit.1.json"]
        )
        self.assertFalse(self.dirty())

    def test_a_name_that_is_taken_is_refused_and_keeps_its_record(self) -> None:
        path = self.put(self.head())
        rival = self.head().model_copy(update={"plan": "sha256:" + "b" * 64})
        with self.assertRaisesRegex(ValueError, r"v1\.conduit\.1\.json"):
            starts.claim(self.root, rival)
        self.assertEqual(path.read_bytes(), self.head().content)
        self.assertEqual(list(self.folder.iterdir()), [path])

    def test_the_whole_record_is_on_disk_before_it_has_its_name(self) -> None:
        """Then the folder is forced, so a power cut can't lose the name."""
        done: list[str] = []
        sync, link = os.fsync, os.link

        def noting_sync(handle: int) -> None:
            size = os.fstat(handle).st_size
            whole = size == len(self.head().content)
            done.append("record" if whole else "folder")
            sync(handle)

        def noting_link(source: Path, name: Path) -> None:
            self.assertEqual(source.read_bytes(), self.head().content)
            self.assertEqual(source.suffix, ".partial")
            done.append("link")
            link(source, name)

        with (
            patch("starts.os.fsync", noting_sync),
            patch("starts.os.link", noting_link),
        ):
            starts.claim(self.root, self.head())
        self.assertEqual(done[:2], ["record", "link"])
        self.assertIn("folder", done[2:])

    def test_it_is_forced_past_the_drives_own_cache_where_that_can_be_asked(
        self,
    ) -> None:
        """macOS's fsync leaves the bytes there (man 2 fsync). The platform is faked:
        one that has F_FULLFSYNC, a file system that doesn't know it, a disk that
        fails, and a platform without it."""
        full, real = 51, os.fsync

        def drained(handle: int, command: int) -> int:
            self.assertEqual(command, full)
            done.append(("drained", os.fstat(handle).st_ino))
            return 0

        def refusing(number: int) -> Callable[[int, int], int]:
            def refuses(handle: int, command: int) -> int:
                drained(handle, command)
                raise OSError(number, "fake-refusal")

            return refuses

        def synced(handle: int) -> None:
            done.append(("synced", os.fstat(handle).st_ino))
            real(handle)

        path = self.put(self.head())
        inodes = [each.stat().st_ino for each in (path, *path.parents[:3])]
        both = [(how, each) for each in inodes for how in ("synced", "drained")]
        ways: dict[str, tuple[SimpleNamespace, list[tuple[str, int]]]] = {
            "it has it": (SimpleNamespace(F_FULLFSYNC=full, fcntl=drained), both),
            "no such call": (
                SimpleNamespace(F_FULLFSYNC=full, fcntl=refusing(errno.ENOTTY)),
                both,
            ),
            "not supported": (
                SimpleNamespace(F_FULLFSYNC=full, fcntl=refusing(errno.ENOTSUP)),
                both,
            ),
            "it hasn't": (SimpleNamespace(), both[::2]),
        }
        for name, (platform, wanted) in ways.items():
            done: list[tuple[str, int]] = []
            with (
                self.subTest(name),
                patch("starts.fcntl", platform),
                patch("starts.os.fsync", synced),
            ):
                starts.forced(path)
                self.assertEqual(done, wanted)
        broken = SimpleNamespace(F_FULLFSYNC=full, fcntl=refusing(errno.EIO))
        with patch("starts.fcntl", broken), self.assertRaises(OSError):
            starts.forced(path)

    def test_a_record_has_its_name_once_the_drive_has_it(self) -> None:
        done: list[str] = []
        link = os.link

        def linked(source: Path, name: Path) -> None:
            done.append("link")
            link(source, name)

        platform = SimpleNamespace(
            F_FULLFSYNC=51, fcntl=lambda *_: done.append("drained")
        )
        with patch("starts.fcntl", platform), patch("starts.os.link", linked):
            starts.claim(self.root, self.head())
        self.assertEqual(done, ["drained", "link", *["drained"] * 4])

    def test_half_a_record_dirties_nothing_and_no_reader_sees_it(self) -> None:
        def seen(*_: Path) -> None:
            self.assertFalse(self.dirty())
            self.assertEqual(starts.records(self.root), ())
            raise OSError("fake-full")

        with (
            patch("starts.os.link", seen),
            self.assertRaisesRegex(ValueError, "couldn't be written") as raised,
        ):
            starts.claim(self.root, self.head())
        self.assertNotIn("fake-full", str(raised.exception))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_of_two_processes_at_once_exactly_one_gets_the_name(self) -> None:
        """Each round, both are told the same root and claim the same record."""
        script = (
            "import sys, pathlib, starts, test_starts\n"
            "for line in sys.stdin:\n"
            "    root, commit = line.split()\n"
            "    try:\n"
            "        starts.claim(pathlib.Path(root), test_starts.record(commit))\n"
            "        print('won', flush=True)\n"
            "    except ValueError:\n"
            "        print('lost', flush=True)\n"
        )
        rivals = [
            subprocess.Popen(
                [sys.executable, "-c", script],
                cwd=HARNESS,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
            for _ in range(2)
        ]
        for number in range(40):
            root = self.root / str(number)
            root.mkdir()
            for rival in rivals:
                cast(IO[str], rival.stdin).write(f"{root} {self.repo.head}\n")
                cast(IO[str], rival.stdin).flush()
            answers = [cast(IO[str], rival.stdout).readline() for rival in rivals]
            self.assertEqual(sorted(answers), ["lost\n", "won\n"])
            self.assertEqual(starts.records(root), (self.head(),))
        for rival in rivals:
            rival.communicate()
            self.assertEqual(rival.returncode, 0)


class BelongingTests(unittest.TestCase):
    def test_a_plan_finds_its_record_whatever_its_spending_limit(self) -> None:
        first = record("c" * 40)
        plan_hash = run_report.plan_hash(PLAN)
        ours = record("c" * 40, number=2).model_copy(update={"plan": plan_hash})
        larger = PLAN | {"money": PLAN["money"] | {"max_usd": "9"}}
        for plan in (PLAN, larger):
            self.assertEqual(starts.record_of(plan, (first, ours)), ours)
        for name, changed in {
            "commit": "d" * 40,
            "rerun_reason": "Power cut",
            "machine": {"os": "Fake 2.0"},
            "hashes": {"manifest": "sha256:n"},
        }.items():
            with self.subTest(name):
                self.assertIsNone(
                    starts.record_of(PLAN | {name: changed}, (first, ours))
                )
        self.assertIsNone(starts.record_of(PLAN, ()))
