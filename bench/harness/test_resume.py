"""Tests for `run.py --resume` and resume.py: a stopped run goes on, no finished run is
made again, and what doesn't fit together is refused (#430).

Everything is faked as in test_run.py. `Killed` is a kill: the command ends where it is
raised, and writes nothing more. bench/README.md, *Resuming a stopped run*, has the rules.

Run: uv run pytest bench/harness/test_resume.py
"""

import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import IO, Any, NoReturn, cast
from unittest.mock import patch

import flags
import freeze
import starts
from aqa_core.price_map import vendored
from aqa_core.spec import canonical_hash
from aqa_core.unlinked import Unread, read_below
from aqa_runner.anthropic_client import KEY_VARIABLE
from aqa_runner.redaction import Redactor
from aqa_runner.run_record import COSTS
from aqa_runner.strict_replay import Replayed, StrictRun
from run import HealFactory
from test_pilot_replay import ACCOUNT, BINDING, SECRET
from test_run import (
    BENIGN,
    BUG,
    FOUND,
    HEALED,
    KEY,
    LOST,
    MACHINE,
    MOVED,
    OTHER,
    PRIVATE,
    SOURCE,
    TOO_LARGE,
    End,
    FakeRuns,
    KeyedDocker,
    RunTestCase,
    ctrl_c,
    forcing,
    raising,
    step,
    torn,
    writing,
)

HARNESS = Path(__file__).parent
CUT = "stopped_while_running"
type Ends = dict[tuple[str, str], list[End]]


class Killed(BaseException):
    """A kill, a closed terminal or a power cut."""


# The runs of `story`, by the flag that is on and the spec. The sixth is a repeat.
ORDER = [
    *(("", "alpha"), ("", "beta"), ("ben1", "alpha"), ("ben1", "beta")),
    *(("bug1", "alpha"), ("bug1", "alpha"), ("bug1", "beta")),
    *(("bug2", "alpha"), ("bug2", "beta")),
]
MISSED = {
    "kind": "bug",
    "detected": False,
    "invariants_only": False,
    "exact_match": False,
}


def story() -> Ends:
    """A repair, a bug found by its repeat, a problem elsewhere and a second repair."""
    return {
        ("ben1", "alpha"): [HEALED],
        ("bug1", "alpha"): [LOST, FOUND],
        ("bug1", "beta"): [FOUND],
        ("bug2", "alpha"): [HEALED],
    }


class StoppableRuns(FakeRuns):
    """Fake runs of which the one numbered `at`, among those the command under way
    makes, ends as `cut` says, or raises `early` before it has a run record."""

    at = 0
    cut = End()
    early: BaseException | None = None

    async def __call__(
        self, strict: StrictRun, scan: Redactor, heal: HealFactory
    ) -> Replayed:
        if len(self.seen) + 1 == self.at:
            if self.early is not None:
                raise self.early
            key = self.docker.bench_flags, strict.spec.frontmatter.id
            self.ends.setdefault(key, []).insert(0, self.cut)
        return await super().__call__(strict, scan, heal)


def by_error() -> BaseException:
    return RuntimeError(PRIVATE)


def by_ctrl_c() -> BaseException:
    return asyncio.CancelledError()


# How a command can stop, and what its stop then says.
WAYS: Mapping[str, tuple[Callable[[], BaseException], str]] = {
    "an error": (by_error, "unexpected"),
    "a Ctrl-C": (by_ctrl_c, "interrupted"),
    "a kill": (Killed, "no_report"),
}


class ResumeTestCase(RunTestCase):
    runs: StoppableRuns

    def fresh(self, name: str) -> None:
        super().fresh(name)
        self.runs = StoppableRuns(self.docker, self.client, self.out)
        self.runs.ends = story()

    def until(self, *extra: str, limit: str = "5") -> int | None:
        """The exit code of a command that may be killed, None when it was."""
        self.runs.seen.clear()
        self.docker.calls.clear()
        try:
            return self.command(*extra, limit=limit)[0]
        except Killed:
            return None

    def cut_at(
        self,
        number: int,
        how: str = "a Ctrl-C",
        *extra: str,
        spends: tuple[str, ...] = (),
        limit: str = "5",
    ) -> int | None:
        """Stop a command while its run `number` is under way, once that spent."""
        make, _ = WAYS[how]
        self.runs.at, self.runs.cut = number, End(spends=spends, error=make())
        code = self.until(*extra, limit=limit)
        self.runs.at = 0
        self.assertEqual(code, {"an error": 3, "a Ctrl-C": 130, "a kill": None}[how])
        return code

    def resumed(self, *extra: str, limit: str = "5") -> Any:
        """The report of a resumed command that completes."""
        self.assertEqual(self.until("--resume", *extra, limit=limit), 0)
        report = self.document("report.json")
        self.assertTrue(report["completed"])
        return report

    def stops(self) -> list[tuple[int, str]]:
        found = self.document("report.json")["stops"]
        return [(each["after_run"], each["why"]) for each in found]

    def outcomes(self) -> list[str]:
        return [each["outcome"] for each in self.document("report.json")["runs"]]

    def builds(self) -> int:
        return sum(args[0] == "build" for _, args, _ in self.docker.calls)

    def state(self) -> dict[str, bytes]:
        """Every file of `--out`, by its place there."""
        files = (path for path in self.out.rglob("*") if path.is_file())
        return {str(path.relative_to(self.out)): path.read_bytes() for path in files}

    def costs(self, report: Any) -> Decimal:
        """What every run of `report` spent, from the runs' own records."""
        records = self.bench.qa() / ".aqa" / "runs"
        lines = [
            json.loads(line)
            for each in report["runs"]
            if (records / each["run_id"] / COSTS).exists()
            for line in (records / each["run_id"] / COSTS).read_text().splitlines()
        ]
        return sum((Decimal(line["cost_usd"]) for line in lines), Decimal(0))


class EachRunTests(ResumeTestCase):
    """Every run of the story is cut short in turn, by a Ctrl-C and by a kill."""

    def test_the_rest_is_made_in_order_and_scores_as_if_it_had_never_stopped(
        self,
    ) -> None:
        self.assertEqual(self.until(), 0)
        self.assertEqual(self.runs.seen, ORDER)
        wanted = self.scored()
        for how in ("a Ctrl-C", "a kill"):
            for number in range(1, 10):
                with self.subTest(how, run=number):
                    self.fresh(f"{how[2:].replace(' ', '-')}-{number}")
                    self.cut_at(number, how, spends=("0.03",))
                    self.goes_on(number, WAYS[how][1], wanted)

    def goes_on(self, number: int, why: str, wanted: Mapping[Any, Any]) -> None:
        before = self.state()
        report = self.resumed()
        after = self.state()
        for name in before:
            if name.startswith(("plan", "runs/", "commands/")):
                self.assertEqual(after[name], before[name], name)
        # The fifth run gives no answer either way, and the sixth is its repeat.
        lost = number in (5, 6)
        made = ORDER[number if lost else number - 1 :]
        self.assertEqual(self.runs.seen, made)
        self.assertLessEqual(max(Counter(ORDER[:number] + made).values()), 2)
        rows = {(BUG, "alpha"): MISSED} if lost else {}
        self.assertEqual(self.scored(), {**wanted, **rows})
        self.assertEqual(self.stops(), [(number - 1, why)])
        self.assertEqual(self.outcomes()[number - 1], CUT)
        numbers = [each["number"] for each in report["runs"]]
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))
        self.assertEqual(Decimal(report["spent_usd"]), self.costs(report))


class PlaceTests(ResumeTestCase):
    """The other places where a stop can fall."""

    def test_before_the_first_run(self) -> None:
        died = flags.FlagError(PRIVATE)
        ways: dict[str, tuple[Callable[..., NoReturn], str]] = {
            "an error": (raising(died), "switch_failed"),
            "a Ctrl-C": (ctrl_c(died), "interrupted"),
            "a kill": (raising(Killed()), "no_report"),
        }
        for place in ("run.flags.build", "run.flags.switch"):
            for how, (act, why) in ways.items():
                with self.subTest(place, how=how):
                    self.fresh(f"{place}-{why}")
                    with patch(place, act):
                        self.until()
                    self.assertEqual(self.runs.seen, [])
                    self.resumed()
                    self.assertEqual(self.runs.seen, ORDER)
                    self.assertEqual(self.stops(), [(0, why)])

    def test_between_a_receipt_and_the_next_start_mark(self) -> None:
        """Nothing of the next run is on disk, so none was cut short."""
        for how, (make, why) in WAYS.items():
            for number in (2, 3):
                with self.subTest(how, before=number):
                    self.fresh(f"{why}-{number}")
                    self.runs.at, self.runs.early = number, make()
                    self.until()
                    self.runs.at = 0
                    self.resumed()
                    self.assertEqual(self.runs.seen, ORDER[number - 1 :])
                    self.assertEqual(self.stops(), [(number - 1, why)])
                    self.assertNotIn(CUT, self.outcomes())

    def test_in_a_later_switch(self) -> None:
        died = flags.FlagError(PRIVATE)
        for why, act in {
            "switch_failed": raising(died),
            "interrupted": ctrl_c(died),
            "no_report": raising(Killed()),
        }.items():
            with self.subTest(why):
                self.fresh(why)

                def up(flag: str, act: Callable[..., NoReturn] = act) -> None:
                    if flag == "bug1":
                        act()

                self.docker.on_up = up
                self.until()
                self.docker.on_up = lambda _flags: None
                self.resumed()
                self.assertEqual(self.runs.seen, ORDER[4:])
                self.assertEqual(self.stops(), [(4, why)])
                self.assertNotIn(CUT, self.outcomes())

    def test_a_run_that_an_error_cut_short_has_its_repeat(self) -> None:
        self.cut_at(3, "an error")
        self.resumed()
        self.assertEqual(self.runs.seen, ORDER[2:])
        self.assertEqual(self.stops(), [(2, "unexpected")])

    def test_a_run_that_ended_and_has_no_receipt(self) -> None:
        """It had healed, and still counts as a run with no answer (rule A)."""
        fake = self.runs

        async def spoiled(*args: Any) -> Replayed:
            ended = await fake(*args)
            if len(fake.seen) == 3:
                signal.raise_signal(signal.SIGINT)
            return ended

        def dies(_: Path) -> None:
            raise Killed

        places: dict[str, tuple[Any, str]] = {
            "a kill before the write": (writing("0003.json", dies), "no_report"),
            "a write that fails": (torn("0003.json", OSError(PRIVATE)), "unexpected"),
            "a Ctrl-C as it ends": (patch.object(self, "runs", spoiled), "interrupted"),
        }
        for name, (place, why) in places.items():
            with self.subTest(name):
                self.fresh(why)
                fake = self.runs
                with place:
                    self.stopped_by(fake)
                self.runs = fake
                self.runs.ends["ben1", "alpha"] = [HEALED]
                self.resumed()
                self.assertEqual(fake.seen, ORDER[2:])
                self.assertEqual(self.stops(), [(2, why)])
                self.assertEqual(self.outcomes()[2:4], [CUT, "drift_consistent"])
                (first, second) = self.document("report.json")["runs"][2:4]
                self.assertEqual(
                    [each["cost_usd"] for each in first["calls"]], ["0.02"]
                )
                self.assertEqual(
                    second["repeats"], {"number": 3, "outcome": "stopped_while_running"}
                )

    def stopped_by(self, fake: StoppableRuns) -> None:
        """A command that ends early, its runs' notes kept by `fake`."""
        fake.seen.clear()
        try:
            code, _ = self.command()
        except Killed:
            return
        self.assertNotEqual(code, 0)

    def test_between_a_run_with_no_answer_and_its_repeat(self) -> None:
        for how in ("a Ctrl-C", "a kill"):
            with self.subTest(how):
                make, why = WAYS[how]
                self.fresh(why)
                self.runs.at, self.runs.early = 6, make()
                self.until()
                self.runs.at = 0
                report = self.resumed()
                self.assertEqual(self.runs.seen, ORDER[5:])
                self.assertEqual(self.stops(), [(5, why)])
                self.assertEqual(
                    report["runs"][5]["repeats"],
                    {"number": 5, "outcome": "unreachable"},
                )
                self.assertTrue(self.scored()[BUG, "alpha"]["detected"])

    def test_a_repeat_after_the_stop_is_the_pairs_last_run(self) -> None:
        self.runs.ends["bug1", "alpha"] = [LOST, LOST, FOUND]
        self.runs.at, self.runs.early = 6, Killed()
        self.assertIsNone(self.until())
        self.runs.at = 0
        self.resumed()
        self.assertEqual(self.runs.seen, ORDER[5:])
        self.assertEqual(self.scored()[BUG, "alpha"], MISSED)

    def test_in_a_repeat_which_was_then_the_pairs_last_run(self) -> None:
        """Rule B: a row is a miss, and a pair with no row is listed apart."""
        unanswered = {"kind": "unanswered"}
        for how in ("a Ctrl-C", "a kill"):
            for spec, number, wanted in (("alpha", 6, MISSED), ("beta", 7, unanswered)):
                with self.subTest(how, spec=spec):
                    self.fresh(f"{WAYS[how][1]}-{spec}")
                    self.runs.ends = {("bug1", spec): [LOST]}
                    self.cut_at(number, how)
                    report = self.resumed()
                    self.assertNotIn(("bug1", spec), self.runs.seen)
                    self.assertEqual(self.scored()[BUG, spec], wanted)
                    lost = [[BUG, spec]] if wanted == unanswered else []
                    self.assertEqual(report["scores"]["unanswered"], lost)
                    self.assertEqual(report["scores"]["repeated"], [[BUG, spec]])

    def test_after_the_last_receipt(self) -> None:
        """Nothing is left to run, so nothing is built and no money is needed."""

        def back(_flags: str) -> None:
            if len(self.runs.seen) == 9:
                raise Killed

        self.runs.ends["bug2", "beta"] = [End(spends=("0.05",))]
        self.docker.on_up = back
        self.assertIsNone(self.until())
        self.docker.on_up = lambda _flags: None
        receipts = self.receipts()
        report = self.resumed(limit="0.3")
        self.assertEqual((self.runs.seen, self.builds(), self.ups()), ([], 0, [""]))
        self.assertEqual((report["runs"], self.stops()), (receipts, [(9, "no_report")]))
        self.assertIsNotNone(report["scores"])

    def test_a_changed_source_stays_changed(self) -> None:
        """Whatever else stopped the command, when its last read finds a change."""
        moved = [SOURCE, SOURCE, MOVED]
        self.sources = [*moved]
        self.assertEqual(self.until(), 3)
        self.assertEqual(self.stops(), [(4, "source_changed")])
        self.assertEqual(self.until("--resume"), 3)
        report = self.document("report.json")
        self.assertEqual((report["completed"], self.runs.seen), (True, ORDER[4:]))
        self.assertFalse(report["source_unchanged"])
        self.fresh("interrupted")
        self.sources = [*moved[1:]]
        self.cut_at(1)
        self.assertEqual(self.stops(), [(0, "interrupted")])
        self.assertEqual(self.until("--resume"), 3)
        self.assertEqual(self.stops(), [(0, "source_changed")])
        self.assertFalse(self.document("report.json")["source_unchanged"])

    def test_a_state_whose_runs_are_all_kept_is_not_switched_on(self) -> None:
        self.cut_at(7)
        report = self.resumed()
        self.assertEqual((self.builds(), self.ups()), (1, ["bug1", "bug2", ""]))
        self.assertEqual(self.docker.calls[0][1][0], "build")
        switched = [each["switch_seconds"] is not None for each in report["runs"]]
        # The seventh was cut short, and its repeat is the first run after the switch.
        first = [number for number, yes in enumerate(switched, 1) if yes]
        self.assertEqual(first, [1, 3, 5, 8, 9])

    def test_the_source_and_the_limit_are_checked_before_the_build(self) -> None:
        self.cut_at(7)
        self.sources = [SOURCE, MOVED]
        self.assertEqual(self.until("--resume"), 3)
        self.assertEqual((self.docker.calls, self.runs.seen), ([], []))
        self.assertEqual(self.stops(), [(6, "interrupted"), (7, "source_changed")])

    def test_a_narrowed_run_goes_on_narrowed(self) -> None:
        named = ("--case", BENIGN, "--spec", "alpha")
        self.cut_at(2, "a Ctrl-C", *named)
        report = self.resumed(*named)
        self.assertEqual(self.runs.seen, [("ben1", "alpha")])
        self.assertEqual((report["partial"], report["scores"]), (True, None))

    def test_a_run_whose_record_could_not_be_made_is_kept(self) -> None:
        """Its receipt has no run ID and no start mark."""
        self.runs.ends["ben1", "alpha"] = [End("record_error", recorded=False), HEALED]
        self.cut_at(5)
        self.resumed()
        self.assertEqual(self.outcomes()[2:5], ["record_error", *self.outcomes()[3:5]])
        self.assertEqual(self.runs.seen, ORDER[3:4] + ORDER[4:])


class StoppedAgainTests(ResumeTestCase):
    """A resumed command that stops too."""

    def third(self, first: tuple[int, str], second: tuple[int, str]) -> Any:
        """The report of the third command, which completes: two stops."""
        report = self.resumed()
        self.assertEqual(self.stops(), [first, second])
        self.assertEqual(len(report["commands"]), 3)
        self.assertEqual(
            [line.endswith("--resume") for line in report["commands"]],
            [False, True, True],
        )
        self.assertEqual(self.outcomes().count(CUT) + 9, len(report["runs"]))
        kept = [self.document(f"commands/000{number}.json") for number in (1, 2, 3)]
        self.assertEqual([each["command"] for each in kept], report["commands"])
        self.assertEqual([each["stop"] for each in kept], [None, *report["stops"]])
        self.assertEqual(Decimal(report["spent_usd"]), self.costs(report))
        return report

    def test_at_its_first_instant(self) -> None:
        """Every receipt, stop, command and dollar from before is in its report."""

        def dies(error: BaseException) -> Callable[..., NoReturn]:
            def at_once(work: Any) -> NoReturn:
                work.close()
                raise error

            return at_once

        for how, error in (("a Ctrl-C", KeyboardInterrupt()), ("a kill", Killed())):
            with self.subTest(how):
                self.fresh(WAYS[how][1])
                self.cut_at(4, spends=("0.03",))
                with patch("run.asyncio.run", dies(error)):
                    code = self.until("--resume")
                if how == "a Ctrl-C":
                    report = self.document("report.json")
                    self.assertEqual((code, report["spent_usd"]), (130, "0.05"))
                    self.assertEqual(report["runs"], self.receipts())
                    self.assertEqual(len(report["runs"]), 4)
                    self.assertEqual(len(report["commands"]), 2)
                    self.assertEqual(
                        self.stops(), [(3, "interrupted"), (4, "interrupted")]
                    )
                self.third((3, "interrupted"), (4, WAYS[how][1]))

    def test_in_its_build(self) -> None:
        died = flags.FlagError(PRIVATE)
        for how, act in (
            ("a Ctrl-C", ctrl_c(died)),
            ("a kill", raising(Killed())),
        ):
            with self.subTest(how):
                self.fresh(WAYS[how][1])
                self.cut_at(4)
                with patch("run.flags.build", act):
                    self.until("--resume")
                self.third((3, "interrupted"), (4, WAYS[how][1]))

    def test_in_a_later_run_or_in_the_repeat_of_the_run_cut_short(self) -> None:
        for how in ("a Ctrl-C", "a kill"):
            for number, cut in ((1, [3, 4]), (3, [3, 6])):
                with self.subTest(how, number=number):
                    self.fresh(f"{WAYS[how][1]}-{number}")
                    self.cut_at(3, how, spends=("0.03",))
                    self.cut_at(number, how, "--resume", spends=("0.04",))
                    why = WAYS[how][1]
                    # The story's own answers wait for the runs that end.
                    report = self.resumed()
                    self.assertEqual(self.stops(), [(2, why), (cut[1] - 1, why)])
                    found = [
                        each["number"]
                        for each in report["runs"]
                        if each["outcome"] == CUT
                    ]
                    self.assertEqual(found, cut)
                    self.assertEqual(len(report["commands"]), 3)
                    self.assertEqual(Decimal(report["spent_usd"]), self.costs(report))
                    healed = self.scored()[BENIGN, "alpha"]["healed"]
                    self.assertEqual(healed, number != 1)

    def test_between_its_three_writes(self) -> None:
        """Each leaves an `--out` that can be resumed, with both stops listed."""

        def before(place: str, error: BaseException) -> Any:
            if place == "the closing receipt":
                return writing("0003.json", raising(error))
            return patch("run.Path.rename", raising(error))

        for place, after in (("the closing receipt", 2), ("the renaming", 3)):
            for error in (KeyboardInterrupt(), Killed()):
                with self.subTest(place, error=type(error).__name__):
                    self.fresh(f"{after}-{type(error).__name__}")
                    self.cut_at(3, spends=("0.03",))
                    stopped = self.state()
                    self.docker.calls.clear()
                    with before(place, error), self.assertRaises(type(error)):
                        self.command("--resume")
                    self.assertEqual(self.docker.calls, [])
                    left = self.state()
                    self.assertEqual(left["report.json"], stopped["report.json"])
                    self.assertIn("commands/0002.json", left)
                    self.assertEqual("runs/0003.json" in left, after == 3)
                    self.third((2, "interrupted"), (after, "no_report"))
                    aside = self.state()["commands/0001.report.json"]
                    self.assertEqual(aside, stopped["report.json"])

    def test_an_earlier_report_that_two_killed_commands_left_in_place(self) -> None:
        self.cut_at(3)
        stopped = self.state()["report.json"]
        for _ in range(2):
            with patch("run.Path.rename", raising(Killed())):
                self.assertIsNone(self.until("--resume"))
        self.assertEqual(self.state()["report.json"], stopped)
        self.resumed()
        self.assertEqual(
            self.stops(), [(2, "interrupted"), (3, "no_report"), (3, "no_report")]
        )
        self.assertEqual(self.state()["commands/0001.report.json"], stopped)

    def test_a_report_that_was_never_written_is_a_stop_of_its_own(self) -> None:
        self.runs.at, self.runs.cut = 2, End(error=by_ctrl_c())
        again = KeyboardInterrupt(), KeyboardInterrupt()
        with torn("report.json", *again), self.assertRaises(KeyboardInterrupt):
            self.command()
        self.runs.at = 0
        self.assertNotIn("report.json", self.state())
        self.resumed()
        self.assertEqual(self.stops(), [(1, "no_report")])


class ClosingReceiptTests(ResumeTestCase):
    def test_it_holds_the_mark_the_cost_and_nothing_that_the_run_showed(self) -> None:
        """The run had passed as far as its own journal says."""
        idle = step(0, None) + step(0, "idle")
        for how, error in (("a Ctrl-C", by_ctrl_c()), ("a kill", Killed())):
            with self.subTest(how):
                self.fresh(WAYS[how][1])
                self.runs.at = 3
                self.runs.cut = End(spends=("0.01", "0.03"), error=error, journal=idle)
                self.until()
                self.runs.at = 0
                mark = self.document("runs/0003.started.json")
                self.resumed()
                closing = self.document("runs/0003.json")
                record = self.bench.qa() / ".aqa" / "runs" / mark["run_id"] / COSTS
                calls = [json.loads(line) for line in record.read_text().splitlines()]
                self.assertEqual([each["cost_usd"] for each in calls], ["0.01", "0.03"])
                digest = closing.pop("digest")
                self.assertEqual(canonical_hash(closing), digest)
                self.assertEqual(
                    closing,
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
                        "seconds": None,
                        "switch_seconds": None,
                        "calls": calls,
                        "repeats": None,
                    },
                )

    def test_a_repeat_cut_short_names_the_run_it_repeats(self) -> None:
        self.cut_at(6)
        self.resumed()
        closing = self.document("runs/0006.json")
        self.assertEqual(closing["attempt"], 2)
        self.assertEqual(closing["repeats"], {"number": 5, "outcome": "unreachable"})


class MoneyTests(ResumeTestCase):
    def test_what_was_spent_before_counts_towards_the_limit(self) -> None:
        """0.05 spent and 0.30 to come: 0.34 is refused, and 0.35 just fits."""
        ways: dict[str, Callable[[], object]] = {
            "in a receipt": lambda: self.cut_at(2),
            "split with the run cut short": lambda: self.cut_at(
                2, "a kill", spends=("0.03",)
            ),
        }
        for name, stop in ways.items():
            with self.subTest(name):
                self.fresh(name.replace(" ", "-"))
                first = "0.05" if name == "in a receipt" else "0.02"
                self.runs.ends = {("", "alpha"): [End(spends=(first,))]}
                stop()
                before = self.state()
                code, shown = self.command("--resume", limit="0.34")
                self.assertEqual((code, self.state()), (2, before))
                self.assertRegex(shown, "^error: --max-usd: ")
                self.runs.seen.clear()
                code, shown = self.command("--resume", limit="0.35")
                self.assertEqual((code, len(self.runs.seen)), (0, 7), shown)
                self.assertRegex(
                    shown,
                    r"\Aresumed after run 2, 0\.05 USD already spent, stops at "
                    r"--max-usd 0\.35 USD\n",
                )
                report = self.document("report.json")
                self.assertEqual(report["spent_usd"], "0.05")
                # The plan is the first command's, and so is its limit.
                self.assertEqual(report["money"]["max_usd"], "5")

    def test_a_run_that_the_limit_stopped_goes_on_with_a_larger_one(self) -> None:
        spends = ("0.05",)
        places: dict[str, tuple[Ends, int]] = {
            "a run": ({("", "alpha"): [End(spends=spends)]}, 1),
            "a repeat": ({("ben1", "beta"): [End("no_response", spends=spends)]}, 4),
            "a switch": ({("", "beta"): [End(spends=spends)]}, 2),
        }
        for name, (ends, after) in places.items():
            with self.subTest(name):
                self.fresh(name.replace(" ", "-"))
                self.runs.ends = ends
                self.assertEqual(self.until(limit="0.34"), 3)
                self.assertEqual(self.stops(), [(after, "spend_limit")])
                before = self.state()
                self.assertEqual(self.until("--resume", limit="0.34"), 2)
                self.assertEqual((self.state(), self.docker.calls), (before, []))
                self.resumed(limit="0.35")
                self.assertEqual(len(self.runs.seen), (9 if after == 4 else 8) - after)

    def test_the_limit_holds_over_every_command(self) -> None:
        self.runs.ends = {}
        self.cut_at(2, spends=("0.04",))
        self.cut_at(2, "a kill", "--resume", spends=("0.05",))
        # 0.09 is spent, and 0.30 more passes 0.38.
        self.assertEqual(self.until("--resume", limit="0.38"), 2)
        self.runs.ends = {("ben1", "beta"): [End(spends=("0.01",))]}
        self.assertEqual(self.until("--resume", limit="0.39"), 3)
        report = self.document("report.json")
        self.assertEqual(report["spent_usd"], "0.1")
        self.assertEqual(Decimal(report["spent_usd"]), self.costs(report))
        self.assertEqual(self.stops()[-1][1], "spend_limit")
        self.assertEqual(len(self.stops()), 3)


class CostFileTests(ResumeTestCase):
    """The run cut short is found from its start mark, and its costs from its record."""

    def setUp(self) -> None:
        super().setUp()
        self.cut_at(3, "a kill", spends=("0.03", "0.04"))
        run_id = self.document("runs/0003.started.json")["run_id"]
        self.record = self.bench.qa() / ".aqa" / "runs" / run_id
        self.costs_file = self.record / COSTS

    def test_a_record_without_the_file_spent_nothing(self) -> None:
        self.costs_file.unlink()
        self.assertEqual(self.resumed()["runs"][2]["calls"], [])

    def test_a_whole_file_is_counted_whole(self) -> None:
        report = self.resumed()
        found = [each["cost_usd"] for each in report["runs"][2]["calls"]]
        self.assertEqual(found, ["0.03", "0.04"])

    def test_a_file_or_a_record_that_cannot_be_read_whole_is_refused(self) -> None:
        whole = self.costs_file.read_bytes()
        lines = whole.splitlines(keepends=True)
        elsewhere = self.record.with_name("elsewhere")
        texts = {
            "empty": b"",
            "cut in its last line": whole[:-9],
            "cut before its newline": whole[:-1],
            "NULs after it": whole + b"\0" * 8,
            "a line of NULs": lines[0] + b"\0" * 8 + b"\n",
            "an empty line": lines[0] + b"\n" + lines[1],
            "another document": b"{}\n",
        }
        before = self.state()
        for name, text in texts.items():
            with self.subTest(name):
                self.costs_file.write_bytes(text)
                self.refused_by_its_mark(before)
        self.costs_file.write_bytes(whole)
        with self.subTest("a link"):
            kept = self.costs_file.rename(self.record / "kept")
            self.costs_file.symlink_to(kept)
            self.refused_by_its_mark(before)
            kept.replace(self.costs_file)
        with self.subTest("a record that is gone"):
            self.record.rename(elsewhere)
            self.refused_by_its_mark(before)
        with self.subTest("a record behind a link"):
            self.record.symlink_to(elsewhere)
            self.refused_by_its_mark(before)
            self.record.unlink()
        elsewhere.rename(self.record)
        self.resumed()

    def test_an_amount_that_no_run_can_cost_is_refused(self) -> None:
        """Our own sums can't hold these: they are exact, whatever the exponent."""
        whole, before = self.costs_file.read_text(), self.state()
        huge, tiny = "9" * 18, "-" + "9" * 18
        for exponent in ("+1000000", f"+{huge}", "-1000000", tiny):
            for digit in (0, 1):
                with self.subTest(f"{digit}E{exponent}"):
                    text = whole.replace('"0.04"', f'"{digit}E{exponent}"')
                    self.assertNotEqual(text, whole)
                    self.costs_file.write_text(text)
                    self.refused_by_its_mark(before)

    def test_a_record_that_goes_while_it_is_read_is_refused(self) -> None:
        """It isn't a record without the file, which would have spent nothing."""
        before = self.state()

        def going(root: Path, name: str) -> bytes | Unread:
            self.record.rename(self.record.with_name("elsewhere"))
            return read_below(root, name)

        with patch("resume.read_below", going):
            self.refused_by_its_mark(before)

    def refused_by_its_mark(self, before: dict[str, bytes]) -> None:
        self.runs.seen.clear()
        self.docker.calls.clear()
        code, shown = self.command("--resume")
        self.assertEqual((code, self.docker.calls, self.runs.seen), (2, [], []), shown)
        self.assertIn(f"{self.out}/runs/0003.started.json: run_id: ", shown)
        self.assertEqual(self.state(), before)


class RefusalTestCase(ResumeTestCase):
    def refuses(
        self, *extra: str, want: int = 2, limit: str | None = "5", split: str = "dev"
    ) -> str:
        """The one line that a refused resume prints, with nothing changed."""
        before, names = self.state(), sorted(self.out.rglob("*"))
        self.docker.calls.clear()
        self.runs.seen.clear()
        code, shown = self.command("--resume", *extra, limit=limit, split=split)
        self.assertEqual(
            (code, self.docker.calls, self.runs.seen), (want, [], []), shown
        )
        self.assertEqual((self.state(), sorted(self.out.rglob("*"))), (before, names))
        self.assertNotIn("fake-", shown.replace(str(self.bench.root), ""))
        self.assertEqual(len(shown.splitlines()), 1, shown)
        return shown.removeprefix("error: ").strip()


class AdmissionTests(RefusalTestCase):
    """The checks before the files of `--out` are read."""

    def test_no_provider_key(self) -> None:
        self.cut_at(3)
        with patch.dict("os.environ"):
            del os.environ[KEY_VARIABLE]
            self.assertIn(KEY_VARIABLE, self.refuses())

    def test_a_reason_with_a_resume(self) -> None:
        """The run keeps the reason it has."""
        self.cut_at(3)
        for split in ("dev", "test"):
            with self.subTest(split):
                said = self.refuses("--rerun-reason", "x", split=split)
                self.assertEqual(said, "--rerun-reason: not with --resume")

    def test_a_limit_above_1000_dollars(self) -> None:
        self.cut_at(3)
        before = self.state()
        self.docker.calls.clear()
        for limit in TOO_LARGE:
            with self.subTest(limit[:9]):
                code, shown = self.command("--resume", limit=limit)
                self.assertEqual((code, self.docker.calls), (2, []))
                self.assertRegex(shown, "error: argument --max-usd: .* at most 1000\n$")
                self.assertNotIn(limit, shown)
                self.assertEqual(self.state(), before)

    def test_a_test_secret_that_the_provider_key_holds(self) -> None:
        """Set after the stop: the run itself had another value."""
        self.bench.config["secrets"] = BINDING
        self.bench.specs["alpha"]["preconditions"]["account"] = ACCOUNT
        os.environ |= SECRET
        self.cut_at(3)
        os.environ |= dict.fromkeys(SECRET, KEY)
        said = self.refuses(want=12)
        self.assertRegex(said, rf"^AQA_SECRET_\*: .*{KEY_VARIABLE}")
        os.environ |= SECRET
        self.resumed()

    def test_a_dirty_tree_comes_before_an_out_with_no_plan(self) -> None:
        dirty = SOURCE._replace(dirty=True)
        self.sources = [dirty]
        self.assertIn("uncommitted changes", self.refuses())
        self.assertEqual(
            self.refuses(), f"{self.out}: no plan.json, so nothing to resume"
        )

    def test_an_out_that_holds_no_run(self) -> None:
        nothing = f"{self.out}: no plan.json, so nothing to resume"
        self.assertEqual(self.refuses(), nothing)
        self.assertFalse(self.out.exists())
        self.out.write_text("a file")
        self.assertEqual(self.refuses(), nothing)
        self.out.unlink()
        self.out.mkdir()
        self.assertEqual(self.refuses(), nothing)
        plan = self.out / "plan.json"
        for text in ("{", "[]", "{}", '{"money": []}', '{"money": {}, "app": 1e999}'):
            with self.subTest(text):
                plan.write_text(text)
                self.assertEqual(self.refuses(), f"{plan}: can't be read")

    def test_without_the_option_an_out_that_exists_is_refused_as_before(self) -> None:
        self.cut_at(3)
        before = self.state()
        code, shown = self.command()
        self.assertEqual((code, self.state()), (2, before))
        self.assertIn(f"{self.out}: exists", shown)

    def test_what_every_run_refuses(self) -> None:
        self.cut_at(3)
        self.assertIn("heal_model_usd", self.refuses(limit="0.29"))
        self.assertIn("nosuchspec: not a spec", self.refuses("--spec", "nosuchspec"))
        with patch.object(flags, "STACKS", {}):
            self.assertIn("conduit: no stack", self.refuses())
        self.bench.config["secrets"] = BINDING
        self.bench.specs["alpha"]["preconditions"]["account"] = ACCOUNT
        self.assertIn("alpha.json: unusable test secret", self.refuses(want=12))


class PlanTests(RefusalTestCase):
    """Another run than the one that stopped is refused by the plan's fields."""

    def setUp(self) -> None:
        super().setUp()
        self.cut_at(3)

    def differs(self, fields: str, *extra: str, **given: Any) -> None:
        said = self.refuses(*extra, **given)
        self.assertRegex(said, rf"\A{self.out}/plan\.json: {fields}: ")

    def test_another_commit_or_tree(self) -> None:
        others = {"commit": MOVED, "tree": SOURCE._replace(tree="d" * 40)}
        for name, source in others.items():
            with self.subTest(name):
                self.sources = [source]
                self.differs(name)
                # Another limit isn't another run, so the money isn't named.
                self.sources = [source]
                self.differs(name, limit="9")

    def test_another_app(self) -> None:
        self.bench.add_medusa()
        self.bench.save()
        self.app = "medusa"
        same = {"medusa": flags.STACKS["conduit"]}
        with patch.dict(flags.STACKS, same):
            self.differs("app, cases, hashes, money")

    def test_another_selection(self) -> None:
        self.differs("cases, money, partial", "--case", BUG, "--case", OTHER)
        self.differs("hashes, money, partial, specs", "--spec", "alpha")

    def test_another_manifest_spec_or_script(self) -> None:
        self.bench.cases[BUG]["summary"] = "Another summary"
        self.differs("hashes")
        self.bench.cases[BUG]["summary"] = "x"

    def test_another_spec(self) -> None:
        self.bench.specs["alpha"]["goal"] = "Another goal"
        self.differs("hashes")

    def test_another_script(self) -> None:
        targets = self.bench.script["targets"]
        targets["send"]["locators"].append({"css": "form > button"})
        self.differs("hashes")

    def test_another_model_price_map_or_budget(self) -> None:
        self.bench.config["roles"] = {"healer": {"effort": "low"}}
        self.differs("models")
        del self.bench.config["roles"]
        other = replace(vendored(), version="another")
        with patch("run_report.vendored", lambda: other):
            self.differs("price_map")
        self.bench.config["budgets"] = {"heal_model_usd": 0.2}
        self.differs("money")

    def test_another_machine_or_freeze(self) -> None:
        with patch("test_run.MACHINE", MACHINE._replace(os="Fake 2.0")):
            self.differs("machine")
        (self.bench.root / freeze.CONTENT_HASH).write_text("0" * 64)
        self.differs("freeze")

    def test_a_machine_with_other_hardware(self) -> None:
        for name, other in (
            ("another processor", MACHINE._replace(processor="Another CPU")),
            ("more processors", MACHINE._replace(logical_processors=16)),
            ("more memory", MACHINE._replace(memory_gib=32)),
            ("a name that can't be read now", MACHINE._replace(processor=None)),
            ("a memory that can't be read now", MACHINE._replace(memory_gib=None)),
        ):
            with self.subTest(name), patch("test_run.MACHINE", other):
                self.differs("machine")

    def test_each_field_alone(self) -> None:
        """A change to an input can show in several, and each has to tell by itself."""
        plan = self.document("plan.json")
        each = {name: "fake-other" for name in plan if name != "money"}
        self.assertEqual(len(each), 16)
        money = plan["money"] | {"heal_model_usd": "fake-other"}
        for name, other in (*each.items(), ("money", money)):
            with self.subTest(name):
                changed = json.dumps(plan | {name: other})
                (self.out / "plan.json").write_text(changed)
                self.differs(name)

    def test_another_reason_or_an_unknown_field(self) -> None:
        plan = self.document("plan.json")
        path = self.out / "plan.json"
        path.write_text(json.dumps(plan | {"rerun_reason": "Power cut"}))
        self.differs("rerun_reason")
        path.write_text(json.dumps(plan | {"fake-key": 1}))
        self.differs("its fields")

    def test_it_comes_before_the_files_of_the_run(self) -> None:
        (self.out / "commands" / "0001.json").write_text("{")
        self.sources = [MOVED]
        self.differs("commit")
        self.assertIn("commands/0001.json: ", self.refuses())


class FileTests(RefusalTestCase):
    """Each way in which the files of a run that stopped twice can fail to fit
    together, one at a time."""

    def setUp(self) -> None:
        super().setUp()
        # A receipt with no run ID comes first, then a stop in run 3 and in run 6.
        self.runs.ends["", "alpha"] = [End("record_error", recorded=False), End()]
        self.cut_at(4)
        self.cut_at(3, "a Ctrl-C", "--resume")
        self.assertEqual(self.stops(), [(3, "interrupted"), (6, "interrupted")])
        self.good = self.out.with_name("good")
        shutil.copytree(self.out, self.good)

    @contextmanager
    def changed(self) -> Iterator[None]:
        """`--out` as it was once the block ends."""
        try:
            yield
        finally:
            shutil.rmtree(self.out)
            shutil.copytree(self.good, self.out)

    def edit(self, name: str, **changes: object) -> None:
        path = self.out / name
        path.write_text(json.dumps(json.loads(path.read_text()) | changes))

    def signed(self, at: int, **changes: object) -> None:
        """Edit a receipt and give it the digest of what it then holds."""
        path = self.out / f"runs/{at:04}.json"
        receipt = json.loads(path.read_text()) | changes
        digest = receipt.pop("digest")
        self.assertRegex(digest, "^sha256:")
        path.write_text(json.dumps(receipt | {"digest": canonical_hash(receipt)}))

    def each(self, faults: Mapping[str, tuple[Callable[[], object], str]]) -> None:
        for name, (change, said) in faults.items():
            with self.subTest(name), self.changed():
                change()
                self.assertRegex(self.refuses(), rf"\A{self.out}/{said}")

    def test_the_files_as_they_are_can_be_resumed(self) -> None:
        self.resumed()
        self.assertEqual(len(self.stops()), 2)

    def test_the_command_files(self) -> None:
        first, second = "commands/0001.json", "commands/0002.json"

        def gone(*names: str) -> Callable[[], object]:
            def change() -> None:
                for name in names:
                    (self.out / name).unlink()

            return change

        def moved(name: str, to: str) -> Callable[[], object]:
            return lambda: (self.out / name).rename(self.out / to)

        def stop(after: int) -> dict[str, object]:
            return {"after_run": after, "why": "interrupted"}

        def third(after: int) -> Callable[[], object]:
            def write() -> None:
                shutil.copy(self.out / second, self.out / "commands/0003.json")
                self.edit("commands/0003.json", number=3, stop=stop(after))

            return write

        self.each(
            {
                "none": (gone(first, second), r"commands/0001\.json: missing"),
                "no folder": (
                    lambda: shutil.rmtree(self.out / "commands"),
                    "commands: not a plain folder",
                ),
                "a gap": (
                    moved(second, "commands/0003.json"),
                    r"commands/0003\.json: ",
                ),
                "none first": (gone(first), r"commands/0002\.json: "),
                "a number below 1": (
                    lambda: shutil.copy(
                        self.out / first, self.out / "commands/0000.json"
                    ),
                    r"commands/0000\.json: ",
                ),
                "another's number": (
                    lambda: self.edit(second, number=1),
                    r"commands/0002\.json: number: ",
                ),
                "a first stop": (
                    lambda: self.edit(first, stop=stop(0)),
                    r"commands/0001\.json: stop: ",
                ),
                "no second stop": (
                    lambda: self.edit(second, stop=None),
                    r"commands/0002\.json: stop: ",
                ),
                "a stop that goes down": (third(2), r"commands/0003\.json: stop: "),
                "a stop past the receipts": (
                    lambda: self.edit(second, stop=stop(7)),
                    r"commands/0002\.json: stop: ",
                ),
                "a stop below 0": (
                    lambda: self.edit(second, stop=stop(-1)),
                    r"commands/0002\.json: stop: ",
                ),
                "no JSON": (
                    lambda: (self.out / second).write_text("{"),
                    r"commands/0002\.json: can't be read",
                ),
                "no command": (
                    lambda: self.edit(first, command=None),
                    r"commands/0001\.json: command: ",
                ),
                "an unknown field": (
                    lambda: self.edit(first, **{"fake-field": 1}),
                    r"commands/0001\.json: all of it: ",
                ),
            }
        )

    def test_the_receipts_and_their_marks(self) -> None:
        def cut() -> None:
            path = self.out / "runs/0003.json"
            path.write_bytes(path.read_bytes()[:-20])

        def without(*names: str) -> Callable[[], object]:
            def change() -> None:
                for name in names:
                    (self.out / "runs" / name).unlink()

            return change

        null = dict.fromkeys(
            (
                *("outcome", "failed_expectations", "violated_invariants"),
                *("complete", "settled", "proposed", "model_checks"),
            )
        )
        third, mark = r"runs/0003\.json: ", r"runs/0003\.started\.json: "
        self.each(
            {
                "cut off": (cut, f"{third}can't be read"),
                "altered": (
                    lambda: self.edit("runs/0003.json", seconds=9),
                    f"{third}digest: ",
                ),
                "no digest": (
                    lambda: self.edit("runs/0003.json", digest=None),
                    f"{third}digest: ",
                ),
                "no object": (
                    lambda: (self.out / "runs/0003.json").write_text("[]"),
                    f"{third}can't be read",
                ),
                "another's number": (
                    lambda: self.signed(3, number=2),
                    f"{third}number: ",
                ),
                "refused evidence": (
                    lambda: self.signed(3, **null),
                    f"{third}outcome: null",
                ),
                "a gap": (
                    without("0003.json", "0003.started.json"),
                    r"runs/0004\.json: ",
                ),
                "a mark alone in the middle": (without("0003.json"), mark),
                "no mark": (without("0003.started.json"), f"{mark}can't be read"),
                "another mark": (
                    lambda: self.edit("runs/0003.started.json", attempt=2),
                    f"{mark}not ",
                ),
                "a mark that says less": (
                    lambda: (self.out / "runs/0003.started.json").write_text("{}"),
                    mark,
                ),
                "a mark of a run that had no record": (
                    lambda: shutil.copy(
                        self.out / "runs/0002.started.json",
                        self.out / "runs/0001.started.json",
                    ),
                    r"runs/0001\.started\.json: ",
                ),
                "a run cut short where nothing stopped": (
                    lambda: self.signed(3, outcome=CUT),
                    f"{third}outcome: ",
                ),
                "no folder": (
                    lambda: shutil.rmtree(self.out / "runs"),
                    "runs: not a plain folder",
                ),
            }
        )

    def test_the_mark_of_the_run_under_way(self) -> None:
        name = "runs/0007.started.json"
        said = r"runs/0007\.started\.json: "
        path = self.out / name

        def dangling() -> None:
            path.unlink()
            path.symlink_to(self.out / "nowhere")

        self.each(
            {
                "cut off": (
                    lambda: path.write_bytes(path.read_bytes()[:-20]),
                    f"{said}can't be read",
                ),
                "a link to nothing": (dangling, f"{said}can't be read"),
                "another's number": (
                    lambda: self.edit(name, number=6),
                    f"{said}number: ",
                ),
                "a path for a run ID": (
                    lambda: self.edit(name, run_id="../../../fake-record"),
                    f"{said}run_id: ",
                ),
                "a run ID of no run": (
                    lambda: self.edit(name, run_id="0" * 36),
                    f"{said}run_id: ",
                ),
                "another run's ID": (
                    lambda: self.edit(
                        name, run_id=self.document("runs/0002.json")["run_id"]
                    ),
                    f"{said}run_id: another run's",
                ),
            }
        )

    def test_the_stopped_report(self) -> None:
        name, said = "report.json", r"report\.json: "
        report = self.document(name)

        def other(field: str, change: Callable[[Any], object]) -> Callable[[], object]:
            def edit() -> None:
                changed = json.loads(json.dumps(report))
                change(changed[field])
                (self.out / name).write_text(json.dumps(changed))

            return edit

        def dangling() -> None:
            (self.out / name).unlink()
            (self.out / name).symlink_to(self.out / "nowhere")

        fewer = report["commands"][:1]
        self.each(
            {
                "no JSON": (
                    lambda: (self.out / name).write_text("{"),
                    f"{said}can't be read",
                ),
                "a link to nothing": (dangling, f"{said}can't be read"),
                "completed": (
                    lambda: self.edit(name, completed=True),
                    f"{said}completed: ",
                ),
                "a field of another shape": (
                    lambda: self.edit(name, stops="fake-stops"),
                    f"{said}stops: ",
                ),
                "another plan": (
                    lambda: self.edit(name, commit="d" * 40, tree="d" * 40),
                    f"{said}commit, tree: ",
                ),
                "another limit": (
                    other("money", lambda money: money.update(max_usd="9")),
                    f"{said}money: ",
                ),
                "a run fewer": (
                    other("runs", lambda runs: runs.pop()),
                    f"{said}runs: ",
                ),
                "a changed run": (
                    other("runs", lambda runs: runs[1].update(seconds=9)),
                    f"{said}runs: ",
                ),
                "no run under way": (
                    lambda: self.edit(name, unfinished=None),
                    f"{said}unfinished: ",
                ),
                "another cost under way": (
                    other("unfinished", lambda left: left.update(calls=[1])),
                    f"{said}unfinished: ",
                ),
                "another command": (
                    lambda: self.edit(name, commands=[*fewer, "fake-command"]),
                    f"{said}commands: ",
                ),
                "no command": (
                    lambda: self.edit(name, commands=[], stops=[]),
                    f"{said}commands, stops: ",
                ),
                "a command more": (
                    lambda: self.edit(name, commands=[*report["commands"], "again"]),
                    f"{said}commands, stops: ",
                ),
                "a stop at another run": (
                    other("stops", lambda stops: stops[1].update(after_run=5)),
                    f"{said}stops: ",
                ),
                "another first stop": (
                    other("stops", lambda stops: stops[0].update(why="unexpected")),
                    f"{said}stops: ",
                ),
                # As if this were the first command's report, which was put aside.
                "an earlier command's": (
                    lambda: shutil.copy(
                        self.out / "commands/0001.report.json", self.out / name
                    ),
                    f"{said}commands: ",
                ),
            }
        )

    def test_a_folder_behind_a_link_is_refused(self) -> None:
        """The lock is on `--out` alone, and the files would go where the link leads."""
        for name in ("commands", "runs"):
            for place in (self.good / name, self.out / "nowhere"):
                with self.subTest(name, to=place.name), self.changed():
                    shutil.rmtree(self.out / name)
                    (self.out / name).symlink_to(place)
                    self.assertEqual(
                        self.refuses(), f"{self.out / name}: not a plain folder"
                    )

    def test_it_comes_before_the_limit(self) -> None:
        (self.out / "report.json").write_text("{")
        self.assertIn("report.json: ", self.refuses(limit="0.3"))

    def test_files_with_other_names_are_no_runs(self) -> None:
        for name in (".DS_Store", "notes.json", "1.json"):
            for folder in ("runs", "commands"):
                (self.out / folder / name).write_text("fake")
        self.resumed()


class OrderTests(RefusalTestCase):
    """The receipts have to be what the plan runs, in its order."""

    def setUp(self) -> None:
        super().setUp()
        self.runs.ends = {("ben1", "alpha"): [LOST, HEALED]}
        # Killed before run 5's start mark, so nothing but the receipts says what ran.
        self.runs.at, self.runs.early = 5, Killed()
        self.assertIsNone(self.until())
        self.runs.at = 0

    def altered(self, number: int, **changes: object) -> None:
        """Change a receipt with its digest, and its start mark with it."""
        path = self.out / f"runs/{number:04}.json"
        receipt = json.loads(path.read_text()) | changes
        del receipt["digest"]
        path.write_text(json.dumps(receipt | {"digest": canonical_hash(receipt)}))
        mark = self.out / f"runs/{number:04}.started.json"
        fields = json.loads(mark.read_text())
        mark.write_text(json.dumps({name: receipt[name] for name in fields}))

    def test_another_case_spec_or_attempt(self) -> None:
        kept = self.state()
        for number, changes in (
            (3, {"case": BUG}),
            (3, {"case": None}),
            (2, {"spec": "alpha"}),
            (4, {"attempt": 1}),
            # An answered run is never repeated, so its repeat is no run of the plan's.
            (3, {"outcome": "passed"}),
            # And a run with no answer has a repeat, not another pair's run.
            (1, {"outcome": "unreachable"}),
        ):
            with self.subTest(number, changes=changes):
                self.altered(number, **changes)
                at = number + 1 if "outcome" in changes else number
                said = self.refuses()
                self.assertRegex(said, rf"\A{self.out}/runs/000{at}\.json: not ")
                for name, content in kept.items():
                    (self.out / name).write_bytes(content)
        self.resumed()
        self.assertEqual(self.runs.seen, [("ben1", "beta"), *ORDER[4:5], *ORDER[6:]])

    def test_a_run_more_than_the_plan_has(self) -> None:
        self.fresh("more")
        self.cut_at(9, "a kill")
        shutil.rmtree(self.out)
        self.fresh("done")

        def back(_flags: str) -> None:
            if len(self.runs.seen) == 9:
                raise Killed

        self.docker.on_up = back
        self.assertIsNone(self.until())
        receipt = self.document("runs/0009.json") | {"number": 10}
        del receipt["digest"]
        digest = canonical_hash(receipt)
        (self.out / "runs/0010.json").write_text(
            json.dumps(receipt | {"digest": digest})
        )
        mark = self.document("runs/0009.started.json") | {"number": 10}
        (self.out / "runs/0010.started.json").write_text(json.dumps(mark))
        self.assertRegex(self.refuses(), r"runs/0010\.json: not ")

    def test_a_clean_app_spec_with_no_answer_twice(self) -> None:
        """Both of the pair's runs are used (rule B), whatever ended them."""
        for how in ("a Ctrl-C", "a kill"):
            with self.subTest(how):
                self.fresh(WAYS[how][1])
                self.runs.ends = {("", "beta"): [LOST]}
                self.cut_at(3, how)
                self.assertRegex(self.refuses(), r"/runs/0003\.json: .*clean app")
        self.fresh("unanswered")
        self.runs.ends = {("", "beta"): [LOST, LOST]}
        self.assertEqual(self.until(), 3)
        self.assertEqual(self.stops(), [(3, "clean_unanswered")])
        self.assertRegex(self.refuses(), r"/runs/0003\.json: .*clean app")

    def test_a_run_that_completed(self) -> None:
        def fails(_flags: str) -> None:
            if len(self.runs.seen) == 9:
                raise flags.FlagError(PRIVATE)

        def stopped(_flags: str) -> None:
            if len(self.runs.seen) == 9:
                ctrl_c(flags.FlagError(PRIVATE))()

        for name, on_up, wanted in (
            ("done", lambda _flags: None, 0),
            ("failed-back", fails, 3),
            ("interrupted-back", stopped, 130),
        ):
            with self.subTest(name):
                self.fresh(name)
                self.docker.on_up = on_up
                self.assertEqual(self.until(), wanted)
                self.assertIn("report.json: completed: ", self.refuses())

    def test_evidence_that_the_scorer_refused(self) -> None:
        self.fresh("refused")
        self.runs.ends["", "beta"] = [End(journal=step(0, "idle") * 2)]
        self.assertEqual(self.until(), 3)
        self.assertRegex(self.refuses(), r"/runs/0002\.json: outcome: null")


class LockTests(RefusalTestCase):
    """One command at a time on one `--out`."""

    def test_of_two_that_resume_at_once_exactly_one_goes_on(self) -> None:
        self.cut_at(3)
        script = f"""
import sys
from pathlib import Path
import run
from test_run import MACHINE, SOURCE, FakeRuns, KeyedDocker, ScriptedClient

class Waiting(KeyedDocker):
    def compose(self, *args, **kwargs):
        if not self.calls:
            print("goes on", flush=True)
            sys.stdin.readline()
        return super().compose(*args, **kwargs)

docker, client = Waiting(), ScriptedClient()
argv = ["--root", {str(self.bench.root)!r}, "conduit", "--split", "dev"]
argv += ["--max-usd", "5", "--out", {str(self.out)!r}, "--resume"]
fakes = docker, lambda *_: SOURCE, client, FakeRuns(docker, client, Path({str(self.out)!r}))
print("ready", flush=True)
sys.stdin.readline()
print("exit", run.main(argv, *fakes, machine=lambda: MACHINE), flush=True)
"""
        rivals = [self.child(script) for _ in range(2)]
        for rival in rivals:
            self.assertEqual(self.line(rival), "ready")
        for rival in rivals:
            self.tell(rival)
        # Neither line waits for the other command: one holds `--out` until it is told
        # to go on, and the other ends by itself.
        said = [self.until_line(rival, "goes on", "exit 2") for rival in rivals]
        self.assertEqual(sorted(lines[-1] for lines in said), ["exit 2", "goes on"])
        lost = next(lines for lines in said if lines[-1] == "exit 2")
        self.assertEqual(lost[0], f"error: {self.out}: another command is using it")
        names = {path.name for path in (self.out / "commands").iterdir()}
        self.assertEqual(names, {"0001.json", "0002.json", "0001.report.json"})
        winner = rivals[[lines[-1] for lines in said].index("goes on")]
        self.tell(winner)
        self.assertEqual(self.until_line(winner, "exit 0")[-1], "exit 0")
        report = self.document("report.json")
        self.assertEqual((len(report["commands"]), len(report["stops"])), (2, 1))

    def child(self, script: str) -> subprocess.Popen[str]:
        child = subprocess.Popen(
            [sys.executable, "-c", script],
            cwd=HARNESS,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.addCleanup(child.communicate)
        self.addCleanup(child.kill)
        return child

    def line(self, child: subprocess.Popen[str]) -> str:
        return cast(IO[str], child.stdout).readline().rstrip("\n")

    def tell(self, child: subprocess.Popen[str]) -> None:
        cast(IO[str], child.stdin).write("go on\n")
        cast(IO[str], child.stdin).flush()

    def until_line(self, child: subprocess.Popen[str], *last: str) -> list[str]:
        """What `child` prints up to one of `last`, or until it ends."""
        lines: list[str] = []
        while not (lines and lines[-1] in last):
            line = cast(IO[str], child.stdout).readline()
            if not line:
                break
            lines.append(line.rstrip("\n"))
        return lines

    def test_a_run_that_is_still_going_cannot_be_resumed(self) -> None:
        said: list[str] = []

        def inside(flag: str) -> None:
            if flag == "ben1":
                calls, seen = list(self.docker.calls), list(self.runs.seen)
                before = self.state()
                with patch.dict("os.environ", {KEY_VARIABLE: KEY}):
                    code, shown = self.command("--resume")
                self.assertEqual((code, self.state()), (2, before))
                self.assertEqual((self.docker.calls, self.runs.seen), (calls, seen))
                said.append(shown)

        self.docker.on_up = inside
        code, _ = self.command()
        self.assertEqual(code, 0)
        self.assertEqual(said, [f"error: {self.out}: another command is using it\n"])
        self.assertEqual(len(self.document("report.json")["commands"]), 1)

    def test_a_killed_command_leaves_no_lock(self) -> None:
        self.cut_at(3)
        holder = self.child(
            "import sys, pathlib, resume\n"
            f"with resume.locked(pathlib.Path({str(self.out)!r})):\n"
            "    print('held', flush=True)\n"
            "    sys.stdin.read()\n"
        )
        self.assertEqual(self.line(holder), "held")
        self.assertEqual(self.refuses(), f"{self.out}: another command is using it")
        holder.kill()
        holder.wait()
        self.resumed()


class WrittenTests(RefusalTestCase):
    """What a resumed command writes before it runs anything, and when."""

    def test_its_files_are_forced_before_the_first_docker_call(self) -> None:
        self.cut_at(3, spends=("0.03",))
        report = self.state()["report.json"]
        places = [
            self.out / name
            for name in (
                *("commands/0002.json", "runs/0003.json"),
                *("commands/0001.report.json", "commands", "runs", "."),
            )
        ]
        found: list[bool] = []
        with forcing() as forced:

            def called(*args: Any, **kwargs: Any) -> str:
                if not found:
                    found.extend(each.stat().st_ino in forced for each in places)
                return KeyedDocker.compose(self.docker, *args, **kwargs)

            with patch.object(self.docker, "compose", called):
                self.resumed()
        self.assertEqual(found, [True] * len(places))
        self.assertEqual(self.state()["commands/0001.report.json"], report)
        command = self.document("commands/0002.json")
        self.assertEqual(
            (command["number"], command["stop"]),
            (2, {"after_run": 2, "why": "interrupted"}),
        )
        self.assertEqual(
            [self.document(f"commands/000{n}.json")["command"] for n in (1, 2)],
            self.document("report.json")["commands"],
        )

    def test_a_killed_commands_line_is_in_the_last_report(self) -> None:
        self.cut_at(3, "a kill")
        first, second = self.resumed()["commands"]
        self.assertTrue(first.endswith("--split dev"), first)
        self.assertEqual(second, f"{first} --resume")

    def test_a_first_line_that_nobody_can_read_leaves_a_run_that_can_go_on(
        self,
    ) -> None:
        """Its files are written by then, whether the command starts or resumes."""

        def closed(*line: str, file: Any = None, **how: Any) -> None:
            if file is None:
                raise BrokenPipeError(PRIVATE)
            print(*line, file=file, **how)

        for name, extra in (("0001.json", ()), ("0002.json", ("--resume",))):
            with self.subTest(name), patch("run.print", closed, create=True):
                code, shown = self.command(*extra)
                self.assertEqual((code, shown), (2, "error: BrokenPipeError\n"))
                self.assertEqual((self.docker.calls, self.runs.seen), ([], []))
                self.assertIn(f"commands/{name}", self.state())
        self.resumed()
        self.assertEqual(self.stops(), [(0, "no_report"), (0, "no_report")])

    def test_a_full_disk_leaves_everything_as_it_was(self) -> None:
        full = OSError(PRIVATE)
        force = starts.forced

        def unforced(path: Path) -> None:
            if path.name == "0001.report.json":
                raise full
            force(path)

        self.cut_at(3)
        for name, fault in {
            "its command file": torn("0002.json", full),
            "the closing receipt": torn("0003.json", full),
            "the renaming": patch("run.Path.rename", raising(full)),
        }.items():
            with self.subTest(name), fault:
                self.assertEqual(self.refuses(), "OSError")
        with (
            self.subTest("the renaming, once it is done"),
            patch("run.starts.forced", unforced),
        ):
            self.assertEqual(self.refuses(), "OSError")
        self.resumed()
