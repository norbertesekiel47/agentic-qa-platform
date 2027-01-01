"""Turn finished benchmark runs into one results file: the JSON, and the Markdown made
from it alone (#374; TESTING.md §5, ADR-0015).

It reads each run's report.json, scores its receipts again, and computes every figure
with metrics.py. The flake, replay times and strict replay cost come from flake.py's
reports, one for each app (#454), and a dev baseline's verified tables from verified.py's,
one for each app and verifier (#486). It starts nothing: no Docker, no browser, no model.
From Git it reads the committed file of an overlay, and nothing else. bench/README.md,
*Results files*, has the JSON's keys. A refusal is a ValueError that names a file, an app,
a field or an ID of the checkout's own, never a value that a report holds.

Run: uv run python bench/harness/results.py write DIR [DIR ...] [--flake DIR ...]
     [--verified DIR ...] [--root DIR]
     uv run python bench/harness/results.py table FILE.json
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Final, Literal

import flake_report
import manifest
import metrics
import overlays
import roster
import run_inputs
import run_report
import starts
import verified_report
from aqa_core.config import Perception
from aqa_core.model_costs import Status
from aqa_core.spec import InvariantName, canonical_hash
from aqa_runner.replay_result import Outcome
from manifest import Case
from metrics import BenignCase, BugCase, Count, Rate, SpecReplays
from pilot import _sha256
from pilot_report import write_once
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from results_table import file_name, render
from roster import Roster
from run_inputs import Selection, split_cases
from run_report import Json, Record, Why, usd
from scoring import (
    STOPPED,
    Ending,
    FinishedRun,
    ModelCheck,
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
NO_FLAKE_REPORT: Final = "No flake report was given"
NO_SPEC_PASSED: Final = "No spec passed even once"
NO_SAMPLE_PASSED: Final = "No sample passed"
NO_VERIFIED: Final = "No verified report was given"


# What a results file needs of a report, and nothing else of it: a published string
# that isn't free text (a command, the machine, a model) has to match its pattern.

type Name = Annotated[str, Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
type Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
type Input = Annotated[
    str, Field(pattern=r"^(manifest|(spec|script):[a-z0-9]+(-[a-z0-9]+)*)$")
]
type Usd = Annotated[Decimal, Field(ge=0)]
# Not `Literal[0]`, which takes `false` and 0.0 even in a strict model.
type Zero = Annotated[int, Field(ge=0, le=0)]
type Positive = Annotated[int, Field(ge=1)]


class _Read(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)


class Call(_Read):
    role: str
    mode: str
    provider: str
    model: str
    status: Status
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
    model_checks: list[ModelCheck]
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
            model_checks=tuple(self.model_checks),
        )


class Selected(_Read):
    selected: list[Name]


class Specs(Selected):
    model_checked: list[Name]


class Machine(_Read):
    os: str
    architecture: str
    chromium: str
    # Null when it couldn't be read, and never missing.
    processor: str | None
    logical_processors: Positive | None
    memory_gib: Positive | None


class Model(_Read):
    provider: str
    model: str
    effort: str | None
    fallback: str | None


class _Laid(_Read):
    """The file that a run laid over its config, and nothing besides."""

    model_config = ConfigDict(extra="forbid")

    name: Name
    hash: Hash


class Overlay(_Laid):
    """An ablation's, which changes how a heal is made."""

    values: overlays.Values


class VerifierOverlay(_Laid):
    """A verified run's, which changes the verifier's model."""

    values: overlays.VerifierValues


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
    tree: Commit
    partial: Literal[False]
    cases: Selected
    specs: Specs
    hashes: dict[Input, Hash]
    models: dict[str, Model]
    overlay: Overlay | None
    perception: Perception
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


class Replay(_Read):
    """A flake run's receipt. What it has to hold besides its types is for
    `flake_report.figures` to say."""

    kind: str
    round: int
    spec: Name
    outcome: Outcome
    seconds: Annotated[float, Field(allow_inf_nan=False)]
    wall_seconds: Annotated[float, Field(allow_inf_nan=False)]
    clients_built: object
    digest: Hash


class Designated(_Read):
    spec: Name
    steps: int


class FlakeReport(_Read):
    """What the report of a full flake run that completed and exits 0 says of itself.
    A digest covers a receipt alone, so all the rest is the report's own word."""

    schema_version: Literal[1]
    kind: Literal["flake"]
    app: Name
    commit: Commit
    tree: Commit
    diagnostic: Literal[False]
    repeat: int
    timing_samples: int
    specs: Selected
    ten_step_specs: list[Designated]
    hashes: dict[Input, Hash]
    machine: Machine
    runs: list[Replay]
    unfinished: None
    clients_built: Zero
    figures: object
    completed: Literal[True]
    stops: Annotated[list[object], Field(max_length=0)]
    source_unchanged: Literal[True]
    exit: Zero
    commands: Annotated[list[str], Field(min_length=1, max_length=1)]
    ended_at: Stamp


class Verifier(_Read):
    """The one role that a verified run has."""

    model_config = ConfigDict(extra="forbid")

    verifier: Model


class Unpriced(_Read):
    calls: Zero


class VerifiedReport(_Read):
    """What the report of a verified run that completed and exits 0 says of itself. As
    with a flake run's, all but its receipts is the report's own word."""

    schema_version: Literal[1]
    kind: Literal["verified"]
    app: Name
    split: Literal["dev"]
    commit: Commit
    tree: Commit
    cases: Selected
    specs: Selected
    hashes: dict[Input, Hash]
    models: Verifier
    overlay: VerifierOverlay | None
    machine: Machine
    runs: list[Receipt]
    unfinished: None
    pairs: list[object]
    table: dict[str, object]
    spent_usd: Usd
    unpriced: Unpriced
    completed: Literal[True]
    stops: Annotated[list[object], Field(max_length=0)]
    source_unchanged: Literal[True]
    exit: Zero
    commands: Annotated[list[str], Field(min_length=1, max_length=1)]
    ended_at: Stamp
    notes: list[str]


def intact(receipt: Json) -> bool:
    """Whether `receipt` has the digest that the rest of it gives. That covers this
    one receipt, and neither the report around it nor the run that it came from."""
    rest = {name: value for name, value in receipt.items() if name != "digest"}
    try:
        return canonical_hash(rest) == receipt["digest"]
    except ValueError:  # a number that no JSON can hold
        return False


@dataclass(frozen=True)
class Given[R: (Report, FlakeReport, VerifiedReport)]:
    """One report as it was read: its file, all it holds, and what is used of it."""

    path: Path
    document: dict[str, Any]
    report: R


def _read[R: (Report, FlakeReport, VerifiedReport)](
    folder: Path, model: type[R], what: str
) -> Given[R]:
    """The report of `what` in `folder`, each of its receipts intact."""
    path = folder / "report.json"
    try:
        raw = path.read_bytes()
        document = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        raise ValueError(f"{path}: can't be read") from None
    try:
        report = model.model_validate_json(raw)
    except ValidationError as error:
        # Its message quotes what it was given, so only our own fields leave here.
        wrong = {str(each["loc"][0]) for each in error.errors() if each["loc"]}
    else:
        for place, receipt in enumerate(document["runs"]):
            if not intact(receipt):
                raise ValueError(f"{path}: runs.{place}: digest: not its receipt's")
        return Given(path, document, report)
    names = ", ".join(sorted(wrong)) or "all of it"
    raise ValueError(f"{path}: {names}: not what a full {what} that completed has")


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


def _judged(
    given: Given[Report], cases: tuple[Case, ...], start: StartRecord | None
) -> AppRun:
    """The run in `given`, scored again from its receipts alone."""
    path, report = given.path, given.report
    if report.cases.selected != [case.id for case in cases]:
        raise ValueError(
            f"{path}: cases: not the manifest's {report.split} cases of {report.app}"
        )
    receipts = _by_pair(report.runs)
    states = (None, *(case.id for case in cases))
    planned = {(state, spec) for state in states for spec in report.specs.selected}
    # The scorer can't miss a clean run, or a run of a spec that a case's row omits.
    if receipts.keys() != planned:
        raise ValueError(
            f"{path}: runs: not each spec on the clean app and under each case"
        )
    scores, pairs = _scored(path, report.app, cases, report.specs, receipts)
    # As JSON holds them: a tuple reads back as a list.
    scored = json.loads(json.dumps([pairs, run_report.scores(scores)]))
    if scored != [given.document["pairs"], given.document["scores"]]:
        raise ValueError(f"{path}: pairs, scores: not what its receipts score")
    return AppRun(report, cases, receipts, scores, pairs, start)


def _by_pair(runs: Iterable[Receipt]) -> dict[Key, list[Receipt]]:
    """The receipts of each pair, in the order they ran."""
    receipts: dict[Key, list[Receipt]] = {}
    for receipt in runs:
        receipts.setdefault((receipt.case, receipt.spec), []).append(receipt)
    return receipts


def _scored(
    path: Path,
    app: str,
    cases: tuple[Case, ...],
    specs: Specs,
    receipts: Mapping[Key, list[Receipt]],
) -> tuple[Scores, list[Json]]:
    """What `receipts`, those of the report at `path`, score, and each pair of them."""
    try:
        runs = _paired(receipts)
        twins = specs.model_checked
        scores = score(app, cases, list(runs.values()), model_checked=twins)
        return scores, _pairs(cases, specs, receipts, runs, scores)
    except ValueError:
        raise ValueError(f"{path}: runs: scoring.py refuses them") from None


def _paired(receipts: Mapping[Key, list[Receipt]]) -> dict[Key, PairRuns]:
    """The runs that the receipts of each pair show, as `scoring.py` takes them."""
    return {
        key: PairRuns(key[0], tuple(each.finished for each in found))
        for key, found in receipts.items()
    }


def _pairs(
    cases: Iterable[Case],
    specs: Specs,
    receipts: Mapping[Key, list[Receipt]],
    runs: Mapping[Key, PairRuns],
    scores: Scores,
) -> list[Json]:
    """Each pair that has receipts, in the order its command lists it: a case's rows on
    specs that weren't run, since a model checks them, come first."""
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
            if key not in receipts:  # a twin runs under its own cases alone
                continue
            scored: Record | None = (
                clean[spec] if case is None else score_pair(case, runs[key])
            )
            numbers = [each.number for each in receipts[key]]
            listed.append(run_report.pair(key[0], spec, numbers, scored))
    return listed


def _together(given: Sequence[Given[Report]]) -> None:
    """Refuse reports that one file can't hold."""
    first = given[0]
    for each in given[1:]:
        for name, ours, theirs in (
            ("commit", first.report.commit, each.report.commit),
            ("split", first.report.split, each.report.split),
            ("hashes.manifest", _manifest_hash(first), _manifest_hash(each)),
            ("freeze", first.report.freeze, each.report.freeze),
            ("overlay", first.report.overlay, each.report.overlay),
        ):
            if ours != theirs:
                raise ValueError(f"{each.path}: {name}: not that of {first.path}")
    seen: set[str] = set()
    for each in given:
        if each.report.app in seen:
            raise ValueError(f"{each.report.app}: given twice")
        seen.add(each.report.app)


def _manifest_hash[R: (Report, VerifiedReport)](given: Given[R]) -> str | None:
    return given.report.hashes.get("manifest")


def _start(given: Given[Report], records: Iterable[StartRecord]) -> StartRecord:
    """The start record of a test-split run, on a source that stayed as it was."""
    if not given.report.source_unchanged:
        raise ValueError(
            f"{given.path}: source_unchanged: false, so no commit has these numbers"
        )
    record = starts.record_of(run_report.plan_of(given.document), records)
    if record is None:
        raise ValueError(f"{given.path}: no start record in {starts.STARTS} is its")
    return record


@dataclass(frozen=True)
class FlakeRun:
    """One app's flake report, with each spec's replays and the figures that its plan
    and its receipts give."""

    report: FlakeReport
    replays: list[SpecReplays]
    figures: dict[str, Any]


def _flake_runs(
    root: Path, given: Iterable[Given[Report]], folders: Iterable[Path]
) -> list[FlakeRun]:
    """The flake runs in `folders`, by app: none, or exactly one for each app that has
    a split run in `given`. A figure over some of the apps would read as the whole."""
    reports = [_read(folder, FlakeReport, "flake run") for folder in folders]
    if not reports:
        return []
    splits = {each.report.app: each for each in given}
    count = Counter(each.report.app for each in reports)
    for app in sorted({*splits, *count}):
        for wrong, what in (
            (app not in splits, "given a flake report and no split run"),
            (count[app] > 1, "given more than one flake report"),
            (not count[app], "given no flake report, where another app has one"),
        ):
            if wrong:
                raise ValueError(f"{app}: {what}")
    planned = roster.load(root)
    reports.sort(key=lambda each: each.report.app)
    return [_recounted(each, splits[each.report.app], planned) for each in reports]


def _recounted(
    given: Given[FlakeReport], split: Given[Report], planned: Roster
) -> FlakeRun:
    """The flake run in `given`, once its report says that it is a full one of the split
    run's source, which doesn't prove it: an edited report can say so too. Its figures
    are computed from its plan and its receipts, and none of its own is used."""
    path, report = given.path, given.report
    for name in ("commit", "tree", "hashes"):
        if getattr(report, name) != getattr(split.report, name):
            raise ValueError(f"{path}: {name}: not that of {split.path}")
    timed = [each.spec for each in report.ten_step_specs]
    for name, ours, rows in (
        ("specs", report.specs.selected, planned.specs),
        ("ten_step_specs", timed, planned.ten_step_specs),
    ):
        listed = {str(app): sorted(specs) for app, specs in rows.items()}
        # An app that the roster lacks has no list, not even an empty one.
        if ours != listed.get(report.app):
            raise ValueError(f"{path}: {name}: not the roster's, each once in ID order")
    plan = report.model_dump()
    try:
        figures = flake_report.figures(plan, plan["runs"])
    except ValueError as error:  # a fixed sentence, which names a field
        raise ValueError(f"{path}: {error}") from None
    if json.loads(json.dumps(figures)) != given.document["figures"]:
        raise ValueError(f"{path}: figures: not what its plan and its receipts give")
    return FlakeRun(report, flake_report.spec_replays(plan, plan["runs"]), figures)


def _verified(
    root: Path, given: Sequence[Given[Report]], folders: Sequence[Path]
) -> Json:
    """The tables of the verified runs in `folders`, by app and then by overlay, the one
    without first. Each app that has a split run in `given` has at most one of each
    configuration, and may have none."""
    reports = [_read(folder, VerifiedReport, "verified run") for folder in folders]
    if not reports:
        return _unmeasured(NO_VERIFIED)
    first = given[0]
    for name, wrong in (
        ("split", first.report.split != "dev"),
        ("overlay", first.report.overlay is not None),
    ):
        if wrong:
            raise ValueError(
                f"{first.path}: {name}: only the results file of a dev baseline takes "
                "verified reports"
            )
    splits = {each.report.app: each for each in given}
    count = Counter(map(_configuration, reports))
    for app, overlay in sorted(count):
        if app not in splits:
            raise ValueError(f"{app}: given a verified report and no split run")
        if count[app, overlay] > 1:
            raise ValueError(f"{app}: given two verified reports of one configuration")
    planned = roster.load(root)
    twins = {
        app: run_inputs.select_twins(root, app, planned)
        for app in sorted({each.report.app for each in reports})
    }
    tables = []
    for each in sorted(reports, key=_configuration):
        app = each.report.app
        tables.append(_verified_table(root, each, splits[app], twins[app]))
    return {"measured": True, "tables": tables}


def _configuration(given: Given[VerifiedReport]) -> tuple[str, str]:
    """The app of the run in `given`, and its overlay's name, empty when it had none."""
    overlay = given.report.overlay
    return given.report.app, "" if overlay is None else overlay.name


def _verified_table(
    root: Path, given: Given[VerifiedReport], split: Given[Report], twins: Selection
) -> Json:
    """What the results file has of the verified run in `given`, once it is a full run of
    `twins` on the split run's source by its own account, and its receipts give what it
    says of them. Every figure and amount is computed from them (#486)."""
    path, report = given.path, given.report
    for name, ours, theirs in (
        ("commit", report.commit, split.report.commit),
        ("tree", report.tree, split.report.tree),
        ("hashes.manifest", _manifest_hash(given), _manifest_hash(split)),
    ):
        if ours != theirs:
            raise ValueError(f"{path}: {name}: not that of {split.path}")
    receipts = _by_pair(report.runs)
    _refuse_partial(given, twins, receipts)
    specs = Specs(selected=report.specs.selected, model_checked=[])
    scores, pairs = _scored(path, report.app, twins.cases, specs, receipts)
    ended = list(_paired(receipts).values())
    dumped = [each.model_dump() for each in report.runs]
    table = verified_report.table(scores, twins.cases, ended, dumped)
    computed = json.loads(json.dumps([pairs, table]))
    if computed != [given.document["pairs"], given.document["table"]]:
        raise ValueError(f"{path}: pairs, table: not what its receipts give")
    model, overlay = report.models.verifier, report.overlay
    if overlay is not None and overlay.values["roles.verifier.model"] != model.model:
        raise ValueError(f"{path}: overlay, models: they don't agree")
    _refuse_calls(path, report.runs, {"verifier": model}, "verified")
    _refuse_overlay(root, path, report.commit, overlay)
    caught = metrics.detection(scores.bugs)
    alarms = metrics.false_positives(scores.clean)
    silent, silent_clean = verified_report.without_verdict(twins.cases, ended)
    copied = report.model_dump(
        include={"app", "overlay", "machine", "ended_at", "notes"}
    )
    return copied | {
        "model": model.model_dump(),
        "runs": [
            {
                "run": each.number,
                "case": each.case,
                "spec": each.spec,
                "outcome": each.outcome,
                "cost_usd": verified_report.exact(each.spent),
                "model_checks": [asdict(check) for check in each.model_checks],
                "others_failed": each.finished.others_failed,
            }
            for each in report.runs
        ],
        "detected": _figure(caught.detected, NO_BUG),
        "exact_match": _figure(caught.exact, NO_BUG),
        "false_positives": _figure(alarms, NO_CLEAN_RUN),
        "no_verdict": _figure(silent, NO_BUG),
        "no_verdict_clean": _figure(silent_clean, NO_CLEAN_RUN),
        "cost_usd": table["cost_usd"],
        "command": report.commands[0],
    }


def _refuse_partial(
    given: Given[VerifiedReport],
    twins: Selection,
    receipts: Mapping[Key, list[Receipt]],
) -> None:
    """Refuse a report whose runs aren't each of `twins` on the clean app and under its
    own cases, or don't add up to its sum, and one without `verified.py`'s notes."""
    report = given.report
    planned = {(None, spec) for spec in twins.specs} | {
        (case.id, row.spec) for case in twins.cases for row in case.expected
    }
    spent = run_report.total(each.spent for each in report.runs)
    for wrong, what in (
        (
            report.specs.selected != list(twins.specs),
            "specs: not the roster's twins, each once in ID order",
        ),
        (
            report.cases.selected != [case.id for case in twins.cases],
            "cases: not each dev case that the manifest gives a twin",
        ),
        (
            [each.number for each in report.runs] != [*range(1, len(report.runs) + 1)],
            "runs: not numbered from 1 up",
        ),
        (
            receipts.keys() != planned,
            "runs: not each twin on the clean app and under its own cases",
        ),
        (report.spent_usd != spent, "spent_usd: not the sum of what its runs spent"),
        (
            report.notes != list(verified_report.NOTES),
            "notes: not those of every verified report",
        ),
    ):
        if wrong:
            raise ValueError(f"{given.path}: {what}")


def gathered(
    root: Path,
    folders: Sequence[Path],
    flakes: Sequence[Path],
    verified: Sequence[Path],
) -> Json:
    """The results file of the runs in `folders`, one for each app, of the flake runs in
    `flakes`, one for each of those apps or none, and of the `verified` runs."""
    reports = [_read(folder, Report, "run") for folder in folders]
    given = sorted(reports, key=lambda each: each.report.app)
    _together(given)
    if _manifest_hash(given[0]) != _sha256(root / manifest.MANIFEST):
        raise ValueError(f"{manifest.MANIFEST}: not the one these runs were made with")
    split = given[0].report.split
    if split == "test":
        for each in given:
            if each.report.overlay is not None:
                raise ValueError(
                    f"{each.path}: overlay: a run of the test split has none"
                )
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
    _agree(root, given)
    repeated = _flake_runs(root, given, flakes)
    tables = _verified(root, given, verified)
    document = _document(runs, missing, records) | {"verified": tables}
    if repeated:
        document["figures"] |= _repeated_figures(repeated)
        document["flake_runs"] = {
            each.report.app: each.report.model_dump(
                include={"commands", "machine", "ended_at"}
            )
            for each in repeated
        }
    return document


def _agree(root: Path, given: Iterable[Given[Report]]) -> None:
    """Refuse a report whose own account can't be true, once every one adds up."""
    for each in given:
        _adds_up(each)
    for each in given:
        path, report = each.path, each.report
        _refuse_calls(path, report.runs, report.models, "heal")
        _refuse_overlay(root, path, report.commit, report.overlay)


def _adds_up(given: Given[Report]) -> None:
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
        (
            report.overlay is not None and not _laid(report, report.overlay),
            "overlay, perception, models: they don't agree",
        ),
        (
            report.models.keys() != {*overlays.ROLES[report.perception]},
            "perception, models: they don't agree",
        ),
    ):
        if wrong:
            raise ValueError(f"{given.path}: {what}")


def _laid(report: Report, overlay: Overlay) -> bool:
    """Whether `report` ran with each value of `overlay`."""
    models = {role: each.model for role, each in report.models.items()}
    return overlay.values.items() <= overlays.held(report.perception, models).items()


def _refuse_calls(
    path: Path, runs: Iterable[Receipt], models: Mapping[str, Model], mode: str
) -> None:
    """Refuse a call in `runs` that a run in `mode` with `models` doesn't make. The
    digests cover the calls, so a report whose model for a role was edited is refused
    once a run called that role, even when the real one is given as the fallback (#486).
    What still passes: an edited model of a role that no run called, an edited fallback
    that no run called, an edited `effort`, which no call holds, another `perception`
    whose roles `models` was edited to have, unless a run called one that it lacks, and
    any edit whose digests were computed again to match."""
    for place, receipt in enumerate(runs):
        calls = receipt.calls
        for before, call in zip((None, *calls), calls, strict=False):
            of = models.get(call.role)
            if (
                of is None
                or (call.mode, call.provider) != (mode, of.provider)
                or not (call.model == of.model or _answers(call, before, of))
            ):
                raise ValueError(
                    f"{path}: runs.{place}: calls, models: they don't agree"
                )


def _answers(call: Call, before: Call | None, of: Model) -> bool:
    """Whether `call` is by the fallback of its role, which is `of`, right after that
    role's own model refused. `ModelRouter.call` makes a fallback's call in no other
    way, and lets no other call come between the two."""
    if before is None or call.model != of.fallback:
        return False
    asked = (before.role, before.model, before.status)
    return asked == (call.role, of.model, "refusal")


def _refuse_overlay(root: Path, path: Path, commit: str, overlay: _Laid | None) -> None:
    """Refuse an overlay that isn't its own file, as Git has it at `commit`: one whose
    name was typed over another's values, or whose file had changes that Git was told
    not to show (#486). Its name is judged before it becomes part of a path."""
    if overlay is None:
        return
    if overlay.name not in overlays.NAMES:
        raise ValueError(f"{path}: overlay: not one of {', '.join(overlays.NAMES)}")
    place = overlays.place(overlay.name)
    held = overlays.parsed(overlay.name, starts.file_at(root, commit, place))
    if held._asdict() != overlay.model_dump():
        raise ValueError(
            f"{path}: overlay: not {place} as Git has it at the report's commit"
        )


def _document(
    runs: Sequence[AppRun], missing: Sequence[str], records: Iterable[StartRecord]
) -> dict[str, Any]:
    """All of the file but the verified tables and what flake reports fill in."""
    first = runs[0].report
    return {
        "schema_version": SCHEMA_VERSION,
        "date": max(run.report.ended_at for run in runs)[:10],
        "split": first.split,
        "commit": first.commit,
        "manifest": {"version": starts.VERSION, "hash": first.hashes["manifest"]},
        "freeze": first.freeze.model_dump(),
        "overlay": None if first.overlay is None else first.overlay.model_dump(),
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
            "flake": _unmeasured(NO_FLAKE_REPORT),
            "replay_time": _unmeasured(NO_FLAKE_REPORT),
            "strict_replay_cost": _unmeasured(NO_FLAKE_REPORT),
        },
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
        *("commands", "machine", "models", "perception", "price_map", "hashes"),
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


def _repeated_figures(runs: Sequence[FlakeRun]) -> Json:
    """The figures of the repeated replays: flake over every app's specs together, and
    each designated spec's times apart. `$0` is what the watch saw in each replay."""
    found = metrics.flake([each for run in runs for each in run.replays])
    by_app = {run.report.app: run.report for run in runs}
    flaky = [
        _own_count(run.report, spec)
        for run in runs
        for spec in run.figures["flake"]["flaky"]
    ]
    return {
        "flake": {
            "measured": True,
            "pooled": _figure(found.pooled, NO_SPEC_PASSED),
            "incidence": _figure(found.incidence, NO_SPEC_PASSED),
            "broken": [
                _own_count(by_app[each.app], each.spec_id) for each in found.broken
            ],
            "flaky": flaky,
        },
        "replay_time": {
            "measured": True,
            "specs": [
                {"app": run.report.app}
                | timed
                | {kind: _samples(timed[kind]) for kind in flake_report.TIMED}
                for run in runs
                for timed in run.figures["replay_time"]
            ],
        },
        "strict_replay_cost": {
            "measured": True,
            "usd": "0",
            "clients_built": 0,
            "replays": sum(len(run.report.runs) for run in runs),
        },
    }


def _own_count(report: FlakeReport, spec: str) -> Json:
    """One spec's replays in the flake pass, and how each ended, in round order, which
    is the receipts' (`flake_report.figures` refuses any other). No timing sample is in
    it."""
    outcomes = [
        each.outcome
        for each in report.runs
        if (each.kind, each.spec) == ("flake", spec)
    ]
    return {
        "app": report.app,
        "spec": spec,
        "replays": len(outcomes),
        "passed": outcomes.count("passed"),
        "outcomes": outcomes,
    }


def _samples(found: Mapping[str, Any]) -> Json:
    """One spec's samples of one kind, where a time that no sample gave says so."""
    return {**found} | {
        name: {"measured": True, **found[name]}
        if found[name]
        else _unmeasured(NO_SAMPLE_PASSED)
        for name in ("seconds", "wall_seconds")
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


def write(
    root: Path,
    folders: Sequence[Path],
    flakes: Sequence[Path] = (),
    verified: Sequence[Path] = (),
) -> Path:
    """Write the results file of the runs in `folders`, the flake runs in `flakes` and
    the `verified` runs, and its Markdown: the JSON's path. Neither replaces a file, and
    neither is left without the other."""
    document = gathered(root, folders, flakes, verified)
    path = root / RESULTS / f"{file_name(document)}.json"
    both = path, path.with_suffix(".md")
    for each in both:
        if each.exists():
            raise ValueError(
                f"{each}: exists, and no option replaces or adds to it. So verified "
                "and flake reports have to be given when it is first written"
            )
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
    one.add_argument(
        "--flake",
        type=Path,
        action="append",
        default=[],
        metavar="DIR",
        help="flake.py's --out: give none, or one for each app",
    )
    one.add_argument(
        "--verified",
        type=Path,
        action="append",
        default=[],
        metavar="DIR",
        help="verified.py's --out: at most one for each app and verifier's overlay, "
        "beside a dev baseline alone",
    )
    one.add_argument("--root", type=Path, default=manifest.REPO_ROOT)
    again = commands.add_parser("table", help="write the Markdown again from the JSON")
    again.add_argument("file", type=Path, metavar="FILE.json")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "write":
            path = write(args.root, args.folders, args.flake, args.verified)
        else:
            path = args.file
            write_table(path)
    except (ValueError, OSError, manifest.ManifestError, roster.RosterError) as error:
        # Any error but our own can quote what a file holds.
        shown = str(error) if type(error) is ValueError else type(error).__name__
        print(f"error: {shown}", file=sys.stderr)
        return 2
    print(f"{path} and {path.with_suffix('.md').name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
