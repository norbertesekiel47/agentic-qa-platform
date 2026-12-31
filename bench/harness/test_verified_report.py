"""Tests for verified_report.py: a verified run's money, the stops that its spending
causes, its table and its report (#485).

Run: uv run pytest bench/harness/test_verified_report.py
"""

import json
import unittest
from collections.abc import Sequence
from dataclasses import asdict, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import metrics
import results
import run_report
import verified_report
from aqa_core.config import ModelRole, ProjectConfig
from aqa_core.model_costs import CostRecord, Usage, cost_record
from aqa_core.model_roles import resolve_roles
from aqa_core.price_map import vendored
from aqa_core.project import Project
from aqa_runner.redaction import NO_SECRETS
from aqa_runner.replay_result import Stop
from manifest import VIOLATED, Case, Expected
from overlays import Overlay
from pydantic import TypeAdapter, ValidationError
from run_inputs import Selection
from run_report import Start
from scoring import FinishedRun, ModelCheck, PairRuns, score
from test_flake_report import MACHINE, PRIVATE, SOURCE
from verified_report import Progress, Why

HAIKU, OPUS, SONNET = "claude-haiku-4-5", "claude-opus-5-5", "claude-sonnet-5-5"
OVERLAY = Overlay("verifier-haiku", {"roles.verifier.model": HAIKU}, "sha256:0")
SILENT = Stop("no_response", NO_SECRETS.redact(PRIVATE))
UNWRITTEN = Stop("record_error", NO_SECRETS.redact(PRIVATE))
# What a report has beside its plan (Requirement 16 of #485).
ADDED = {
    *("runs", "unfinished", "pairs", "table", "spent_usd", "completed", "stops"),
    *("source_unchanged", "switched_back_seconds", "exit", "commands", "ended_at"),
    *("notes", "unpriced"),
}


def bug(number: int, *specs: str) -> Case:
    rows = tuple(Expected(spec, VIOLATED, (1,), ()) for spec in specs)
    return Case(
        id=f"conduit-bug-{number:03}",
        app="conduit",
        kind="bug",
        category="visual",
        split="dev",
        family=f"conduit-{number}",
        flag=f"bug{number}",
        summary="s",
        expected=rows,
    )


# Three twins, and four rows on them: the last case has two.
CASES = (bug(1, "a-model"), bug(2, "b-model"), bug(3, "a-model", "c-model"))
TWINS = ("a-model", "b-model", "c-model")


def selection(overlay: Overlay | None = None, **roles: ModelRole) -> Selection:
    config = ProjectConfig.model_validate(
        {"roles": {name: role.model_dump() for name, role in roles.items()}}
    )
    return Selection(
        app="conduit",
        split="dev",
        project=Project(Path("qa"), config, {}),
        cases=CASES,
        specs=TWINS,
        omitted_cases=(),
        omitted_specs=(),
        model_checked=(),
        partial=False,
        overlay=overlay,
    )


def plan(chosen: Selection | None = None, limit: str = "5") -> Any:
    chosen = chosen or selection()
    money = verified_report.money_for(chosen, Decimal(limit))
    hashes = {"manifest": "sha256:m"}
    return verified_report.plan_document(chosen, SOURCE, money, hashes, MACHINE)


def priced(cost: str = "0.01", **changes: str) -> CostRecord:
    """A response of the committed verifier that cost `cost`, but for `changes`."""
    model = resolve_roles(ProjectConfig(), vendored())["verifier"].model
    usage = Usage(input_tokens=0, cached_input_tokens=0, output_tokens=0)
    record = cost_record(
        role="verifier",
        mode="verified",
        model=model,
        usage=usage,
        latency_ms=1,
        status="ok",
    )
    return record.model_copy(update={"cost_usd": Decimal(cost), **changes})


class MoneyTests(unittest.TestCase):
    def test_the_planned_runs_are_each_twin_once_and_each_row_once(self) -> None:
        money = verified_report.money_for(selection(), Decimal(5))
        self.assertEqual((money.planned_runs, money.worst_case), (7, Decimal("2.1")))

    def test_one_run_may_spend_the_verified_budget_read_as_a_replay_reads_it(
        self,
    ) -> None:
        budgets = {"verified_model_usd": 0.1, "heal_model_usd": 7}
        config = ProjectConfig.model_validate({"budgets": budgets})
        chosen = selection()
        chosen = replace(chosen, project=replace(chosen.project, config=config))
        money = verified_report.money_for(chosen, Decimal("0.2"))
        self.assertEqual(money.each, Decimal("0.1"))
        self.assertTrue(money.fits(Decimal("0.1")))
        # 28 digits, the default context's, would round this sum to the limit.
        self.assertFalse(money.fits(Decimal("0.1000000000000000000000000000001")))


class SpendTests(unittest.TestCase):
    """Why a command can't go on after a run, from what the run's calls show."""

    def fault(
        self,
        calls: Sequence[CostRecord] = (),
        stops: Sequence[Stop] = (),
        stated: object = None,
        planned: Any = None,
    ) -> Why | None:
        total = run_report.total(each.cost_usd for each in calls)
        stated = verified_report.exact(total) if stated is None else stated
        return verified_report.spend_fault(
            planned or plan(), calls, stops, stated, unpriced=0
        )

    def test_calls_of_the_planned_verifier_that_add_up_are_no_fault(self) -> None:
        self.assertIsNone(self.fault())
        self.assertIsNone(self.fault([priced("0.01"), priced("0.02")]))

    def test_a_call_with_no_response_is_a_fault_whatever_else_holds(self) -> None:
        for calls in ((), (priced(),), (priced(role="healer"),)):
            for stops in ((SILENT,), (UNWRITTEN, SILENT)):
                with self.subTest(calls=len(calls), stops=len(stops)):
                    self.assertEqual(self.fault(calls, stops), "no_response")
        self.assertEqual(self.fault((), (SILENT,), "fake-cost"), "no_response")

    def test_a_call_with_no_priced_response_comes_before_every_other_fault(
        self,
    ) -> None:
        """The verifier's own stops say nothing of it (#486)."""
        unplanned, planned = priced(role="healer"), priced()
        for calls, stated in (
            ((), "0"),
            ((planned,), "0.01"),
            ((unplanned,), "0.01"),
            ((planned,), "fake-cost"),
        ):
            for stops in ((), (UNWRITTEN,)):
                for unpriced, wanted in ((1, "no_response"), (3, "no_response")):
                    with self.subTest(calls=calls, stops=len(stops), n=unpriced):
                        found = verified_report.spend_fault(
                            plan(), calls, stops, stated, unpriced
                        )
                        self.assertEqual(found, wanted)
        self.assertIsNone(
            verified_report.spend_fault(plan(), [planned], (), "0.01", unpriced=0)
        )

    def test_a_cost_line_that_is_not_on_disk_is_no_fault(self) -> None:
        self.assertIsNone(self.fault([priced()], [UNWRITTEN]))

    def test_a_response_of_another_role_mode_provider_or_model_is_unplanned(
        self,
    ) -> None:
        for name, value in {
            "role": "healer",
            "mode": "heal",
            "provider": "fake-provider",
            "model": OPUS,
        }.items():
            with self.subTest(name):
                calls = [priced(), priced(**{name: value})]
                self.assertEqual(self.fault(calls), "unplanned_call")
                self.assertEqual(self.fault(calls, stated="9"), "unplanned_call")

    def test_the_plans_fallback_is_planned_too(self) -> None:
        planned = plan(selection(verifier=ModelRole(fallback=OPUS)))
        self.assertIsNone(self.fault([priced(), priced(model=OPUS)], planned=planned))
        haiku = priced(model=HAIKU)
        self.assertEqual(self.fault([haiku], planned=planned), "unplanned_call")
        haiku_plan = plan(selection(verifier=ModelRole(model=HAIKU)))
        self.assertIsNone(self.fault([haiku], planned=haiku_plan))
        self.assertEqual(self.fault([priced()], planned=haiku_plan), "unplanned_call")

    def test_a_stated_cost_that_is_not_the_exact_sum_is_unexpected(self) -> None:
        tiny = "0.0000000000000000000000000000001"
        calls = [priced("1000"), priced(tiny)]
        self.assertIsNone(self.fault(calls, stated=f"1000{tiny[1:]}"))
        for stated in ("1000", "0", "", 1000.0, None):
            with self.subTest(stated):
                found = verified_report.spend_fault(plan(), calls, (), stated, 0)
                self.assertEqual(found, "unexpected")
        self.assertEqual(self.fault((), stated="0.01"), "unexpected")


class EndingTests(unittest.TestCase):
    def ended(self, **changes: object) -> Progress:
        """A command that completed, but for `changes`."""
        progress = Progress(
            table={"cost_usd": "0.01"},
            completed=True,
            source_unchanged=True,
            switched_back=1.5,
        )
        for name, value in changes.items():
            setattr(progress, name, value)
        return progress

    def test_only_a_full_run_that_exits_0_has_a_table(self) -> None:
        for changes, code in (
            ({}, 0),
            ({"completed": False}, 3),
            ({"source_unchanged": False}, 3),
            ({"switched_back": None}, 3),
            ({"interrupted": True}, 130),
            ({"interrupted": True, "completed": False}, 130),
        ):
            with self.subTest(changes):
                progress = self.ended(**changes)
                report = verified_report.report_document(plan(), progress)
                self.assertEqual(report["exit"], code)
                self.assertEqual(run_report.exit_code(progress), code)
                table = {"cost_usd": "0.01"} if code == 0 else None
                self.assertEqual(report["table"], table)

    def test_the_first_reason_to_stop_is_kept_and_none_once_completed(self) -> None:
        for why in ("no_response", "unplanned_call", "spend_limit"):
            with self.subTest(why):
                progress = Progress(receipts=[{}, {}])
                progress.stop(why)
                progress.stop("interrupted")
                self.assertEqual(progress.stops, [{"after_run": 2, "why": why}])
                self.assertTrue(progress.interrupted)
        progress = Progress(completed=True)
        progress.stop("interrupted")
        self.assertEqual((progress.stops, progress.interrupted), ([], True))

    def test_the_new_reasons_are_not_the_ones_a_results_file_reads(self) -> None:
        shared = TypeAdapter[run_report.Why](run_report.Why)
        for why in ("no_response", "unplanned_call"):
            self.assertEqual(TypeAdapter[Why](Why).validate_python(why), why)
            with self.assertRaises(ValidationError):
                shared.validate_python(why)


def run(
    spec: str,
    outcome: Any = "passed",
    failed: frozenset[int] = frozenset(),
    *,
    complete: bool = True,
    model: Any = "as it ended",
    beside: bool = False,
) -> FinishedRun:
    """A twin's run. Its model's check is on expectation 1 and has the verdict `model`,
    None for no verdict, or else the one that `outcome` and `failed` say. `beside` is
    whether a check beside it failed."""
    if model == "as it ended":
        model = "expectation_violated" if 1 in failed else "pass"
        model = "inconclusive" if outcome == "inconclusive" else model
    return FinishedRun(
        spec_id=spec,
        outcome=outcome,
        failed_expectations=failed,
        violated_invariants=frozenset(),
        complete=complete,
        settled=True,
        proposed=False,
        model_checks=(ModelCheck(1, model, beside),),
    )


def tabled(
    *rows: tuple[int, str, FinishedRun | tuple[FinishedRun, ...]],
    clean: FinishedRun,
    receipts: Sequence[Any] = (),
) -> Any:
    """The table of the CASES' runs in `rows`, one each or a run and its repeat, with
    `clean` as `a-model`'s run on the clean app."""
    pairs = [PairRuns(None, (clean,))]
    pairs += [PairRuns(None, (run(spec),)) for spec in TWINS[1:]]
    for n, _, ended in rows:
        runs = ended if isinstance(ended, tuple) else (ended,)
        pairs.append(PairRuns(f"conduit-bug-{n:03}", runs))
    scores = score("conduit", CASES, pairs, model_checked=())
    return verified_report.table(scores, CASES, pairs, receipts)


ONE = frozenset({1})
FOUND, MISSED = ("expectation_violated", ONE), ("inconclusive", frozenset[int]())


def receipt(number: int, *costs: str) -> Any:
    marked = run_report.mark(Start(number, None, "a-model", 1), f"r{number}")
    calls = [priced(cost) for cost in costs]
    return run_report.receipt(marked, run("a-model"), calls, seconds=1.0)


class TableTests(unittest.TestCase):
    def test_the_figures_are_metrics_own_over_the_cases_and_the_clean_runs(
        self,
    ) -> None:
        both = frozenset({0, 1})
        table = tabled(
            (1, "a-model", run("a-model", *FOUND)),
            (2, "b-model", run("b-model", *MISSED, complete=False)),
            # Detected in one of its pairs, and matched exactly in neither.
            (3, "a-model", run("a-model", "expectation_violated", both)),
            (3, "c-model", run("c-model", *MISSED, complete=False)),
            clean=run("a-model", "expectation_violated", both),
            receipts=[receipt(1), receipt(2, "0.01")],
        )
        self.assertEqual(table["detected"], asdict(metrics.wilson(2, 3)))
        self.assertEqual(table["exact_match"], asdict(metrics.wilson(1, 3)))
        self.assertEqual(table["false_positives"], asdict(metrics.wilson(1, 3)))
        self.assertEqual(
            set(table),
            {
                *("detected", "exact_match", "false_positives"),
                *("no_verdict", "no_verdict_clean", "cost_usd", "cost_by_run"),
            },
        )

    def test_a_bug_or_an_alarm_of_the_check_beside_the_models_is_in_no_figure(
        self,
    ) -> None:
        """The contrast check failed in each of these, and the model said `pass`."""
        ended = {spec: run(spec, *FOUND, model="pass", beside=True) for spec in TWINS}
        rows = [(n, spec, ended[spec]) for n, spec in ROWS]
        table = tabled(*rows, clean=ended["a-model"])
        for name in ("detected", "exact_match", "false_positives"):
            self.assertEqual((table[name]["count"], table[name]["total"]), (0, 3), name)
        # It did give a verdict.
        self.assertEqual(table["no_verdict"], {"count": 0, "total": 4})
        self.assertEqual(table["no_verdict_clean"], {"count": 0, "total": 3})

    def test_the_runs_where_the_model_gave_no_verdict_are_counted_of_all_of_them(
        self,
    ) -> None:
        lost = run("c-model", "unreachable", model=None)
        table = tabled(
            (1, "a-model", run("a-model", *MISSED, complete=False)),
            # The contrast check beside each failed, so the run is a violation.
            (2, "b-model", run("b-model", *FOUND, model=None, beside=True)),
            (3, "a-model", run("a-model", *FOUND)),
            (3, "c-model", (lost, lost)),
            clean=run("a-model", *FOUND, model="inconclusive", beside=True),
        )
        # Four runs of three cases: a count of cases would hide one of the last two.
        self.assertEqual(table["no_verdict"], {"count": 3, "total": 4})
        self.assertEqual(table["no_verdict_clean"], {"count": 1, "total": 3})
        self.assertEqual(table["detected"], asdict(metrics.wilson(1, 3)))
        self.assertEqual(table["false_positives"], asdict(metrics.wilson(0, 3)))

    def test_only_the_repeat_of_a_run_that_gave_no_answer_is_counted(self) -> None:
        lost = run("a-model", "unreachable", model=None)
        rows = [(n, spec, run(spec)) for n, spec in ROWS[1:]]
        for repeat, count in ((run("a-model"), 0), (run("a-model", *MISSED), 1)):
            with self.subTest(count):
                pair = (1, "a-model", (lost, repeat))
                table = tabled(pair, *rows, clean=run("a-model"))
                self.assertEqual(table["no_verdict"], {"count": count, "total": 4})

    def test_the_cost_is_the_exact_sum_of_every_call_with_each_runs_beside_it(
        self,
    ) -> None:
        tiny = "0.0000000000000000000000000000001"
        rows = [(n, spec, run(spec, *FOUND)) for n, spec in ROWS]
        receipts = [receipt(1, "1000", tiny), receipt(2), receipt(3, "0.01", "0.02")]
        table = tabled(*rows, clean=run("a-model"), receipts=receipts)
        self.assertEqual(
            table["cost_by_run"],
            [
                {"number": 1, "cost_usd": f"1000{tiny[1:]}"},
                {"number": 2, "cost_usd": "0"},
                {"number": 3, "cost_usd": "0.03"},
            ],
        )
        self.assertEqual(table["cost_usd"], "1000.0300000000000000000000000000001")


ROWS = ((1, "a-model"), (2, "b-model"), (3, "a-model"), (3, "c-model"))


class DocumentTests(unittest.TestCase):
    def test_the_plan_names_the_verifier_the_money_and_no_heal(self) -> None:
        role = {"provider": "anthropic", "effort": None, "fallback": None}
        self.assertEqual(
            plan(limit="5.00"),
            {
                "schema_version": 1,
                "kind": "verified",
                "app": "conduit",
                "split": "dev",
                "commit": SOURCE.commit,
                "tree": SOURCE.tree,
                "cases": {"selected": [case.id for case in CASES]},
                "specs": {"selected": [*TWINS]},
                "hashes": {"manifest": "sha256:m"},
                "models": {"verifier": role | {"model": SONNET}},
                "overlay": None,
                "price_map": vendored().version,
                "money": {
                    "verified_model_usd": "0.3",
                    "planned_runs": 7,
                    "worst_case_usd": "2.1",
                    "max_usd": "5",
                },
                "machine": MACHINE._asdict(),
            },
        )

    def test_the_plan_names_the_overlay_and_the_model_it_gives(self) -> None:
        laid = selection(OVERLAY, verifier=ModelRole(model=HAIKU, effort="low"))
        found = plan(laid)
        self.assertEqual(found["overlay"], OVERLAY._asdict())
        verifier = found["models"]["verifier"]
        self.assertEqual((verifier["model"], verifier["effort"]), (HAIKU, "low"))

    def test_the_report_is_the_plan_and_what_happened(self) -> None:
        planned = plan()
        spent = Decimal("1000.0000000000000000000000000000001")
        progress = Progress(receipts=[receipt(1)], commands=["fake"], spent=spent)
        report = verified_report.report_document(planned, progress)
        self.assertEqual(report.keys() - planned.keys(), ADDED)
        self.assertEqual({name: report[name] for name in planned}, planned)
        self.assertEqual(report["runs"], progress.receipts)
        self.assertEqual(report["spent_usd"], str(spent))
        self.assertEqual(json.loads(json.dumps(report)), report)

    def test_every_report_says_what_it_does_not_show(self) -> None:
        full = Progress(completed=True, source_unchanged=True, switched_back=1.0)
        for progress in (Progress(), full):
            report = verified_report.report_document(plan(), progress)
            self.assertEqual(report["notes"], list(verified_report.NOTES))
        again, few, target, cost = verified_report.NOTES
        self.assertIn("Nothing counts verified runs", again)
        self.assertIn("wide intervals", few)
        self.assertIn("no off-target figure", target)
        self.assertIn("priced responses alone", cost)
        self.assertIn("retried by itself", cost)

    def test_every_report_says_how_many_calls_nobody_priced_and_of_which_run(
        self,
    ) -> None:
        note = verified_report.UNPRICED
        lost = Progress(unpriced=verified_report.Unpriced(2, 5), interrupted=True)
        for progress, calls, number in ((Progress(), 0, None), (lost, 2, 5)):
            report = verified_report.report_document(plan(), progress)
            wanted = {"calls": calls, "run": number, "note": note}
            self.assertEqual(report["unpriced"], wanted)
        self.assertIn("has no priced response", note)
        self.assertIn("The provider may have billed it", note)
        self.assertIn("in no amount here", note)

    def test_a_results_file_takes_it_for_neither_kind_of_report(self) -> None:
        full = Progress(completed=True, source_unchanged=True, switched_back=1.0)
        report = verified_report.report_document(plan(), full)
        shapes: tuple[Any, ...] = (results.Report, results.FlakeReport)
        for shape in shapes:
            with self.subTest(shape.__name__), self.assertRaises(ValidationError):
                shape.model_validate(report)


if __name__ == "__main__":
    unittest.main()
