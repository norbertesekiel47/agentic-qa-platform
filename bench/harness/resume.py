"""What the stopped commands of a benchmark run left in its `--out`, read and checked
before a resumed one changes anything (#430; bench/README.md, *Resuming a stopped run*).

It writes nothing: run.py does, and makes the runs that are left. A refusal is a
ValueError that names a file or one of our own fields, never a value."""

import fcntl
import json
import os
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal

import run_report
from aqa_core.model_costs import CostRecord
from aqa_core.unlinked import Unread, folder, read_below
from aqa_runner.run_record import COSTS
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from results import Name, Receipt, Stop, intact
from run_report import Json
from scoring import STOPPED, FinishedRun, stopped_run

# A JSON file of ours, as it was read.
type Document = dict[str, Any]

# Where an app's `qa/` keeps its run records.
RECORDS: Final = (".aqa", "runs")
_RUN_ID: Final = "[0-9a-f-]{36}"
_COMMAND: Final = re.compile(r"([0-9]{4,})\.json")
_RUN: Final = re.compile(r"([0-9]{4,})(\.started)?\.json")
# Prices are floats, so no cost is near a thousand digits wide. An exact sum with a
# wider one, such as 1E+1000000, may not fit in memory.
_WIDEST: Final = 1000


class _File(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class _Command(_File):
    schema_version: Literal[1]
    number: int
    command: str
    stop: Stop | None


class _Mark(_File):
    """The start mark of a run that has a record."""

    schema_version: Literal[1]
    number: int
    case: Name | None
    spec: Name
    attempt: Literal[1, 2]
    # It becomes part of a path.
    run_id: str = Field(pattern=f"^{_RUN_ID}$")


class _Report(BaseModel):
    """What is used of a stopped command's report, beside the plan in it."""

    model_config = ConfigDict(strict=True, frozen=True)

    runs: list[object]
    unfinished: object
    completed: bool
    stops: list[Stop]
    source_unchanged: bool
    commands: list[str]


@contextmanager
def locked(out: Path) -> Iterator[None]:
    """`out`, for one command alone. The lock is gone once this process has ended,
    however it ended, and no child process keeps it."""
    try:
        handle = os.open(out, os.O_RDONLY | os.O_DIRECTORY)
    except (FileNotFoundError, NotADirectoryError):
        raise ValueError(f"{out}: no plan.json, so nothing to resume") from None
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError(f"{out}: another command is using it") from None
        yield
    finally:
        os.close(handle)


def stopped_plan(out: Path) -> Document:
    """The plan of the run in `out`."""
    path = out / "plan.json"
    if not _there(path):
        raise ValueError(f"{out}: no plan.json, so nothing to resume")
    plan, _ = _document(path)
    try:
        run_report.plan_hash(plan)
    except (LookupError, TypeError, AttributeError, ValueError):
        raise ValueError(f"{path}: can't be read") from None
    return plan


def same_plan(out: Path, stopped: Document, now: Json) -> None:
    """Refuse to go on with another run than the one that stopped."""
    if run_report.plan_hash(stopped) == run_report.plan_hash(now):
        return
    # As JSON holds them, and without the one figure that may differ.
    both = [json.loads(json.dumps(each)) for each in (stopped, now)]
    for plan in both:
        plan["money"].pop("max_usd", None)
    raise ValueError(
        f"{out / 'plan.json'}: {_differing(*both)}: not what this command would run"
    )


def _differing(found: Document, wanted: Document) -> str:
    """The names in `wanted` that `found` lacks or has another value for. A name that
    `found` alone has isn't one of ours, so it isn't shown."""
    names = [k for k, v in wanted.items() if k not in found or found[k] != v]
    return ", ".join(sorted(names)) or "its fields"


@dataclass(frozen=True)
class Stopped:
    """What a run has when a command resumes it.

    - `commands`: the line of each command so far.
    - `stops`: the stop of each of them, the newest one's last.
    - `receipts`: one for each run, that of the run cut short included.
    - `finished`: what each of those runs showed, and `spent` what they cost.
    - `closing`: the last receipt, when it isn't on disk yet.
    - `aside`: where the report in `--out` goes, None when there is none.
    - `missing`: whether the plan has a run without a receipt.
    """

    commands: list[str]
    stops: list[Json]
    receipts: list[Json]
    finished: tuple[FinishedRun, ...]
    spent: Decimal
    closing: Json | None
    aside: Path | None
    missing: bool


def read(out: Path, plan: Document, qa: Path) -> Stopped:
    """What the run of `plan` left in `out`, once all of it fits together. `qa` is
    its app's, which has the runs' own records."""
    files = _files(out, qa)
    stop, aside = _newest(out, plan, files)
    closing = (
        None if files.under_way is None else files.under_way.closed(files.receipts)
    )
    receipts = files.receipts if closing is None else [*files.receipts, closing]
    runs = [Receipt.model_validate_json(json.dumps(each)) for each in receipts]
    finished = tuple(each.finished for each in runs)
    return Stopped(
        commands=files.commands,
        stops=[*files.stops, stop],
        receipts=receipts,
        finished=finished,
        spent=run_report.total(each.spent for each in runs),
        closing=closing,
        aside=aside,
        missing=_missing(out / "runs", plan, receipts, finished),
    )


def nothing_newer(out: Path, found: Stopped, started: str, qa: Path) -> None:
    """Refuse an `out` that lacks the last runs of its app, whose `qa/` has a record of
    each: it lost them, or it is a copy of one that went on, and would make them again.
    Anything else that ran on the app since is refused too, because a record doesn't
    say what made it.

    Run IDs are UUIDv7s, so they sort by time. When `out` has none, the time `started`
    stands in. An empty record is that of a run that ended before its first step."""
    place, runs = qa.joinpath(*RECORDS), out / "runs"
    ids = [str(each["run_id"]) for each in found.receipts if each.get("run_id")]
    known = max(ids, default="")
    try:
        names = [each for each in _names(qa, RECORDS) if re.fullmatch(_RUN_ID, each)]
    except FileNotFoundError:
        names = []
    except OSError:
        raise ValueError(f"{place}: not a plain folder") from None
    if known and known not in names:
        raise ValueError(f"{place / known}: missing, and it's the last run's in {runs}")
    for name in sorted(names):
        if name > (known or _first_id(started)) and not _empty(qa, name):
            raise ValueError(f"{place / name}: a newer run than the last in {runs}")


def _first_id(started: str) -> str:
    """What the ID of a run since `started` can't be below: a UUIDv7 starts with its
    time in milliseconds."""
    stamp = f"{int(datetime.fromisoformat(started).timestamp() * 1000):012x}"
    return f"{stamp[:8]}-{stamp[8:]}"


def _empty(qa: Path, name: str) -> bool:
    """Whether a run's record is a folder with nothing in it."""
    try:
        return not _names(qa, (*RECORDS, name))
    except OSError:
        return False


def _names(root: Path, folders: Sequence[str]) -> list[str]:
    """What is in the folder `folders` below `root`, reached through no link."""
    with folder(root.resolve(), folders) as at, os.scandir(at) as entries:
        return [each.name for each in entries]


@dataclass(frozen=True)
class _UnderWay:
    """The start mark of a run that has no receipt, and what the run spent."""

    mark: Json
    calls: list[CostRecord]

    @property
    def reported(self) -> Json:
        """As the report of its command has it."""
        return self.mark | {"calls": run_report.costs(self.calls)}

    def closed(self, earlier: Sequence[Json]) -> Json:
        """Its receipt, after the `earlier` ones. Nothing else of its own record is
        used, not even an answer."""
        repeats = earlier[-1] if earlier and self.mark["attempt"] == 2 else None
        cut = stopped_run(str(self.mark["spec"]))
        return run_report.receipt(
            self.mark, cut, self.calls, seconds=None, repeats=repeats
        )


@dataclass(frozen=True)
class _Files:
    """What `commands/` and `runs/` hold: each command's line, the stop that each but
    the first resumed from, each receipt, and the run that has none."""

    commands: list[str]
    stops: list[Document]
    receipts: list[Json]
    under_way: _UnderWay | None

    def reported(self, number: int) -> Document:
        """What the report of the command `number` says of them. Only the newest can
        have stopped for a reason that isn't here."""
        newest = number == len(self.commands)
        after = len(self.receipts) if newest else self.stops[number - 1]["after_run"]
        left = None if self.under_way is None else self.under_way.reported
        if after < len(self.receipts):
            # A command that was killed at once had closed this run already.
            closed = self.receipts[after]
            left = {name: closed[name] for name in (*_Mark.model_fields, "calls")}
        return {
            "runs": self.receipts[:after],
            "unfinished": left,
            "commands": self.commands[:number],
            "stops": self.stops[:number],
        }


def _files(out: Path, qa: Path) -> _Files:
    commands = _commands(out / "commands")
    stops = [each.stop for each in commands if each.stop is not None]
    receipts, under_way = _runs(out / "runs", qa)
    after = [stop.after_run for stop in stops]
    for number, each in enumerate(after, 2):
        if each > len(receipts):
            raise ValueError(
                f"{out / 'commands' / _name(number)}: stop: after a run with no receipt"
            )
    for before, receipt in enumerate(receipts):
        if receipt["outcome"] == STOPPED and before not in after:
            raise ValueError(
                f"{out / 'runs' / _name(before + 1)}: outcome: no command stopped "
                "during this run"
            )
    lines = [each.command for each in commands]
    return _Files(lines, [stop.model_dump() for stop in stops], receipts, under_way)


def _there(path: Path) -> bool:
    """Whether `path` is there, a link to nothing included."""
    return path.exists(follow_symlinks=False)


def _document(path: Path) -> tuple[Document, bytes]:
    """The object in the JSON file `path`, and the file's bytes."""
    with suppress(OSError, ValueError, RecursionError):
        raw = path.read_bytes()
        document = json.loads(raw)
        if isinstance(document, dict):
            return document, raw
    raise ValueError(f"{path}: can't be read")


def _shaped[Read: BaseModel](path: Path, raw: bytes, shape: type[Read]) -> Read:
    try:
        return shape.model_validate_json(raw)
    except ValidationError as error:
        # Its message quotes what it was given, so only our own fields leave here.
        wrong = {each["loc"][0] for each in error.errors() if each["loc"]}
    names = ", ".join(sorted(shape.model_fields.keys() & wrong)) or "all of it"
    raise ValueError(f"{path}: {names}: not what run.py writes")


def _name(number: int) -> str:
    """The file of a command or of a run's receipt."""
    return f"{number:04}.json"


def _mark_of(receipt: Path) -> Path:
    return receipt.with_suffix(".started.json")


def _count(place: Path, pattern: re.Pattern[str]) -> int:
    """How many numbers the files of `place`, a folder of `--out`, have. They count up
    from 1. A file with another name than `pattern`'s isn't ours. Behind a link the
    files would be outside `--out`, whose lock doesn't cover them."""
    try:
        names = _names(place.parent, (place.name,))
    except OSError:
        raise ValueError(f"{place}: not a plain folder") from None
    found = [match for name in names if (match := pattern.fullmatch(name))]
    numbers = sorted({int(each[1]) for each in found})
    for wanted, number in enumerate(numbers, 1):
        if number != wanted:
            raise ValueError(
                f"{place / _name(number)}: the numbers before it have a gap"
            )
    return len(numbers)


def _commands(place: Path) -> list[_Command]:
    """Each command so far. All but the first name the stop they resumed from."""
    count, after = _count(place, _COMMAND), 0
    if not count:
        raise ValueError(f"{place / _name(1)}: missing")
    found = []
    for number in range(1, count + 1):
        path = place / _name(number)
        command = _shaped(path, _document(path)[1], _Command)
        if command.number != number:
            raise ValueError(f"{path}: number: another command's")
        if (command.stop is None) != (number == 1):
            raise ValueError(f"{path}: stop: null for the first command, and no other")
        if command.stop is not None:
            if command.stop.after_run < after:
                raise ValueError(f"{path}: stop: after_run goes down")
            after = command.stop.after_run
        found.append(command)
    return found


def _runs(place: Path, qa: Path) -> tuple[list[Json], _UnderWay | None]:
    """The receipt of each run, and the last run when it has none."""
    count = _count(place, _RUN)
    found: list[Json] = []
    for number in range(1, count + 1):
        path = place / _name(number)
        if _there(path):
            found.append(_receipt(path, number))
        elif number == count:
            mark = _mark_of(path)
            left = _under_way(mark, number, qa)
            if left.mark["run_id"] in [each.get("run_id") for each in found]:
                raise ValueError(f"{mark}: run_id: another run's")
            return found, left
        else:
            raise ValueError(f"{_mark_of(path)}: no receipt, and not the last run's")
    return found, None


def _receipt(path: Path, number: int) -> Document:
    document, raw = _document(path)
    if document.get("outcome", "") is None:
        raise ValueError(
            f"{path}: outcome: null, since the scorer refused this run's evidence"
        )
    receipt = _shaped(path, raw, Receipt)
    if not intact(document):
        raise ValueError(f"{path}: digest: not its receipt's")
    if receipt.number != number:
        raise ValueError(f"{path}: number: another run's")
    # A run that got no record left no mark.
    mark = _mark_of(path)
    if document.get("run_id") is None:
        if _there(mark):
            raise ValueError(f"{mark}: its run's receipt has no run_id")
    elif _document(mark)[0] != {k: document.get(k) for k in _Mark.model_fields}:
        raise ValueError(f"{mark}: not what its run's receipt says")
    return document


def _under_way(path: Path, number: int, qa: Path) -> _UnderWay:
    mark = _shaped(path, _document(path)[1], _Mark)
    if mark.number != number:
        raise ValueError(f"{path}: number: another run's")
    return _UnderWay(mark.model_dump(), _calls(path, mark.run_id, qa.resolve()))


def _calls(path: Path, run_id: str, qa: Path) -> list[CostRecord]:
    """Each priced response of the run that `path` marks, from the run's own record.
    None is left out, or the run could spend past `--max-usd`."""
    record = (*RECORDS, run_id)
    raw = read_below(qa, "/".join((*record, COSTS)))
    if raw is Unread.ABSENT:
        # No response was priced, unless the whole record is gone.
        try:
            with folder(qa, record):
                return []
        except OSError:
            raise ValueError(f"{path}: run_id: its run record can't be read") from None
    if isinstance(raw, bytes):
        *lines, rest = raw.split(b"\n")
        if lines and not rest:
            with suppress(ValidationError):
                calls = [CostRecord.model_validate_json(line) for line in lines]
                if all(abs(each.cost_usd.adjusted()) < _WIDEST for each in calls):
                    return calls
    raise ValueError(f"{path}: run_id: its run's {COSTS} can't be read whole")


def _newest(out: Path, plan: Document, files: _Files) -> tuple[Json, Path | None]:
    """The stop of the newest command, and where the report in `out` goes, once it
    says what the files beside it say."""
    ended: Json = {"after_run": len(files.receipts), "why": "no_report"}
    path = out / "report.json"
    if not _there(path):
        return ended, None
    report, raw = _document(path)
    given = _shaped(path, raw, _Report)
    if given.completed:
        raise ValueError(f"{path}: completed: the run did, so nothing is left of it")
    number, newest = len(given.commands), len(files.commands)
    if not 1 <= number <= newest or len(given.stops) != number:
        raise ValueError(f"{path}: commands, stops: not one for each command")
    aside = out / "commands" / f"{number:04}.report.json"
    if _there(aside):
        raise ValueError(f"{path}: commands: {aside.name} is there already")
    stops = [stop.model_dump() for stop in given.stops]
    if not given.source_unchanged:
        stops[-1]["why"] = "source_changed"
    wanted = plan | files.reported(number)
    # An earlier command's report is one that a killed resume hadn't put aside, and
    # then the newest command has none.
    if number == newest:
        wanted["stops"] = [*files.stops, ended | {"why": stops[-1]["why"]}]
        ended = stops[-1]
    found = {name: report[name] for name in ("runs", "unfinished", "commands")}
    found |= run_report.plan_of(report) | {"stops": stops}
    if found != wanted:
        names = _differing(found, wanted)
        raise ValueError(f"{path}: {names}: not what the files beside it say")
    return ended, aside


def _missing(
    place: Path,
    plan: Document,
    receipts: Sequence[Json],
    finished: Sequence[FinishedRun],
) -> bool:
    """Whether the plan has a run without a receipt, once the receipts are the runs
    that it has, in its order."""
    left = iter(zip(receipts, finished, strict=True))
    for case in (None, *plan["cases"]["selected"]):
        for spec in plan["specs"]["selected"]:
            for attempt in (1, 2):
                receipt, ended = next(left, (None, None))
                if receipt is None or ended is None:
                    return True
                path = place / f"{receipt['number']:04}.json"
                run = receipt["case"], receipt["spec"], receipt.get("attempt")
                if run != (case, spec, attempt):
                    raise ValueError(f"{path}: not the run that the plan has there")
                if ended.answered:
                    break
            else:
                if case is None:
                    raise ValueError(
                        f"{path}: the spec gave no answer twice on the clean app"
                    )
    for receipt, _ in left:
        path = place / f"{receipt['number']:04}.json"
        raise ValueError(f"{path}: not a run that the plan has")
    return False
