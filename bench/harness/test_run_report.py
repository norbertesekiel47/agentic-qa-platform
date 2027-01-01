"""Tests for run_report.py: a benchmark run's money figures and documents (#428).

Run: uv run pytest bench/harness/test_run_report.py
"""

import json
import unittest
from collections.abc import Sequence
from dataclasses import fields, replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, NoReturn, get_args

import langsmith
import run_inputs
import run_report
from aqa_core.config import Effort, Perception, ProjectConfig
from aqa_core.model_costs import CostRecord, Usage, cost_record
from aqa_core.model_roles import RoutedModel, resolve_roles
from aqa_core.price_map import vendored
from aqa_core.spec import canonical_hash
from aqa_runner.heal import Healing
from aqa_runner.model_router import ModelRouter
from aqa_runner.model_turns import Spending
from aqa_runner.run_record import RunRecord
from machine import Machine
from metrics import BenignPair, BugPair, CleanRun, UnscoredPair
from pilot import Source
from run_report import Money, Progress, Setting, Start
from scoring import (
    FinishedRun,
    ModelCheck,
    PairRuns,
    finished_run,
    score,
    stopped_run,
)
from test_run_inputs import Bench
from test_scoring import DROPPED, REFUSED, Went, document, entries, journal, script

SOURCE = Source("c" * 40, "t" * 40, False)
PASSED = FinishedRun(
    spec_id="alpha",
    outcome="passed",
    failed_expectations=frozenset(),
    violated_invariants=frozenset(),
    complete=True,
    settled=True,
    proposed=False,
)
SETTING = Setting(
    Machine("Darwin 27.2.0", "arm64", "149.0.1.2"),
    {"split": "a" * 64, "content": None},
    "Power cut",
)
START = Start(number=3, case="conduit-bug-001", spec="alpha", attempt=1)


def call(tokens: int = 1000) -> CostRecord:
    model = resolve_roles(ProjectConfig(), vendored())["healer"].model
    usage = Usage(input_tokens=tokens, cached_input_tokens=0, output_tokens=0)
    return cost_record(
        role="healer", mode="heal", model=model, usage=usage, latency_ms=1, status="ok"
    )


def unbuilt(model: RoutedModel, _effort: Effort | None) -> NoReturn:
    raise AssertionError(f"a client was built for {model.name}")


def receipt(finished: FinishedRun = PASSED, calls: Sequence[CostRecord] = ()) -> Any:
    mark = run_report.mark(START, "r3")
    return run_report.receipt(mark, finished, calls, seconds=1.25)


class MoneyTests(unittest.TestCase):
    def money(self, limit: str = "1") -> Money:
        return Money(
            Decimal("0.3"), planned_runs=6, expected_heals=2, limit=Decimal(limit)
        )

    def test_the_two_figures_are_exact(self) -> None:
        money = self.money()
        self.assertEqual(
            (money.worst_case, money.expected_limit), (Decimal("1.8"), Decimal("0.6"))
        )

    def test_a_run_fits_only_with_its_whole_budget_left(self) -> None:
        money = self.money("1")
        self.assertTrue(money.fits(Decimal("0.7")))
        # 28 digits, the default context's, would round this sum to the limit.
        self.assertFalse(money.fits(Decimal("0.7000000000000000000000000000001")))
        self.assertFalse(money.fits(Decimal("0.71")))

    def test_the_budget_is_read_as_strict_replay_reads_it(self) -> None:
        config = ProjectConfig.model_validate({"budgets": {"heal_model_usd": 0.1}})
        self.assertEqual(run_report.budget_of(config), Decimal("0.1"))

    def test_a_total_keeps_every_digit(self) -> None:
        tiny, large = Decimal("1E-30"), Decimal(1000)
        self.assertEqual(
            str(run_report.total([large, tiny])), "1000.000000000000000000000000000001"
        )


class PlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bench = Bench(self)
        self.bench.save()
        # A router switches LangSmith's tracing off for the whole process.
        self.addCleanup(langsmith.configure, enabled=None, client=None)

    def selection(
        self, cases: tuple[str, ...] = (), specs: tuple[str, ...] = ()
    ) -> run_inputs.Selection:
        return run_inputs.select(self.bench.root, "conduit", "dev", cases, specs)

    def plan(self, selection: run_inputs.Selection, limit: str = "5") -> Any:
        money = run_report.money_for(selection, Decimal(limit))
        return run_report.plan_document(
            selection, SOURCE, money, {"manifest": "sha256:m"}, SETTING
        )

    def test_the_plan_holds_all_that_a_resumed_run_must_match(self) -> None:
        healer = {
            "provider": "anthropic",
            "model": "claude-sonnet-5-5",
            "effort": None,
            "fallback": None,
        }
        self.assertEqual(
            self.plan(self.selection(("conduit-benign-001",), ("alpha",)), "5.00"),
            {
                "schema_version": 1,
                "app": "conduit",
                "split": "dev",
                "commit": SOURCE.commit,
                "tree": SOURCE.tree,
                "partial": True,
                "cases": {
                    "selected": ["conduit-benign-001"],
                    "omitted": ["conduit-bug-001", "conduit-bug-002"],
                },
                "specs": {
                    "selected": ["alpha"],
                    "omitted": ["beta"],
                    "model_checked": ["twin"],
                },
                "hashes": {"manifest": "sha256:m"},
                "models": {"healer": healer, "vision_fallback": healer},
                "overlay": None,
                "perception": "hybrid",
                "price_map": vendored().version,
                "money": {
                    "heal_model_usd": "0.3",
                    "planned_runs": 2,
                    "worst_case_usd": "0.6",
                    "expected_limit_usd": "0.3",
                    "max_usd": "5",
                },
                "machine": {
                    "os": "Darwin 27.2.0",
                    "architecture": "arm64",
                    "chromium": "149.0.1.2",
                },
                "freeze": {"split": "a" * 64, "content": None},
                "rerun_reason": "Power cut",
            },
        )

    def test_a_plans_hash_is_of_all_of_it_but_the_spending_limit(self) -> None:
        plan = self.plan(self.selection())
        want = run_report.plan_hash(plan)
        money = {k: v for k, v in plan["money"].items() if k != "max_usd"}
        self.assertEqual(want, canonical_hash(plan | {"money": money}))
        self.assertEqual(want, run_report.plan_hash(self.plan(self.selection(), "9")))
        for name in plan.keys() - {"money"}:
            changed = plan | {name: "changed"}
            self.assertNotEqual(run_report.plan_hash(changed), want, name)
        for name in money:
            changed = plan | {"money": plan["money"] | {name: "changed"}}
            self.assertNotEqual(run_report.plan_hash(changed), want, name)

    def test_a_full_plan_counts_the_clean_app_and_only_drift_rows(self) -> None:
        money = self.plan(self.selection())["money"]
        self.assertEqual((money["planned_runs"], money["worst_case_usd"]), (8, "2.4"))
        self.assertEqual(money["expected_limit_usd"], "0.3")

    def test_an_expected_heal_needs_its_spec_selected(self) -> None:
        money = self.plan(self.selection(specs=("beta",)))["money"]
        self.assertEqual(money["expected_limit_usd"], "0")

    def test_the_models_are_those_of_the_roles_a_healer_may_call(self) -> None:
        """`run.json` names a healer's roles (`strict_replay._models`)."""
        self.assertEqual(len(get_args(Perception)), 3)
        for perception in get_args(Perception):
            with self.subTest(perception):
                config = ProjectConfig.model_validate(
                    {
                        "heal": {"perception": perception},
                        "roles": {"healer": {"effort": "low"}},
                    }
                )
                record = RunRecord.create(self.bench.root)
                router = ModelRouter.from_config(config, unbuilt)
                spending = Spending(record, Decimal(1))
                healing = Healing(router, spending, 1, 1.0, perception)
                named = run_report.models(config)
                self.assertEqual(tuple(named), healing.roles)
                if "healer" in named:
                    self.assertEqual(
                        json.loads(json.dumps(named["healer"]))["effort"], "low"
                    )


class ReceiptTests(unittest.TestCase):
    def test_a_start_mark_says_which_run_and_where_its_record_is(self) -> None:
        self.assertEqual(
            run_report.mark(START, "r3"),
            {
                "schema_version": 1,
                "number": 3,
                "case": "conduit-bug-001",
                "spec": "alpha",
                "attempt": 1,
                "run_id": "r3",
            },
        )

    def test_a_receipt_holds_every_field_of_the_finished_run(self) -> None:
        finished = replace(
            PASSED,
            outcome="expectation_violated",
            failed_expectations=frozenset({2, 0}),
            violated_invariants=frozenset({"http_5xx", "console_errors"}),
            model_checks=(
                ModelCheck(2, "inconclusive", True),
                ModelCheck(3, None, False),
            ),
        )
        found = receipt(finished, [call()])
        checks = [
            {"expect": 2, "verdict": "inconclusive", "failed_beside": True},
            {"expect": 3, "verdict": None, "failed_beside": False},
        ]
        for each in fields(FinishedRun):
            value = getattr(finished, each.name)
            value = checks if each.name == "model_checks" else value
            wanted = sorted(value) if isinstance(value, frozenset) else value
            self.assertEqual(found[each.name], wanted, each.name)
        self.assertEqual(found["calls"], [call().model_dump(mode="json")])
        self.assertEqual((found["seconds"], found["switch_seconds"]), (1.25, None))
        self.assertIsNone(found["repeats"])

    def test_a_run_without_a_model_check_has_an_empty_list_of_them(self) -> None:
        """As every run of `run.py` has. One whose evidence was refused has null."""
        self.assertEqual(receipt()["model_checks"], [])
        mark = run_report.mark(START, "r3")
        refused = run_report.receipt(mark, None, (), seconds=1.0)
        self.assertIsNone(refused["model_checks"])

    def test_a_receipt_counts_the_heals_a_claims_spelling_ended_and_quotes_none(
        self,
    ) -> None:
        """Two integers, and nothing of the reasons they were counted from (#301)."""
        private = "fake-page-words"
        heal = DROPPED.replace("the meaning;", f"the meaning {private};")
        went = Went(checks=dict.fromkeys(("a0", "a1", "a2"), "binding_unresolved"))
        made = document(went)
        drifted = [
            each for each in entries(made) if each.get("assertion") in went.checks
        ]
        for each, reason in zip(drifted, (heal, heal, REFUSED), strict=True):
            each["reason"] = reason
        found = receipt(finished_run(made, script(), journal(went)))
        counts = "heals_claim_dropped", "heals_claim_refused"
        self.assertEqual([found[name] for name in counts], [2, 1])
        text = json.dumps(found)
        for said in (private, "claim were", "spells its", "heal gave up", "locators"):
            self.assertNotIn(said, text)

        mark = run_report.mark(START, "r3")
        refused = run_report.receipt(mark, None, (), seconds=1.0)
        self.assertEqual([refused[name] for name in counts], [None, None])
        stopped = run_report.receipt(mark, stopped_run("alpha"), (), seconds=None)
        self.assertEqual([stopped[name] for name in counts], [0, 0])

    def test_a_repeat_names_the_run_it_repeats(self) -> None:
        first = receipt(replace(PASSED, outcome="unreachable"))
        again = run_report.receipt(
            run_report.mark(START._replace(number=4, attempt=2), "r4"),
            PASSED,
            (),
            seconds=1.0,
            repeats=first,
        )
        self.assertEqual(again["repeats"], {"number": 3, "outcome": "unreachable"})

    def test_a_run_cut_short_has_no_time_and_an_intact_digest(self) -> None:
        mark = run_report.mark(START, "r3")
        found = run_report.receipt(mark, stopped_run("alpha"), [call()], seconds=None)
        digest = found.pop("digest")
        self.assertEqual(
            found,
            mark
            | {
                "spec_id": "alpha",
                "outcome": "stopped_while_running",
                "failed_expectations": [],
                "violated_invariants": [],
                "complete": False,
                "settled": True,
                "proposed": False,
                "model_checks": [],
                "heals_claim_dropped": 0,
                "heals_claim_refused": 0,
                "seconds": None,
                "calls": [call().model_dump(mode="json")],
                "repeats": None,
                "switch_seconds": None,
            },
        )
        self.assertEqual(canonical_hash(found), digest)

    def test_a_command_is_kept_with_the_stop_it_resumes_from(self) -> None:
        stop = {"after_run": 3, "why": "no_report"}
        self.assertEqual(
            run_report.command(2, "run.py shop --resume", stop),
            {
                "schema_version": 1,
                "number": 2,
                "command": "run.py shop --resume",
                "stop": stop,
            },
        )

    def test_a_receipt_reads_back_to_its_digest_and_a_changed_one_does_not(
        self,
    ) -> None:
        written = json.loads(json.dumps(receipt(calls=[call()])))
        digest = written.pop("digest")
        self.assertEqual(canonical_hash(written), digest)
        for name in written:
            changed = written | {name: "changed"}
            self.assertNotEqual(canonical_hash(changed), digest, name)


class ScoreTests(unittest.TestCase):
    def test_a_pairs_score_has_its_kind_and_its_records_booleans(self) -> None:
        bug = BugPair("alpha", detected=True, invariants_only=False, exact_match=True)
        cases: list[tuple[Any, dict[str, object]]] = [
            (
                bug,
                {
                    "kind": "bug",
                    "detected": True,
                    "invariants_only": False,
                    "exact_match": True,
                },
            ),
            (BenignPair("alpha", healed=False), {"kind": "benign", "healed": False}),
            (
                UnscoredPair("c", "conduit", "alpha", finding=True),
                {"kind": "unscored", "finding": True},
            ),
            (
                CleanRun("conduit", "alpha", finding=False),
                {"kind": "clean", "finding": False},
            ),
            (None, {"kind": "unanswered"}),
        ]
        for record, wanted in cases:
            with self.subTest(wanted["kind"]):
                self.assertEqual(run_report.scored(record), wanted)

    def test_scores_keep_every_record_and_name_the_repeated_pairs(self) -> None:
        lost = replace(PASSED, outcome="unreachable")
        scores = score(
            "conduit", (), (PairRuns(None, (lost, PASSED)),), model_checked=()
        )
        document = json.loads(json.dumps(run_report.scores(scores)))
        self.assertEqual(list(document), [each.name for each in fields(scores)])
        self.assertEqual(document["repeated"], [[None, "alpha"]])
        self.assertEqual(
            document["clean"],
            [{"app": "conduit", "spec_id": "alpha", "finding": False}],
        )


class ReportTests(unittest.TestCase):
    def ended(self, **changes: Any) -> Progress:
        ended = {"completed": True, "source_unchanged": True, "switched_back": 1.5}
        return Progress(**(ended | changes))

    def test_the_exit_codes_are_the_documented_ones(self) -> None:
        cases: list[tuple[str, dict[str, Any], int]] = [
            ("completed", {}, 0),
            ("stopped short", {"completed": False, "switched_back": None}, 3),
            ("the source changed", {"source_unchanged": False}, 3),
            ("the switch back failed", {"switched_back": None}, 3),
            ("interrupted", {"completed": False, "interrupted": True}, 130),
            (
                "interrupted while switching back",
                {"switched_back": None, "interrupted": True},
                130,
            ),
            (
                "interrupted, and the source changed",
                {"source_unchanged": False, "interrupted": True},
                130,
            ),
        ]
        for name, changes, want in cases:
            with self.subTest(name):
                self.assertEqual(run_report.exit_code(self.ended(**changes)), want)

    def test_misses_do_not_change_the_exit_code(self) -> None:
        missed = run_report.pair(
            "conduit-bug-001", "alpha", (1,), BenignPair("alpha", False)
        )
        self.assertEqual(run_report.exit_code(self.ended(pairs=[missed])), 0)

    def test_the_report_adds_the_ending_to_the_plan(self) -> None:
        plan = {"schema_version": 1, "app": "conduit"}
        first, unfinished = receipt(calls=[call()]), run_report.mark(START, "r3")
        progress = self.ended(
            completed=False,
            switched_back=None,
            receipts=[first],
            unfinished=unfinished | {"calls": []},
            spent=Decimal("0.030"),
            commands=["run.py conduit"],
            ended_at="2026-12-23T10:00:00Z",
        )
        progress.stop("spend_limit")
        self.assertEqual(
            run_report.report_document(plan, progress),
            plan
            | {
                "runs": [first],
                "unfinished": unfinished | {"calls": []},
                "pairs": [],
                "scores": None,
                "spent_usd": "0.03",
                "completed": False,
                "stops": [{"after_run": 1, "why": "spend_limit"}],
                "source_unchanged": True,
                "switched_back_seconds": None,
                "exit": 3,
                "commands": ["run.py conduit"],
                "ended_at": "2026-12-23T10:00:00Z",
            },
        )

    def test_a_report_gives_its_plan_back(self) -> None:
        plan: dict[str, object] = {"schema_version": 1, "app": "conduit"}
        report = run_report.report_document(plan, self.ended())
        self.assertGreater(len(report), len(plan))
        self.assertEqual(run_report.plan_of(report), plan)

    def test_a_time_is_written_in_utc_to_the_second(self) -> None:
        when = datetime(2026, 12, 23, 1, 30, 5, 999, timezone(timedelta(hours=2)))
        self.assertEqual(run_report.stamp(when), "2026-12-22T23:30:05Z")
        now = datetime.now(UTC)
        self.assertEqual(
            datetime.fromisoformat(run_report.stamp(now)), now.replace(microsecond=0)
        )

    def test_a_command_has_one_stop_its_first(self) -> None:
        progress = Progress(commands=["run.py conduit"])
        progress.stop("spend_limit")
        progress.stop("interrupted")
        first = {"after_run": 0, "why": "spend_limit"}
        self.assertEqual((progress.stops, progress.interrupted), ([first], True))
        progress.commands.append("run.py conduit --resume")
        progress.stop("interrupted")
        progress.stop("unexpected")
        second = {"after_run": 0, "why": "interrupted"}
        self.assertEqual(progress.stops, [first, second])

    def test_a_stop_after_completion_is_never_listed(self) -> None:
        progress = self.ended()
        progress.stop("interrupted")
        self.assertEqual((progress.stops, progress.interrupted), ([], True))
