"""The guard that lets the benchmark's test split run once (ADR-0022, D2 and its
#374, #449, #457 and #540 amendments; bench/README.md, *Benchmark run*).

A run of an app's test split counts from the moment its start record is in place
under bench/results/starts/, finished or not. A second run needs a reason, and
exactly one of two commands at once gets the record. A refusal is a ValueError that
names a path, a ref, a stash entry, an app or an option, never a value.

flake.py runs its checks of the code, of the tree and of what is hidden too (#470)."""

import errno
import fcntl
import hashlib
import inspect
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from datetime import datetime
from itertools import groupby
from pathlib import Path
from types import ModuleType
from typing import Annotated, Any, Final, Literal
from uuid import uuid4

import aqa_core
import aqa_runner
import freeze
import manifest
from aqa_core.unlinked import Unread, folder, read_below
from pilot import Source
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError
from run_inputs import split_cases
from run_report import plan_hash, stamp
from toggle import HARNESS

STARTS: Final = Path("bench/results/starts")
# The manifest's version, from its own file name: v1 of manifest.v1.json.
VERSION: Final = manifest.MANIFEST.name.split(".")[1]
# A record that isn't whole yet. The root .gitignore names the same suffix.
PARTIAL: Final = ".partial"
MAX_REASON: Final = 200
# What `--content-hash` can be, and what is said of every fault in it: neither the hash
# nor what was typed, so it never tells how near a guess was (#540).
_STATED: Final = re.compile("[0-9a-f]{12,64}")
_UNSTATED: Final = (
    "--content-hash: must be the first 12 to 64 characters of the hash in "
    f"{freeze.CONTENT_HASH}, to say which frozen benchmark you mean, so that a dev "
    "command with one word changed can't start the test split"
)
# A start record's name, `<manifest>.<app>.<number>.json`, and the parts of it.
_VERSION: Final = "v[1-9][0-9]*"
_APP: Final = "[a-z][a-z0-9]*"
_NAME: Final = re.compile(rf"{_VERSION}\.{_APP}\.[1-9][0-9]*\.json")
_PLAIN: Final = re.compile("[A-Za-z0-9._/-]+")
# How a file system says that it doesn't know a command.
_NOT_KNOWN: Final = (errno.ENOTTY, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL)


def is_reason(text: str) -> bool:
    """Whether `text` can say why an app runs again: one short printable line."""
    return (
        0 < len(text) <= MAX_REASON and text.isprintable() and text == text.strip(" ")
    )


def _reason(text: str) -> str:
    if not is_reason(text):
        raise ValueError("not a reason")
    return text


def _stamped(text: str) -> str:
    if stamp(datetime.fromisoformat(text)) != text:
        raise ValueError("not a time that stamp writes")
    return text


type Stamp = Annotated[
    str,
    Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"),
    AfterValidator(_stamped),
]
type Commit = Annotated[str, Field(pattern=r"^([0-9a-f]{40}|[0-9a-f]{64})$")]
type Hash = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]


class StartRecord(BaseModel):
    """That one app's test split was started: `number` counts from 1 for each app and
    manifest version, `plan` is the hash of the run's plan (`plan_hash`), and `reason`
    says why it runs again, None on a first run."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    schema_version: Literal[1] = 1
    app: str = Field(pattern=f"^{_APP}$")
    manifest: str = Field(pattern=f"^{_VERSION}$")
    number: int = Field(ge=1)
    commit: Commit
    plan: Hash
    reason: Annotated[str, AfterValidator(_reason)] | None
    started_at: Stamp

    @property
    def name(self) -> str:
        return f"{self.manifest}.{self.app}.{self.number}.json"

    @property
    def content(self) -> bytes:
        """The file's bytes. A file that holds any others isn't a record."""
        text = json.dumps(self.model_dump(), indent=2, sort_keys=True)
        return f"{text}\n".encode()


def _record(root: Path, name: str) -> StartRecord | None:
    """The record in the file `name`, reached through no link: None unless the file
    is byte for byte what `claim` writes under that name."""
    raw = read_below(root.resolve(), (STARTS / name).as_posix())
    record = None if isinstance(raw, Unread) else _parsed(raw)
    if record is None or (record.name, record.content) != (name, raw):
        return None
    return record


def _parsed(raw: bytes) -> StartRecord | None:
    """The start record that `raw` spells, under whatever name and spacing."""
    try:
        return StartRecord.model_validate_json(raw)
    except ValidationError:
        return None


def _printed(path: str | Path) -> str:
    """`path`, or a ref's name, for a message: quoted and escaped unless it is plain,
    since either can hold what a terminal obeys."""
    text = str(path)
    return text if _PLAIN.fullmatch(text) else ascii(text)


def _names(root: Path) -> list[str]:
    """What is in `root`'s folder of start records, reached through no link. A
    partial one is a run that hasn't started."""
    with folder(root.resolve(), STARTS.parts) as at, os.scandir(at) as entries:
        return sorted(each.name for each in entries if not each.name.endswith(PARTIAL))


def records(root: Path) -> tuple[StartRecord, ...]:
    """Every start record on disk, committed or not, by version, app and number.

    One file that isn't a record refuses them all, since nobody can tell which app it
    belonged to, and so does a missing number, which is what a deleted record leaves."""
    try:
        names = _names(root)
    except FileNotFoundError:
        return ()
    except OSError:
        raise ValueError(f"{STARTS}: not a plain folder") from None
    found = []
    for name in names:
        record = _record(root, name)
        if record is None:
            raise ValueError(f"{_printed(STARTS / name)}: not a start record")
        found.append(record)
    found.sort(key=lambda each: (*_series(each), each.number))
    for (version, app), series in groupby(found, _series):
        if any(each.number != n for n, each in enumerate(series, 1)):
            raise ValueError(f"{STARTS}: a record of {app} on {version} is missing")
    return tuple(found)


def _series(record: StartRecord) -> tuple[str, str]:
    return record.manifest, record.app


def record_of(plan: dict[str, Any], among: Iterable[StartRecord]) -> StartRecord | None:
    """The record of the run that `plan` describes, None when there is none. A larger
    `--max-usd` is still the same run (`plan_hash`), so a stopped run that resumes
    finds its own record (#430). A verified run's plan is refused, and so is one with an
    overlay: a record is of `run.py`'s run on the committed config, and the hash alone
    would match one made for either."""
    if plan.get("kind") == "verified":
        raise ValueError(
            "kind: a verified run is of the dev split alone, so no start record is this "
            "plan's"
        )
    if plan.get("overlay") is not None:
        raise ValueError(
            "overlay: a run of the test split has none, so no start record is this "
            "plan's"
        )
    wanted = plan_hash(plan)
    return next((each for each in among if each.plan == wanted), None)


def running() -> Mapping[Path, Path]:
    """The code that makes a run's numbers: where each part of it is in a checkout,
    and where this process loaded it from."""
    return {
        HARNESS: Path(__file__).resolve().parent,
        Path("packages/runner/src/aqa_runner"): _loaded(aqa_runner),
        Path("packages/core/src/aqa_core"): _loaded(aqa_core),
    }


def _loaded(package: ModuleType) -> Path:
    return Path(inspect.getfile(package)).resolve().parent


def modules() -> Mapping[Path, Path | None]:
    """The harness modules this process has loaded: where each one is in a checkout,
    and the file it came from, None when it has none. A module is the harness's when
    a file beside this one has its name, so there is no list to keep."""
    beside = Path(__file__).resolve().parent.iterdir()
    return {
        HARNESS / path.name: _file(getattr(sys.modules[path.stem], "__file__", None))
        for path in sorted(beside)
        if path.suffix == ".py" and path.stem in sys.modules
    }


def _file(path: str | Path | None) -> Path | None:
    return None if path is None else Path(path).resolve()


def read_source(root: Path, out: Path) -> Source:
    """`pilot.git_source`, except that the start record of a run at HEAD doesn't make
    the tree dirty. Without that, two apps could never share a commit: the first one's
    record would stop the second one's run.

    One `git status` lists every change, so a record that appears while this reads
    can't look like one."""
    here, there = root.resolve(), out.resolve()
    # Git leaves `out` out of the status, which would hide a deleted record.
    if _inside(here / STARTS, there) or _inside(there, here / STARTS):
        raise ValueError(f"--out: it can't hold {STARTS} or be inside it")
    inside = there.is_relative_to(here)
    outside = [f":(exclude,literal){there.relative_to(here)}"] if inside else []
    listed = ("--porcelain", "--untracked-files=all", "--", ".")
    changes = _listed(root, "status", *listed, *outside)
    commit, tree = _git(root, "rev-parse", "HEAD", "HEAD^{tree}").decode().split()
    dirty = not all(_is_start(root, each, commit) for each in changes)
    return Source(commit, tree, dirty)


def _git(root: Path, *args: str) -> bytes:
    """What Git prints at `root`, without inherited GIT_* variables: GIT_DIR would
    outrank `root`. It reads each object as it was stored: one that `git replace` put
    in its place could hide a start record."""
    return subprocess.check_output(["git", *args], cwd=root, env=_env())


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return env | {"GIT_NO_REPLACE_OBJECTS": "1"}


def file_at(root: Path, commit: str, name: str) -> bytes:
    """What the file `name` holds in `commit`, read from Git as `_git` reads. So a change
    on disk that Git was told not to show isn't in it (#486). What Git says of a failure
    names the commit, so it is dropped."""
    command = ["git", "cat-file", "blob", f"{commit}:{name}"]
    found = subprocess.run(
        command, cwd=root, env=_env(), capture_output=True, check=False
    )
    if found.returncode:
        raise ValueError(f"{name}: Git has no such file at the report's commit")
    return found.stdout


def _listed(root: Path, command: str, *args: str) -> list[str]:
    """The entries of a Git command that can end each one with a NUL."""
    entries = _git(root, command, "-z", *args).split(b"\0")
    return [os.fsdecode(each) for each in entries if each]


def _lines(root: Path, *args: str) -> list[str]:
    """The lines that a Git command prints. `str.splitlines` would also end one at
    U+0085, which a ref's name can hold."""
    return [each for each in _git(root, *args).decode().split("\n") if each]


def _inside(path: Path, folder: Path) -> bool:
    return any(_same(each, folder) for each in (path, *path.parents))


def _same(one: Path, other: Path) -> bool:
    """Whether the file system takes two paths for one. A name that isn't there yet
    is compared whatever its case, since a disk may not tell two spellings apart."""
    try:
        return one.samefile(other)
    except (FileNotFoundError, NotADirectoryError):
        names = one.name.casefold(), other.name.casefold()
        return names[0] == names[1] and _same(one.parent, other.parent)


def _is_start(root: Path, change: str, commit: str) -> bool:
    """Whether `change`, an entry of `git status`, is an untracked start record of a
    run at `commit`. A tracked file's entry never starts with `??`."""
    place, _, name = change.rpartition("/")
    if place != f"?? {STARTS.as_posix()}":
        return False
    record = _record(root, name)
    return record is not None and record.commit == commit


@contextmanager
def refusing() -> Iterator[None]:
    """Name each refusal by the option that asked for the guard."""
    try:
        yield
    except ValueError as error:
        # A subclass, such as a UnicodeDecodeError, isn't ours and can quote a file.
        shown = str(error) if type(error) is ValueError else type(error).__name__
        raise ValueError(f"--split test: {shown}") from None


def admit(root: Path, script: str, typed: Mapping[str, Path | None]) -> None:
    """Refuse code that isn't `root`'s own, before anything of `root` is read, and an
    absolute path among those `typed`, by their option. The harness's `script` that was
    started is code too, and `typed` has the path it was started by under its name."""
    whose = "that of --root" if "--root" in typed else "this checkout's"
    started = {HARNESS / script: _file(typed[script])}
    for places in (running(), started, modules()):
        for place, loaded in places.items():
            if loaded != root.resolve() / place:
                raise ValueError(
                    f"{place}: the code that runs isn't {whose}, so the commit in the "
                    "report wouldn't be the one that made the numbers"
                )
    for option, path in typed.items():
        if path is not None and path.is_absolute():
            raise ValueError(
                f"{option}: must be a relative path, since the command is published "
                "as typed"
            )


def stated(text: str | None) -> str:
    """`text`, what `--content-hash` was given or None without it, once it has the form
    of a hash's start. `guard` compares it, when the hash is known to be right."""
    if text is None or _STATED.fullmatch(text) is None:
        raise ValueError(_UNSTATED)
    return text


def _merged(root: Path) -> None:
    """Refuse a start record that Git holds and this checkout doesn't: one of HEAD's
    that is gone from the disk, or one that another branch or tag has. Refuse also a
    file in the place of a ref that Git doesn't list: it leaves a damaged one out,
    with a warning at most, and a record there would go unseen.

    Other refs don't count. Some are a tool's snapshots of the working tree (Codex
    keeps such), which hold records that nobody has committed yet."""
    ours = _held(root, "HEAD")
    for entry in sorted(ours):
        name = entry.partition("\t")[2]
        if not (root / name).is_file():
            raise ValueError(f"HEAD: its start record {_printed(name)} isn't on disk")
    kinds = ("refs/heads", "refs/remotes", "refs/tags")
    # The files first: a branch that is made in between is then no file too many.
    files = {each for kind in kinds for each in _ref_files(root, kind)}
    refs = _lines(root, "for-each-ref", "--format=%(refname)", *kinds)
    if unread := files.difference(refs):
        # Git leaves out the `origin/HEAD` that names a damaged branch too, so the
        # branch comes first: putting it right does the same for the other.
        ref = min(unread, key=lambda each: (each.endswith("/HEAD"), each))
        raise ValueError(
            f"{_printed(ref)}: this file isn't a ref that Git can read, so put it "
            "right first (bench/README.md says how)"
        )
    for ref in refs:
        if not _held(root, ref) <= ours:
            raise ValueError(
                f"{_printed(ref)}: it has a start record that HEAD doesn't, so merge "
                "it first"
            )


def _ref_files(root: Path, kind: str) -> list[str]:
    """Each file below Git's folder `kind`, by the name of the ref it would be. Links
    are followed, as Git does. Refs in the reftable format have no such folder."""
    top = _git_path(root, kind)
    found = top.rglob("*", recurse_symlinks=True)
    files = [each.relative_to(top).as_posix() for each in found if not each.is_dir()]
    return [f"{kind}/{name}" for name in files]


def _held(root: Path, ref: str) -> set[str]:
    """The mode, blob and path of each start record that `ref` has."""
    return set(_listed(root, "ls-tree", "-r", ref, STARTS.as_posix()))


def _stashed(root: Path) -> None:
    """Refuse a start record that a stash entry has and this checkout's disk doesn't.

    An entry is a commit of the tracked files, whose second parent is the index. A
    third holds the untracked files, when they were stashed too."""
    for number, (commit, *parents) in enumerate(_stashes(root)):
        for tree in (commit, *parents[1:]):
            if lost := _lost(root, tree):
                raise ValueError(
                    f"stash@{{{number}}}: its start record {_printed(lost[0])} isn't "
                    "on disk here, byte for byte, so bring it back first "
                    f"(git stash apply stash@{{{number}}})"
                )


def _stashes(root: Path) -> list[list[str]]:
    """Each stash entry's commit and parents, in the order of `git stash list`.

    Without a word, Git leaves out an entry whose commit or line in the log is lost,
    and every entry when the ref is. So the list must have an entry for each line of
    the log, and start with the ref's. A ref's file must name an entry, and the log
    must end with a whole line: a power cut can leave either otherwise, with no line
    to count (#457)."""
    ref = "refs/stash"
    newest = _commits(root, "for-each-ref", "--format=%(objectname) %(parent)", ref)
    listed = _commits(root, "rev-list", "-g", "--parents", ref) if newest else []
    whole = not listed or listed[0] == newest[0]
    whole = whole and (bool(newest) or not _git_path(root, ref).is_file())
    # There is no such file without a stash, or when the refs aren't kept as files.
    with suppress(FileNotFoundError):
        *lines, rest = _git_path(root, f"logs/{ref}").read_bytes().split(b"\n")
        whole = whole and not rest and len(lines) == len(listed)
    if not whole:
        raise ValueError(f"{ref}: Git can't read all of its entries")
    # The ref outlives an emptied log, and still leads to its newest entry.
    return listed or newest


def _git_path(root: Path, name: str) -> Path:
    """Where Git keeps `name`, which all worktrees share for a stash or a branch."""
    path = _git(root, "rev-parse", "--git-path", name)
    return root / os.fsdecode(path).removesuffix("\n")


def _commits(root: Path, *args: str) -> list[list[str]]:
    """The commits on each line that a Git command prints."""
    return [line.split() for line in _lines(root, *args)]


def _lost(root: Path, tree: str) -> list[str]:
    """The start records in `tree` that aren't on disk here, byte for byte."""
    lost = []
    for entry in _held(root, tree):
        about, _, name = entry.partition("\t")
        raw = read_below(root.resolve(), name)
        here = isinstance(raw, bytes) and _is_blob(raw, about.split()[-1])
        if not (here or name.endswith(PARTIAL)):
            lost.append(name)
    return sorted(lost)


def _is_blob(raw: bytes, blob: str) -> bool:
    """Whether `blob` is Git's ID for a file that holds `raw`. A repository's IDs are
    SHA-1's or, longer, SHA-256's."""
    kind = "sha1" if len(blob) == 40 else "sha256"
    whole = b"blob %d\0" % len(raw) + raw
    return hashlib.new(kind, whole, usedforsecurity=False).hexdigest() == blob


def _in_worktrees(root: Path) -> None:
    """Refuse a start record that another worktree has and this checkout's disk
    doesn't, and a folder or a file there that can't be read. Any other file there is
    refused too, but only one that can't be a record is called one to delete.

    Only a folder that isn't there is passed over, whatever Git calls the worktree:
    one that it can't read is `prunable` too."""
    for line in _git(root, "worktree", "list", "--porcelain", "-z").split(b"\0"):
        key, _, path = os.fsdecode(line).partition(" ")
        if key != "worktree":
            continue
        other = Path(path)
        for name in _others(root, other):
            place = (STARTS / name).as_posix()
            raw = _there(other, place)
            if raw == read_below(root.resolve(), place):
                continue
            if _NAME.fullmatch(name) is None and _parsed(raw) is None:
                raise ValueError(
                    f"worktree {other}: {_printed(place)} is no start record, and its "
                    "folder holds nothing but start records, so this file can be "
                    "deleted there"
                )
            raise ValueError(
                f"worktree {other}: its start record {_printed(place)} isn't on disk "
                "here, byte for byte, so bring it here first"
            )


def _others(root: Path, other: Path) -> list[str]:
    """What the worktree `other` has in its folder of start records: nothing when it
    is `root`, or when there is no such folder."""
    try:
        return [] if _same(other, root) else _names(other)
    except FileNotFoundError:
        return []
    except OSError:
        raise ValueError(
            f"worktree {other}: its {STARTS} can't be read as a plain folder"
        ) from None


def _there(other: Path, place: str) -> bytes:
    raw = read_below(other.resolve(), place)
    if isinstance(raw, bytes):
        return raw
    raise ValueError(f"worktree {other}: its {_printed(place)} can't be read")


def nothing_hidden(root: Path, out: Path, committed: Iterable[Path] = ()) -> None:
    """Refuse what a clean `git status` can hide: a file whose changes Git was told
    not to show, one of `committed` that Git doesn't track, since it may ignore it,
    and a tracked path that `out` took the place of.

    Once nothing is hidden, each tracked file on disk is HEAD's."""
    tracked = set()
    for entry in _listed(root, "ls-files", "-v"):
        tag, _, name = entry.partition(" ")
        if tag != "H":
            raise ValueError(
                f"{name}: Git was told not to show its changes (skip-worktree or "
                "assume-unchanged)"
            )
        tracked.add(name)
    for path in committed:
        if path.as_posix() not in tracked:
            raise ValueError(f"{path}: not committed")
    here, there = root.resolve(), out.resolve()
    if any((here / name).is_relative_to(there) for name in tracked):
        raise ValueError("--out: a path that Git tracks, or a folder with such a file")


def guard(
    root: Path,
    out: Path,
    app: str,
    reason: str | None,
    *,
    content_hash: str,
    resume: bool = False,
) -> tuple[StartRecord, ...]:
    """`app`'s earlier runs, once nothing is hidden, both hashes match, the content
    hash starts with `content_hash`, as `stated` gave it, and the app may run (again).
    With `resume` no run is about to start, so `resumed` judges them instead."""
    _merged(root)
    _stashed(root)
    _in_worktrees(root)
    nothing_hidden(root, out, (manifest.SPLIT_HASH, freeze.CONTENT_HASH))
    if manifest.check(root):
        raise ValueError(
            f"{manifest.SPLIT_HASH}: missing, or not the hash of {manifest.MANIFEST} "
            "(manifest.py says which)"
        )
    if freeze.committed(root)["content"] != (frozen := freeze.content_hash(root)):
        raise ValueError(
            f"{freeze.CONTENT_HASH}: missing, or not the hash of the test cases, "
            "their specs and the toggle checks (freeze.py prints it)"
        )
    # Not before: only now is the committed hash known to be right.
    if not frozen.startswith(content_hash):
        raise ValueError(_UNSTATED)
    if not split_cases(root, app, "test"):
        raise ValueError(f"{app}: no test-split case")
    earlier = _earlier(root, app)
    if resume:
        return earlier
    if earlier and reason is None:
        raise ValueError(f"{app}: ran before, so it needs a --rerun-reason")
    if reason is not None and not earlier:
        raise ValueError(f"--rerun-reason: {app} hasn't run before")
    if reason is not None and not is_reason(reason):
        raise ValueError(
            f"--rerun-reason: must be 1 to {MAX_REASON} printable characters on one "
            "line, with no space at either end"
        )
    return earlier


def _earlier(root: Path, app: str) -> tuple[StartRecord, ...]:
    """The start records of `app` on this manifest version."""
    return tuple(each for each in records(root) if _series(each) == (VERSION, app))


def resumed(root: Path, plan: dict[str, Any]) -> StartRecord:
    """The start record of the run that `plan` describes, which has to be its app's
    newest: a run that was started again is over. The records are read each time, since
    another command can start the app meanwhile."""
    app = plan["app"]
    earlier = _earlier(root, app)
    record = record_of(plan, earlier)
    if record is None:
        raise ValueError(f"--resume: {app}: no start record is this run's")
    if record != earlier[-1]:
        raise ValueError(f"--resume: {app}: it was started again after this run")
    return record


def next_record(
    plan: dict[str, Any], earlier: tuple[StartRecord, ...], when: datetime
) -> StartRecord:
    """The start record of the run that `plan` describes. Two runs with one plan
    would leave a report that belongs to both."""
    if record_of(plan, earlier) is not None:
        raise ValueError(
            "--rerun-reason: an earlier run from this same source gave the same one"
        )
    return StartRecord(
        app=plan["app"],
        manifest=VERSION,
        number=len(earlier) + 1,
        commit=plan["commit"],
        plan=plan_hash(plan),
        reason=plan["rerun_reason"],
        started_at=stamp(when),
    )


def claim(root: Path, record: StartRecord) -> None:
    """Put `record` in place, whole, or refuse when its name is taken. From then on
    the run counts, even if this then raises because the disk couldn't be forced."""
    place = root / STARTS / record.name
    partial = place.with_name(f"{record.name}.{uuid4().hex}{PARTIAL}")
    try:
        place.parent.mkdir(parents=True, exist_ok=True)
        with partial.open("xb") as file:
            file.write(record.content)
            file.flush()
            _sync(file.fileno())
        # Fails when the name exists, where a rename would replace the other's record.
        os.link(partial, place)
        forced(place)
    except FileExistsError:
        raise ValueError(
            f"{STARTS / record.name}: another run of {record.app} just took it"
        ) from None
    except OSError:
        raise ValueError(f"{STARTS / record.name}: couldn't be written") from None
    finally:
        with suppress(OSError):
            partial.unlink()


def forced(path: Path) -> None:
    """Force `path` to disk, with the three directories that lead to it."""
    for place in (path, *path.parents[:3]):
        handle = os.open(place, os.O_RDONLY)
        try:
            _sync(handle)
        finally:
            os.close(handle)


def _sync(handle: int) -> None:
    """Force an open file or folder to disk. On macOS `os.fsync` can leave it in the
    drive's own cache, which F_FULLFSYNC empties (man 2 fsync). A platform or a file
    system without that keeps the plain one."""
    os.fsync(handle)
    command = getattr(fcntl, "F_FULLFSYNC", None)
    if command is None:
        return
    try:
        fcntl.fcntl(handle, command)
    except OSError as error:
        if error.errno not in _NOT_KNOWN:
            raise
