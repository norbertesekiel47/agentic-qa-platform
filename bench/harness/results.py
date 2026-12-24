"""Turn finished benchmark runs into one results file: the JSON, and the Markdown made
from it alone (#374; TESTING.md §5, ADR-0015).

It reads each run's report.json, scores its receipts again, and computes every figure
with metrics.py. It starts nothing: no Docker, no browser and no model.
bench/README.md, *Results files*, has the JSON's keys. A refusal is a ValueError that
names a file, an app or a field, never a value.

Run: uv run python bench/harness/results.py write DIR [DIR ...] [--root DIR]
     uv run python bench/harness/results.py table FILE.json
"""

import argparse
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Final, Literal

import manifest
import metrics
import run_report
import starts
from aqa_core.spec import InvariantName, canonical_hash
from manifest import Case
from metrics import BenignCase, BugCase, Count, Rate
from pilot import _sha256
from pilot_report import write_once
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from results_table import file_name, render
from run_inputs import split_cases
from run_report import Json, Record, Why, usd
from scoring import (
    STOPPED,
    Ending,
    FinishedRun,
    PairRuns,
    Scores,
    score,
    score_pair,
)
from starts import Commit, Hash, Stamp, StartRecord

RESULTS: Final = Path("bench/results")
SCHEMA_VERSION: Final = 1
# The bootstrap's seed: this issue's number. Nobody can choose another, since one
# could be picked for the interval it gives (ADR-0015's #374 amendment).
SEED: Final = 374

# Why a figure isn't there, each in one fixed sentence.
NO_BUG: Final = "There was no bug to detect"
NOT_DETECTED: Final = "No bug was detected"
NO_CHANGE: Final = "There was no harmless change to repair"
NO_CLEAN_RUN: Final = "No spec ran on the clean app"
NO_OTHER_SPEC: Final = "No other spec gave an answer"
NO_MODEL_CALL: Final = "No run that ended called a paid model"
NO_FLAKE: Final = "Repeated replays aren't measured yet (#375)"
NO_TIME: Final = "Replay time isn't measured yet (#375)"
NO_REPLAY_COST: Final = "The cost of a plain replay isn't measured yet (#375)"
NO_VERIFIED: Final = "The checks that a model makes aren't measured yet (#393)"


# What a results file needs of a report, and nothing else of it: a published string
# that isn't free text (a command, the machine, a model) has to match its pattern.

type Name = Annotated[str, Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
type Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
type Input = Annotated[
    str, Field(pattern=r"^(manifest|(spec|script):[a-z0-9]+(-[a-z0-9]+)*)$")
]
type Usd = Annotated[Decimal, Field(ge=0)]


class _Read(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)


class Call(_Read):
    cost_usd: Usd


class Receipt(_Read):
    number: int
    case: Name | None
    spec: Name
    outcome: Ending
    failed_expectations: list[int]
    violated_invariants: list[InvariantName]
    complete: bool
    settled: bool
    proposed: bool
    calls: list[Call]
    digest: Hash

    @property
    def spent(self) -> Decimal:
        return run_report.total(call.cost_usd for call in self.calls)

    @property
    def finished(self) -> FinishedRun:
        return FinishedRun(
            spec_id=self.spec,
            outcome=self.outcome,
            failed_expectations=frozenset(self.failed_expectations),
            violated_invariants=frozenset(self.violated_invariants),
            complete=self.complete,
            settled=self.settled,
            proposed=self.proposed,
        )


class Selected(_Read):
    selected: list[Name]


class Specs(Selected):
    model_checked: list[Name]


class Machine(_Read):
    os: str
    architecture: str
    chromium: str


class Model(_Read):
    provider: str
    model: str
    effort: str | None
    fallback: str | None


class Freeze(_Read):
    split: Digest | None
    content: Digest | None


class Stop(_Read):
    after_run: int
    why: Why


class Report(_Read):
    """A full run that completed."""

    schema_version: Literal[1]
    app: Name
    split: Literal["dev", "test"]
    commit: Commit
    partial: Literal[False]
    cases: Selected
    specs: Specs
    hashes: dict[Input, Hash]
    models: dict[str, Model]
    money: dict[str, object]  # the plan's, whose hash finds the start record
    price_map: str
    machine: Machine
    freeze: Freeze
    runs: list[Receipt]
    pairs: list[object]
    scores: dict[str, object]
    spent_usd: Usd
    completed: Literal[True]
    stops: list[Stop]
    source_unchanged: bool
    exit: int
    commands: list[str]
    ended_at: Stamp


def intact(receipt: Json) -> bool:
    """Whether `receipt` still has the digest it was written with."""
    rest = {name: value for name, value in receipt.items() if name != "digest"}
    try:
        return canonical_hash(rest) == receipt["digest"]
    except ValueError:  # a number that no JSON can hold
        return False


@dataclass(frozen=True)
class Given:
    """One report as it was read: its file, all it holds, and what is used of it."""

    path: Path
    document: dict[str, Any]
    report: Report


def _read(folder: Path) -> Given:
    path = folder / "report.json"
    try:
        raw = path.read_bytes()
        document = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        raise ValueError(f"{path}: can't be read") from None
    try:
        report = Report.model_validate_json(raw)
    except ValidationError as error:
        # Its message quotes what it was given, so only our own fields leave here.
        wrong = {str(each["loc"][0]) for each in error.errors() if each["loc"]}
    else:
        for place, receipt in enumerate(document["runs"]):
            if not intact(receipt):
                raise ValueError(f"{path}: runs.{place}: digest: not its receipt's")
        return Given(path, document, report)
    names = ", ".join(sorted(wrong)) or "all of it"
    raise ValueError(f"{path}: {names}: not what a full run that completed has")


# A pair: its case, None on the clean app, and its spec.
type Key = tuple[str | None, str]


@dataclass(frozen=True)
class AppRun:
    """One app's run, and its score.

    - `receipts`: those of each pair, in the order they ran. The last one is scored.
    - `pairs`: every pair with its runs and its score, as run.py lists them.
    """

    report: Report
    cases: tuple[Case, ...]
    receipts: Mapping[Key, list[Receipt]]
    scores: Scores
    pairs: list[Json]
    start: StartRecord | None

    @property
    def app(self) -> str:
        return self.report.app


def _judged(given: Given, cases: tuple[Case, ...], start: StartRecord | None) -> AppRun:
    """The run in `given`, scored again from its receipts alone."""
    path, report = given.path, given.report
    if report.cases.selected != [case.id for case in cases]:
        raise ValueError(
            f"{path}: cases: not the manifest's {report.split} cases of {report.app}"
        )
    receipts: dict[Key, list[Receipt]] = {}
    for receipt in report.runs:
        receipts.setdefault((receipt.case, receipt.spec), []).append(receipt)
    states = (None, *(case.id for case in cases))
    planned = {(state, spec) for state in states for spec in report.specs.selected}
    # The scorer can't miss a clean run, or a run of a spec that a case's row omits.
    if receipts.keys() != planned:
        raise ValueError(
            f"{path}: runs: not each spec on the clean app and under each case"
        )
    try:
        runs = {
            key: PairRuns(key[0], tuple(each.finished for each in found))
            for key, found in receipts.items()
        }
        twins = report.specs.model_checked
        scores = score(report.app, cases, list(runs.values()), model_checked=twins)
        pairs = _pairs(cases, report.specs, receipts, runs, scores)
    except ValueError:
        raise ValueError(f"{path}: runs: scoring.py refuses them") from None
    # As JSON holds them: a tuple reads back as a list.
    scored = json.loads(json.dumps([pairs, run_report.scores(scores)]))
    if scored != [given.document["pairs"], given.document["scores"]]:
        raise ValueError(f"{path}: pairs, scores: not what its receipts score")
    return AppRun(report, cases, receipts, scores, pairs, start)


def _pairs(
    cases: Iterable[Case],
    specs: Specs,
    receipts: Mapping[Key, list[Receipt]],
    runs: Mapping[Key, PairRuns],
    scores: Scores,
) -> list[Json]:
    """Each pair in the order run.py lists it: a case's rows on twins come first."""
    clean = {each.spec_id: each for each in scores.clean}
    listed: list[Json] = []
    for case in (None, *cases):
        if case is not None:
            listed += [
                run_report.model_checked(case.id, row.spec)
                for row in case.expected
                if row.spec in specs.model_checked
            ]
        for spec in specs.selected:
            key = (None if case is None else case.id, spec)
            scored: Record | None = (
                clean[spec] if case is None else score_pair(case, runs[key])
            )
            numbers = [each.number for each in receipts[key]]
            listed.append(run_report.pair(key[0], spec, numbers, scored))
    return listed


def _together(given: Sequence[Given]) -> None:
    """Refuse reports that one file can't hold."""
    first = given[0]
    for each in given[1:]:
        for name, ours, theirs in (
            ("commit", first.report.commit, each.report.commit),
            ("split", first.report.split, each.report.split),
            ("hashes.manifest", _manifest_hash(first), _manifest_hash(each)),
            ("freeze", first.report.freeze, each.report.freeze),
        ):
            if ours != theirs:
                raise ValueError(f"{each.path}: {name}: not that of {first.path}")
    seen: set[str] = set()
    for each in given:
        if each.report.app in seen:
            raise ValueError(f"{each.report.app}: given twice")
        seen.add(each.report.app)


def _manifest_hash(given: Given) -> str | None:
    return given.report.hashes.get("manifest")


def _start(given: Given, records: Iterable[StartRecord]) -> StartRecord:
    """The start record of a test-split run, on a source that stayed as it was."""
    if not given.report.source_unchanged:
        raise ValueError(
            f"{given.path}: source_unchanged: false, so no commit has these numbers"
        )
    record = starts.record_of(run_report.plan_of(given.document), records)
    if record is None:
        raise ValueError(f"{given.path}: no start record in {starts.STARTS} is its")
    return record


def gathered(root: Path, folders: Sequence[Path]) -> Json:
    """The results file of the runs in `folders`, one for each app."""
    given = sorted(map(_read, folders), key=lambda each: each.report.app)
    _together(given)
    if _manifest_hash(given[0]) != _sha256(root / manifest.MANIFEST):
        raise ValueError(f"{manifest.MANIFEST}: not the one these runs were made with")
    split = given[0].report.split
    records = starts.records(root) if split == "test" else ()
    runs = []
    for each in given:
        cases = tuple(split_cases(root, each.report.app, split).values())
        start = _start(each, records) if split == "test" else None
        runs.append(_judged(each, cases, start))
    apps = {
        case.app for case in manifest.load(root).cases.values() if case.split == split
    }
    missing = sorted(apps - {run.app for run in runs})
    if missing and split == "test":
        raise ValueError(
            f"{', '.join(missing)}: has test cases, and no report was given"
        )
    started = {each.app for each in records if each.manifest == starts.VERSION}
    strangers = sorted(started - {run.app for run in runs})
    if strangers:
        raise ValueError(
            f"{starts.STARTS}: a record of {', '.join(strangers)}, and no report was "
            "given"
        )
    for each in given:
        _adds_up(each)
    return _document(runs, missing, records)


def _adds_up(given: Given) -> None:
    """Refuse a report whose own account of its commands and stops can't be true."""
    report = given.report
    numbers = [each.number for each in report.runs]
    after = [stop.after_run for stop in report.stops]
    cut = {each.number - 1 for each in report.runs if each.outcome == STOPPED}
    moved = any(stop.why == "source_changed" for stop in report.stops)
    spent = run_report.total(each.spent for each in report.runs)
    for wrong, what in (
        (numbers != list(range(1, len(numbers) + 1)), "runs: not numbered from 1 up"),
        (
            len(report.commands) != len(after) + 1,
            "commands, stops: not one command more than stops",
        ),
        (
            after != sorted(after) or not {*after} <= {0, *numbers},
            "stops: after_run goes down, or is no run's number",
        ),
        (
            not cut <= {*after},
            "runs, stops: a run was cut short where no command stopped",
        ),
        (
            moved and report.source_unchanged,
            "source_unchanged, stops: only one says that the source changed",
        ),
        (report.spent_usd != spent, "spent_usd: not the sum of what its runs spent"),
    ):
        if wrong:
            raise ValueError(f"{given.path}: {what}")


def _document(
    runs: Sequence[AppRun], missing: Sequence[str], records: Iterable[StartRecord]
) -> Json:
    first = runs[0].report
    return {
        "schema_version": SCHEMA_VERSION,
        "date": max(run.report.ended_at for run in runs)[:10],
        "split": first.split,
        "commit": first.commit,
        "manifest": {"version": starts.VERSION, "hash": first.hashes["manifest"]},
        "freeze": first.freeze.model_dump(),
        "apps": {"given": [run.app for run in runs], "missing": list(missing)},
        "runs": {run.app: _run(run) for run in runs},
        "starts": [
            each.model_dump() for each in records if each.manifest == starts.VERSION
        ]
        if first.split == "test"
        else None,
        "figures": {
            "total": _figures(runs),
            "by_app": {run.app: _figures([run]) for run in runs},
            "by_category": _by_category(runs),
            "flake": _unmeasured(NO_FLAKE),
            "replay_time": _unmeasured(NO_TIME),
            "strict_replay_cost": _unmeasured(NO_REPLAY_COST),
        },
        "verified": _unmeasured(NO_VERIFIED),
        "pairs": [{"app": run.app, **pair} for run in runs for pair in run.pairs],
        "misses": _misses(runs),
        "repeated": [each for run in runs for each in _repeated(run)],
        "unanswered": [
            _place(run, *key) for run in runs for key in run.scores.unanswered
        ],
        "model_checked": [
            _place(run, *key) for run in runs for key in run.scores.model_checked
        ],
    }


def _run(run: AppRun) -> Json:
    """How one app's run was made, each field copied by name."""
    copied = {
        *("commands", "machine", "models", "price_map", "hashes"),
        *("source_unchanged", "stops", "exit", "ended_at"),
    }
    return run.report.model_dump(include=copied) | {
        "spent_usd": usd(run.report.spent_usd),
        "cases": {"bugs": len(run.scores.bugs), "benign": len(run.scores.benign)},
        "specs": len(run.report.specs.selected),
        "stopped_runs": [
            {
                "run": each.number,
                "case": each.case,
                "spec": each.spec,
                "spent_usd": usd(each.spent),
            }
            for each in run.report.runs
            if each.outcome == STOPPED
        ],
        "start": None if run.start is None else run.start.number,
    }


def _unmeasured(reason: str) -> Json:
    return {"measured": False, "reason": reason}


def _figure(found: Rate | Count, reason: str) -> Json:
    """`found` as metrics.py gives it, or `reason` when there was nothing to count."""
    return {"measured": True, **asdict(found)} if found.total else _unmeasured(reason)


def _detection(found: metrics.Detection) -> Json:
    none = NOT_DETECTED if found.detected.total else NO_BUG
    return {
        "detected": _figure(found.detected, NO_BUG),
        "exact_match": _figure(found.exact, NO_BUG),
        "invariants_only": _figure(found.invariants_only, none),
    }


def _figures(runs: Sequence[AppRun]) -> Json:
    bugs: list[BugCase] = [each for run in runs for each in run.scores.bugs]
    benign: list[BenignCase] = [each for run in runs for each in run.scores.benign]
    clean = [each for run in runs for each in run.scores.clean]
    others = [each for run in runs for each in run.scores.unscored]
    return _detection(metrics.detection(bugs)) | {
        "heal_accuracy": _figure(metrics.heal_accuracy(benign), NO_CHANGE),
        "false_positives": _figure(metrics.false_positives(clean), NO_CLEAN_RUN),
        "off_target": _figure(metrics.off_target(others), NO_OTHER_SPEC),
        "median_heal_cost": _median_cost(runs),
    }


def _by_category(runs: Sequence[AppRun]) -> Json:
    bugs = [each for run in runs for each in run.scores.bugs]
    found = metrics.detection_by_category(bugs, manifest.CATEGORIES)
    return {category: _detection(each) for category, each in found.items()}


def _median_cost(runs: Sequence[AppRun]) -> Json:
    """Over every run that a model answered, whatever it ended as: leaving out the
    failed attempts would hide what they cost (ADR-0015's #374 amendment). A run that
    a stop cut short is left out: what it spent isn't the cost of a whole attempt
    (its #430 amendment)."""
    costs = [
        receipt.spent
        for run in runs
        for receipt in run.report.runs
        if receipt.calls and receipt.outcome != STOPPED
    ]
    if not costs:
        return _unmeasured(NO_MODEL_CALL)
    found = asdict(metrics.median_cost(costs, SEED))
    return {"measured": True} | {
        name: usd(value) if isinstance(value, Decimal) else value
        for name, value in found.items()
    }


def _place(run: AppRun, case: str | None, spec: str) -> Json:
    return {"app": run.app, "case": case, "spec": spec}


def _repeated(run: AppRun) -> list[Json]:
    return [
        _place(run, *key)
        | {
            "runs": [each.number for each in found],
            "outcomes": [each.outcome for each in found],
        }
        for key, found in run.receipts.items()
        if len(found) > 1
    ]


def _misses(runs: Sequence[AppRun]) -> dict[str, list[Json]]:
    """Every pair behind a figure that isn't perfect, by case ID. A detected bug
    lists only the pairs that didn't match, an undetected one every pair it has."""
    listed: dict[str, list[tuple[AppRun, str | None, str]]] = {
        "bugs_not_detected": [],
        "bugs_not_matched_exactly": [],
        "changes_not_repaired": [],
        "clean_app_findings": [],
        "off_target_findings": [],
    }
    for run in runs:
        for bug in run.scores.bugs:
            if any(pair.detected for pair in bug.pairs):
                kind, missed = (
                    "bugs_not_matched_exactly",
                    [pair for pair in bug.pairs if not pair.exact_match],
                )
            else:
                kind, missed = "bugs_not_detected", list(bug.pairs)
            listed[kind] += [(run, bug.case_id, pair.spec_id) for pair in missed]
        listed["changes_not_repaired"] += [
            (run, change.case_id, pair.spec_id)
            for change in run.scores.benign
            for pair in change.pairs
            if not pair.healed
        ]
        listed["clean_app_findings"] += [
            (run, None, each.spec_id) for each in run.scores.clean if each.finding
        ]
        listed["off_target_findings"] += [
            (run, each.case_id, each.spec_id)
            for each in run.scores.unscored
            if each.finding
        ]
    return {kind: [_miss(*each) for each in found] for kind, found in listed.items()}


def _miss(run: AppRun, case_id: str | None, spec: str) -> Json:
    """One pair's row, None when its case has none for the spec, and its scored run."""
    scored = run.receipts[case_id, spec][-1]
    rows = [
        row
        for case in run.cases
        for row in case.expected
        if (case.id, row.spec) == (case_id, spec)
    ]
    return _place(run, case_id, spec) | {
        "run": scored.number,
        "expected": {
            "verdict": rows[0].verdict,
            "expectations": list(rows[0].expect),
            "invariants": list(rows[0].invariants),
        }
        if rows
        else None,
        "given": {
            "outcome": scored.outcome,
            "expectations": scored.failed_expectations,
            "invariants": scored.violated_invariants,
            "every_check_decided": scored.complete,
            "every_page_settled": scored.settled,
        },
    }


def write(root: Path, folders: Sequence[Path]) -> Path:
    """Write the results file of the runs in `folders`, and its Markdown: the JSON's
    path. Neither replaces a file, and neither is left without the other."""
    document = gathered(root, folders)
    path = root / RESULTS / f"{file_name(document)}.json"
    both = path, path.with_suffix(".md")
    for each in both:
        if each.exists():
            raise ValueError(f"{each}: exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        write_once(path, document)
        write_table(path)
    except FileExistsError:  # another command just wrote it
        raise
    except (OSError, ValueError):
        for each in both:
            each.unlink(missing_ok=True)
        raise
    return path


def write_table(path: Path) -> None:
    """Write the Markdown of the results file at `path` beside it, from that file
    alone, over any that is there."""
    if path.suffix != ".json":
        raise ValueError(f"{path}: not a .json file")
    try:
        text = render(json.loads(path.read_bytes()))
    except (ValueError, LookupError, TypeError):
        raise ValueError(f"{path}: not a results file") from None
    path.with_suffix(".md").write_text(text, encoding="utf-8")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Turn finished benchmark runs into one results file."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("write", help="write the JSON and the Markdown")
    one.add_argument(
        "folders", type=Path, nargs="+", metavar="DIR", help="run.py's --out"
    )
    one.add_argument("--root", type=Path, default=manifest.REPO_ROOT)
    again = commands.add_parser("table", help="write the Markdown again from the JSON")
    again.add_argument("file", type=Path, metavar="FILE.json")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "write":
            path = write(args.root, args.folders)
        else:
            path = args.file
            write_table(path)
    except (ValueError, OSError, manifest.ManifestError) as error:
        # Any error but our own can quote what a file holds.
        shown = str(error) if type(error) is ValueError else type(error).__name__
        print(f"error: {shown}", file=sys.stderr)
        return 2
    print(f"{path} and {path.with_suffix('.md').name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
