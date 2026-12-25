"""Tests for flake.py: the command that measures flake and replay time on a clean app
(#375, #470).

Each command is typed at the root of a throwaway Git repository. Docker, the reading of
the source but in `SourceTests` and, but for `RealReplayTests` and `DriverTests`, the
replays are faked. `RealReplayTests` replays a loopback page in Chromium.

Run: uv run pytest bench/harness/test_flake.py
"""

import asyncio
import ctypes
import gc
import json
import operator
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import unittest
from collections.abc import Callable, Iterator, Mapping
from contextlib import (
    AbstractContextManager,
    chdir,
    contextmanager,
    nullcontext,
    redirect_stderr,
    redirect_stdout,
    suppress,
)
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import anthropic
import flags
import flake
import freeze
import manifest
import pilot_report
import roster
import run_report
import starts
from anthropic._base_client import AsyncAPIClient, SyncAPIClient
from aqa_runner.anthropic_client import KEY_VARIABLE, AnthropicClient
from aqa_runner.model_router import ModelRouter
from aqa_runner.redaction import NO_SECRETS, Redactor
from aqa_runner.sandbox import SandboxUnavailableError
from aqa_runner.strict_replay import Replayed, StrictRun
from flake import CLIENTS, ClientBuiltError, Tools
from langchain_anthropic import ChatAnthropic
from machine import read_machine
from pilot import Source
from playwright.async_api import Error as PlaywrightError
from starts import STARTS
from test_flake_report import MACHINE, back, cold, keys
from test_flake_report import flake as flaked
from test_pilot import FlagDocker, FlagServer
from test_pilot_replay import ACCOUNT, BINDING, SECRET, SEND
from test_run import KEY, MOVED, PRIVATE, SOURCE, KeyedDocker, ctrl_c, raising
from test_run_inputs import Bench
from test_starts import Repo, record

# What a class with no `__init__` of its own has.
INHERITED = "inherited"


def inits() -> Mapping[str, object]:
    """The `__init__` that each watched class itself has."""
    return {each.__name__: vars(each).get("__init__", INHERITED) for each in CLIENTS}


# As imported, before any test: a class that one command left changed fails the rest.
UNTOUCHED = inits()


class WatchTests(unittest.TestCase):
    def test_every_way_to_build_a_client_is_refused_and_counted(self) -> None:
        with flake.no_client() as watch:
            for number, client in enumerate(CLIENTS, 1):
                with self.subTest(client.__name__):
                    self.assertRaises(ClientBuiltError, client)
                    self.assertEqual(watch.built, number)
            settings = {"model": "claude-sonnet-5-5", "api_key": "fake-key"}
            self.assertRaises(ClientBuiltError, ChatAnthropic.model_validate, settings)
            self.assertEqual(watch.built, 8)

    def test_every_client_of_the_sdk_is_refused_and_counted_once(self) -> None:
        """Bedrock's and Vertex's come from the SDK's two base clients alone. Any other
        has a constructor of its own, which is refused before it reaches its base's."""
        region = "fake-region"
        builds: tuple[tuple[type, dict[str, str]], ...] = (
            (anthropic.AnthropicBedrock, {"aws_region": region}),
            (anthropic.AsyncAnthropicBedrock, {"aws_region": region}),
            (anthropic.AnthropicVertex, {"region": region}),
            (anthropic.AsyncAnthropicVertex, {"region": region}),
            *((ModelRouter, {}), (AnthropicClient, {}), (ChatAnthropic, {})),
            *((anthropic.Anthropic, {}), (anthropic.AsyncAnthropic, {})),
        )
        for client, given in builds:
            with self.subTest(client.__name__), flake.no_client() as watch:
                self.assertRaises(ClientBuiltError, client, **given)
                self.assertEqual(watch.built, 1)

    def test_every_client_the_sdk_exports_has_a_watched_base(self) -> None:
        exported = {
            each
            for each in vars(anthropic).values()
            if isinstance(each, type) and hasattr(each, "with_options")
        }
        self.assertLessEqual(
            {
                *(anthropic.AnthropicBedrock, anthropic.AsyncAnthropicBedrock),
                *(anthropic.AnthropicVertex, anthropic.AsyncAnthropicVertex),
            },
            exported,
        )
        for each in exported:
            with self.subTest(each.__name__):
                self.assertTrue(issubclass(each, (SyncAPIClient, AsyncAPIClient)))

    def test_each_class_is_as_it_was_however_the_watch_ends(self) -> None:
        self.assertEqual(UNTOUCHED["ChatAnthropic"], INHERITED)
        for error in (None, RuntimeError(), KeyboardInterrupt(), SystemExit()):
            with self.subTest(type(error).__name__):
                try:
                    with flake.no_client():
                        self.assertNotEqual(inits(), UNTOUCHED)
                        if error is not None:
                            raise error
                except (RuntimeError, KeyboardInterrupt, SystemExit) as raised:
                    self.assertIs(raised, error)
                self.assertEqual(inits(), UNTOUCHED)

    def test_importing_the_command_changes_no_class(self) -> None:
        code = (
            "import sys\n"
            f"sys.path.insert(0, {str(Path(__file__).parent)!r})\n"
            "import anthropic\n"
            "from anthropic._base_client import AsyncAPIClient, SyncAPIClient\n"
            "from aqa_runner.anthropic_client import AnthropicClient\n"
            "from aqa_runner.model_router import ModelRouter\n"
            "from langchain_anthropic import ChatAnthropic\n"
            "found = [ModelRouter, AnthropicClient, ChatAnthropic]\n"
            "found += [anthropic.Anthropic, anthropic.AsyncAnthropic]\n"
            "found += [SyncAPIClient, AsyncAPIClient]\n"
            "before = [dict(vars(each)).get('__init__') for each in found]\n"
            "import flake\n"
            "assert list(flake.CLIENTS) == found\n"
            "after = [dict(vars(each)).get('__init__') for each in found]\n"
            "print(all(a is b for a, b in zip(before, after, strict=True)))\n"
        )
        shown = subprocess.check_output([sys.executable, "-c", code], text=True)
        self.assertEqual(shown, "True\n")


@dataclass(frozen=True)
class End:
    """How a faked replay ends: its outcome and time; the model client it asks for,
    and whether it swallows the refusal; the error it raises in place of an outcome;
    and whether its record could be made."""

    outcome: str = "passed"
    seconds: float = 2.5
    builds: type | None = None
    swallows: bool = False
    error: BaseException | None = None
    recorded: bool = True


LOST = End("inconclusive", seconds=12.5)


class FakeReplays:
    """Stands in for one strict replay. `ends` says how the replay of each number
    ends, and any other passes. `seen` has each replay's spec, and how often the
    stack had been recreated by then."""

    def __init__(self, docker: KeyedDocker) -> None:
        self.docker = docker
        self.ends: dict[int, End] = {}
        self.seen: list[tuple[str, int]] = []
        self.scans: list[Redactor] = []
        self.keyed: list[bool] = []

    async def __call__(self, strict: StrictRun, scan: Redactor) -> Replayed:
        spec_id = strict.spec.frontmatter.id
        self.seen.append((spec_id, self.docker.generation))
        self.scans.append(scan)
        self.keyed.append(KEY_VARIABLE in os.environ)
        end = self.ends.get(len(self.seen), End())
        if end.builds is not None:
            with suppress(*[ClientBuiltError] * end.swallows):
                end.builds()
        if end.error is not None:
            raise end.error
        document = {"outcome": PRIVATE, "reasons": [PRIVATE], "page": PRIVATE}
        kept = strict.root / ".aqa" / "runs" / f"r{len(self.seen)}"
        path = kept if end.recorded else None
        return Replayed(cast(Any, end.outcome), document, path, end.seconds)


def planned(
    ten_steps: tuple[str, ...] = ("alpha",), specs: tuple[str, ...] = ("alpha", "beta")
) -> roster.Roster:
    """The committed roster, with these specs as Conduit's."""
    text = (manifest.REPO_ROOT / roster.ROSTER).read_text()
    row = roster.Spec(batch=roster.PILOT, planned_steps=12, flow="x")
    ours = {"conduit": dict.fromkeys(specs, row)}
    return roster.parse(text).model_copy(
        update={"specs": ours, "ten_step_specs": {"conduit": ten_steps}}
    )


class FlakeTestCase(unittest.TestCase):
    """Commands typed at the root of `repo`, which has neither freeze hash. `code` and
    `modules` stand in for where their code was loaded from, which here is really this
    repository."""

    def setUp(self) -> None:
        self.bench, self.repo = Bench(self), Repo(self)
        self.root = self.bench.root = self.repo.root
        os.environ[KEY_VARIABLE] = KEY
        self.code = {place: self.root / place for place in starts.running()}
        self.enterContext(patch("starts.running", lambda: self.code))
        self.modules: dict[Path, Path | None] = {
            place: self.root / place for place in starts.modules()
        }
        self.enterContext(patch("starts.modules", lambda: self.modules))
        self.enterContext(patch("sys.argv", ["bench/harness/flake.py"]))
        # Nothing here has to outlive a power cut, and asking the drive takes a while.
        self.enterContext(patch("starts.fcntl", SimpleNamespace()))
        self.enterContext(chdir(self.root))
        # What each read of the source finds, or a function that finds it or raises.
        self.sources: list[Source | Callable[[], Source]] = []
        self.source_keyed: list[bool] = []
        self.roster = planned()
        self.app = "conduit"
        self.fresh("out")

    def fresh(self, name: str) -> None:
        """A new `--out`, on a stack that nothing has touched."""
        self.out = self.bench.root / name
        self.docker = KeyedDocker()
        self.replays = FakeReplays(self.docker)

    def source(self, _root: Path, _out: Path) -> Source:
        """The next of `sources`, then the source as it was."""
        self.source_keyed.append(KEY_VARIABLE in os.environ)
        found = self.sources.pop(0) if self.sources else SOURCE
        return found if isinstance(found, Source) else found()

    def tools(self) -> Tools:
        return Tools(
            self.docker,
            self.source,
            self.replays,
            lambda: MACHINE,
            lambda _root: self.roster,
        )

    def command(self, *extra: str) -> tuple[int, str]:
        """The exit code and what was printed. However it ends, no class, no variable
        and no signal's handler is changed by it."""
        self.bench.save()
        before = dict(os.environ), signal.getsignal(signal.SIGINT)
        out = str(self.out.relative_to(self.root))
        shown = StringIO()
        with redirect_stdout(shown), redirect_stderr(shown):
            try:
                code = flake.main(
                    [self.app, "--out", out, *extra], self.root, self.tools()
                )
            except SystemExit as error:  # argparse refuses this way
                code = cast(int, error.code)
        after = dict(os.environ), signal.getsignal(signal.SIGINT)
        self.assertEqual((inits(), after), (UNTOUCHED, before))
        # What flake.py refuses isn't the test split's.
        self.assertNotIn("--split test", shown.getvalue())
        return code, shown.getvalue()

    def ended(self, *extra: str) -> tuple[int, Any]:
        code, shown = self.command(*extra)
        self.assertTrue((self.out / "report.json").exists(), shown)
        report = self.document("report.json")
        self.assertEqual(report["exit"], code)
        return code, report

    def stopped(self, *extra: str) -> tuple[int, list[tuple[int, str]], Any]:
        """A run that measured nothing."""
        code, report = self.ended(*extra)
        self.assertIsNone(report["figures"])
        self.assertNotIn("usd", set(keys(report)))
        stops = [(each["after_run"], each["why"]) for each in report["stops"]]
        return code, stops, report

    def document(self, name: str) -> Any:
        return json.loads((self.out / name).read_text())

    def receipts(self) -> list[Any]:
        paths = sorted((self.out / "runs").iterdir())
        return [json.loads(path.read_text()) for path in paths]

    def ups(self) -> list[str]:
        return [env["BENCH_FLAGS"] for _, env in self.docker.up_calls()]


class FullRunTests(FlakeTestCase):
    def test_a_full_run_times_the_long_spec_then_replays_every_spec_in_rounds(
        self,
    ) -> None:
        code, report = self.ended()
        self.assertEqual((code, report["completed"], report["stops"]), (0, True, []))
        timed = [
            (kind, number, "alpha")
            for number in range(1, 6)
            for kind in ("cold", "back_to_back")
        ]
        rounds = [
            ("flake", number, spec)
            for number in range(1, 21)
            for spec in ("alpha", "beta")
        ]
        receipts = self.receipts()
        self.assertEqual(
            [(each["kind"], each["round"], each["spec"]) for each in receipts],
            timed + rounds,
        )
        self.assertEqual([each["number"] for each in receipts], list(range(1, 51)))
        self.assertEqual([each["run_id"] for each in receipts[:2]], ["r1", "r2"])
        self.assertEqual(report["runs"], receipts)
        self.assertEqual((report["unfinished"], report["clients_built"]), (None, 0))
        plan = self.document("plan.json")
        self.assertEqual({name: report[name] for name in plan}, plan)
        self.assertEqual(plan["specs"]["model_checked"], ["twin"])
        self.assertEqual((plan["repeat"], plan["diagnostic"]), (20, False))
        self.assertLessEqual({"manifest", "script:beta"}, plan["hashes"].keys())

    def test_the_stack_is_recreated_before_each_cold_replay_and_once_for_the_rounds(
        self,
    ) -> None:
        self.command()
        generations = [generation for _, generation in self.replays.seen]
        pairs = [n for number in range(1, 6) for n in (number, number)]
        self.assertEqual(generations, pairs + [6] * 40)
        self.assertEqual(len(self.ups()), 6)
        builds = [args for _, args, _ in self.docker.calls if args[0] == "build"]
        self.assertEqual((len(builds), self.docker.calls[0][1]), (1, builds[0]))

    def test_no_flag_is_switched_on_and_no_file_names_a_split_or_a_case(self) -> None:
        splits = {each["split"] for each in self.bench.cases.values()}
        self.assertEqual(splits, {"dev", "test"})
        self.command()
        self.assertEqual(self.ups(), [""] * 6)
        for name in ("plan.json", "report.json"):
            found = set(keys(self.document(name)))
            self.assertEqual(found & {"split", "cases", "case"}, set(), name)

    def test_cold_and_back_to_back_times_are_told_apart(self) -> None:
        for number in range(1, 6):
            self.replays.ends[cold(number)] = End(seconds=10.0 + number)
            self.replays.ends[back(number)] = End(seconds=20.0 + number)
        (timed,) = self.ended()[1]["figures"]["replay_time"]
        self.assertEqual(timed["cold"]["seconds"], {"median": 13.0, "slowest": 15.0})
        self.assertEqual(
            timed["back_to_back"]["seconds"], {"median": 23.0, "slowest": 25.0}
        )

    def test_a_timed_spec_is_listed_with_its_scripts_own_number_of_steps(self) -> None:
        for steps in (9, 10):
            with self.subTest(steps=steps):
                self.fresh(f"steps-{steps}")
                self.bench.script["steps"] = [
                    SEND | {"seq": number} for number in range(1, steps + 1)
                ]
                (timed,) = self.ended()[1]["figures"]["replay_time"]
                self.assertEqual(
                    (timed["steps"], timed["ten_steps"]), (steps, steps == 10)
                )

    def test_a_broken_and_a_flaky_spec_are_told_apart_and_nothing_is_replayed_again(
        self,
    ) -> None:
        endings = (
            *("no_sandbox", "reset_unsafe", "unreachable"),
            *("record_error", "egress_blocked"),
        )
        self.replays.ends = {
            flaked("alpha", n): End(endings[n % 5], recorded=n % 5 != 3)
            for n in range(1, 21)
        }
        self.replays.ends[flaked("beta", 3)] = LOST
        code, report = self.ended()
        self.assertEqual((code, len(self.replays.seen)), (0, 50))
        found = report["figures"]["flake"]
        self.assertEqual([each["spec_id"] for each in found["broken"]], ["alpha"])
        self.assertEqual(found["flaky"], ["beta"])
        self.assertEqual((found["pooled"]["count"], found["pooled"]["total"]), (1, 20))
        unmade = report["runs"][flaked("alpha", 3) - 1]
        self.assertEqual((unmade["outcome"], unmade["run_id"]), ("record_error", None))

    def test_each_ending_that_gave_no_answer_counts_as_a_failure(self) -> None:
        self.replays.ends = {
            flaked("beta", number): End(outcome)
            for number, outcome in enumerate(
                (
                    *("no_sandbox", "reset_unsafe", "unreachable"),
                    *("record_error", "egress_blocked"),
                ),
                1,
            )
        }
        _, report = self.ended()
        pooled = report["figures"]["flake"]["pooled"]
        self.assertEqual((pooled["count"], pooled["total"]), (5, 40))
        self.assertEqual(len(self.replays.seen), 50)

    def test_the_cost_is_zero_over_every_replay(self) -> None:
        self.assertEqual(
            self.ended()[1]["figures"]["strict_replay_cost"],
            {"usd": "0", "clients_built": 0, "replays": 50},
        )

    def test_every_replay_scans_for_every_selected_specs_secrets(self) -> None:
        self.bench.config["secrets"] = BINDING
        self.bench.specs["beta"]["preconditions"]["account"] = ACCOUNT
        os.environ.update(SECRET)
        self.command()
        secret = SECRET["AQA_SECRET_TEST_PASSWORD"]
        self.assertEqual(
            [each.finds(secret) for each in self.replays.scans], [True] * 50
        )

    def test_the_report_has_its_command_as_typed_and_its_end(self) -> None:
        typed = ["bench/harness/flake.py", "conduit", "--out", "out dir/x"]
        self.bench.save()
        with (
            patch("sys.argv", typed),
            chdir(self.bench.root),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(flake.main(None, self.bench.root, self.tools()), 0)
        self.out = self.bench.root / "out dir" / "x"
        report = self.document("report.json")
        self.assertEqual(
            report["commands"], ["bench/harness/flake.py conduit --out 'out dir/x'"]
        )
        self.assertRegex(report["ended_at"], r"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
        self.assertEqual(report["machine"], MACHINE._asdict())


class DiagnosticTests(FlakeTestCase):
    def test_a_diagnostic_run_has_its_replays_and_no_figure(self) -> None:
        cases = {
            "fewer": (("--repeat", "19"), 48),
            "more": (("--repeat", "21"), 52),
            "one spec": (("--spec", "alpha"), 30),
            "as many as a full run": (("--repeat", "20"), 50),
            "every spec by name": (("--spec", "beta", "--spec", "alpha"), 50),
        }
        for name, (extra, replays) in cases.items():
            with self.subTest(name):
                self.fresh(name.replace(" ", "-"))
                code, stops, report = self.stopped("--diagnostic", *extra)
                self.assertEqual((code, stops, report["completed"]), (0, [], True))
                self.assertEqual(len(report["runs"]), replays)
                self.assertTrue(report["diagnostic"])

    def test_with_no_long_spec_selected_there_is_no_timing_pass(self) -> None:
        extra = ("--diagnostic", "--repeat", "1", "--spec", "beta")
        _, report = self.ended(*extra)
        self.assertEqual([each["kind"] for each in report["runs"]], ["flake"])
        self.assertEqual((self.ups(), report["ten_step_specs"]), ([""], []))
        self.assertEqual(report["specs"]["omitted"], ["alpha"])

    def test_specs_that_are_not_the_rosters_need_a_diagnostic(self) -> None:
        self.roster = planned(specs=("alpha", "gamma"))
        code, _ = self.ended("--diagnostic", "--repeat", "1")
        self.assertEqual(code, 0)

    def test_a_line_is_printed_for_each_replay(self) -> None:
        self.replays.ends = {cold(1): LOST}
        _, shown = self.command("--diagnostic", "--repeat", "1")
        self.assertIn("cold 1  alpha  inconclusive  12.5 s\n", shown)
        self.assertIn("back_to_back 1  alpha  passed  2.5 s\n", shown)
        self.assertIn("flake 1  beta  passed  2.5 s\n", shown)


class ClientTests(FlakeTestCase):
    def test_a_client_stops_the_run_whether_or_not_its_error_is_swallowed(self) -> None:
        for client in CLIENTS:
            for swallows in (False, True):
                with self.subTest(client.__name__, swallows=swallows):
                    self.fresh(f"{client.__name__}-{swallows}")
                    self.replays.ends = {4: End(builds=client, swallows=swallows)}
                    code, stops, report = self.stopped()
                    ended = 4 if swallows else 3
                    self.assertEqual((code, stops), (3, [(ended, "client_built")]))
                    self.assertEqual(len(self.replays.seen), 4)
                    self.assertEqual(report["clients_built"], 1)
                    built = [each["clients_built"] for each in report["runs"]]
                    self.assertEqual(built, [0, 0, 0, 1][:ended])
                    left = report["unfinished"]
                    self.assertEqual(left and left["number"], None if swallows else 4)

    def test_a_client_in_the_last_replay_leaves_no_figure(self) -> None:
        self.replays.ends = {50: End(builds=ChatAnthropic, swallows=True)}
        code, stops, report = self.stopped()
        self.assertEqual((code, stops), (3, [(50, "client_built")]))
        self.assertFalse(report["completed"])

    def test_a_client_outside_a_replay_stops_the_run_too(self) -> None:
        """In a switch, which its error fails, and once every replay has ended, as the
        source is read again, where its error is swallowed."""

        def builds(_flags: str) -> None:
            if len(self.replays.seen) == 2:
                ChatAnthropic(model_name="fake", timeout=None, stop=None)

        def late() -> Source:
            with suppress(ClientBuiltError):
                ChatAnthropic(model_name="fake", timeout=None, stop=None)
            return SOURCE

        self.docker.on_up = builds
        code, stops, _ = self.stopped()
        self.assertEqual((code, stops), (3, [(2, "client_built")]))
        self.fresh("late")
        self.sources = [*[SOURCE] * 26, late]
        code, stops, report = self.stopped()
        self.assertEqual((code, report["clients_built"]), (3, 1))
        self.assertEqual(stops, [(50, "client_built")])
        self.assertFalse(report["completed"])
        self.assertTrue(report["source_unchanged"])

    def asks(
        self, *, swallows: bool = True, interrupted: bool = False
    ) -> Callable[[], Source]:
        """A read of the source that asks for a client, with a Ctrl-C or without."""

        def read() -> Source:
            with suppress(*[ClientBuiltError] * swallows):
                anthropic.Anthropic()
            if interrupted:
                signal.raise_signal(signal.SIGINT)
            return SOURCE

        return read

    def test_a_client_in_the_last_read_of_the_source_is_a_stop(self) -> None:
        for swallows in (True, False):
            with self.subTest(swallows=swallows):
                self.fresh(f"late-{swallows}")
                self.sources = [*[SOURCE] * 26, self.asks(swallows=swallows)]
                code, shown = self.command()
                self.assertEqual(code, 3)
                path = f"late-{swallows}/report.json"
                self.assertEqual(
                    shown.splitlines()[-1], f"stopped (client_built), exit 3: {path}"
                )
                report = self.document("report.json")
                self.assertEqual(
                    report["stops"], [{"after_run": 50, "why": "client_built"}]
                )
                self.assertEqual(
                    (report["figures"], report["completed"], report["clients_built"]),
                    (None, False, 1),
                )
                # An error in place of an answer doesn't say that nothing changed.
                self.assertEqual(report["source_unchanged"], swallows)
                self.assertEqual(report["exit"], 3)

    def test_a_late_client_beside_another_ending(self) -> None:
        self.sources = [*[SOURCE] * 26, self.asks(interrupted=True)]
        code, stops, report = self.stopped()
        self.assertEqual((code, stops), (130, [(50, "client_built")]))
        self.assertFalse(report["completed"])

        self.fresh("moved")
        self.sources = [*[SOURCE] * 7, MOVED, self.asks()]
        code, stops, _ = self.stopped()
        both = [(12, "source_changed"), (12, "client_built")]
        self.assertEqual((code, stops), (3, both))

        self.fresh("twice")
        self.replays.ends = {50: End(builds=ChatAnthropic, swallows=True)}
        self.sources = [*[SOURCE] * 26, self.asks()]
        code, stops, report = self.stopped()
        self.assertEqual((code, stops), (3, [(50, "client_built")]))
        self.assertEqual(report["clients_built"], 2)

    def test_a_client_decides_over_the_process_ending(self) -> None:
        exits = SystemExit(PRIVATE)
        self.replays.ends = {2: End(builds=ChatAnthropic, swallows=True, error=exits)}
        code, stops, _ = self.stopped()
        self.assertEqual((code, stops), (3, [(1, "client_built")]))


class EndingTests(FlakeTestCase):
    def test_a_changed_source_stops_before_the_round_it_is_found_in(self) -> None:
        for name, reads, after, ups in (
            ("the third timing round", 3, 4, 2),
            ("the first flake round", 6, 10, 6),
            ("the second flake round", 7, 12, 6),
        ):
            with self.subTest(name):
                self.fresh(name.replace(" ", "-"))
                self.sources = [*[SOURCE] * reads, MOVED]
                code, stops, report = self.stopped()
                self.assertEqual((code, stops), (3, [(after, "source_changed")]))
                self.assertEqual(
                    (len(self.ups()), len(self.replays.seen)), (ups, after)
                )
                # It is as it was again by now, and still changed under the run.
                self.assertFalse(report["source_unchanged"])

    def test_a_source_that_changes_in_the_last_round_leaves_no_figure(self) -> None:
        for name, last in (("changed", MOVED), ("unread", raising(OSError(PRIVATE)))):
            with self.subTest(name):
                self.fresh(name)
                self.sources = [*[SOURCE] * 26, last]
                code, stops, report = self.stopped()
                self.assertEqual((code, stops, report["completed"]), (3, [], True))
                self.assertFalse(report["source_unchanged"])
                self.assertEqual(self.sources, [])

    def test_a_ctrl_c_during_a_replay_leaves_it_unfinished(self) -> None:
        for error in (asyncio.CancelledError(), KeyboardInterrupt()):
            with self.subTest(type(error).__name__):
                self.fresh(type(error).__name__)
                self.replays.ends = {flaked("beta", 1): End(error=error)}
                code, stops, report = self.stopped()
                self.assertEqual((code, stops), (130, [(11, "interrupted")]))
                self.assertEqual(
                    report["unfinished"],
                    {"number": 12, "kind": "flake", "round": 1, "spec": "beta"},
                )
                self.assertEqual(len(report["runs"]), 11)

    def test_a_replay_that_ends_as_the_ctrl_c_lands_counts_neither_way(self) -> None:
        """Chromium and the driver die of the same Ctrl-C."""
        fake = self.replays

        async def spoiled(*args: Any) -> Replayed:
            ended = await fake(*args)
            signal.raise_signal(signal.SIGINT)
            return ended

        with patch.object(self, "replays", MagicMock(side_effect=spoiled)):
            code, stops, report = self.stopped()
        self.assertEqual((code, stops), (130, [(0, "interrupted")]))
        self.assertEqual((report["runs"], report["unfinished"]["number"]), ([], 1))

    def test_a_ctrl_c_during_a_switch_or_after_the_last_replay_ends_in_130(
        self,
    ) -> None:
        """Docker and git die of the same Ctrl-C, before the task is cancelled."""

        def third(_flags: str) -> None:
            if len(self.replays.seen) == 4:
                ctrl_c(flags.FlagError(PRIVATE))()

        self.docker.on_up = third
        code, stops, report = self.stopped()
        self.assertEqual((code, stops), (130, [(4, "interrupted")]))
        self.assertIsNone(report["unfinished"])

        self.fresh("last")
        git = subprocess.CalledProcessError(-2, PRIVATE)
        self.sources = [*[SOURCE] * 26, ctrl_c(git)]
        code, stops, report = self.stopped()
        self.assertEqual((code, stops), (130, []))
        self.assertEqual((report["completed"], len(report["runs"])), (True, 50))

    @contextmanager
    def at_the_moment(
        self, before: tuple[Callable[[], object], ...] = (), after: int = 0
    ) -> Iterator[None]:
        """`before` runs just before the command stops listening to Ctrl-C, and
        `after` Ctrl-Cs land just after. No Python code runs between `before` and the
        call of the real `signal.signal`, so a signal that `before` leaves waiting
        still waits as that call starts.

        That one is a Python function around a C one, so the handler can run as it is
        entered. A test then shows that a Ctrl-C which still waits at the call isn't
        lost, and not that the C function itself would run its handler."""
        real = signal.signal

        def wrapped(number: int, handler: Any) -> Any:
            if (number, handler) != (signal.SIGINT, signal.SIG_IGN):
                return real(number, handler)
            steps: tuple[Any, ...] = (*before, partial(real, number, handler))
            heard = list(map(operator.call, steps))[-1]
            for _ in range(after):
                signal.raise_signal(signal.SIGINT)
            return heard

        with patch("signal.signal", wrapped):
            yield

    def test_a_ctrl_c_up_to_the_moment_gives_no_figure(self) -> None:
        def noted(when: datetime) -> str:
            signal.raise_signal(signal.SIGINT)
            return run_report.stamp(when)

        # A second one raises at once, and the command finishes the run again.
        raised = [KeyboardInterrupt(), "2026-12-24T10:00:00Z"]
        # The C library's own leaves the handler waiting, where Python's runs it.
        waiting = partial(getattr(ctypes.CDLL(None), "raise"), signal.SIGINT)
        handled = partial(signal.raise_signal, signal.SIGINT)
        landings: dict[str, AbstractContextManager[object]] = {
            "noted": patch("flake.stamp", noted),
            "raised": patch("flake.stamp", side_effect=raised),
            "handled": self.at_the_moment(before=(handled,)),
            "waiting": self.at_the_moment(before=(waiting,)),
        }
        for name, landing in landings.items():
            with self.subTest(name):
                self.fresh(name)
                with landing:
                    code, shown = self.command()
                report = self.document("report.json")
                self.assertEqual((code, report["exit"]), (130, 130))
                self.assertEqual(
                    shown.splitlines()[-1],
                    f"completed, exit 130: {name}/report.json",
                )
                self.assertIsNone(report["figures"])
                self.assertEqual((report["completed"], report["stops"]), (True, []))

    def test_a_ctrl_c_after_the_moment_is_too_late(self) -> None:
        """Two at once: the first only asks a task to end, and the second raises."""
        left = [signal.SIGINT] * 2

        def written(path: Path, document: Mapping[str, object]) -> None:
            pilot_report.write_once(path, document)
            while path.name == "report.json" and left:
                signal.raise_signal(left.pop())

        for name, landing in {
            "not heard": self.at_the_moment(after=2),
            "written": self.writes(written),
        }.items():
            with self.subTest(name):
                self.fresh(name)
                with landing:
                    code, shown = self.command()
                self.assertEqual(
                    (code, shown.splitlines()[-1]),
                    (0, f"completed, exit 0: {name}/report.json"),
                )
                report = self.document("report.json")
                self.assertEqual((report["exit"], report["completed"]), (0, True))
                self.assertIsNotNone(report["figures"])

    def test_ctrl_c_is_heard_again_once_the_run_has_finished(self) -> None:
        """While the loop still closes, when a hang has to be ended."""
        real, heard = flake.Run.finish, list[object]()

        def finish(run: flake.Run) -> int:
            heard.append(signal.getsignal(signal.SIGINT))
            try:
                return real(run)
            finally:
                heard.append(signal.getsignal(signal.SIGINT))

        landings: dict[str, AbstractContextManager[None]] = {
            "written": nullcontext(),
            "unwritten": self.broken("report.json"),
        }
        for name, landing in landings.items():
            with self.subTest(name), patch.object(flake.Run, "finish", finish):
                self.fresh(name)
                heard.clear()
                with landing:
                    code, _ = self.command()
                self.assertEqual(code, 0 if name == "written" else 3)
                before, after = heard
                self.assertTrue(callable(before))
                self.assertIs(before, after)

    def test_an_error_in_place_of_an_outcome_stops_the_run(self) -> None:
        for error in (RuntimeError(PRIVATE), SystemExit(PRIVATE)):
            with self.subTest(type(error).__name__):
                self.fresh(type(error).__name__)
                self.replays.ends = {3: End(error=error)}
                code, stops, report = self.stopped()
                self.assertEqual((code, stops), (3, [(2, "unexpected")]))
                self.assertEqual(report["unfinished"]["number"], 3)
                self.assertEqual(len(self.replays.seen), 3)

    def test_a_failed_switch_or_build_stops_the_run(self) -> None:
        def second(_flags: str) -> None:
            if len(self.replays.seen) == 2:
                raise flags.FlagError(PRIVATE)

        self.docker.on_up = second
        code, stops, _ = self.stopped()
        self.assertEqual((code, stops), (3, [(2, "switch_failed")]))
        self.fresh("build")
        with patch("flags.build", raising(flags.FlagError(PRIVATE))):
            code, stops, _ = self.stopped()
        self.assertEqual((code, stops), (3, [(0, "switch_failed")]))

    @contextmanager
    def writes(
        self, write: Callable[[Path, Mapping[str, object]], None]
    ) -> Iterator[None]:
        """`write` in the place of `write_once`, for the report's writer too."""
        with patch("flake.write_once", write), patch("run.write_once", write):
            yield

    def broken(self, name: str, *, half: bool = False) -> AbstractContextManager[None]:
        """Writing the file `name` fails, as a full disk makes it: at once, or with
        `half` of it written."""

        def write(path: Path, document: Mapping[str, object]) -> None:
            if path.name != name:
                return pilot_report.write_once(path, document)
            if half:
                path.write_text(json.dumps(document, sort_keys=True)[:-2])
            raise OSError(PRIVATE)

        return self.writes(write)

    def test_a_receipt_that_cannot_be_written_stops_the_run(self) -> None:
        with self.broken("0002.json"):
            code, stops, report = self.stopped()
        self.assertEqual((code, stops), (3, [(1, "unexpected")]))
        self.assertEqual(report["unfinished"]["number"], 2)

    def test_a_report_that_cannot_be_written_is_said_in_fixed_words(self) -> None:
        line = "error: report.json couldn't be written\n"
        with self.broken("report.json"):
            code, shown = self.command()
            self.assertEqual((code, shown.endswith(line)), (3, True), shown)
            self.assertNotIn("fake-sensitive", shown)
            self.fresh("interrupted")
            self.replays.ends = {1: End(error=asyncio.CancelledError())}
            code, shown = self.command()
            self.assertEqual((code, shown.endswith(line)), (130, True), shown)

    def test_a_report_that_fails_halfway_leaves_no_file(self) -> None:
        """Its keys are sorted, so half of one can hold the figures."""
        cancelled = End(error=asyncio.CancelledError())
        for name, ends, want in (
            ("completed", {}, 3),
            ("interrupted", {3: cancelled}, 130),
        ):
            with self.subTest(name):
                self.fresh(name)
                self.replays.ends = ends
                with self.broken("report.json", half=True):
                    code, shown = self.command()
                self.assertEqual(
                    (code, shown.splitlines()[-1]),
                    (want, "error: report.json couldn't be written"),
                )
                self.assertFalse((self.out / "report.json").exists())
                documents = [self.document("plan.json"), *self.receipts()]
                self.assertEqual(len(documents), 51 if want == 3 else 3)
                for each in documents:
                    self.assertNotIn("figures", set(keys(each)))


class RefusalTestCase(FlakeTestCase):
    count = 0

    def refused(self, *extra: str, want: int = 2) -> str:
        """The one line a refusal prints, once nothing was touched."""
        existed = self.out.exists()
        code, shown = self.command(*extra)
        self.assertEqual(
            (code, self.docker.calls, self.replays.seen), (want, [], []), shown
        )
        self.assertEqual(self.out.exists(), existed)
        self.assertNotIn("fake-", shown)
        return shown.splitlines()[-1]

    def refuses(self, line: str, *extra: str, out: str | None = None) -> None:
        """Neither a full run nor a diagnostic does anything but print `line`."""
        for kind in ((), ("--diagnostic",)):
            self.count += 1
            self.fresh(out or f".scratch/refused{self.count}")
            with self.subTest(line, kind=kind):
                code, shown = self.command(*extra, *kind)
                self.assertEqual((code, shown), (2, f"error: {line}\n"))
                self.assertEqual((self.docker.calls, self.replays.seen), ([], []))
                self.assertFalse(self.out.exists())

    def runs(self) -> None:
        """The same two commands run, with no hash file to be found."""
        for path in (manifest.SPLIT_HASH, freeze.CONTENT_HASH):
            self.assertFalse((self.root / path).exists())
        for kind in ((), ("--diagnostic",)):
            with self.subTest("without the fault", kind=kind):
                self.fresh(f".scratch/runs{len(kind)}")
                code, shown = self.command(*kind)
                self.assertEqual(code, 0, shown)


class AdmissionTests(RefusalTestCase):
    """Whose code runs, which comes before anything of the checkout is read."""

    def foreign(self, place: Path, *extra: str) -> None:
        self.refuses(
            f"{place}: the code that runs isn't this checkout's, so the commit in the "
            "report wouldn't be the one that made the numbers",
            *extra,
        )

    def test_code_of_another_checkout_comes_before_the_tree(self) -> None:
        self.sources = [SOURCE._replace(dirty=True)] * 6
        for place in tuple(self.code):
            with patch.dict(self.code, {place: Path("/nowhere") / place}):
                self.foreign(place)
        self.assertEqual(self.source_keyed, [])
        # Before what a full run refuses of its options, too.
        with patch.dict(self.code, dict.fromkeys(self.code, Path("/nowhere"))):
            self.assertIn("isn't this checkout's", self.refused("--repeat", "19"))
        self.sources = []
        self.runs()

    def test_a_copied_harness_module(self) -> None:
        place = Path("bench/harness/metrics.py")
        for file in (Path("/nowhere") / place, self.root / "metrics.py", None):
            with patch.dict(self.modules, {place: file}):
                self.foreign(place)
        self.runs()

    def test_a_started_script_that_is_another(self) -> None:
        link = self.root / ".scratch" / "flake.py"
        link.parent.mkdir()
        link.symlink_to("/nowhere/bench/harness/flake.py")
        for script in (
            *("../flake.py", "bench/flake.py", ".scratch/flake.py"),
            *("bench/harness/run.py", "-c"),
        ):
            with self.subTest(script), patch("sys.argv", [script]):
                self.foreign(Path("bench/harness/flake.py"))
        # The same file, however its path is spelled.
        with patch("sys.argv", ["bench/../bench/harness/flake.py"]):
            self.runs()

    def test_an_absolute_path_in_the_command(self) -> None:
        said = "must be a relative path, since the command is published as typed"
        with patch("sys.argv", [str(self.root / "bench/harness/flake.py")]):
            self.refuses(f"flake.py: {said}")
        given = self.root / "given"
        self.refuses(f"--out: {said}", "--out", str(given))
        self.assertFalse(given.exists())
        self.runs()


class RefusalTests(RefusalTestCase):
    def test_other_repeats_and_named_specs_need_a_diagnostic(self) -> None:
        for option, value in (
            ("--repeat", "19"),
            ("--repeat", "21"),
            ("--spec", "alpha"),
        ):
            with self.subTest(value):
                shown = self.refused(option, value)
                self.assertRegex(shown, rf"\Aerror: {option}: .*--diagnostic")
        self.assertEqual(self.source_keyed, [])

    def test_a_repeat_that_is_no_count_is_refused_either_way(self) -> None:
        for value in ("0", "-1", "1.5", "x"):
            for extra in ((), ("--diagnostic",)):
                with self.subTest(value, extra=extra):
                    shown = self.refused("--repeat", value, *extra)
                    self.assertIn("--repeat: must be a whole number from 1", shown)

    def test_what_the_split_run_takes_is_no_option_here(self) -> None:
        for option in ("--root", "--split", "--max-usd"):
            with self.subTest(option):
                self.assertIn(option, self.refused(option, "x"))

    def test_a_dirty_tree(self) -> None:
        self.sources = [SOURCE._replace(dirty=True)]
        self.assertIn("uncommitted changes", self.refused())

    def test_an_out_that_exists(self) -> None:
        self.out.mkdir()
        self.assertEqual(self.refused(), "error: out: exists")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_an_app_with_no_stack_and_an_invalid_stack_variable(self) -> None:
        self.app = "shop"
        self.assertEqual(self.refused(), "error: shop: no stack for this app")
        self.app = "conduit"
        os.environ["CONDUIT_BENCH_PORT"] = "fake-port"
        self.assertIn("CONDUIT_BENCH_PORT must be", self.refused())

    def test_a_spec_that_is_not_the_apps_or_is_a_twin(self) -> None:
        for spec, why in (
            ("gamma", "gamma: not a spec of conduit"),
            ("twin", "twin: a model checks this spec"),
        ):
            with self.subTest(spec):
                shown = self.refused("--diagnostic", "--spec", spec)
                self.assertIn(why, shown)

    def test_a_spec_that_admission_refuses(self) -> None:
        self.bench.uncompiled.add("beta")
        self.assertIn("beta.json: invalid compiled input", self.refused())
        self.bench.uncompiled.remove("beta")
        # A side-effect step with no reset hook.
        del self.bench.specs["alpha"]["preconditions"]["reset"]
        self.assertIn("alpha.json: invalid pilot input", self.refused())

    def test_a_roster_or_a_manifest_that_does_not_load(self) -> None:
        real = self.tools()._replace(roster=roster.load)
        with patch.object(self, "tools", lambda: real):
            self.assertEqual(self.refused(), "error: RosterError")
        self.bench.cases["conduit-bug-001"]["flag"] = "fake-flag"
        self.assertEqual(self.refused(), "error: ManifestError")

    def test_specs_that_are_not_exactly_the_rosters(self) -> None:
        self.roster = planned(specs=("alpha", "gamma"))
        self.assertEqual(
            self.refused(),
            "error: conduit: a full run needs exactly the roster's specs, and these "
            "differ: beta, gamma",
        )
        self.roster = planned(specs=("alpha",))
        self.assertTrue(self.refused().endswith("these differ: beta"))

    def test_a_chromium_that_does_not_start_sandboxed(self) -> None:
        real = self.tools()._replace(machine=read_machine)
        unsafe = AsyncMock(side_effect=SandboxUnavailableError(PRIVATE))
        with (
            patch("machine.async_playwright", MagicMock()),
            patch("machine.launch", unsafe),
            patch.object(self, "tools", lambda: real),
        ):
            shown = self.refused()
        self.assertIn("Chromium didn't start (SandboxUnavailableError)", shown)

    def test_an_unusable_secret_exits_12_once_nothing_else_is_wrong(self) -> None:
        self.bench.config["secrets"] = BINDING
        self.bench.specs["alpha"]["preconditions"]["account"] = ACCOUNT
        self.assertIn("alpha.json: unusable test secret", self.refused(want=12))
        self.bench.uncompiled.add("beta")
        self.assertIn("beta.json", self.refused())

    def test_an_error_that_is_not_ours_is_shown_by_its_type(self) -> None:
        self.sources = [
            raising(UnicodeDecodeError("utf-8", b"\xff", 0, 1, "fake-text"))
        ]
        self.assertEqual(self.refused(), "error: UnicodeDecodeError")

    def test_a_plan_that_cannot_be_written_leaves_nothing(self) -> None:
        with patch("flake.write_once", raising(OSError(PRIVATE))):
            self.assertEqual(self.refused(), "error: OSError")


class SourceTests(RefusalTestCase):
    """The real tree check, in a throwaway repository."""

    def setUp(self) -> None:
        super().setUp()
        self.bench.save()
        self.repo.commit()
        self.fresh(".scratch/out")

    def tools(self) -> Tools:
        return super().tools()._replace(source=starts.read_source)

    def small(self) -> tuple[int, str]:
        return self.command("--diagnostic", "--repeat", "1", "--spec", "beta")

    def test_a_start_record_of_this_commit_is_no_change(self) -> None:
        head = self.repo.git("rev-parse", "HEAD").strip()
        folder = self.bench.root / STARTS
        folder.mkdir(parents=True)
        for app in ("conduit", "medusa"):
            found = record(head, app)
            (folder / found.name).write_bytes(found.content)
        code, shown = self.small()
        self.assertEqual(code, 0, shown)
        self.assertEqual(self.document("report.json")["commit"], head)
        self.fresh(".scratch/other")
        (folder / "notes.txt").write_text("x")
        code, shown = self.small()
        self.assertEqual((code, self.docker.calls), (2, []))
        self.assertIn("uncommitted changes", shown)

    def test_an_out_among_the_start_records_is_refused(self) -> None:
        self.fresh(f"{STARTS}/out")
        code, shown = self.small()
        self.assertEqual((code, self.docker.calls), (2, []))
        self.assertIn("--out: it can't hold", shown)

    def test_a_change_that_git_was_told_not_to_show(self) -> None:
        config = (self.bench.qa() / "config.yaml").relative_to(self.root).as_posix()
        for told in ("skip-worktree", "assume-unchanged"):
            with self.subTest(told):
                self.repo.git("update-index", f"--{told}", "--", config)
                self.bench.config["budgets"] = {"resolve_seconds": 5}
                self.bench.save()
                self.assertEqual(self.repo.git("status", "--porcelain"), "")
                self.assertNotEqual(
                    self.repo.git("show", f"HEAD:{config}"), Path(config).read_text()
                )
                self.refuses(
                    f"{config}: Git was told not to show its changes (skip-worktree or "
                    "assume-unchanged)"
                )
                # It comes before an `--out` that exists.
                self.out.mkdir(parents=True)
                self.assertIn(f"{config}: Git was told", self.refused())
                del self.bench.config["budgets"]
                self.repo.git("update-index", f"--no-{told}", "--", config)
        self.runs()

    def test_an_output_in_place_of_a_tracked_path(self) -> None:
        """The tree check leaves `--out` out, so what it replaced wouldn't show."""
        page = self.root / "docs" / "guide" / "page.txt"
        page.parent.mkdir(parents=True)
        page.write_text("fake-page")
        self.repo.commit()
        shutil.rmtree(self.root / "docs")
        for out in ("docs/guide/page.txt", "docs/guide", "docs"):
            self.refuses(
                "--out: a path that Git tracks, or a folder with such a file", out=out
            )
        self.repo.git("checkout", "--", "docs")
        self.runs()


class PrivacyTests(FlakeTestCase):
    def written(self, shown: str) -> str:
        files = [path for path in self.out.rglob("*") if path.is_file()]
        return shown + "".join(path.read_text() for path in files)

    def test_nothing_a_replay_showed_leaves_its_record(self) -> None:
        ends = {"completed": End(), "stopped": End(error=RuntimeError(PRIVATE))}
        for name, end in ends.items():
            with self.subTest(name):
                self.fresh(name)
                self.replays.ends = {3: LOST, 50: end}
                _, shown = self.command()
                self.assertEqual(len(self.receipts()), 49 + (name == "completed"))
                for private in ("fake-sensitive", "http", KEY):
                    self.assertNotIn(private, self.written(shown))

    def test_nothing_sees_the_provider_key_which_is_as_it_was_afterwards(self) -> None:
        for value in (KEY, "", None):
            with self.subTest(value=value):
                self.fresh(f"key-{value}")
                os.environ.pop(KEY_VARIABLE, None)
                if value is not None:
                    os.environ[KEY_VARIABLE] = value
                self.assertEqual(self.command()[0], 0)
                self.assertEqual(os.environ.get(KEY_VARIABLE), value)
        seen = self.docker.keyed + self.replays.keyed + self.source_keyed
        self.assertEqual((set(seen), len(self.source_keyed)), ({False}, 81))

    def test_the_key_is_back_after_a_defect(self) -> None:
        self.sources = [raising(LookupError("fake-defect"))]
        with self.assertRaises(LookupError):
            self.command()
        self.assertEqual(os.environ[KEY_VARIABLE], KEY)

    def test_a_background_error_is_shown_by_its_type_alone(self) -> None:
        fake = self.replays

        async def leaves_an_error(*args: Any) -> Replayed:
            async def fails() -> None:
                raise ValueError(PRIVATE)

            task = asyncio.create_task(fails())
            await asyncio.wait({task})
            del task
            gc.collect()
            return await fake(*args)

        with (
            patch.object(self, "replays", MagicMock(side_effect=leaves_an_error)),
            self.assertNoLogs("asyncio"),
        ):
            extra = ("--diagnostic", "--repeat", "1", "--spec", "beta")
            code, shown = self.command(*extra)
        self.assertEqual(code, 0)
        self.assertIn("ValueError", shown)
        self.assertNotIn("fake-sensitive", shown)


class DriverTests(FlakeTestCase):
    def test_a_replay_has_a_driver_of_its_own_and_no_healer_or_verifier(self) -> None:
        for died in (None, PlaywrightError(PRIVATE), OSError(PRIVATE)):
            with self.subTest(died=type(died).__name__):
                driver = MagicMock(stop=AsyncMock(side_effect=died))
                started = MagicMock(start=AsyncMock(return_value=driver))
                registered, replayed = AsyncMock(), AsyncMock(return_value="ended")
                strict = MagicMock()
                with (
                    patch("run.async_playwright", lambda started=started: started),
                    patch("run.register_identity_engine", registered),
                    patch("flake.strict_replay", replayed),
                ):
                    ended = asyncio.run(flake.replay_once(strict, NO_SECRETS))
                self.assertEqual(ended, "ended")
                registered.assert_awaited_once_with(driver)
                replayed.assert_awaited_once_with(strict, driver, NO_SECRETS)
                driver.stop.assert_awaited_once()

    def test_a_slow_driver_is_in_the_wider_time_alone(self) -> None:
        async def slowly() -> MagicMock:
            await asyncio.sleep(0.05)
            return MagicMock(stop=slowly)

        replayed = AsyncMock(return_value=Replayed("passed", {}, None, 0.01))
        with (
            patch("run.async_playwright", lambda: MagicMock(start=slowly)),
            patch("run.register_identity_engine", AsyncMock()),
            patch("flake.strict_replay", replayed),
            patch.object(self, "replays", flake.replay_once),
        ):
            began = time.monotonic()
            extra = ("--diagnostic", "--repeat", "1", "--spec", "beta")
            _, report = self.ended(*extra)
            took = time.monotonic() - began
        (receipt,) = report["runs"]
        self.assertEqual(receipt["seconds"], 0.01)
        self.assertTrue(0.09 < receipt["wall_seconds"] < took, receipt)


class RealReplayTests(FlakeTestCase):
    def test_two_real_replays_of_a_loopback_page(self) -> None:
        """The command with its own replay, in Chromium."""
        server = FlagServer()
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        os.environ["CONDUIT_BENCH_PORT"] = str(server.server_address[1])
        self.roster = planned(ten_steps=("beta",))
        self.docker = cast(KeyedDocker, FlagDocker(server))
        with patch.object(self, "replays", flake.replay_once):
            extra = ("--diagnostic", "--repeat", "2", "--spec", "alpha")
            code, report = self.ended(*extra)
        self.assertEqual((code, report["stops"]), (0, []), report)
        self.assertEqual(
            [(each["kind"], each["outcome"]) for each in report["runs"]],
            [("flake", "passed")] * 2,
        )
        self.assertEqual((report["clients_built"], report["figures"]), (0, None))
        for each in report["runs"]:
            kept = self.bench.qa() / ".aqa" / "runs" / each["run_id"] / "run.json"
            document = json.loads(kept.read_text())
            self.assertEqual(document["duration_seconds"], each["seconds"])
            self.assertEqual((document["models"], each["clients_built"]), ({}, 0))
            self.assertLess(each["seconds"], each["wall_seconds"])
        self.assertEqual(server.log, ["POST /reset", "GET /", "POST /submit"] * 2)


if __name__ == "__main__":
    unittest.main()
