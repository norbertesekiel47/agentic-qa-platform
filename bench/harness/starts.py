"""The guard that lets the benchmark's test split run once (ADR-0022, D2 and its
#374 amendment; bench/README.md, *Benchmark run*).

A run of an app's test split counts from the moment its start record is in place
under bench/results/starts/, finished or not. A second run needs a reason, and
exactly one of two commands at once gets the record. A refusal is a ValueError that
names a path, an app or an option, never a value."""

import json
import os
import subprocess
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime
from itertools import groupby
from pathlib import Path
from typing import Annotated, Any, Final, Literal
from uuid import uuid4

import freeze
import manifest
from aqa_core.unlinked import Unread, folder, read_below
from pilot import Source
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError
from run_inputs import split_cases
from run_report import plan_hash, stamp

STARTS: Final = Path("bench/results/starts")
# The manifest's version, from its own file name: v1 of manifest.v1.json.
VERSION: Final = manifest.MANIFEST.name.split(".")[1]
# A record that isn't whole yet. The root .gitignore names the same suffix.
PARTIAL: Final = ".partial"
MAX_REASON: Final = 200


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
    app: str = Field(pattern=r"^[a-z][a-z0-9]*$")
    manifest: str = Field(pattern=r"^v[1-9][0-9]*$")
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
    if isinstance(raw, Unread):
        return None
    try:
        record = StartRecord.model_validate_json(raw)
    except ValidationError:
        return None
    return record if (record.name, record.content) == (name, raw) else None


def records(root: Path) -> tuple[StartRecord, ...]:
    """Every start record on disk, committed or not, by version, app and number.

    One file that isn't a record refuses them all, since nobody can tell which app it
    belonged to, and so does a missing number, which is what a deleted record leaves.
    A partial one is a run that hasn't started."""
    try:
        with folder(root.resolve(), STARTS.parts) as at, os.scandir(at) as entries:
            names = [each.name for each in entries if not each.name.endswith(PARTIAL)]
    except FileNotFoundError:
        return ()
    except OSError:
        raise ValueError(f"{STARTS}: not a plain folder") from None
    found = []
    for name in sorted(names):
        record = _record(root, name)
        if record is None:
            raise ValueError(f"{STARTS / name}: not a start record")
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
    finds its own record (#430)."""
    wanted = plan_hash(plan)
    return next((each for each in among if each.plan == wanted), None)


def read_source(root: Path, out: Path) -> Source:
    """`pilot.git_source`, except that the start record of a run at HEAD doesn't make
    the tree dirty. Without that, two apps could never share a commit: the first one's
    record would stop the second one's run.

    One `git status` lists every change, so a record that appears while this reads
    can't look like one."""
    here, there = root.resolve(), out.resolve()
    starts = here / STARTS
    # Git leaves `out` out of the status, which would hide a deleted record.
    if starts.is_relative_to(there) or there.is_relative_to(starts):
        raise ValueError(f"--out: it can't hold {STARTS} or be inside it")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", *args], cwd=root, env=env)

    inside = there.is_relative_to(here)
    outside = [f":(exclude,literal){there.relative_to(here)}"] if inside else []
    listed = ("status", "--porcelain", "-z", "--untracked-files=all", "--", ".")
    changes = [each for each in git(*listed, *outside).split(b"\0") if each]
    commit, tree = git("rev-parse", "HEAD", "HEAD^{tree}").decode().split()
    dirty = not all(_is_start(root, os.fsdecode(each), commit) for each in changes)
    return Source(commit, tree, dirty)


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


def guard(root: Path, app: str, reason: str | None) -> tuple[StartRecord, ...]:
    """`app`'s earlier runs, once both hashes match and it may run (again)."""
    if manifest.check(root):
        raise ValueError(
            f"{manifest.SPLIT_HASH}: missing, or not the hash of {manifest.MANIFEST} "
            "(manifest.py says which)"
        )
    if freeze.committed(root)["content"] != freeze.content_hash(root):
        raise ValueError(
            f"{freeze.CONTENT_HASH}: missing, or not the hash of the test cases, "
            "their specs and the toggle checks (freeze.py prints it)"
        )
    if not split_cases(root, app, "test"):
        raise ValueError(f"{app}: no test-split case")
    ours = (VERSION, app)
    earlier = tuple(each for each in records(root) if _series(each) == ours)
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
            os.fsync(file.fileno())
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
            os.fsync(handle)
        finally:
            os.close(handle)
