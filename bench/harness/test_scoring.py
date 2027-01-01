"""Tests for scoring.py: how a finished `aqa run` scores (TESTING.md §5, ADR-0015).

Every document is what `replay_result.present` makes of a run built by hand, and
every step journal is what `RunRecord` wrote for it, so what a run can and can't
say is the runner's word. A refusal test may edit one.
Every expected score is a literal.

Run: uv run pytest bench/harness/test_scoring.py
"""

from __future__ import annotations

import json
import traceback
import unittest
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache, partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal, cast

import scoring
from aqa_core.compiled import Click, CompiledScript, Press, Target
from aqa_core.config import ProjectConfig
from aqa_core.project import load_spec, parse_compiled
from aqa_core.spec import InvariantName
from aqa_runner.egress import InfrastructureEvent
from aqa_runner.egress_proxy import EgressBlocks
from aqa_runner.evaluation import (
    AssertionOutcome,
    AssertionResult,
    Verified,
    VerifierSaid,
)
from aqa_runner.executor import RunResult, StepOutcome, StepResult
from aqa_runner.invariants import INVARIANTS, InvariantResult
from aqa_runner.redaction import NO_SECRETS
from aqa_runner.repairs import Basis, Repaired, StepAt
from aqa_runner.replay_result import (
    EXIT_CODES,
    Outcome,
    ReplayEnd,
    Stop,
    Stoppage,
    present,
)
from aqa_runner.run_record import STEPS, RunRecord
from aqa_runner.settling import Settled
from manifest import Case, Expected
from metrics import (
    BenignCase,
    BenignPair,
    BugCase,
    BugPair,
    CleanRun,
    Count,
    UnscoredPair,
    off_target,
)
from scoring import (
    ANSWERED,
    UNANSWERED,
    FinishedRun,
    PairRuns,
    Scores,
    finished_run,
    score,
    score_pair,
)
from test_pilot_results import script as pilot_script

SPEC = "sign-in"
# What a run saw on its page, which no record and no refusal may repeat.
PAGE_TEXT = "fake page text"


def script(spec_id: str = SPEC) -> CompiledScript:
    """One click, then four checks: a0 on expectation 0, a1 and a2 both on 1, and
    on 2 a check whose ID is an invariant's name. So no check but the first two
    has its expectation's index for its place, and an ID can be mistaken."""
    data = pilot_script().model_dump(mode="json")
    data["spec_id"] = spec_id
    data["steps"] = [
        {"seq": 1, "action": "click", "target": "pay_button", "side_effect": False}
    ]
    data["assertions"][3]["id"] = "http_5xx"
    data["coverage"]["expectations"][2]["assertions"] = ["http_5xx"]
    return parse_compiled(json.dumps(data), ProjectConfig(), source=Path("made.json"))


@dataclass(frozen=True)
class Went:
    """How a run went. Each check passes, each invariant holds and the click
    completes, but for what this says.

    - `checks`: the outcome of each check that didn't pass, by ID.
    - `click`: the click's outcome. No check is evaluated after one that didn't
      complete.
    - `timed_out`: each step, by its seq, whose page was still busy when settling
      gave up. The start URL's navigation is 0 and the click is 1.
    - `healed`: the click's target drifted, and heal bound it anew.
    - `inserted`: the click drifted, and heal inserted a step ahead of it, seq 2.
    - `unresolved`: the click that failed is a side effect, so its intent stays
      unresolved.
    - `returned`: false when replay raised, so there is no result to judge.
    - `came_to`: what each check that a model makes came to, by ID (`twin`).
    """

    checks: Mapping[str, AssertionOutcome] = field(default_factory=dict)
    violated: tuple[InvariantName, ...] = ()
    click: StepOutcome = "completed"
    timed_out: tuple[int, ...] = ()
    healed: bool = False
    inserted: bool = False
    unresolved: bool = False
    returned: bool = True
    blocked: bool = False
    unreachable: bool = False
    stop: Stoppage | None = None
    came_to: Mapping[str, Verified] = field(default_factory=dict)


PASSED = Went()
HEALED = Went(healed=True)
STOPPED = Went(click="drifted")


def _step(went: Went, seq: int) -> StepResult:
    if seq != 1 or went.click == "completed":
        settled: Settled = "timeout" if seq in went.timed_out else "idle"
        return StepResult(seq, "completed", settled=settled)
    return StepResult(
        seq, went.click, error=PAGE_TEXT if went.click == "failed" else None
    )


def _result(went: Went, compiled: CompiledScript) -> RunResult:
    stopped = went.click != "completed" or went.unreachable
    return RunResult(
        "fake-run",
        "passed",
        tuple(_step(went, seq) for seq in ((0, 2, 1) if went.inserted else (0, 1))),
        tuple(
            AssertionResult(check.id, "not_evaluated", stopped_at=1)
            if stopped
            else AssertionResult(check.id, went.checks.get(check.id, "pass"))
            for check in compiled.assertions
        ),
        (),
        (),
        tuple(
            InvariantResult(name, "violated", (PAGE_TEXT,), 1)
            if name in went.violated
            else InvariantResult(name, "held", (), 0)
            for name in INVARIANTS
        ),
        EgressBlocks((), False),
        None,
        0,
        repairs=(_healing(went, compiled),) if went.healed or went.inserted else (),
    )


def _healing(went: Went, compiled: CompiledScript) -> Repaired:
    """The repair that bound the click's target to another locator, or that
    inserted a step ahead of the click."""
    click = compiled.steps[0]
    if not isinstance(click, Click):
        raise TypeError("the script's one step is a click")
    update: dict[str, object] = {}
    if went.healed:
        semantic = compiled.targets[click.target].semantic
        bound = Target.model_validate(
            {"semantic": semantic, "locators": [{"role": "button", "name": PAGE_TEXT}]}
        )
        update["targets"] = {**compiled.targets, click.target: bound}
    if went.inserted:
        press = Press(seq=2, action="press", key="Escape", side_effect=False)
        update["steps"] = [press, click]
    return Repaired(
        StepAt(click),
        ("no match",),
        (),
        compiled.model_copy(update=update),
        Basis(NO_SECRETS.redact(PAGE_TEXT)),
    )


def _journalled(record: RunRecord, went: Went, steps: Sequence[StepResult]) -> None:
    """Write `steps` in `record`'s step journal as the executor does: no line for a
    step that drifted, and no completion for one that failed."""
    for step in steps:
        if step.outcome == "drifted":
            continue
        record.step_intent(
            step.seq,
            {"key": PAGE_TEXT},
            side_effect=went.unresolved and step.seq == 1,
            target_used=None,
        )
        if step.settled is not None:
            record.step_completed(step.seq, locator_used=None, settled=step.settled)


Journal = list[dict[str, Any]]


def document(
    went: Went = PASSED,
    spec_id: str = SPEC,
    mode: Literal["run", "strict", "verified"] = "run",
) -> dict[str, object]:
    """The document of a run of `script(spec_id)` that went as `went` says."""
    return _recorded(went, spec_id, mode)[0]


def journal(went: Went = PASSED) -> Journal:
    """The step journal of the same run, parsed."""
    return _recorded(went, SPEC, "run")[1]


def _recorded(
    went: Went, spec_id: str, mode: Literal["run", "strict", "verified"]
) -> tuple[dict[str, object], Journal]:
    compiled = script(spec_id)
    result = _result(went, compiled) if went.returned else None
    if result is not None:
        checks = (
            replace(each, verified=went.came_to.get(each.id))
            for each in result.assertions
        )
        result = replace(result, assertions=tuple(checks))
    with TemporaryDirectory() as folder:
        base = Path(folder)
        file = base / f"{spec_id}.spec.md"
        file.write_text(
            f"---\nid: {spec_id}\ngoal: {PAGE_TEXT}\n"
            "preconditions:\n  start_url: /\n"
            f"expect:\n{f'  - {PAGE_TEXT}\n' * 3}---\n"
        )
        record = RunRecord.create(base)
        # A run that raised here did so before its first step.
        _journalled(record, went, result.steps if result else ())
        presented = present(
            ReplayEnd(
                record,
                load_spec(file, ProjectConfig()),
                compiled,
                result,
                EgressBlocks((), went.blocked),
                (InfrastructureEvent("fake-host", 443, PAGE_TEXT),)
                if went.unreachable
                else (),
                ()
                if went.stop is None
                else (Stop(went.stop, NO_SECRETS.redact(PAGE_TEXT)),),
                base="0" * 40 if mode == "run" else None,
                verified=() if mode == "verified" else None,
            )
        )
        written = record.path / STEPS
        lines = written.read_text().splitlines() if written.exists() else []
        return presented, [json.loads(line) for line in lines]


def entries(made: dict[str, object]) -> list[dict[str, Any]]:
    """The document's verdicts, to read or to edit."""
    return cast(list[dict[str, Any]], made["verdicts"])


def ended(went: Went = PASSED, spec_id: str = SPEC) -> FinishedRun:
    made, lines = _recorded(went, spec_id, "run")
    return finished_run(made, script(spec_id), lines)


# A run that ends each way. Wherever the runner can judge something and still end
# that way, an invariant that the rows below name failed too.
ENDINGS: Mapping[Outcome, Went] = {
    "passed": PASSED,
    "drift_consistent": HEALED,
    "inconclusive": Went(checks={"a1": "check_timed_out"}),
    "expectation_violated": Went(checks={"a1": "failed"}, violated=("http_5xx",)),
    "non_resumable": Went(click="failed", unresolved=True, violated=("http_5xx",)),
    "no_sandbox": Went(returned=False, stop="no_sandbox"),
    "reset_unsafe": Went(returned=False, stop="reset_unsafe"),
    "unreachable": Went(unreachable=True, violated=("http_5xx",)),
    "record_error": Went(stop="record_error", violated=("http_5xx",)),
    "no_response": Went(click="drifted", stop="no_response", violated=("http_5xx",)),
    "egress_blocked": Went(blocked=True, violated=("http_5xx",)),
}
CASE = "shop-bug-001"
BENIGN = "shop-benign-001"


@cache
def ending(outcome: Outcome, spec_id: str = SPEC) -> FinishedRun:
    return ended(ENDINGS[outcome], spec_id)


def pair(
    *outcomes: Outcome, case_id: str | None = CASE, spec_id: str = SPEC
) -> PairRuns:
    """The runs of one spec with one case switched on, by how each ended."""
    return PairRuns(case_id, tuple(ending(each, spec_id) for each in outcomes))


DRIFTS = Expected(SPEC, "drift_consistent", (), ())
VIOLATES = Expected(SPEC, "expectation_violated", (1,), ("http_5xx",))


def bug(*rows: Expected, case_id: str = CASE) -> Case:
    return Case(
        id=case_id,
        app="shop",
        kind="bug",
        category="functional",
        split="dev",
        family="shop-family",
        flag="ab12",
        summary=PAGE_TEXT,
        expected=rows,
    )


def benign(*rows: Expected, case_id: str = BENIGN) -> Case:
    return replace(bug(*rows, case_id=case_id), kind="benign", category=None)


class OutcomesTest(unittest.TestCase):
    def test_each_outcome_is_an_answer_or_none_and_never_both(self) -> None:
        self.assertEqual(
            ANSWERED,
            {
                "passed",
                "drift_consistent",
                "inconclusive",
                "expectation_violated",
                "non_resumable",
            },
        )
        self.assertEqual(
            UNANSWERED,
            {
                "no_sandbox",
                "reset_unsafe",
                "unreachable",
                "record_error",
                "no_response",
                "egress_blocked",
            },
        )
        self.assertEqual(ANSWERED & UNANSWERED, frozenset())
        self.assertEqual(ANSWERED | UNANSWERED, set(EXIT_CODES))

    def test_a_run_says_whether_it_gave_an_answer(self) -> None:
        self.assertEqual(set(ENDINGS), set(EXIT_CODES))
        for outcome in ENDINGS:
            with self.subTest(outcome=outcome):
                run = ending(outcome)
                self.assertEqual(run.outcome, outcome)
                self.assertIs(run.answered, outcome in ANSWERED)


class FinishedRunTest(unittest.TestCase):
    def test_a_passing_run_holds_nothing_but_its_outcome(self) -> None:
        self.assertEqual(
            ended(),
            FinishedRun(
                spec_id="sign-in",
                outcome="passed",
                failed_expectations=frozenset(),
                violated_invariants=frozenset(),
                complete=True,
                settled=True,
                proposed=False,
            ),
        )

    def test_a_failed_check_is_read_by_the_expectation_it_is_on(self) -> None:
        for failed, expectations in (
            (("a0",), {0}),
            (("a1",), {1}),
            # The third check, whose place and ID both say 2.
            (("a2",), {1}),
            (("a1", "a2"), {1}),
            # The fourth, whose ID is an invariant's name.
            (("http_5xx",), {2}),
            (("a0", "http_5xx"), {0, 2}),
        ):
            with self.subTest(failed=failed):
                run = ended(Went(checks=dict.fromkeys(failed, "failed")))
                self.assertEqual(run.outcome, "expectation_violated")
                self.assertEqual(run.failed_expectations, expectations)
                self.assertEqual(run.violated_invariants, frozenset())

    def test_a_violated_invariant_is_no_check_of_the_same_name(self) -> None:
        run = ended(Went(violated=("http_5xx", "js_exceptions")))
        self.assertEqual(run.outcome, "expectation_violated")
        self.assertEqual(run.violated_invariants, {"http_5xx", "js_exceptions"})
        self.assertEqual(run.failed_expectations, frozenset())

    def test_a_run_is_complete_when_every_check_came_to_a_verdict(self) -> None:
        for went, complete in (
            (Went(checks={"a0": "failed"}), True),
            (Went(checks={"a0": "failed", "a1": "check_timed_out"}), False),
            (Went(checks={"a0": "failed", "a1": "binding_unresolved"}), False),
            # A step stopped the run, so no check ran. An invariant still failed.
            (Went(click="drifted", violated=("http_5xx",)), False),
            (Went(click="failed", violated=("http_5xx",)), False),
            # No entry at all.
            (Went(blocked=True), False),
        ):
            with self.subTest(went=went):
                self.assertIs(ended(went).complete, complete)

    def test_a_healed_step_leaves_a_run_complete(self) -> None:
        went = Went(healed=True, checks={"a1": "failed"})
        # The step completed, and reads `inconclusive` since the run didn't pass.
        steps = [each for each in entries(document(went)) if each.get("step") == 1]
        self.assertEqual([each["verdict"] for each in steps], ["inconclusive"])
        self.assertTrue(ended(went).complete)

    def test_a_run_is_settled_when_no_step_left_a_busy_page(self) -> None:
        for went, seqs in (
            (Went(), (0, 1)),
            (Went(checks={"a1": "failed"}), (0, 1)),
            # The completion of a step heal bound anew, or inserted, counts too.
            (Went(healed=True, checks={"a1": "failed"}), (0, 1)),
            (Went(inserted=True, checks={"a1": "failed"}), (0, 2, 1)),
            (HEALED, (0, 1)),
        ):
            with self.subTest(went=went):
                self.assertTrue(ended(went).settled)
            for timed_out in (*((seq,) for seq in seqs), seqs):
                with self.subTest(went=went, timed_out=timed_out):
                    run = ended(replace(went, timed_out=timed_out))
                    self.assertFalse(run.settled)
                    # Nothing else about the run changes.
                    self.assertEqual(replace(run, settled=True), ended(went))
                    self.assertTrue(run.complete)

    def test_a_run_that_stopped_is_settled_by_the_steps_it_completed(self) -> None:
        for went, lines in (
            # A step that drifted has no line, and one that failed has an intent.
            (STOPPED, ["intent", "completed"]),
            (Went(click="failed"), ["intent", "completed", "intent"]),
            (ENDINGS["non_resumable"], ["intent", "completed", "intent"]),
            # A blocked run has a journal and no verdict.
            (Went(blocked=True), ["intent", "completed"] * 2),
        ):
            with self.subTest(went=went):
                self.assertEqual([line["state"] for line in journal(went)], lines)
                run = ended(went)
                self.assertEqual((run.complete, run.settled), (False, True))
                self.assertFalse(ended(replace(went, timed_out=(0,))).settled)
        # And one that never reached a page has no line at all.
        self.assertEqual(journal(ENDINGS["no_sandbox"]), [])
        never = ending("no_sandbox")
        self.assertEqual((never.complete, never.settled), (False, True))

    def test_a_healed_pass_has_a_proposal_and_nothing_else_does(self) -> None:
        healed = ended(HEALED)
        self.assertEqual((healed.outcome, healed.proposed), ("drift_consistent", True))
        self.assertTrue(healed.complete)
        for went in (PASSED, STOPPED, Went(healed=True, checks={"a1": "failed"})):
            with self.subTest(went=went):
                self.assertFalse(ended(went).proposed)

    def test_a_saved_document_reads_the_same(self) -> None:
        went = Went(checks={"a2": "failed"}, violated=("http_5xx",))
        saved = json.loads(json.dumps(document(went)))
        self.assertEqual(finished_run(saved, script(), journal(went)), ended(went))

    def test_a_run_keeps_no_page_text(self) -> None:
        for went in (
            HEALED,
            Went(checks={"a1": "failed"}, violated=("js_exceptions",)),
            Went(click="failed", stop="no_response"),
        ):
            with self.subTest(went=went):
                self.assertIn(PAGE_TEXT, json.dumps(document(went)))
                self.assertIn(PAGE_TEXT, json.dumps(journal(went)))
                self.assertNotIn(PAGE_TEXT, repr(ended(went)))


# The reasons of the two heals that a claim's spelling ended, as test_heal_bind.py
# pins them (#301), and of one that nothing of the kind ended.
LEFT_NONE = (
    "a pick had no locator left once those that spell its text check's claim were "
    "dropped, and they might not have found it alone either"
)
SPELLS = (
    "/targets/summary/locators/0/css: a heal finds no assertion's target by a string "
    "that spells its text check's claim"
)
NO_ELEMENT = "drift: heal gave up: the healer found no element for the meaning"
DROPPED = f"{NO_ELEMENT}; {LEFT_NONE} (no match)"
REFUSED = f"drift: replay refused the heal's repair: {SPELLS} (no match)"


class ClaimCountTest(unittest.TestCase):
    """The heals that the spelling of a check's claim ended, by our own fixed words
    (ADR-0025's #301 amendment)."""

    def counted(self, *reasons: str | None) -> tuple[int, int]:
        """`heals_claim_dropped` and `heals_claim_refused` of a run whose first checks
        drifted, for `reasons`."""
        checks = ("a0", "a1", "a2")[: len(reasons)]
        went = Went(checks=dict.fromkeys(checks, "binding_unresolved"))
        made = document(went)
        told = [each for each in entries(made) if each.get("assertion") in checks]
        for each, reason in zip(told, reasons, strict=True):
            self.assertEqual(each["verdict"], "inconclusive")
            each["reason"] = reason
        run = finished_run(made, script(), journal(went))
        self.assertNotIn("claim were", repr(run))
        self.assertNotIn("spells its", repr(run))
        return run.heals_claim_dropped, run.heals_claim_refused

    def test_each_form_has_its_own_count(self) -> None:
        self.assertEqual(self.counted(DROPPED), (1, 0))
        self.assertEqual(self.counted(REFUSED), (0, 1))
        self.assertEqual(self.counted(DROPPED, REFUSED), (1, 1))

    def test_each_heal_counts_once_however_often_it_was_refused(self) -> None:
        self.assertEqual(self.counted(DROPPED, DROPPED), (2, 0))
        self.assertEqual(self.counted(REFUSED, REFUSED), (0, 2))
        twice = REFUSED.replace(SPELLS, f"{SPELLS}; {SPELLS.replace('0', '1')}")
        self.assertEqual(self.counted(twice), (0, 1))

    def test_another_heal_that_came_to_nothing_and_no_heal_are_none(self) -> None:
        for reason in (
            f"{NO_ELEMENT} (no match)",
            "drift: heal gave up (no match)",
            "drift: replay refused the heal's repair: /steps: refused (no match)",
            "drift: strict replay doesn't heal (no match)",
            None,
        ):
            with self.subTest(reason=reason):
                self.assertEqual(self.counted(reason), (0, 0))
        for went in (PASSED, HEALED, STOPPED):
            with self.subTest(went=went):
                run = ended(went)
                counts = run.heals_claim_dropped, run.heals_claim_refused
                self.assertEqual(counts, (0, 0))

    def test_a_reason_that_is_no_heals_and_quotes_one_is_none(self) -> None:
        """As the text of a page could, in an error that quotes it."""
        for quoted in (LEFT_NONE, SPELLS, DROPPED, REFUSED):
            with self.subTest(quoted=quoted):
                self.assertEqual(self.counted(quoted.removeprefix("drift: ")), (0, 0))
                self.assertEqual(self.counted(f"Error: {quoted}"), (0, 0))
                self.assertEqual(self.counted(f"drift: {quoted}"), (0, 0))

    def test_a_document_without_the_field_reads_as_none(self) -> None:
        made = document()
        for each in entries(made):
            del each["reason"]
        self.assertEqual(finished_run(made, script(), journal()), ended())


class RefusalsCase(unittest.TestCase):
    def refusal(self, refused: Callable[[], object]) -> str:
        """What `refused` raises says. It is our own message, and neither it nor
        its traceback quotes the page."""
        with self.assertRaises(ValueError) as raised:
            refused()
        # A pydantic error is a ValueError too, and quotes what it was given.
        self.assertIs(type(raised.exception), ValueError)
        shown = "".join(traceback.format_exception(raised.exception))
        self.assertNotIn(PAGE_TEXT, shown)
        return str(raised.exception)


class DocumentRefusalsTest(RefusalsCase):
    def test_only_a_run_that_heals_is_read(self) -> None:
        for mode in ("strict", "verified"):
            with self.subTest(mode=mode):
                made = document(mode=mode)
                self.assertEqual((made["mode"], made["outcome"]), (mode, "passed"))
                # So only its mode is wrong.
                made.setdefault("heal_proposal", None)
                said = self.refusal(partial(finished_run, made, script(), journal()))
                self.assertIn("sign-in: the document's mode", said)

    def test_a_document_of_another_spec_is_refused(self) -> None:
        said = self.refusal(
            lambda: finished_run(document(), script("read-article"), journal())
        )
        self.assertIn("read-article: the document's spec_id", said)

    def test_a_check_the_script_does_not_have_is_refused(self) -> None:
        for verdict in ("pass", "expectation_violated"):
            with self.subTest(verdict=verdict):
                made = document()
                entries(made)[3] |= {"assertion": PAGE_TEXT, "verdict": verdict}
                said = self.refusal(partial(finished_run, made, script(), journal()))
                self.assertIn("sign-in: verdicts.3", said)

    def test_a_document_that_lacks_what_is_read_is_refused(self) -> None:
        for name in ("mode", "spec_id", "outcome", "verdicts", "heal_proposal"):
            with self.subTest(name=name):
                made = document()
                del made[name]
                said = self.refusal(partial(finished_run, made, script(), journal()))
                self.assertIn(f"sign-in: the document's {name}", said)
        for name in ("verdict", "assertion"):
            with self.subTest(entry=name):
                made = document()
                del entries(made)[2][name]
                said = self.refusal(partial(finished_run, made, script(), journal()))
                self.assertIn("sign-in: the document's verdicts.2", said)

    def test_a_value_the_runner_never_writes_is_refused_and_not_quoted(self) -> None:
        for name in ("mode", "spec_id", "outcome", "verdicts"):
            with self.subTest(name=name):
                made = document() | {name: PAGE_TEXT}
                said = self.refusal(partial(finished_run, made, script(), journal()))
                self.assertIn(f"sign-in: the document's {name}", said)
        for place, name in ((2, "verdict"), (2, "assertion"), (6, "invariant")):
            with self.subTest(entry=name):
                made = document()
                self.assertIn(name, entries(made)[place])
                entries(made)[place][name] = PAGE_TEXT
                said = self.refusal(partial(finished_run, made, script(), journal()))
                self.assertIn(f"verdicts.{place}", said)
        # A reason can be any text, and nothing but text.
        made = document()
        entries(made)[2]["reason"] = [PAGE_TEXT]
        said = self.refusal(partial(finished_run, made, script(), journal()))
        self.assertIn("sign-in: the document's verdicts.2.reason", said)

    def test_a_verdict_on_two_things_at_once_is_refused(self) -> None:
        made = document()
        entries(made)[2]["invariant"] = "http_5xx"
        said = self.refusal(lambda: finished_run(made, script(), journal()))
        self.assertIn("sign-in: the document's verdicts.2", said)


class JournalRefusalsTest(RefusalsCase):
    def refused(self, went: Went, lines: Sequence[Mapping[str, object]]) -> str:
        return self.refusal(partial(finished_run, document(went), script(), lines))

    def test_a_line_that_lacks_what_is_read_is_refused(self) -> None:
        # Line 0 is the navigation's intent and line 3 the click's completion.
        for place, name in (
            (0, "seq"),
            (0, "state"),
            (3, "seq"),
            (3, "state"),
            (3, "settled"),
        ):
            with self.subTest(place=place, name=name):
                lines = journal()
                del lines[place][name]
                said = self.refused(PASSED, lines)
                self.assertIn(f"sign-in: the journal's lines.{place}", said)

    def test_a_line_the_runner_never_writes_is_refused_and_not_quoted(self) -> None:
        for place, name, value in (
            (0, "seq", PAGE_TEXT),
            (0, "state", PAGE_TEXT),
            (3, "settled", PAGE_TEXT),
            (3, "settled", None),
            # A page that settled before its step was dispatched.
            (2, "settled", "idle"),
        ):
            with self.subTest(place=place, name=name, value=value):
                lines = journal()
                lines[place][name] = value
                said = self.refused(PASSED, lines)
                self.assertIn(f"sign-in: the journal's lines.{place}", said)
        # A line that the caller didn't parse.
        unparsed = [*journal(), cast(dict[str, Any], json.dumps({"seq": PAGE_TEXT}))]
        self.assertIn("lines.4", self.refused(PASSED, unparsed))

    def test_a_step_that_completed_needs_its_completion(self) -> None:
        def without(went: Went, seq: int) -> Journal:
            return [
                line
                for line in journal(went)
                if (line["seq"], line["state"]) != (seq, "completed")
            ]

        failed: Mapping[str, AssertionOutcome] = {"a1": "failed"}
        for went, seq, verdict in (
            (PASSED, 0, 0),
            (PASSED, 1, 1),
            (HEALED, 1, 1),
            # Its verdict is `inconclusive`, and the checks ran, so it completed.
            (Went(healed=True, checks=failed), 1, 1),
            (Went(inserted=True, checks=failed), 2, 1),
            (Went(checks=failed), 1, 1),
            # No check ran, and the step before the one that stopped passed.
            (STOPPED, 0, 0),
        ):
            with self.subTest(went=went, seq=seq):
                said = self.refused(went, without(went, seq))
                self.assertIn(f"sign-in: verdicts.{verdict} is on a step", said)
        self.assertIn("verdicts.0", self.refused(PASSED, []))

    def test_a_completion_the_document_has_no_step_for_is_refused(self) -> None:
        busy = Went(inserted=True, timed_out=(2,))
        for went in (PASSED, STOPPED):
            with self.subTest(went=went):
                said = self.refused(went, journal(busy))
                self.assertIn("sign-in: the journal's lines.3 completes", said)

    def test_a_step_completed_twice_is_refused(self) -> None:
        # The journals of a run and its repeat, read as one.
        lines = [*journal(Went(timed_out=(0,))), *journal()]
        said = self.refused(PASSED, lines)
        self.assertIn("sign-in: the journal's lines.5 completes", said)
        # Without verdicts too.
        said = self.refused(Went(blocked=True), lines)
        self.assertIn("sign-in: the journal's lines.5 completes", said)


class PairRunsTest(RefusalsCase):
    def test_one_answer_or_one_repeat_after_no_answer_is_a_pair(self) -> None:
        for outcomes in (
            *((answer,) for answer in ANSWERED),
            *((none, "passed") for none in UNANSWERED),
            *((none, "egress_blocked") for none in UNANSWERED),
        ):
            for case_id in (CASE, None):
                with self.subTest(outcomes=outcomes, case_id=case_id):
                    made = pair(*outcomes, case_id=case_id)
                    self.assertEqual(made.spec_id, "sign-in")
                    self.assertEqual(tuple(run.outcome for run in made.runs), outcomes)

    def test_any_other_number_of_runs_is_refused(self) -> None:
        refused: list[tuple[Outcome, ...]] = [
            (),
            *((none,) for none in UNANSWERED),
            *((answer, "passed") for answer in ANSWERED),
            *((answer, "no_response") for answer in ANSWERED),
            ("no_response", "no_response", "passed"),
            ("no_response", "passed", "passed"),
        ]
        for outcomes in refused:
            for case_id, named in ((CASE, CASE), (None, "the clean app")):
                with self.subTest(outcomes=outcomes, case_id=case_id):
                    said = self.refusal(partial(pair, *outcomes, case_id=case_id))
                    self.assertIn(named, said)

    def test_runs_of_two_specs_are_no_pair(self) -> None:
        runs = (ending("no_response"), ending("passed", "read-article"))
        said = self.refusal(lambda: PairRuns(CASE, runs))
        self.assertIn("shop-bug-001: runs of read-article and sign-in", said)


class DriftRowTest(unittest.TestCase):
    """A `drift_consistent` row, on a benign case and on a bug."""

    def score(self, run: FinishedRun) -> tuple[object, object]:
        return (
            score_pair(benign(DRIFTS), PairRuns(BENIGN, (run,))),
            score_pair(bug(DRIFTS), PairRuns(CASE, (run,))),
        )

    def test_a_plain_pass_on_a_drift_consistent_row_is_a_mismatch(self) -> None:
        self.assertEqual(
            self.score(ending("passed")),
            (
                BenignPair("sign-in", healed=False),
                BugPair(
                    "sign-in", detected=False, invariants_only=False, exact_match=False
                ),
            ),
        )

    def test_a_healed_pass_on_the_same_row_is_a_match(self) -> None:
        self.assertEqual(
            self.score(ending("drift_consistent")),
            (
                BenignPair("sign-in", healed=True),
                BugPair(
                    "sign-in", detected=False, invariants_only=False, exact_match=True
                ),
            ),
        )

    def test_a_page_that_never_settled_heals_but_never_matches(self) -> None:
        for went in (
            replace(HEALED, timed_out=(0,)),
            replace(HEALED, timed_out=(1,)),
            Went(inserted=True, timed_out=(2,)),
        ):
            with self.subTest(went=went):
                busy = ended(went)
                self.assertFalse(busy.settled)
                self.assertEqual(
                    self.score(busy),
                    (
                        BenignPair("sign-in", healed=True),
                        BugPair(
                            "sign-in",
                            detected=False,
                            invariants_only=False,
                            exact_match=False,
                        ),
                    ),
                )
                # Its busy page is all that keeps it from a match.
                self.assertEqual(
                    self.score(replace(busy, settled=True)),
                    self.score(ending("drift_consistent")),
                )

    def test_a_match_needs_both_the_outcome_and_the_proposal(self) -> None:
        for run in (
            replace(ending("drift_consistent"), proposed=False),
            replace(ending("passed"), proposed=True),
        ):
            with self.subTest(run=run):
                self.assertEqual(self.score(run), self.score(ending("passed")))


# What a bug's pair scored: detected, invariants_only, exact_match.
MISS = (False, False, False)
EXACT = (True, False, True)
CAUGHT = (True, False, False)
BY_INVARIANT = (True, True, False)
BY_INVARIANT_EXACTLY = (True, True, True)


class ViolatedRowTest(unittest.TestCase):
    """An `expectation_violated` row."""

    def score(self, run: FinishedRun, row: Expected) -> tuple[bool, bool, bool]:
        scored = score_pair(bug(row), PairRuns(CASE, (run,)))
        if not isinstance(scored, BugPair):
            raise TypeError("a bug's row scores a bug's pair")
        self.assertEqual(scored.spec_id, "sign-in")
        return scored.detected, scored.invariants_only, scored.exact_match

    def assert_scores(
        self,
        *cases: tuple[
            Went, tuple[int, ...], tuple[InvariantName, ...], tuple[bool, bool, bool]
        ],
    ) -> None:
        for went, expect, invariants, scored in cases:
            with self.subTest(went=went, expect=expect, invariants=invariants):
                run = ended(went)
                self.assertEqual(run.outcome, "expectation_violated")
                row = replace(VIOLATES, expect=expect, invariants=invariants)
                self.assertEqual(self.score(run, row), scored)

    def test_exactly_the_named_items_failing_is_an_exact_match(self) -> None:
        both = Went(checks={"a1": "failed"}, violated=("http_5xx",))
        self.assert_scores(
            (Went(checks={"a1": "failed"}), (1,), (), EXACT),
            # Two checks on one expectation, and either one fails it.
            (Went(checks={"a2": "failed"}), (1,), (), EXACT),
            (Went(checks={"a1": "failed", "a2": "failed"}), (1,), (), EXACT),
            (Went(checks={"a0": "failed", "a1": "failed"}), (0, 1), (), EXACT),
            (both, (1,), ("http_5xx",), EXACT),
            (Went(violated=("http_5xx",)), (), ("http_5xx",), BY_INVARIANT_EXACTLY),
        )

    def test_a_bug_is_missed_when_only_unnamed_items_failed(self) -> None:
        self.assert_scores(
            (Went(checks={"a0": "failed"}), (1,), (), MISS),
            (Went(violated=("js_exceptions",)), (1,), ("http_5xx",), MISS),
            # A check on expectation 2 whose ID is the invariant the row names.
            (Went(checks={"http_5xx": "failed"}), (), ("http_5xx",), MISS),
            # The named check came to no verdict, which is no failure.
            (Went(checks={"a0": "failed", "a1": "check_timed_out"}), (1,), (), MISS),
            (Went(checks={"a0": "failed", "a1": "binding_unresolved"}), (1,), (), MISS),
        )

    def test_one_named_item_is_enough_to_detect_a_bug(self) -> None:
        self.assert_scores(
            (Went(checks={"a1": "failed"}), (0, 1), (), CAUGHT),
            (Went(checks={"a1": "failed"}), (1,), ("http_5xx",), CAUGHT),
            (Went(violated=("http_5xx",)), (1,), ("http_5xx",), BY_INVARIANT),
        )

    def test_an_unnamed_failure_beside_a_named_one_is_no_exact_match(self) -> None:
        self.assert_scores(
            (Went(checks={"a0": "failed", "a1": "failed"}), (1,), (), CAUGHT),
            (
                Went(checks={"a1": "failed"}, violated=("js_exceptions",)),
                (1,),
                (),
                CAUGHT,
            ),
            (
                Went(violated=("http_5xx", "js_exceptions")),
                (),
                ("http_5xx",),
                BY_INVARIANT,
            ),
            # No named expectation failed, so the named invariant caught it alone.
            (
                Went(checks={"a0": "failed"}, violated=("http_5xx",)),
                (1,),
                ("http_5xx",),
                BY_INVARIANT,
            ),
        )

    def test_a_run_that_left_a_check_open_detects_but_never_matches(self) -> None:
        self.assert_scores(
            (Went(checks={"a0": "check_timed_out", "a1": "failed"}), (1,), (), CAUGHT),
            # The click stopped the run, so no check ran.
            (
                Went(click="drifted", violated=("http_5xx",)),
                (),
                ("http_5xx",),
                BY_INVARIANT,
            ),
        )

    def test_a_page_that_never_settled_detects_but_never_matches(self) -> None:
        named = Went(checks={"a1": "failed"})
        healed = replace(named, healed=True)
        inserted = replace(named, inserted=True)
        invariant = Went(violated=("http_5xx",))
        self.assert_scores(
            (named, (1,), (), EXACT),
            (replace(named, timed_out=(0,)), (1,), (), CAUGHT),
            (replace(named, timed_out=(1,)), (1,), (), CAUGHT),
            (replace(healed, timed_out=(1,)), (1,), (), CAUGHT),
            (inserted, (1,), (), EXACT),
            (replace(inserted, timed_out=(2,)), (1,), (), CAUGHT),
            (invariant, (), ("http_5xx",), BY_INVARIANT_EXACTLY),
            (replace(invariant, timed_out=(1,)), (), ("http_5xx",), BY_INVARIANT),
        )

    def test_a_healed_step_does_not_prevent_an_exact_match(self) -> None:
        self.assert_scores(
            (Went(healed=True, checks={"a1": "failed"}), (1,), (), EXACT),
        )

    def test_a_run_that_ended_another_way_detects_nothing(self) -> None:
        # The verdicts name the row's invariant, and the outcome outranks them.
        run = ending("non_resumable")
        self.assertEqual(run.violated_invariants, {"http_5xx"})
        self.assertEqual(self.score(run, VIOLATES), MISS)
        exact = replace(ending("expectation_violated"), outcome="non_resumable")
        self.assertEqual(self.score(exact, VIOLATES), MISS)
        # A healed pass matches only the other kind of row.
        self.assertEqual(self.score(ending("drift_consistent"), VIOLATES), MISS)


HEALED_ROW = (False, False, True)


class EveryOutcomeTest(unittest.TestCase):
    """Every outcome, on each kind of pair a case has."""

    # On an `expectation_violated` row, on a bug's `drift_consistent` row, healed
    # on a benign row, and the finding with no row, None when nothing answered.
    SCORES: Mapping[
        Outcome,
        tuple[tuple[bool, bool, bool], tuple[bool, bool, bool], bool, bool | None],
    ] = {
        "passed": (MISS, MISS, False, False),
        "drift_consistent": (MISS, HEALED_ROW, True, False),
        "inconclusive": (MISS, MISS, False, False),
        "expectation_violated": (EXACT, MISS, False, True),
        "non_resumable": (MISS, MISS, False, False),
        "no_sandbox": (MISS, MISS, False, None),
        "reset_unsafe": (MISS, MISS, False, None),
        "unreachable": (MISS, MISS, False, None),
        "record_error": (MISS, MISS, False, None),
        "no_response": (MISS, MISS, False, None),
        "egress_blocked": (MISS, MISS, False, None),
    }

    def assert_scored(self, outcomes: tuple[Outcome, ...], by: Outcome) -> None:
        violated, drifted, healed, finding = self.SCORES[by]
        runs = pair(*outcomes)
        self.assertEqual(score_pair(bug(VIOLATES), runs), BugPair("sign-in", *violated))
        self.assertEqual(score_pair(bug(DRIFTS), runs), BugPair("sign-in", *drifted))
        self.assertEqual(
            score_pair(benign(DRIFTS), pair(*outcomes, case_id=BENIGN)),
            BenignPair("sign-in", healed),
        )
        elsewhere = replace(VIOLATES, spec="read-article")
        self.assertEqual(
            score_pair(bug(elsewhere), runs),
            None
            if finding is None
            else UnscoredPair("shop-bug-001", "shop", "sign-in", finding),
        )

    def test_each_outcome_scores_as_it_ended(self) -> None:
        self.assertEqual(set(self.SCORES), set(EXIT_CODES))
        for outcome in self.SCORES:
            with self.subTest(outcome=outcome):
                # Without an answer, both runs ended that way.
                times = 1 if outcome in ANSWERED else 2
                self.assert_scored((outcome,) * times, by=outcome)

    def test_a_repeat_is_scored_and_not_the_run_it_repeats(self) -> None:
        for first in UNANSWERED:
            for repeat in EXIT_CODES:
                with self.subTest(first=first, repeat=repeat):
                    self.assert_scored((first, repeat), by=repeat)


class StoppedRunTest(RefusalsCase):
    """A run that its command's stop cut short: rules A and B of ADR-0015's #430
    amendment."""

    CUT = scoring.stopped_run(SPEC)

    def test_it_is_no_ending_of_the_tools_and_no_answer(self) -> None:
        self.assertEqual(
            self.CUT,
            FinishedRun(
                spec_id="sign-in",
                outcome="stopped_while_running",
                failed_expectations=frozenset(),
                violated_invariants=frozenset(),
                complete=False,
                settled=True,
                proposed=False,
            ),
        )
        self.assertFalse(self.CUT.answered)
        self.assertNotIn(scoring.STOPPED, ANSWERED | UNANSWERED | set(EXIT_CODES))
        made = document() | {"outcome": scoring.STOPPED}
        said = self.refusal(partial(finished_run, made, script(), journal()))
        self.assertIn("sign-in: the document's outcome", said)

    def test_its_pair_has_the_one_repeat_and_the_repeat_is_scored(self) -> None:
        self.refusal(partial(PairRuns, CASE, (self.CUT,)))
        found = PairRuns(CASE, (self.CUT, ending("expectation_violated")))
        self.assertEqual(score_pair(bug(VIOLATES), found), BugPair("sign-in", *EXACT))

    def test_a_repeat_cut_short_was_the_pairs_last_run(self) -> None:
        for first in (ending("unreachable"), self.CUT):
            with self.subTest(first=first.outcome):
                lost = PairRuns(CASE, (first, self.CUT))
                self.assertEqual(
                    score_pair(bug(VIOLATES), lost), BugPair("sign-in", *MISS)
                )
                elsewhere = replace(VIOLATES, spec="read-article")
                self.assertIsNone(score_pair(bug(elsewhere), lost))
                clean = PairRuns(None, (first, self.CUT))
                said = self.refusal(
                    partial(score, "shop", [], [clean], model_checked=())
                )
                self.assertIn("sign-in: no answer on the clean app", said)
                again = (*lost.runs, ending("passed"))
                self.refusal(partial(PairRuns, CASE, again))


class ScorePairRefusalsTest(RefusalsCase):
    def test_the_runs_of_another_case_or_of_the_clean_app_are_refused(self) -> None:
        for case_id, named in ((BENIGN, BENIGN), (None, "the clean app")):
            with self.subTest(case_id=case_id):
                runs = pair("passed", case_id=case_id)
                said = self.refusal(partial(score_pair, bug(VIOLATES), runs))
                self.assertIn(f"shop-bug-001: given the runs of {named}", said)


def on(spec_id: str, row: Expected) -> Expected:
    return replace(row, spec=spec_id)


class ScoreTest(RefusalsCase):
    def score(
        self,
        cases: Sequence[Case],
        *pairs: PairRuns,
        model_checked: Collection[str] = (),
    ) -> Scores:
        return score("shop", cases, pairs, model_checked=model_checked)

    def test_every_record_keeps_the_order_it_was_given_in(self) -> None:
        second = bug(VIOLATES, on("read-article", DRIFTS), case_id="shop-bug-002")
        scores = self.score(
            [second, benign(DRIFTS), bug(VIOLATES)],
            pair("passed", case_id=None),
            pair("passed", spec_id="read-article"),
            pair("expectation_violated"),
            pair("drift_consistent", case_id=BENIGN),
            pair("drift_consistent", case_id="shop-bug-002", spec_id="read-article"),
            pair("inconclusive", case_id="shop-bug-002"),
            pair("expectation_violated", case_id=BENIGN, spec_id="read-article"),
            pair("expectation_violated", case_id=None, spec_id="read-article"),
        )
        self.assertEqual(
            scores,
            Scores(
                bugs=(
                    BugCase(
                        "shop-bug-002",
                        "shop",
                        "functional",
                        (
                            BugPair("sign-in", *MISS),
                            BugPair("read-article", *HEALED_ROW),
                        ),
                    ),
                    BugCase(
                        "shop-bug-001",
                        "shop",
                        "functional",
                        (BugPair("sign-in", *EXACT),),
                    ),
                ),
                benign=(
                    BenignCase(
                        "shop-benign-001", "shop", (BenignPair("sign-in", True),)
                    ),
                ),
                unscored=(
                    UnscoredPair("shop-bug-001", "shop", "read-article", False),
                    UnscoredPair("shop-benign-001", "shop", "read-article", True),
                ),
                unanswered=(),
                clean=(
                    CleanRun("shop", "sign-in", False),
                    CleanRun("shop", "read-article", True),
                ),
                model_checked=(),
                repeated=(),
            ),
        )

    def test_each_outcome_on_the_clean_app(self) -> None:
        findings: Mapping[Outcome, bool] = {
            "passed": False,
            "drift_consistent": False,
            "inconclusive": False,
            "expectation_violated": True,
            "non_resumable": False,
        }
        self.assertEqual(set(findings), ANSWERED)
        for outcome, finding in findings.items():
            for first in ((), *((none,) for none in UNANSWERED)):
                with self.subTest(outcome=outcome, first=first):
                    runs = pair(*first, outcome, case_id=None)
                    scores = self.score([], runs)
                    self.assertEqual(
                        scores.clean, (CleanRun("shop", "sign-in", finding),)
                    )
                    self.assertEqual(scores.repeated, (runs,) if first else ())

    def test_a_clean_run_is_a_finding_by_its_outcome_and_not_by_its_checks(
        self,
    ) -> None:
        failed = ending("expectation_violated")
        self.assertEqual(failed.failed_expectations, {1})
        run = replace(failed, outcome="non_resumable")
        scores = self.score([], PairRuns(None, (run,)))
        self.assertEqual(scores.clean, (CleanRun("shop", "sign-in", False),))

    def test_a_page_that_never_settled_leaves_a_finding_a_finding(self) -> None:
        went = replace(ENDINGS["expectation_violated"], timed_out=(1,))
        busy = ended(went)
        self.assertFalse(busy.settled)
        scores = self.score([], PairRuns(None, (busy,)))
        self.assertEqual(scores.clean, (CleanRun("shop", "sign-in", True),))
        elsewhere = ended(went, "read-article")
        scores = self.score(
            [bug(VIOLATES)], pair("passed"), PairRuns(CASE, (elsewhere,))
        )
        self.assertEqual(
            scores.unscored, (UnscoredPair(CASE, "shop", "read-article", True),)
        )

    def test_no_answer_on_the_clean_app_stops_every_figure(self) -> None:
        for none in UNANSWERED:
            # Both runs ended the same way, or each its own.
            for repeat in {none, "egress_blocked", "no_sandbox"}:
                with self.subTest(first=none, repeat=repeat):
                    runs = pair(none, repeat, case_id=None)
                    said = self.refusal(partial(self.score, [], runs))
                    self.assertIn("sign-in: no answer on the clean app", said)
                    self.assertIn(f"{none}, then {repeat}", said)

    def test_a_bug_needs_the_category_its_record_has(self) -> None:
        case = replace(bug(VIOLATES), category=None)
        said = self.refusal(partial(self.score, [case], pair("passed")))
        self.assertIn("shop-bug-001: a bug with no category", said)

    def test_a_scored_row_with_no_answer_is_a_miss_and_stays(self) -> None:
        for none in UNANSWERED:
            with self.subTest(outcome=none):
                on_bug = pair(none, none)
                on_benign = pair(none, none, case_id=BENIGN)
                scores = self.score([bug(VIOLATES), benign(DRIFTS)], on_bug, on_benign)
                self.assertEqual(scores.bugs[0].pairs, (BugPair("sign-in", *MISS),))
                self.assertEqual(
                    scores.benign[0].pairs, (BenignPair("sign-in", False),)
                )
                self.assertEqual(scores.unscored, ())
                self.assertEqual(scores.unanswered, ())
                self.assertEqual(scores.repeated, (on_bug, on_benign))

    def test_a_pair_with_no_row_and_no_answer_is_listed_apart(self) -> None:
        for none in UNANSWERED:
            with self.subTest(outcome=none):
                lost = pair(none, none, spec_id="read-article")
                regained = pair(none, "expectation_violated", spec_id="publish-article")
                scores = self.score(
                    [bug(VIOLATES)],
                    pair("expectation_violated"),
                    lost,
                    regained,
                    pair("passed", spec_id="post-comment"),
                )
                self.assertEqual(scores.unanswered, (("shop-bug-001", "read-article"),))
                self.assertEqual(scores.repeated, (lost, regained))
                self.assertEqual(
                    [each.spec_id for each in scores.unscored],
                    ["publish-article", "post-comment"],
                )
                # One finding on the two pairs that gave an answer: the third is in
                # neither the count nor the total.
                self.assertEqual(off_target(scores.unscored), Count(1, 2))

    def test_a_model_checked_row_is_listed_and_neither_scored_nor_unscored(
        self,
    ) -> None:
        scores = self.score(
            [
                bug(on("sign-in-model", VIOLATES), VIOLATES),
                benign(DRIFTS, on("sign-in-model", DRIFTS)),
            ],
            pair("expectation_violated"),
            pair("drift_consistent", case_id=BENIGN),
            model_checked={"sign-in-model", "read-article-model"},
        )
        self.assertEqual(scores.bugs[0].pairs, (BugPair("sign-in", *EXACT),))
        self.assertEqual(scores.benign[0].pairs, (BenignPair("sign-in", True),))
        self.assertEqual(scores.unscored, ())
        self.assertEqual(scores.unanswered, ())
        self.assertEqual(
            scores.model_checked,
            (
                ("shop-bug-001", "sign-in-model"),
                ("shop-benign-001", "sign-in-model"),
            ),
        )

    def test_a_model_checked_spec_is_matched_by_its_whole_id(self) -> None:
        # "sign" starts the model-checked spec's ID, and "sign-in-again" extends it.
        scores = self.score(
            [bug(on("sign", VIOLATES), VIOLATES, on("sign-in-again", VIOLATES))],
            pair("expectation_violated", spec_id="sign"),
            pair("expectation_violated", spec_id="sign-in-again"),
            model_checked={"sign-in"},
        )
        self.assertEqual(
            scores.bugs[0].pairs,
            (BugPair("sign", *EXACT), BugPair("sign-in-again", *EXACT)),
        )
        self.assertEqual(scores.model_checked, (("shop-bug-001", "sign-in"),))


class ScoreRefusalsTest(RefusalsCase):
    def refused(
        self,
        cases: Sequence[Case],
        *pairs: PairRuns,
        model_checked: Collection[str] = (),
    ) -> str:
        return self.refusal(
            partial(score, "shop", cases, pairs, model_checked=model_checked)
        )

    def test_a_case_of_another_app_or_given_twice_is_refused(self) -> None:
        foreign = replace(bug(VIOLATES), app=PAGE_TEXT)
        said = self.refused([foreign], pair("passed"))
        self.assertIn("shop-bug-001: a case of another app", said)
        said = self.refused([bug(VIOLATES), bug(VIOLATES)], pair("passed"))
        self.assertIn("shop-bug-001: a case given twice", said)

    def test_the_runs_of_a_case_that_was_not_given_are_refused(self) -> None:
        stray = pair("passed", case_id="shop-bug-002")
        said = self.refused([bug(VIOLATES)], pair("passed"), stray)
        self.assertIn("shop-bug-002: runs of sign-in, but no such case", said)

    def test_two_pairs_of_one_case_and_spec_are_refused(self) -> None:
        for other in (pair("expectation_violated"), pair("no_response", "passed")):
            with self.subTest(other=other):
                said = self.refused([bug(VIOLATES)], pair("passed"), other)
                self.assertIn("shop-bug-001: sign-in has two pairs", said)
        # With no row, a second pair would count twice in the off-target total.
        stray = pair("passed", spec_id="read-article")
        said = self.refused([bug(VIOLATES)], pair("passed"), stray, stray)
        self.assertIn("shop-bug-001: read-article has two pairs", said)
        clean = pair("passed", case_id=None)
        said = self.refused([], clean, clean)
        self.assertIn("the clean app: sign-in has two pairs", said)

    def test_a_run_of_a_model_checked_spec_is_refused(self) -> None:
        for case_id, row, named in (
            (CASE, "sign-in-model", CASE),
            (CASE, "read-article", CASE),
            (None, "read-article", "the clean app"),
        ):
            with self.subTest(case_id=case_id, row=row):
                said = self.refused(
                    [bug(VIOLATES, on(row, VIOLATES))],
                    pair("expectation_violated"),
                    pair("passed", spec_id="read-article"),
                    pair("passed", case_id=case_id, spec_id="sign-in-model"),
                    model_checked=("sign-in-model",),
                )
                self.assertIn(f"{named}: runs of sign-in-model, which a model", said)

    def test_a_scored_row_with_no_runs_is_refused(self) -> None:
        for case in (
            bug(VIOLATES, on("read-article", VIOLATES)),
            benign(DRIFTS, on("read-article", DRIFTS)),
        ):
            with self.subTest(case=case.id):
                said = self.refused([case], pair("passed", case_id=case.id))
                self.assertIn(f"{case.id}: no runs of read-article", said)

    def test_a_case_left_with_no_scored_row_is_refused(self) -> None:
        said = self.refused([benign(DRIFTS)], model_checked=("sign-in",))
        self.assertIn("shop-benign-001: no scored pair", said)

    def test_a_bug_that_no_scored_row_could_detect_is_refused(self) -> None:
        drifts = on("read-article", DRIFTS)
        healed = pair("drift_consistent", spec_id="read-article")
        missed = pair("passed", spec_id="read-article")
        for rows, runs in (
            ((VIOLATES, drifts), (healed,)),
            ((VIOLATES, drifts), (missed,)),
            # Before any run is looked at: no pair, or one refused by itself.
            ((VIOLATES, drifts), ()),
            ((VIOLATES, drifts), (missed, missed)),
            ((VIOLATES,), ()),
        ):
            with self.subTest(rows=rows, runs=runs):
                said = self.refused([bug(*rows)], *runs, model_checked=("sign-in",))
                self.assertIn(
                    "shop-bug-001: a bug whose expectation_violated rows are all "
                    "model-checked",
                    said,
                )


def twin(*models: str) -> CompiledScript:
    """`script()` as a twin's, with the same IDs: a model makes each of the checks
    `models`, and `a1` reads the contrast. So `a1` stands beside `a2`, on expectation
    1, whose `model_verify` check comes after it."""
    data = script().model_dump(mode="json")
    for place, check in enumerate(data["assertions"]):
        made: dict[str, object] = {}
        if check["id"] in models:
            made = {"check": "model_verify", "target": "pay_button"}
        elif check["id"] == "a1":
            made = {"check": "contrast_min", "target": "pay_button", "min_ratio": 3}
        if made:
            on = {name: check[name] for name in ("id", "expect_index")}
            data["assertions"][place] = on | made
    return parse_compiled(json.dumps(data), ProjectConfig(), source=Path("made.json"))


type Came = Literal["pass", "expectation_violated", "inconclusive"]


def came(verdict: Came, reported: Came | None = None) -> Verified:
    """A model's check that came to `verdict`, whose model itself reported that, or
    `reported`."""
    page_text = NO_SECRETS.redact(PAGE_TEXT)
    said = VerifierSaid(reported or verdict, (page_text,), 0.9, page_text)
    return Verified(verdict, said=said)


def judged(
    came_to: Mapping[str, Came | None],
    checks: Mapping[str, AssertionOutcome] | None = None,
    violated: tuple[InvariantName, ...] = (),
) -> FinishedRun:
    """A verified replay of the twin that a model makes the checks `came_to` of. Each
    came to its verdict there, and one with None has no entry in the document."""
    given = {check: came(verdict or "pass") for check, verdict in came_to.items()}
    went = Went(checks=checks or {}, violated=violated, came_to=given)
    made = document(went, mode="verified")
    lost = {check for check, verdict in came_to.items() if verdict is None}
    made["verdicts"] = [
        each for each in entries(made) if each.get("assertion") not in lost
    ]
    return finished_run(made, twin(*came_to), journal(went), mode="verified")


VISUAL = replace(VIOLATES, invariants=())
DECIDED: tuple[Came, ...] = ("pass", "expectation_violated")
# The contrast check, the model's check beside it, and then what the run is: detected
# and matched exactly under a bug whose row names their expectation alone, and a finding
# on the clean app (#546).
BESIDE: tuple[tuple[AssertionOutcome, Came | None, bool, bool, bool], ...] = (
    ("failed", "pass", False, False, False),
    ("failed", "expectation_violated", True, True, True),
    ("pass", "expectation_violated", True, True, True),
    ("failed", "inconclusive", False, False, False),
    ("failed", None, False, False, False),
    ("check_timed_out", "expectation_violated", True, False, True),
)


class ModelCheckedRunTest(unittest.TestCase):
    """A run of a script that a model makes a check of counts by what that check itself
    ended as (ADR-0015's #546 amendment)."""

    def under(self, run: FinishedRun, row: Expected = VISUAL) -> tuple[bool, ...]:
        """`run` under a bug: detected, invariants_only, exact_match."""
        scored = score_pair(bug(row), PairRuns(CASE, (run,)))
        if not isinstance(scored, BugPair):
            raise TypeError("a bug's row scores a bug's pair")
        return scored.detected, scored.invariants_only, scored.exact_match

    def finding(self, run: FinishedRun) -> bool:
        """Whether `run` is a false alarm on the clean app."""
        clean = PairRuns(None, (run,))
        (found,) = score("shop", [], [clean], model_checked=()).clean
        return found.finding

    def test_a_bug_that_only_the_contrast_check_caught_is_a_miss(self) -> None:
        run = judged({"a2": "pass"}, {"a1": "failed"})
        self.assertEqual(run.outcome, "expectation_violated")
        self.assertEqual(run.failed_expectations, {1})
        self.assertEqual(self.under(run), MISS)

    def test_a_bug_that_the_model_caught_beside_it_matches_exactly(self) -> None:
        run = judged({"a2": "expectation_violated"}, {"a1": "failed"})
        self.assertEqual(run.outcome, "expectation_violated")
        self.assertEqual(self.under(run), EXACT)

    def test_each_pair_of_verdicts_under_a_bug(self) -> None:
        for contrast, model, detected, exact, _ in BESIDE:
            with self.subTest(contrast=contrast, model=model):
                run = judged({"a2": model}, {"a1": contrast})
                self.assertEqual(run.outcome, "expectation_violated")
                self.assertEqual(self.under(run), (detected, False, exact))

    def test_each_pair_of_verdicts_on_the_clean_app(self) -> None:
        for contrast, model, _, _, finding in BESIDE:
            with self.subTest(contrast=contrast, model=model):
                run = judged({"a2": model}, {"a1": contrast})
                self.assertEqual(run.outcome, "expectation_violated")
                self.assertIs(self.finding(run), finding)

    def test_a_failed_check_of_another_expectation_counts_for_nothing(self) -> None:
        for model, scored, finding in (
            ("pass", MISS, False),
            # The row doesn't name it, so it denies the exact match.
            ("expectation_violated", CAUGHT, True),
        ):
            with self.subTest(model=model):
                run = judged({"a2": cast(Came, model)}, {"a0": "failed"})
                self.assertEqual(run.outcome, "expectation_violated")
                self.assertEqual(self.under(run), scored)
                self.assertIs(self.finding(run), finding)

    def test_a_violated_invariant_counts_for_nothing(self) -> None:
        for model, scored, finding in (
            ("pass", MISS, False),
            ("expectation_violated", CAUGHT, True),
        ):
            with self.subTest(model=model):
                run = judged({"a2": cast(Came, model)}, violated=("http_5xx",))
                self.assertEqual(run.outcome, "expectation_violated")
                self.assertEqual(self.under(run), scored)
                self.assertIs(self.finding(run), finding)
        # Not even one that the row names.
        run = judged({"a2": "pass"}, violated=("http_5xx",))
        self.assertEqual(self.under(run, VIOLATES), MISS)

    def test_two_model_checks_each_count_for_their_own_expectation(self) -> None:
        run = judged({"a2": "expectation_violated", "http_5xx": "pass"})
        both = judged(
            {"a2": "expectation_violated", "http_5xx": "expectation_violated"}
        )
        for ended, expect, scored in (
            (run, (1,), EXACT),
            (run, (2,), MISS),
            (run, (1, 2), CAUGHT),
            (both, (1,), CAUGHT),
            (both, (2,), CAUGHT),
            (both, (1, 2), EXACT),
        ):
            with self.subTest(ended=ended, expect=expect):
                self.assertEqual(
                    self.under(ended, replace(VISUAL, expect=expect)), scored
                )
        self.assertTrue(self.finding(run))
        # A contrast check that failed beside the first is no failure of either.
        passed = judged({"a2": "pass", "http_5xx": "pass"}, {"a1": "failed"})
        self.assertEqual(self.under(passed, replace(VISUAL, expect=(1, 2))), MISS)
        self.assertFalse(self.finding(passed))

    def test_the_checks_own_verdict_counts_and_not_what_the_model_reported(
        self,
    ) -> None:
        """A reply that cites the wrong references decides nothing, and its report is
        still in the document."""
        given = came("inconclusive", reported="expectation_violated")
        went = Went(checks={"a1": "failed"}, came_to={"a2": given})
        made = document(went, mode="verified")
        (entry,) = (each for each in entries(made) if each.get("assertion") == "a2")
        self.assertEqual(
            (entry["verdict"], entry["verifier"]["verdict"]),
            ("inconclusive", "expectation_violated"),
        )
        run = finished_run(made, twin("a2"), journal(went), mode="verified")
        self.assertEqual(run.outcome, "expectation_violated")
        self.assertEqual(self.under(run), MISS)
        self.assertFalse(self.finding(run))
        self.assertEqual(run.model_checks[0].verdict, "inconclusive")

    def test_the_outcome_still_decides_first(self) -> None:
        run = judged({"a2": "expectation_violated"})
        self.assertEqual(self.under(run), EXACT)
        stuck = replace(run, outcome="non_resumable")
        self.assertEqual(self.under(stuck), MISS)
        self.assertFalse(self.finding(stuck))

    def test_an_exact_match_still_needs_a_settled_page(self) -> None:
        run = judged({"a2": "expectation_violated"}, {"a1": "failed"})
        self.assertEqual(self.under(replace(run, settled=False)), CAUGHT)

    def test_a_run_has_an_entry_for_each_model_check_in_the_scripts_order(
        self,
    ) -> None:
        check = scoring.ModelCheck
        for came_to, checks, entered in (
            ({"a2": "pass"}, {}, (check(1, "pass", False),)),
            ({"a2": "pass"}, {"a1": "failed"}, (check(1, "pass", True),)),
            # Only a failure counts, and only one of the same expectation.
            ({"a2": "pass"}, {"a1": "check_timed_out"}, (check(1, "pass", False),)),
            ({"a2": "pass"}, {"a0": "failed"}, (check(1, "pass", False),)),
            # Its own failure is none beside it.
            (
                {"a2": "expectation_violated"},
                {},
                (check(1, "expectation_violated", False),),
            ),
            ({"a2": "inconclusive"}, {}, (check(1, "inconclusive", False),)),
            ({"a2": None}, {"a1": "failed"}, (check(1, None, True),)),
            (
                {"http_5xx": "inconclusive", "a2": "pass"},
                {"a1": "failed"},
                (check(1, "pass", True), check(2, "inconclusive", False)),
            ),
        ):
            with self.subTest(came_to=came_to, checks=checks):
                run = judged(
                    cast(Mapping[str, Came | None], came_to),
                    cast(Mapping[str, AssertionOutcome], checks),
                )
                self.assertEqual(run.model_checks, entered)
                self.assertNotIn(PAGE_TEXT, repr(run))

    def test_two_model_checks_of_one_expectation_are_none_beside_each_other(
        self,
    ) -> None:
        run = judged({"a1": "expectation_violated", "a2": "pass"})
        check = scoring.ModelCheck
        entered = check(1, "expectation_violated", False), check(1, "pass", False)
        self.assertEqual(run.model_checks, entered)
        self.assertEqual(self.under(run), EXACT)

    def test_a_run_that_reached_no_check_has_an_entry_without_a_verdict(self) -> None:
        for went in (Went(click="drifted"), Went(blocked=True)):
            with self.subTest(went=went):
                made = document(went, mode="verified")
                run = finished_run(made, twin("a2"), journal(went), mode="verified")
                entered = (scoring.ModelCheck(1, None, False),)
                self.assertEqual(run.model_checks, entered)

    def test_a_script_without_one_and_a_run_that_was_stopped_have_no_entry(
        self,
    ) -> None:
        for run in (
            ended(Went(checks={"a1": "failed"})),
            judged({}, {"a1": "failed"}),
            scoring.stopped_run(SPEC),
        ):
            with self.subTest(run=run):
                self.assertEqual(run.model_checks, ())

    def test_another_check_or_an_invariant_that_failed_is_told_apart(self) -> None:
        for came_to, checks, violated, others in (
            ("pass", {}, (), False),
            ("expectation_violated", {}, (), False),
            ("pass", {"a1": "check_timed_out"}, (), False),
            # Beside the model's check, whatever that said.
            ("pass", {"a1": "failed"}, (), True),
            ("expectation_violated", {"a1": "failed"}, (), True),
            (None, {"a1": "failed"}, (), True),
            # Of another expectation, and of none.
            ("expectation_violated", {"a0": "failed"}, (), True),
            ("pass", {}, ("js_exceptions",), True),
        ):
            with self.subTest(came_to=came_to, checks=checks, violated=violated):
                run = judged(
                    {"a2": cast(Came | None, came_to)},
                    cast(Mapping[str, AssertionOutcome], checks),
                    cast(tuple[InvariantName, ...], violated),
                )
                self.assertIs(run.others_failed, others)


class NoVerdictTest(unittest.TestCase):
    """The runs that the verified table counts as ones where the model gave no
    verdict."""

    def silent(
        self, *runs: FinishedRun, expect: tuple[int, ...] = (1,)
    ) -> tuple[bool, bool]:
        """Whether the last of `runs` is one under a bug whose row names `expect`, and
        on the clean app."""
        case = bug(replace(VISUAL, expect=expect))
        return (
            scoring.no_verdict(case, PairRuns(CASE, runs)),
            scoring.no_verdict(None, PairRuns(None, runs)),
        )

    def test_a_check_that_is_undecided_or_has_no_verdict_gave_none(self) -> None:
        undecided: tuple[Came | None, ...] = ("inconclusive", None)
        contrasts: tuple[AssertionOutcome, ...] = ("pass", "failed", "check_timed_out")
        for contrast in contrasts:
            checks = {"a1": contrast}
            for model in undecided:
                with self.subTest(contrast=contrast, model=model):
                    run = judged({"a2": model}, checks)
                    self.assertEqual(self.silent(run), (True, True))
            for model in DECIDED:
                with self.subTest(contrast=contrast, model=model):
                    run = judged({"a2": model}, checks)
                    self.assertEqual(self.silent(run), (False, False))

    def test_under_a_bug_only_a_check_that_the_row_names_is_asked(self) -> None:
        run = judged({"a2": "pass", "http_5xx": "inconclusive"})
        self.assertEqual(self.silent(run, expect=(1,)), (False, True))
        self.assertEqual(self.silent(run, expect=(2,)), (True, True))
        self.assertEqual(self.silent(run, expect=(1, 2)), (True, True))

    def test_a_run_that_was_caught_is_none_of_them(self) -> None:
        """One check found it, and the other one came to nothing."""
        run = judged({"a2": "expectation_violated", "http_5xx": "inconclusive"})
        self.assertEqual(self.silent(run, expect=(1, 2)), (False, False))
        # Without its outcome it is a miss, and no finding.
        stuck = replace(run, outcome="non_resumable")
        self.assertEqual(self.silent(stuck, expect=(1, 2)), (True, True))

    def test_only_the_scored_run_counts(self) -> None:
        lost = replace(judged({"a2": None}), outcome="unreachable")
        self.assertEqual(self.silent(lost, lost), (True, True))
        passed = judged({"a2": "pass"})
        self.assertEqual(self.silent(lost, passed), (False, False))
        # No answer is no verdict, whatever its check came to.
        for model in DECIDED:
            with self.subTest(model=model):
                run = judged({"a2": model})
                none = replace(run, outcome="egress_blocked")
                self.assertEqual(self.silent(lost, none), (True, True))


if __name__ == "__main__":
    unittest.main()
