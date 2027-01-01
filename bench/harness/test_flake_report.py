"""Tests for flake_report.py: what a flake run writes about itself, and its figures
(#375).

Run: uv run pytest bench/harness/test_flake_report.py
"""

import json
import unittest
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any, cast, get_args

import flake_report
import metrics
import run_inputs
from aqa_runner.replay_result import Outcome
from aqa_runner.strict_replay import Replayed
from flake_report import Progress, Size, Start
from machine import Machine
from metrics import SpecReplays
from pilot import Source
from results import intact
from test_run_inputs import Bench

SOURCE = Source("c" * 40, "t" * 40, False)
MACHINE = Machine("Fake 1.0", "fake64", "149.0.1.2", "Fake CPU", 12, 24)
PRIVATE = "fake-sensitive http://fake-sensitive.test/page"
# A full run of two specs, of which `alpha` alone is timed.
PLAN: dict[str, Any] = {
    "app": "conduit",
    "diagnostic": False,
    "repeat": 20,
    "timing_samples": 5,
    "specs": {"selected": ["alpha", "beta"], "omitted": [], "model_checked": []},
    "ten_step_specs": [{"spec": "alpha", "steps": 12}],
}
type Changes = Mapping[int, Mapping[str, object]]


def cold(number: int) -> int:
    """The number of the receipt of `alpha`'s cold sample `number`."""
    return 2 * number - 1


def back(number: int) -> int:
    return 2 * number


def flake(spec: str, number: int) -> int:
    """The number of the receipt of `spec`'s replay in round `number`."""
    return 10 + 2 * number - (spec == "alpha")


def full(
    changes: Changes | None = None, *, repeat: int = 20, timing_samples: int = 5
) -> list[dict[str, Any]]:
    """The receipts of a full run by PLAN: each replay passed in 1 s, in 2 s with its
    driver, but for the fields that `changes` gives by receipt number. Another size
    gives every receipt of a plan of that size."""
    samples, rounds = range(1, timing_samples + 1), range(1, repeat + 1)
    timed = [("alpha", kind, n) for n in samples for kind in ("cold", "back")]
    order = [(spec, "back_to_back" if k == "back" else k, n) for spec, k, n in timed]
    order += [(spec, "flake", n) for n in rounds for spec in ("alpha", "beta")]
    return [
        {
            "number": number,
            "kind": kind,
            "round": round_,
            "spec": spec,
            "outcome": "passed",
            "seconds": 1.0,
            "wall_seconds": 2.0,
            "clients_built": 0,
        }
        | dict((changes or {}).get(number, {}))
        for number, (spec, kind, round_) in enumerate(order, 1)
    ]


def figures(changes: Changes | None = None, **plan: object) -> Any:
    return flake_report.figures(PLAN | plan, full(changes))


def lost(outcome: str = "inconclusive", seconds: float = 99.0) -> dict[str, object]:
    return {"outcome": outcome, "seconds": seconds, "wall_seconds": seconds + 1}


def keys(document: object) -> Iterator[str]:
    """Every key in `document`, at any depth."""
    if isinstance(document, dict):
        yield from document
    if isinstance(document, dict | list | tuple):
        nested = document.values() if isinstance(document, dict) else document
        for each in nested:
            yield from keys(each)


class PlanTests(unittest.TestCase):
    def test_the_plan_names_its_source_its_inputs_and_no_split(self) -> None:
        bench = Bench(self)
        bench.save()
        selection = run_inputs.select(bench.root, "conduit", "dev", (), ("alpha",))
        self.assertTrue(selection.cases)
        plan = flake_report.plan_document(
            selection,
            SOURCE,
            Size(repeat=3, diagnostic=True, ten_steps={"alpha": 12}),
            {"manifest": "sha256:m"},
            MACHINE,
        )
        self.assertEqual(
            plan,
            {
                "schema_version": 1,
                "kind": "flake",
                "app": "conduit",
                "commit": SOURCE.commit,
                "tree": SOURCE.tree,
                "diagnostic": True,
                "repeat": 3,
                "timing_samples": 5,
                "specs": {
                    "selected": ["alpha"],
                    "omitted": ["beta"],
                    "model_checked": ["twin"],
                },
                "ten_step_specs": [{"spec": "alpha", "steps": 12}],
                "hashes": {"manifest": "sha256:m"},
                "machine": MACHINE._asdict(),
            },
        )


class ReceiptTests(unittest.TestCase):
    def receipt(self, record: Path | None = Path("qa/.aqa/runs/r3")) -> dict[str, Any]:
        document = {"reasons": [PRIVATE], "outcome": PRIVATE}
        replayed = Replayed("inconclusive", document, record, 1.25)
        return flake_report.receipt(
            Start(3, "back_to_back", 2, "alpha"), replayed, 1.75, 0
        )

    def test_a_receipt_holds_what_was_measured_and_nothing_the_run_showed(self) -> None:
        receipt = self.receipt()
        digest = receipt.pop("digest")
        self.assertRegex(digest, r"\Asha256:[0-9a-f]{64}\Z")
        self.assertEqual(
            receipt,
            {
                "schema_version": 1,
                "number": 3,
                "kind": "back_to_back",
                "round": 2,
                "spec": "alpha",
                "run_id": "r3",
                "outcome": "inconclusive",
                "seconds": 1.25,
                "wall_seconds": 1.75,
                "clients_built": 0,
            },
        )

    def test_a_replay_with_no_record_has_no_run_id(self) -> None:
        self.assertIsNone(self.receipt(None)["run_id"])

    def test_a_changed_receipt_no_longer_has_its_digest(self) -> None:
        receipt = json.loads(json.dumps(self.receipt()))
        self.assertTrue(intact(receipt))
        for name in receipt.keys() - {"digest"}:
            self.assertFalse(intact(receipt | {name: "changed"}), name)


class FlakeTests(unittest.TestCase):
    def test_the_flake_figure_is_what_metrics_gives_and_the_flaky_specs(self) -> None:
        found = figures({flake("alpha", 7): lost()})["flake"]
        flaky = found.pop("flaky")
        replays = [
            SpecReplays("conduit", "alpha", (*[True] * 6, False, *[True] * 13)),
            SpecReplays("conduit", "beta", (True,) * 20),
        ]
        self.assertEqual(found, asdict(metrics.flake(replays)))
        self.assertEqual(flaky, ["alpha"])
        self.assertEqual((found["pooled"]["count"], found["pooled"]["total"]), (1, 40))

    def test_a_spec_that_never_passes_is_broken_and_not_flaky(self) -> None:
        never = {flake("alpha", n): lost() for n in range(1, 21)}
        found = figures(never | {flake("beta", 20): lost()})["flake"]
        self.assertEqual([each["spec_id"] for each in found["broken"]], ["alpha"])
        self.assertEqual(found["flaky"], ["beta"])
        self.assertEqual((found["pooled"]["count"], found["pooled"]["total"]), (1, 20))
        incidence = found["incidence"]
        self.assertEqual((incidence["count"], incidence["total"]), (1, 1))

    def test_with_every_spec_broken_there_is_no_rate_to_read(self) -> None:
        found = figures({n: lost() for n in range(11, 51)})["flake"]
        self.assertEqual((len(found["broken"]), found["flaky"]), (2, []))
        for name in ("pooled", "incidence"):
            rate = found[name]
            self.assertEqual(
                (rate["total"], rate["point"], rate["upper"]), (0, None, None)
            )

    def test_every_ending_but_passed_is_a_replay_that_did_not_pass(self) -> None:
        endings = [each for each in get_args(Outcome.__value__) if each != "passed"]
        self.assertEqual(len(endings), 10)
        for outcome in endings:
            with self.subTest(outcome):
                found = figures({flake("beta", 1): lost(outcome)})["flake"]
                self.assertEqual(
                    (found["pooled"]["count"], found["flaky"]), (1, ["beta"])
                )

    def test_a_failed_timing_sample_is_no_flake(self) -> None:
        found = figures({cold(1): lost(), back(1): lost()})["flake"]
        self.assertEqual((found["pooled"]["count"], found["flaky"]), (0, []))


class TimeTests(unittest.TestCase):
    def timed(self, changes: Changes | None = None, steps: int = 12) -> Any:
        """The one entry that a run of PLAN has, since `beta` isn't timed."""
        listed = [{"spec": "alpha", "steps": steps}]
        (found,) = figures(changes, ten_step_specs=listed)["replay_time"]
        return found

    def test_cold_and_back_to_back_times_come_from_their_own_replays(self) -> None:
        changes = {
            cold(n): {"seconds": 10.0 + n, "wall_seconds": 20.0 + n}
            for n in range(1, 6)
        } | {
            back(n): {"seconds": 30.0 + n, "wall_seconds": 40.0 + n}
            for n in range(1, 6)
        }
        passed = {"samples": 5, "passed": 5, "outcomes": ["passed"] * 5}
        self.assertEqual(
            self.timed(changes),
            {
                "spec": "alpha",
                "steps": 12,
                "ten_steps": True,
                "cold": passed
                | {
                    "seconds": {"median": 13.0, "slowest": 15.0},
                    "wall_seconds": {"median": 23.0, "slowest": 25.0},
                },
                "back_to_back": passed
                | {
                    "seconds": {"median": 33.0, "slowest": 35.0},
                    "wall_seconds": {"median": 43.0, "slowest": 45.0},
                },
            },
        )

    def test_a_script_of_fewer_than_ten_steps_is_no_ten_step_time(self) -> None:
        for steps, ten in ((9, False), (10, True), (12, True)):
            with self.subTest(steps=steps):
                found = self.timed(steps=steps)
                self.assertEqual((found["steps"], found["ten_steps"]), (steps, ten))
                # Never scaled to 10 steps, whatever the script's length.
                self.assertEqual(found["cold"]["seconds"]["median"], 1.0)

    def test_a_failed_sample_is_shown_and_its_time_is_not_counted(self) -> None:
        changes = {cold(n): {"seconds": float(n)} for n in (1, 2, 4, 5)}
        found = self.timed(changes | {cold(3): lost("unreachable")})["cold"]
        self.assertEqual((found["samples"], found["passed"]), (5, 4))
        good = ["passed"] * 2
        self.assertEqual(found["outcomes"], [*good, "unreachable", *good])
        self.assertEqual(found["seconds"], {"median": 3.0, "slowest": 5.0})
        self.assertEqual(found["wall_seconds"], {"median": 2.0, "slowest": 2.0})

    def test_samples_that_all_failed_give_no_time(self) -> None:
        found = self.timed({back(n): lost() for n in range(1, 6)})
        back_to_back = found["back_to_back"]
        self.assertEqual((back_to_back["samples"], back_to_back["passed"]), (5, 0))
        self.assertEqual(
            (back_to_back["seconds"], back_to_back["wall_seconds"]), (None, None)
        )
        self.assertEqual(found["cold"]["passed"], 5)

    def test_no_time_sums_up_several_specs(self) -> None:
        both = [{"spec": spec, "steps": 12} for spec in ("alpha", "beta")]
        receipts = full()
        receipts += [each | {"spec": "beta"} for each in receipts[:10]]
        found = cast(
            Any, flake_report.figures(PLAN | {"ten_step_specs": both}, receipts)
        )
        self.assertEqual(
            [each["spec"] for each in found["replay_time"]], ["alpha", "beta"]
        )
        self.assertEqual(found.keys(), {"flake", "replay_time", "strict_replay_cost"})


class CostTests(unittest.TestCase):
    def test_the_cost_is_what_the_watch_saw_over_every_replay(self) -> None:
        self.assertEqual(
            figures()["strict_replay_cost"],
            {"usd": "0", "clients_built": 0, "replays": 50},
        )

    def test_no_figure_comes_from_a_replay_that_built_a_client(self) -> None:
        with self.assertRaisesRegex(ValueError, "a model client"):
            figures({flake("beta", 20): {"clients_built": 1}})


class FullRunTests(unittest.TestCase):
    """`figures` has only the plan and the receipts to tell a full run by."""

    def refused(
        self,
        plan: dict[str, Any],
        receipts: Sequence[Any],
        said: str = "not every replay of a full run",
    ) -> None:
        with self.assertRaisesRegex(ValueError, said):
            flake_report.figures(plan, receipts)

    def test_a_diagnostic_run_has_no_figure(self) -> None:
        self.refused(PLAN | {"diagnostic": True}, full())

    def test_a_run_with_a_replay_missing_or_to_spare_has_no_figure(self) -> None:
        for number in (cold(5), back(5), flake("beta", 20)):
            with self.subTest(number=number):
                receipts = full()
                left = receipts.pop(number - 1)
                self.refused(PLAN, receipts)
                self.refused(PLAN, [*full(), left])

    def test_whole_rounds_that_are_missing_leave_no_figure(self) -> None:
        """Equal counts for each spec, which `metrics.flake` can't tell are short."""
        self.refused(PLAN, full()[:-2])

    def test_a_run_of_another_size_has_no_figure(self) -> None:
        """Not with every receipt that its own plan asks for, nor with a full run's."""
        for repeat in (1, 19, 21):
            for receipts in (full(repeat=repeat), full()):
                with self.subTest(repeat=repeat, receipts=len(receipts)):
                    self.refused(PLAN | {"repeat": repeat}, receipts, "^repeat: ")
        for samples in (0, 4, 6):
            plan = PLAN | {"timing_samples": samples}
            for receipts in (full(timing_samples=samples), full()):
                with self.subTest(timing_samples=samples, receipts=len(receipts)):
                    self.refused(plan, receipts, "^timing_samples: ")

    def test_each_round_is_there_once_and_in_order(self) -> None:
        """The number of receipts can be right all the same: a copy of another
        round's, digest and all, can take the place of a failed one's."""
        for name, at in {"cold": cold, "back_to_back": back}.items():
            self.misplaced(name, at(3), at(4))
        self.misplaced("flake", flake("beta", 7), flake("beta", 8))

    def misplaced(self, name: str, number: int, other: int) -> None:
        """Every fault that the round of receipt `number` can have. `other` is the
        next one of its kind and spec."""
        first, second = number - 1, other - 1
        missing = full()
        del missing[first]
        copied = full({number: lost()})
        copied[first] = dict(copied[second])
        swapped = full()
        swapped[first], swapped[second] = swapped[second], swapped[first]
        for fault, receipts in {
            "missing": missing,
            "copied over another": copied,
            "given twice": [*full(), full()[first]],
            "one too many": [*full(), full()[first] | {"round": 21}],
            "another number": full({number: {"round": 21}}),
            "round 0": full({number: {"round": 0}}),
            "out of order": swapped,
        }.items():
            with self.subTest(name, fault=fault):
                self.refused(PLAN, receipts, "^runs: not every replay of a full run")

    def test_a_receipt_that_the_plan_does_not_ask_for(self) -> None:
        for extra in (
            {"kind": "cold", "spec": "beta", "round": 1},
            {"kind": "flake", "spec": "gamma", "round": 1},
            {"kind": "warm", "spec": "alpha", "round": 1},
        ):
            with self.subTest(**extra):
                self.refused(PLAN, [*full(), full()[0] | extra], "^runs: ")

    def test_only_the_integer_0_counts_as_no_client(self) -> None:
        counts: tuple[object, ...] = (1, -1, False, 0.0, None, "", [])
        for count in counts:
            for number in (cold(2), flake("beta", 20)):
                with self.subTest(count=count, number=number):
                    receipts = full({number: {"clients_built": count}})
                    self.refused(PLAN, receipts, "^runs: clients_built: ")

    def test_a_time_that_is_negative_or_not_finite(self) -> None:
        """In any receipt: a replay that didn't pass gives no time, but its receipt
        is as wrong."""
        for name in ("seconds", "wall_seconds"):
            for time in (-0.1, float("nan"), float("inf"), float("-inf")):
                for outcome in ("passed", "inconclusive"):
                    for number in (cold(2), flake("beta", 20)):
                        change = {"outcome": outcome, name: time}
                        with self.subTest(name, number=number, **change):
                            receipts = full({number: change})
                            self.refused(PLAN, receipts, f"^runs: {name}: ")
        zero = {cold(2): {"seconds": 0.0, "wall_seconds": 0}}
        self.assertEqual(figures(zero)["replay_time"][0]["cold"]["passed"], 5)


class ReportTests(unittest.TestCase):
    def ended(self, **changes: Any) -> Progress:
        """A completed run on an unchanged source, but for `changes`."""
        told: dict[str, Any] = {
            "receipts": full(),
            "completed": True,
            "source_unchanged": True,
        }
        return Progress(**told | changes)

    def test_a_completed_full_run_has_the_figures_of_its_own_receipts(self) -> None:
        report = flake_report.report_document(PLAN, self.ended())
        self.assertEqual((report["exit"], report["stops"]), (0, []))
        self.assertEqual(report["figures"], figures())
        self.assertEqual({name: report[name] for name in PLAN}, PLAN)
        written = json.loads(json.dumps(report))
        again = flake_report.figures(written, written["runs"])
        self.assertEqual(json.loads(json.dumps(again)), written["figures"])

    def test_no_other_run_has_a_figure(self) -> None:
        cases: dict[str, tuple[int, dict[str, Any]]] = {
            "stopped": (3, {"completed": False}),
            "changed source": (3, {"source_unchanged": False}),
            "a client between two replays": (3, {"clients_built": 1}),
            "interrupted after its last replay": (130, {"interrupted": True}),
        }
        for name, (code, changes) in cases.items():
            with self.subTest(name):
                report = flake_report.report_document(PLAN, self.ended(**changes))
                self.assertEqual((report["exit"], report["figures"]), (code, None))
        diagnostic = PLAN | {"diagnostic": True}
        report = flake_report.report_document(diagnostic, self.ended())
        self.assertEqual((report["exit"], report["figures"]), (0, None))
        self.assertEqual(report["runs"], full())

    def test_an_interrupt_wins_over_every_other_ending(self) -> None:
        progress = Progress(interrupted=True, clients_built=1)
        self.assertEqual(flake_report.exit_code(progress), 130)

    def test_a_stop_says_why_and_after_which_replay(self) -> None:
        progress = Progress(receipts=full()[:3])
        progress.stop("client_built")
        self.assertEqual(progress.stops, [{"after_run": 3, "why": "client_built"}])
        self.assertFalse(progress.interrupted)

    def test_an_interrupt_after_the_last_replay_stops_nothing_short(self) -> None:
        progress = self.ended()
        progress.stop("interrupted")
        self.assertEqual((progress.stops, progress.interrupted), ([], True))

    def test_every_report_says_what_it_does_not_show(self) -> None:
        for progress in (Progress(), self.ended()):
            report: Any = flake_report.report_document(PLAN, progress)
            uncounted, left_out = report["notes"]
            self.assertIn("Nothing counts flake runs", uncounted)
            for part in (
                "starting Python",
                "admitting the spec",
                "the start and stop of Playwright's driver",
                "run.json and replay.json",
                "The reset hook is in it",
                "wall_seconds",
            ):
                self.assertIn(part, left_out)

    def test_no_key_names_a_split_or_a_case(self) -> None:
        found = set(keys(flake_report.report_document(PLAN, self.ended())))
        self.assertIn("back_to_back", found)
        self.assertEqual(found & {"split", "cases", "case"}, set())
