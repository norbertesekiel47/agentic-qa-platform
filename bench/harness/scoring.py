"""How a finished `aqa run` scores against its manifest row (TESTING.md §5).

It is pure: run documents and step journals go in, and the records metrics.py
computes the figures from come out. ADR-0015 has the definitions (its 2026-12-10
amendment, D3), the rules that fill their gaps (its #259 amendment), and how a run
with a model's check counts (its #546 amendment). ADR-0025's #301 amendment has the
two counts of heals, which no score reads.

It sees only the runs it is given. It can't tell that a clean run, or a run of a
spec that a case's manifest entry omits, was never passed, so running every spec
is the job of the command that makes the runs (#428).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, Self

from aqa_core.compiled import CompiledScript, ModelVerify
from aqa_core.heal_patch import CLAIM_DROPPED, CLAIM_SPELLED
from aqa_core.spec import InvariantName
from aqa_runner.replay_result import HEAL_GAVE_UP, REPAIR_REFUSED, Outcome, Verdict
from aqa_runner.settling import Settled
from manifest import DRIFT, VIOLATED, Case
from metrics import BenignCase, BenignPair, BugCase, BugPair, CleanRun, UnscoredPair
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

# The endings that are the tool's own answer. A run that has one is never repeated.
ANSWERED: frozenset[Outcome] = frozenset(
    {
        "passed",
        "drift_consistent",
        "inconclusive",
        "expectation_violated",
        "non_resumable",
    }
)
# The endings that gave no answer. A run that has one is repeated once.
UNANSWERED: frozenset[Outcome] = frozenset(
    {
        "no_sandbox",
        "reset_unsafe",
        "unreachable",
        "record_error",
        "no_response",
        "egress_blocked",
    }
)
# A run that was under way when its command stopped (#430). It is none of the tool's
# endings: only the receipt that a resumed command writes for it has this, and it
# counts as a run that gave no answer.
STOPPED: Final = "stopped_while_running"
type Ending = Outcome | Literal["stopped_while_running"]
# What the document of a scored run calls it: `aqa run`'s, or a verified replay's.
type Mode = Literal["run", "verified"]


# What the score reads of a run document and of a step journal (DATA_MODEL.md §7),
# and nothing else.


class _Judged(BaseModel):
    model_config = ConfigDict(strict=True)

    step: int | None = None
    assertion: str | None = None
    invariant: InvariantName | None = None
    verdict: Verdict
    # Only compared with our own fixed words (`_heals`): it can quote the page.
    reason: str | None = None

    @model_validator(mode="after")
    def _on_one_subject(self) -> Self:
        if [self.step, self.assertion, self.invariant].count(None) != 2:
            raise ValueError("a verdict is on one step, check or invariant")
        return self


class _Document(BaseModel):
    model_config = ConfigDict(strict=True)

    mode: str
    spec_id: str
    outcome: str
    verdicts: list[_Judged]


class _Healing(_Document):
    heal_proposal: object


class _Line(BaseModel):
    model_config = ConfigDict(strict=True)

    seq: int
    state: Literal["intent", "completed"]
    settled: Settled | None = None

    @model_validator(mode="after")
    def _settled_once_completed(self) -> Self:
        if (self.state == "completed") != (self.settled is not None):
            raise ValueError("a completion says how settling ended, and no intent does")
        return self


class _Journal(BaseModel):
    model_config = ConfigDict(strict=True)

    lines: list[_Line]


def _read[Read: BaseModel](
    shape: type[Read], given: dict[str, object], where: str
) -> Read:
    try:
        return shape.model_validate(given)
    except ValidationError as error:
        # Its message quotes what it was given, so only the places leave here.
        places = [".".join(map(str, each["loc"])) for each in error.errors()]
    raise ValueError(f"{where} {', '.join(places)} can't be read as a run's")


@dataclass(frozen=True)
class ModelCheck:
    """What one `model_verify` check of a run's script came to (ADR-0015's #546
    amendment).

    - `expect`: the index of the expectation it is on.
    - `verdict`: the check's own verdict, None when it has none. It is never what the
      model itself reported, which decides nothing.
    - `failed_beside`: whether a check of the same expectation that no model makes
      ended `expectation_violated`.
    """

    expect: int
    verdict: Verdict | None
    failed_beside: bool


@dataclass(frozen=True)
class FinishedRun:
    """What one `aqa run` or verified replay of a spec showed. It holds no page text.

    - `outcome`: how the run ended, resolved by the runner's precedence, or `STOPPED`.
    - `failed_expectations`: the index of each expectation a check of which ended
      `expectation_violated`, whichever check that was. On a run with `model_checks`,
      `scored_failures` has the ones that count.
    - `violated_invariants`: each invariant that ended `expectation_violated`.
    - `complete`: every check in the script has a verdict, and none is
      `inconclusive`. Checks run only once every step has completed, so every
      step did. A step's own verdict doesn't say so: one that was healed and
      completed reads `inconclusive` when the run then didn't pass.
    - `settled`: no step that completed left its page still busy when settling gave
      up. It says nothing of a step that didn't complete, which `complete` does.
    - `proposed`: the run has a heal proposal.
    - `model_checks`: each `model_verify` check of the script, in its order. Only a
      verified replay's script has any.
    - `heals_claim_dropped`: how many heals gave up after a pick that had no locator
      left once those that spell its text check's claim were dropped.
    - `heals_claim_refused`: how many heals' repairs replay refused for a locator that
      spells its text check's claim. No score reads either count.
    """

    spec_id: str
    outcome: Ending
    failed_expectations: frozenset[int]
    violated_invariants: frozenset[str]
    complete: bool
    settled: bool
    proposed: bool
    model_checks: tuple[ModelCheck, ...] = ()
    heals_claim_dropped: int = 0
    heals_claim_refused: int = 0

    @property
    def answered(self) -> bool:
        return self.outcome in ANSWERED

    @property
    def _unmodelled(self) -> frozenset[int]:
        """The failed expectations that no `model_verify` check covers."""
        return self.failed_expectations - {each.expect for each in self.model_checks}

    @property
    def scored_failures(self) -> frozenset[int]:
        """The failed expectations that count: one that a `model_verify` check covers
        counts only when that check itself failed."""
        return self._unmodelled | {
            each.expect for each in self.model_checks if each.verdict == VIOLATED
        }

    @property
    def others_failed(self) -> bool:
        """Whether an invariant, or a check that isn't a `model_verify` one, failed."""
        beside = any(each.failed_beside for each in self.model_checks)
        return beside or bool(self.violated_invariants or self._unmodelled)


def finished_run(
    document: Mapping[str, object],
    script: CompiledScript,
    journal: Sequence[Mapping[str, object]],
    *,
    mode: Mode = "run",
) -> FinishedRun:
    """What one run of `script` showed: `document` is its `replay.json`, and
    `journal` each line of its `steps.jsonl`, parsed, in order. The journal is
    empty for a run that wrote none. The document has to be `mode`'s, and a verified
    replay repairs nothing, so no proposal is asked of it."""
    shape = _Healing if mode == "run" else _Document
    read = _read(shape, dict(document), f"{script.spec_id}: the document's")
    lines = _read(
        _Journal, {"lines": list(journal)}, f"{script.spec_id}: the journal's"
    ).lines
    # A strict replay can't end `drift_consistent`, so every benign change
    # would be a miss.
    if read.mode != mode:
        raise ValueError(f"{script.spec_id}: the document's mode isn't {mode}")
    if read.spec_id != script.spec_id:
        raise ValueError(f"{script.spec_id}: the document's spec_id is another spec's")
    outcome = next(
        (known for known in ANSWERED | UNANSWERED if known == read.outcome), None
    )
    if outcome is None:
        raise ValueError(f"{script.spec_id}: the document's outcome isn't a run's")
    expectations = {check.id: check.expect_index for check in script.assertions}
    for place, judged in enumerate(read.verdicts):
        if judged.assertion is not None and judged.assertion not in expectations:
            raise ValueError(
                f"{script.spec_id}: verdicts.{place} is on a check the script "
                "doesn't have"
            )
    checks = [
        (judged.assertion, judged.verdict)
        for judged in read.verdicts
        if judged.assertion is not None
    ]
    return FinishedRun(
        spec_id=script.spec_id,
        outcome=outcome,
        failed_expectations=frozenset(
            expectations[check] for check, verdict in checks if verdict == VIOLATED
        ),
        violated_invariants=frozenset(
            judged.invariant
            for judged in read.verdicts
            if judged.invariant is not None and judged.verdict == VIOLATED
        ),
        complete={check for check, _ in checks} == set(expectations)
        and all(verdict != "inconclusive" for _, verdict in checks),
        settled=_settled(read.verdicts, lines, script.spec_id),
        proposed=isinstance(read, _Healing) and read.heal_proposal is not None,
        model_checks=_model_checks(script, dict(checks)),
        heals_claim_dropped=_heals(read.verdicts, HEAL_GAVE_UP, CLAIM_DROPPED),
        heals_claim_refused=_heals(read.verdicts, REPAIR_REFUSED, CLAIM_SPELLED),
    )


def _heals(verdicts: Sequence[_Judged], start: str, words: str) -> int:
    """How many of `verdicts` have a reason that starts with `start` and holds `words`,
    both our own fixed text. Each is one heal, since a heal is on one subject. A reason
    can quote the page, but never at its start; a heal's own can quote it after that
    (ADR-0025's #301 amendment)."""
    reasons = [each.reason for each in verdicts if each.reason is not None]
    return sum(each.startswith(start) and words in each for each in reasons)


def _model_checks(
    script: CompiledScript, verdicts: Mapping[str, Verdict]
) -> tuple[ModelCheck, ...]:
    """Each `model_verify` check of `script`, with its own verdict in `verdicts`."""
    beside = {
        check.expect_index
        for check in script.assertions
        if not isinstance(check, ModelVerify) and verdicts.get(check.id) == VIOLATED
    }
    return tuple(
        ModelCheck(
            expect=check.expect_index,
            verdict=verdicts.get(check.id),
            failed_beside=check.expect_index in beside,
        )
        for check in script.assertions
        if isinstance(check, ModelVerify)
    )


def stopped_run(spec_id: str) -> FinishedRun:
    """A run of `spec_id` that its command's stop cut short. Whatever its own record
    holds, nothing of it is used but what it spent."""
    return FinishedRun(
        spec_id=spec_id,
        outcome=STOPPED,
        failed_expectations=frozenset(),
        violated_invariants=frozenset(),
        complete=False,
        settled=True,
        proposed=False,
    )


def _settled(verdicts: Sequence[_Judged], lines: Sequence[_Line], spec_id: str) -> bool:
    """Whether every step that completed left its page settled. Refuse a journal
    that has another run's completions, or lacks one of this run's, since it can't
    say."""
    # A run that was blocked, or whose replay raised, has a journal and no verdicts.
    ran = {judged.step for judged in verdicts if judged.step is not None}
    completed: set[int] = set()
    for place, line in enumerate(lines):
        if line.settled is None:
            continue
        if line.seq in completed or (ran and line.seq not in ran):
            raise ValueError(
                f"{spec_id}: the journal's lines.{place} completes a step again, or "
                "one the document doesn't have"
            )
        completed.add(line.seq)
    # Checks run only once every step has completed, whatever its verdict.
    checked = any(judged.assertion is not None for judged in verdicts)
    for place, judged in enumerate(verdicts):
        if (
            judged.step is not None
            and judged.step not in completed
            and (checked or judged.verdict != "inconclusive")
        ):
            raise ValueError(
                f"{spec_id}: verdicts.{place} is on a step that completed, and the "
                "journal has no completion of it"
            )
    return all(line.settled != "timeout" for line in lines)


def _named(case_id: str | None) -> str:
    return "the clean app" if case_id is None else case_id


@dataclass(frozen=True)
class PairRuns:
    """The runs of one spec, in the order they ran, with one case switched on, or
    on the clean app when `case_id` is None.

    A run that gave an answer is the only one, and a run that gave none is
    repeated once. The last run is the one scored. Unlimited repeats would let
    someone rerun until the result looked good.
    """

    case_id: str | None
    runs: tuple[FinishedRun, ...]

    def __post_init__(self) -> None:
        where = _named(self.case_id)
        specs = sorted({run.spec_id for run in self.runs})
        if len(specs) > 1:
            raise ValueError(f"{where}: runs of {' and '.join(specs)} are no pair")
        answered_first = bool(self.runs) and self.runs[0].answered
        if len(self.runs) != (1 if answered_first else 2):
            raise ValueError(
                f"{where}: runs of {specs} that ended "
                f"{[run.outcome for run in self.runs]}, where a pair is one run "
                "that gave an answer, or one that gave none and its one repeat"
            )

    @property
    def spec_id(self) -> str:
        return self.runs[0].spec_id


def score_pair(
    case: Case, pair: PairRuns
) -> BugPair | BenignPair | UnscoredPair | None:
    """One pair's score, by its last run. None says only that the case has no row
    for the spec and neither run gave an answer. On a row, no answer is a miss.

    The run's outcome decides first, never its verdicts alone: a run can violate
    a named invariant and still end another way. Then, on a run with a `model_verify`
    check, an expectation that such a check covers failed only when that check did, and
    only a failed expectation detects (ADR-0015's #546 amendment).
    """
    if pair.case_id != case.id:
        raise ValueError(f"{case.id}: given the runs of {_named(pair.case_id)}")
    run = pair.runs[-1]
    violated = run.outcome == VIOLATED
    healed = run.outcome == DRIFT and run.proposed
    row = next((row for row in case.expected if row.spec == pair.spec_id), None)
    if row is None:
        if not run.answered:
            return None
        return UnscoredPair(
            case_id=case.id, app=case.app, spec_id=pair.spec_id, finding=violated
        )
    if case.kind == "benign":
        return BenignPair(spec_id=row.spec, healed=healed)
    if row.verdict == DRIFT:
        return BugPair(
            spec_id=row.spec,
            detected=False,
            invariants_only=False,
            exact_match=healed and run.settled,
        )
    named = run.scored_failures.intersection(row.expect)
    by_invariant = not run.model_checks and bool(
        run.violated_invariants.intersection(row.invariants)
    )
    detected = violated and (bool(named) or by_invariant)
    return BugPair(
        spec_id=row.spec,
        detected=detected,
        invariants_only=detected and not named,
        exact_match=violated
        and run.complete
        and run.settled
        and run.scored_failures == set(row.expect)
        and run.violated_invariants == set(row.invariants),
    )


@dataclass(frozen=True)
class Scores:
    """Every record of one app, in the order the cases, their rows and the pairs
    were given.

    - `bugs`, `benign`: every case given, each with a pair for each of its rows
      but the model-checked ones.
    - `unscored`: every pair whose case has no row for its spec, and whose last
      run gave an answer.
    - `unanswered`: the case ID and spec ID of each pair with no row that
      `unscored` leaves out, because neither run gave an answer.
    - `clean`: every pair of the clean app.
    - `model_checked`: the case ID and spec ID of each row left out because a
      model checks its spec.
    - `repeated`: every pair that needed a repeat, with both runs.
    """

    bugs: tuple[BugCase, ...]
    benign: tuple[BenignCase, ...]
    unscored: tuple[UnscoredPair, ...]
    unanswered: tuple[tuple[str, str], ...]
    clean: tuple[CleanRun, ...]
    model_checked: tuple[tuple[str, str], ...]
    repeated: tuple[PairRuns, ...]


def score(
    app: str,
    cases: Sequence[Case],
    pairs: Sequence[PairRuns],
    *,
    model_checked: Collection[str],
) -> Scores:
    """Every record of one app, from its cases and the runs made of its specs.
    `model_checked` is the ID of each spec with a `visual: model` expectation,
    which `aqa run` refuses, so its rows count only in the verified table."""
    _refuse_cases(app, cases, model_checked)
    _refuse_pairs(cases, pairs, model_checked)
    given = {case.id: case for case in cases}
    bug_pairs: dict[tuple[str, str], BugPair] = {}
    benign_pairs: dict[tuple[str, str], BenignPair] = {}
    unscored: list[UnscoredPair] = []
    unanswered: list[tuple[str, str]] = []
    clean: list[CleanRun] = []
    for pair in pairs:
        if pair.case_id is None:
            clean.append(_clean_run(app, pair))
            continue
        scored = score_pair(given[pair.case_id], pair)
        key = (pair.case_id, pair.spec_id)
        if scored is None:
            unanswered.append(key)
        elif isinstance(scored, UnscoredPair):
            unscored.append(scored)
        elif isinstance(scored, BugPair):
            bug_pairs[key] = scored
        else:
            benign_pairs[key] = scored
    rows = [
        (case, [row.spec for row in case.expected if row.spec not in model_checked])
        for case in cases
    ]
    return Scores(
        bugs=tuple(
            BugCase(
                case_id=case.id,
                app=app,
                category=_category(case),
                pairs=tuple(bug_pairs[case.id, spec] for spec in specs),
            )
            for case, specs in rows
            if case.kind != "benign"
        ),
        benign=tuple(
            BenignCase(
                case_id=case.id,
                app=app,
                pairs=tuple(benign_pairs[case.id, spec] for spec in specs),
            )
            for case, specs in rows
            if case.kind == "benign"
        ),
        unscored=tuple(unscored),
        unanswered=tuple(unanswered),
        clean=tuple(clean),
        model_checked=tuple(
            (case.id, row.spec)
            for case in cases
            for row in case.expected
            if row.spec in model_checked
        ),
        repeated=tuple(pair for pair in pairs if len(pair.runs) > 1),
    )


def _refuse_cases(
    app: str, cases: Sequence[Case], model_checked: Collection[str]
) -> None:
    seen: set[str] = set()
    for case in cases:
        if case.app != app:
            raise ValueError(f"{case.id}: a case of another app")
        if case.id in seen:
            raise ValueError(f"{case.id}: a case given twice")
        seen.add(case.id)
        # A `drift_consistent` row can match, but it never detects a bug, so this
        # one would sit in the detection total with no way to count.
        if case.kind != "benign" and not any(
            row.verdict == VIOLATED and row.spec not in model_checked
            for row in case.expected
        ):
            raise ValueError(
                f"{case.id}: a bug whose expectation_violated rows are all "
                "model-checked, so no scored run could detect it"
            )


def _refuse_pairs(
    cases: Sequence[Case], pairs: Sequence[PairRuns], model_checked: Collection[str]
) -> None:
    """Refuse what no case or no figure has a place for, and a scored row with no
    runs, which would otherwise leave its case's score unseen."""
    given = {case.id for case in cases}
    seen: set[tuple[str | None, str]] = set()
    for pair in pairs:
        where, spec = _named(pair.case_id), pair.spec_id
        if pair.case_id is not None and pair.case_id not in given:
            raise ValueError(f"{where}: runs of {spec}, but no such case was given")
        if spec in model_checked:
            raise ValueError(f"{where}: runs of {spec}, which a model checks")
        if (pair.case_id, spec) in seen:
            raise ValueError(f"{where}: {spec} has two pairs of runs")
        seen.add((pair.case_id, spec))
    for case in cases:
        for row in case.expected:
            if row.spec not in model_checked and (case.id, row.spec) not in seen:
                raise ValueError(f"{case.id}: no runs of {row.spec}, a row it scores")


def _clean_run(app: str, pair: PairRuns) -> CleanRun:
    run = pair.runs[-1]
    # The clean app has nothing planted that could cause this, and no finding
    # would claim something nobody saw.
    if not run.answered:
        raise ValueError(
            f"{pair.spec_id}: no answer on the clean app, "
            f"{', then '.join(each.outcome for each in pair.runs)}"
        )
    return CleanRun(app=app, spec_id=pair.spec_id, finding=_finding(run))


def _finding(run: FinishedRun) -> bool:
    """Whether `run`, of the clean app, is a false alarm. The outcome decides first, and
    on a run with a `model_verify` check, one of those has to have failed too."""
    checks = run.model_checks
    failed = not checks or any(each.verdict == VIOLATED for each in checks)
    return run.outcome == VIOLATED and failed


def no_verdict(case: Case | None, pair: PairRuns) -> bool:
    """Whether the model gave no verdict in the scored run of `pair`, which is then a
    miss under `case`, and no finding on the clean app, when `case` is None. The run
    gave no answer, or a `model_verify` check ended neither `pass` nor
    `expectation_violated`. Under a case, only a check of an expectation that its row
    names is asked."""
    run = pair.runs[-1]
    if case is None:
        caught, asked = _finding(run), run.model_checks
    else:
        scored = score_pair(case, pair)
        caught = isinstance(scored, BugPair) and scored.detected
        named = {
            index
            for row in case.expected
            if row.spec == pair.spec_id
            for index in row.expect
        }
        asked = tuple(each for each in run.model_checks if each.expect in named)
    undecided = any(each.verdict not in ("pass", VIOLATED) for each in asked)
    return not caught and (undecided or not run.answered)


def _category(case: Case) -> str:
    if case.category is None:
        raise ValueError(f"{case.id}: a bug with no category")
    return case.category
