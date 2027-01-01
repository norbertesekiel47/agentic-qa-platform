"""Tests for run.py: the benchmark's run command (#428).

Docker, git, the model client and, but for one test, the single run are faked. A
faked run makes a real run record and prices its model calls through the real
healer's router. `AqaRunTests` makes real runs of a loopback page in Chromium.

Run: uv run pytest bench/harness/test_run.py
"""

import asyncio
import gc
import json
import os
import re
import signal
import subprocess
import sys
import threading
import unittest
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import chdir, contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from decimal import Decimal
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import IO, Any, NoReturn, cast
from unittest.mock import AsyncMock, MagicMock, patch

import flags
import langsmith
import manifest
import pilot_report
import run
import run_report
import scoring
import starts
from aqa_cli.run import _repair
from aqa_core.config import Effort, ProjectConfig
from aqa_core.model_costs import Usage
from aqa_core.model_roles import RoutedModel
from aqa_core.project import load_config
from aqa_core.spec import canonical_hash
from aqa_runner.anthropic_client import KEY_VARIABLE, AnthropicClient
from aqa_runner.chat_client import ChatClient, Reply
from aqa_runner.model_router import ModelRouter
from aqa_runner.model_turns import Spending
from aqa_runner.redaction import NO_SECRETS, Redactor
from aqa_runner.run_record import COSTS, STEPS, RunRecord
from aqa_runner.strict_replay import Replayed, StrictRun
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.tools import BaseTool
from machine import Machine
from pilot import Source
from playwright.async_api import Error as PlaywrightError
from pydantic import BaseModel
from scoring import UNANSWERED, FinishedRun, PairRuns
from test_flags import FakeDocker
from test_pilot import FlagDocker, FlagServer, case
from test_pilot_replay import ACCOUNT, BINDING, COMPILED, SECRET
from test_run_inputs import Bench

KEY = "fake-provider-key"
MODEL = "claude-sonnet-5-5"
SOURCE = Source("c" * 40, "t" * 40, False)
MOVED = SOURCE._replace(commit="d" * 40)
MACHINE = Machine("Fake 1.0", "fake64", "149.0.1.2", "Fake CPU", 12, 24)
# A million tokens cost a dollar, so a test can say what a response costs.
PRICED = {
    MODEL: {
        "capabilities": ["tools", "structured_output", "vision"],
        "input_usd_per_mtok": 1,
        "output_usd_per_mtok": 1,
    }
}
# Limits above 1,000 USD, of which two would print thousands of digits.
TOO_LARGE = ("1000.01", "1e1000000", "1e5000", "9" * 5000)
# What a run's document can hold, and no file and no line of ours may.
PRIVATE = "fake-sensitive http://fake-sensitive.test/page"
BENIGN, BUG, OTHER = "conduit-benign-001", "conduit-bug-001", "conduit-bug-002"


class ScriptedClient:
    """A model that answers each call with its next move, at the cost the test
    gives. It is its own factory, and notes the provider key each time the
    router builds a client."""

    def __init__(self, *moves: Callable[[str], AIMessage]) -> None:
        self.moves = list(moves)
        self.usd = "0.01"
        self.keys: list[str | None] = []

    def __call__(self, _model: RoutedModel, _effort: Effort | None) -> ChatClient:
        self.keys.append(os.environ.get(KEY_VARIABLE))
        return self

    async def call(
        self,
        messages: Sequence[BaseMessage],
        _tools: Sequence[BaseTool],
        _schema: type[BaseModel] | None,
    ) -> Reply:
        text = messages[-1].text
        message = self.moves.pop(0)(text) if self.moves else AIMessage(PRIVATE)
        tokens = int(Decimal(self.usd) * 1_000_000)
        usage = Usage(input_tokens=tokens, cached_input_tokens=0, output_tokens=0)
        return Reply(message, usage, refused=False, complete=True, parsed=None)


@dataclass(frozen=True)
class End:
    """How a faked run ends: its outcome; whether its one check was violated and
    whether it proposes a heal; what each of its responses costs; the error it
    raises instead, after those; whether its record could be made; and what its
    step journal holds, None when it wrote none."""

    outcome: str = "passed"
    violated: bool = False
    proposed: bool = False
    spends: tuple[str, ...] = ()
    error: BaseException | None = None
    recorded: bool = True
    journal: str | None = None


FOUND = End("expectation_violated", violated=True)
HEALED = End("drift_consistent", proposed=True, spends=("0.02",))
LOST = End("unreachable")


def step(seq: int, settled: str | None) -> str:
    """A line of a step journal: a completion, or an intent when `settled` is None."""
    line: dict[str, object] = {"seq": seq, "action": {"url": PRIVATE}}
    ended = {"state": "completed", "settled": settled}
    return json.dumps(line | ({"state": "intent"} if settled is None else ended)) + "\n"


class FakeRuns:
    """Stands in for one `aqa run`, ending as `ends` says for the flag that is on
    and the spec, in turn, and passing when it says nothing more."""

    def __init__(self, docker: FakeDocker, client: ScriptedClient, out: Path) -> None:
        self.docker, self.client, self.out = docker, client, out
        self.ends: dict[tuple[str, str], list[End]] = {}
        self.seen: list[tuple[str, str]] = []
        self.files: list[list[str]] = []
        self.scans: list[Redactor] = []
        self.keyed: list[bool] = []

    async def __call__(
        self, strict: StrictRun, scan: Redactor, heal: run.HealFactory
    ) -> Replayed:
        spec_id = strict.spec.frontmatter.id
        self.seen.append((self.docker.bench_flags, spec_id))
        self.scans.append(scan)
        self.keyed.append(KEY_VARIABLE in os.environ)
        ends = self.ends.get(self.seen[-1], [])
        end = ends.pop(0) if ends else End()
        document = self.document(spec_id, end)
        if not end.recorded:
            return Replayed("record_error", document, None, 0.5)
        record = RunRecord.create(strict.root).redacting(scan)
        if end.journal is not None:
            (record.path / STEPS).write_text(end.journal)
        spending = Spending(record, Decimal(1))
        healing = heal(spending)
        # No run that acted leaves an empty record.
        (record.path / "run.json").write_text("{}")
        self.files.append(sorted(path.name for path in (self.out / "runs").iterdir()))
        for usd in end.spends:
            self.client.usd = usd
            role, asked = healing.roles[0], [HumanMessage(PRIVATE)]
            await healing.router.call(role, "heal", asked, spend=spending.spend())
        if end.error is not None:
            raise end.error
        return Replayed(cast(Any, end.outcome), document, record.path, 2.5)

    def document(self, spec_id: str, end: End) -> Mapping[str, object]:
        verdict = "expectation_violated" if end.violated else "pass"
        return {
            "mode": "run",
            "spec_id": spec_id,
            "outcome": end.outcome,
            "reasons": [PRIVATE],
            "verdicts": [{"assertion": "a0", "verdict": verdict, "reason": PRIVATE}],
            "heal_proposal": {"id": PRIVATE} if end.proposed else None,
        }


class KeyedDocker(FakeDocker):
    """Notes whether the provider key was set at any call, and runs `on_up`
    after each switch's `up`, given the flags it set."""

    def __init__(self) -> None:
        super().__init__()
        self.keyed: list[bool] = []
        self.on_up: Callable[[str], None] = lambda _flags: None

    def compose(self, *args: Any, **kwargs: Any) -> str:
        self.keyed.append(KEY_VARIABLE in os.environ)
        answer = super().compose(*args, **kwargs)
        if args[1][0] == "up":
            self.on_up(self.bench_flags)
        return answer


def raising(error: BaseException) -> Callable[..., NoReturn]:
    def fails(*_: object) -> NoReturn:
        raise error

    return fails


def ctrl_c(error: Exception) -> Callable[..., NoReturn]:
    """A Ctrl-C, and the `error` of a child process that died of it too."""

    def fails(*_: object) -> NoReturn:
        signal.raise_signal(signal.SIGINT)
        raise error

    return fails


@contextmanager
def forcing() -> Iterator[list[int]]:
    """The inode of each file and folder that is forced to disk, in order."""
    forced: list[int] = []
    force = os.fsync

    def noting(handle: int) -> None:
        force(handle)
        forced.append(os.fstat(handle).st_ino)

    with patch("os.fsync", noting):
        yield forced


def writing(name: str, act: Callable[[Path], object]) -> Any:
    """`act` on the path of each file `name` that a command writes, just before."""
    real = pilot_report.write_once

    def write(path: Path, document: Mapping[str, object]) -> None:
        if path.name == name:
            act(path)
        real(path, document)

    return patch("run.write_once", write)


def torn(name: str, *errors: BaseException) -> Any:
    """Half of the file `name` is written before each of `errors` in turn, and all
    of it after them."""
    left = list(errors)

    def half(path: Path) -> None:
        if left:
            path.write_text("{")
            raise left.pop(0)

    return writing(name, half)


class RunTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.bench = Bench(self)
        self.bench.config["models"] = PRICED
        os.environ[KEY_VARIABLE] = KEY
        # Nothing here has to outlive a power cut, and asking the drive takes a while.
        self.enterContext(patch("starts.fcntl", SimpleNamespace()))
        # What each read of the source finds, or a function that raises instead.
        self.sources: list[Source | Callable[[], NoReturn]] = []
        self.source_keyed: list[bool] = []
        self.app = "conduit"
        self.fresh("out")
        # A router switches LangSmith's tracing off for the whole process.
        self.addCleanup(langsmith.configure, enabled=None, client=None)

    def fresh(self, name: str) -> None:
        """A new `--out`, on a stack and a model nothing has touched."""
        self.out = self.bench.root / name
        self.docker, self.client = KeyedDocker(), ScriptedClient()
        self.runs = FakeRuns(self.docker, self.client, self.out)

    def source(self, _root: Path, _out: Path) -> Source:
        """The next of `sources`, then the source as it was."""
        self.source_keyed.append(KEY_VARIABLE in os.environ)
        found = self.sources.pop(0) if self.sources else SOURCE
        return found if isinstance(found, Source) else found()

    def command(
        self, *extra: str, limit: str | None = "5", split: str | None = "dev"
    ) -> tuple[int, str]:
        self.bench.save()
        argv = ["--root", str(self.bench.root), self.app, "--out", str(self.out)]
        argv += [] if limit is None else ["--max-usd", limit]
        argv += [] if split is None else ["--split", split]
        shown = StringIO()
        with redirect_stdout(shown), redirect_stderr(shown):
            try:
                code = run.main(
                    [*argv, *extra],
                    self.docker,
                    self.source,
                    self.client,
                    self.runs,
                    machine=lambda: MACHINE,
                )
            except SystemExit as error:  # argparse refuses this way
                code = cast(int, error.code)
        return code, shown.getvalue()

    def ended(self, *extra: str, limit: str = "5") -> tuple[int, Any]:
        code, shown = self.command(*extra, limit=limit)
        self.assertTrue((self.out / "report.json").exists(), shown)
        return code, self.document("report.json")

    def document(self, name: str) -> Any:
        return json.loads((self.out / name).read_text())

    def receipts(self) -> list[Any]:
        paths = sorted((self.out / "runs").iterdir())
        kept = [path for path in paths if not path.name.endswith(".started.json")]
        return [json.loads(path.read_text()) for path in kept]

    def ups(self) -> list[str]:
        return [env["BENCH_FLAGS"] for _, env in self.docker.up_calls()]

    def scored(self) -> dict[tuple[str | None, str], Any]:
        pairs = self.document("report.json")["pairs"]
        return {(each["case"], each["spec"]): each["score"] for each in pairs}


class FullRunTests(RunTestCase):
    def test_a_full_run_ends_scored_with_one_receipt_a_run(self) -> None:
        self.runs.ends = {
            ("ben1", "alpha"): [HEALED],
            ("bug1", "alpha"): [LOST, FOUND],
            ("bug1", "beta"): [FOUND],
        }
        code, report = self.ended()
        self.assertEqual((code, report["completed"], report["stops"]), (0, True, []))
        both = ["alpha", "beta"]
        order = [(flag, spec) for flag in ("", "ben1", "bug1", "bug2") for spec in both]
        self.assertEqual(self.runs.seen, [*order[:5], *order[4:]])
        self.assertEqual(self.ups(), ["", "ben1", "bug1", "bug2", ""])
        builds = [args for _, args, _ in self.docker.calls if args[0] == "build"]
        self.assertEqual((len(builds), self.docker.calls[0][1]), (1, builds[0]))

        receipts = self.receipts()
        self.assertEqual([each["number"] for each in receipts], list(range(1, 10)))
        self.assertEqual(report["runs"], receipts)
        states = [(each["case"], each["spec"], each["attempt"]) for each in receipts]
        self.assertEqual(
            states[2:7],
            [
                (BENIGN, "alpha", 1),
                (BENIGN, "beta", 1),
                (BUG, "alpha", 1),
                (BUG, "alpha", 2),
                (BUG, "beta", 1),
            ],
        )
        switched = [each["switch_seconds"] is not None for each in receipts]
        self.assertEqual(
            [number for number, first in enumerate(switched, 1) if first], [1, 3, 5, 8]
        )
        self.assertEqual(self.document("plan.json"), self.planned(report))
        self.assertEqual((report["spent_usd"], report["unfinished"]), ("0.02", None))
        self.assertEqual(report["exit"], 0)
        self.assertGreaterEqual(report["switched_back_seconds"], 0)

    def planned(self, report: dict[str, Any]) -> dict[str, Any]:
        """The fields `report.json` copies from the plan."""
        added = {
            *("runs", "unfinished", "pairs", "scores", "spent_usd", "completed"),
            *("stops", "source_unchanged", "switched_back_seconds", "exit"),
            *("commands", "ended_at"),
        }
        self.assertLessEqual(added, report.keys())
        return {name: value for name, value in report.items() if name not in added}

    def test_the_report_says_where_when_and_by_what_command_it_was_made(self) -> None:
        typed = ["bench/harness/run.py", "conduit", "--split", "dev"]
        typed += ["--out", "out dir/x", "--max-usd", "5"]
        before, root = datetime.now(UTC).replace(microsecond=0), str(self.bench.root)
        with (
            patch("sys.argv", [*typed, "--root", root]),
            redirect_stdout(StringIO()),
            chdir(root),
        ):
            self.bench.save()
            fakes = (self.docker, self.source, self.client, self.runs)
            self.runs.out = self.out = Path("out dir/x")
            self.assertEqual(run.main(None, *fakes, machine=lambda: MACHINE), 0)
            report = self.document("report.json")
        self.assertEqual(
            report["commands"],
            [f"{' '.join(typed[:4])} --out 'out dir/x' --max-usd 5 --root {root}"],
        )
        self.assertRegex(report["ended_at"], r"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
        ended = datetime.fromisoformat(report["ended_at"])
        self.assertTrue(before <= ended <= datetime.now(UTC))
        self.assertEqual(report["machine"], MACHINE._asdict())
        self.assertEqual(report["freeze"], {"split": None, "content": None})
        self.assertIsNone(report["rerun_reason"])

    def test_the_scores_are_what_score_gives_for_the_receipts(self) -> None:
        self.runs.ends = {
            ("ben1", "alpha"): [HEALED],
            ("ben1", "beta"): [LOST, LOST],
            ("bug1", "alpha"): [LOST, FOUND],
            ("bug2", "alpha"): [FOUND],
        }
        _, report = self.ended()
        cases = manifest.load(self.bench.root).cases
        dev = [cases[case_id] for case_id in (BENIGN, BUG, OTHER)]
        found = scoring.score(
            "conduit", dev, self.pairs(report["runs"]), model_checked=("twin",)
        )
        self.assertEqual((len(found.bugs), len(found.repeated)), (2, 2))
        scores = report["scores"]
        self.assertEqual(scores["repeated"], [[BENIGN, "beta"], [BUG, "alpha"]])
        for name in ("bugs", "benign", "unscored", "unanswered", "clean"):
            records = json.loads(json.dumps(getattr(found, name), default=vars))
            self.assertEqual(scores[name], records, name)
        self.assertEqual(scores["model_checked"], [[BUG, "twin"]])

    def pairs(self, receipts: list[Any]) -> list[PairRuns]:
        """The pairs that receipts alone give back, as #374 will read them."""
        found: dict[tuple[str | None, str], list[FinishedRun]] = {}
        for each in receipts:
            values = {field.name: each[field.name] for field in fields(FinishedRun)}
            for name in ("failed_expectations", "violated_invariants"):
                values[name] = frozenset(values[name])
            found.setdefault((each["case"], each["spec"]), []).append(
                FinishedRun(**values)
            )
        return [PairRuns(case_id, tuple(runs)) for (case_id, _), runs in found.items()]

    def test_every_pair_is_listed_with_its_score_and_a_twins_rows_with_no_runs(
        self,
    ) -> None:
        self.runs.ends = {
            ("", "beta"): [FOUND],
            ("ben1", "alpha"): [HEALED],
            ("ben1", "beta"): [LOST, LOST],
            ("bug1", "alpha"): [FOUND],
        }
        _, report = self.ended()
        self.assertEqual(
            self.scored(),
            {
                (None, "alpha"): {"kind": "clean", "finding": False},
                (None, "beta"): {"kind": "clean", "finding": True},
                (BENIGN, "alpha"): {"kind": "benign", "healed": True},
                (BENIGN, "beta"): {"kind": "unanswered"},
                (BUG, "twin"): {"kind": "model_checked"},
                (BUG, "alpha"): {
                    "kind": "bug",
                    "detected": True,
                    "invariants_only": False,
                    "exact_match": True,
                },
                (BUG, "beta"): {"kind": "unscored", "finding": False},
                (OTHER, "alpha"): {"kind": "unscored", "finding": False},
                (OTHER, "beta"): {
                    "kind": "bug",
                    "detected": False,
                    "invariants_only": False,
                    "exact_match": False,
                },
            },
        )
        numbers = {
            (each["case"], each["spec"]): each["runs"] for each in report["pairs"]
        }
        self.assertEqual((numbers[BENIGN, "beta"], numbers[BUG, "twin"]), ([4, 5], []))
        self.assertEqual(report["specs"]["model_checked"], ["twin"])
        self.assertNotIn("twin", {spec for _, spec in self.runs.seen})

    def test_a_test_split_flag_is_never_switched_and_its_case_is_refused(self) -> None:
        self.assertEqual(self.bench.cases["conduit-bug-003"]["split"], "test")
        code, _ = self.command()
        self.assertEqual(code, 0)
        for _, _, env in self.docker.calls:
            self.assertNotIn("tst1", env.get("BENCH_FLAGS", ""))
        self.fresh("named")
        code, shown = self.command("--case", "conduit-bug-003")
        self.assertEqual((code, self.docker.calls), (2, []))
        self.assertIn("conduit-bug-003: not a dev case of conduit", shown)

    def test_another_apps_cases_and_specs_reach_neither_docker_nor_the_scores(
        self,
    ) -> None:
        self.bench.add_medusa()
        code, report = self.ended()
        self.assertEqual(code, 0)
        self.assertEqual({app for app, _, _ in self.docker.calls}, {"conduit"})
        self.assertNotIn("med1", self.ups())
        self.assertEqual(
            {each["app"] for each in report["scores"]["bugs"]}, {"conduit"}
        )
        self.assertNotIn("medusa", json.dumps(report))
        # Every record is in Conduit's own project, not the other `alpha`'s.
        self.assertFalse((self.bench.qa("medusa") / ".aqa").exists())

    def test_a_narrowed_run_is_partial_with_pair_scores_alone(self) -> None:
        self.runs.ends = {("ben1", "alpha"): [HEALED]}
        code, report = self.ended("--case", BENIGN, "--spec", "alpha")
        self.assertEqual(
            (code, report["partial"], report["completed"]), (0, True, True)
        )
        self.assertEqual(self.runs.seen, [("", "alpha"), ("ben1", "alpha")])
        self.assertIsNone(report["scores"])
        self.assertEqual(
            self.scored()[BENIGN, "alpha"], {"kind": "benign", "healed": True}
        )
        self.assertEqual(report["cases"]["omitted"], [BUG, OTHER])

    def test_a_line_is_printed_for_each_finished_run(self) -> None:
        self.runs.ends = {("ben1", "alpha"): [HEALED]}
        _, shown = self.command("--case", BENIGN, "--spec", "alpha")
        self.assertIn("clean  alpha  passed  2.5 s  0 USD\n", shown)
        self.assertIn(f"{BENIGN}  alpha  drift_consistent  2.5 s  0.02 USD\n", shown)
        self.assertRegex(shown, r"worst case 0\.6 USD, expected limit 0\.3 USD")

    def test_nothing_a_run_showed_leaves_its_record(self) -> None:
        self.runs.ends = {
            ("", "alpha"): [End("unreachable", spends=("0.01",)), HEALED],
            ("ben1", "alpha"): [End(spends=("0.01",), error=RuntimeError(PRIVATE))],
        }
        code, shown = self.command()
        self.assertEqual(code, 3)
        files = [path for path in self.out.rglob("*") if path.is_file()]
        self.assertEqual(len(files), 10, [path.name for path in files])
        written = shown + "".join(path.read_text() for path in files)
        for private in ("fake-sensitive", "http", KEY):
            self.assertNotIn(private, written)

    def test_every_run_scans_with_every_selected_specs_secrets(self) -> None:
        self.bench.config["secrets"] = BINDING
        self.bench.specs["beta"]["preconditions"]["account"] = ACCOUNT
        os.environ.update(SECRET)
        self.command("--case", BENIGN)
        found = [
            scan.finds(SECRET["AQA_SECRET_TEST_PASSWORD"]) for scan in self.runs.scans
        ]
        self.assertEqual(found, [True] * 4)


class RepeatTests(RunTestCase):
    def test_each_ending_that_gave_no_answer_is_repeated_once(self) -> None:
        for outcome in sorted(UNANSWERED):
            with self.subTest(outcome):
                self.fresh(outcome)
                self.runs.ends = {("ben1", "alpha"): [End(outcome), HEALED]}
                code, _ = self.ended("--case", BENIGN, "--spec", "alpha")
                self.assertEqual((code, len(self.runs.seen)), (0, 3))
                clean, first, second = self.receipts()
                self.assertEqual((clean["repeats"], first["repeats"]), (None, None))
                self.assertEqual(second["repeats"], {"number": 2, "outcome": outcome})
                self.assertEqual(second["switch_seconds"], None)
                self.assertEqual((first["attempt"], second["attempt"]), (1, 2))

    def test_an_answered_run_is_never_repeated(self) -> None:
        for outcome in sorted(scoring.ANSWERED):
            with self.subTest(outcome):
                self.fresh(outcome)
                self.runs.ends = {("ben1", "alpha"): [End(outcome)]}
                self.ended("--case", BENIGN, "--spec", "alpha")
                self.assertEqual(len(self.runs.seen), 2)

    def test_two_unanswered_runs_under_a_case_are_a_miss_and_the_command_goes_on(
        self,
    ) -> None:
        self.runs.ends = {("ben1", "alpha"): [LOST, LOST]}
        code, report = self.ended()
        self.assertEqual((code, report["completed"], len(report["runs"])), (0, True, 9))
        self.assertEqual(
            self.scored()[BENIGN, "alpha"], {"kind": "benign", "healed": False}
        )

    def test_two_unanswered_clean_runs_stop_before_any_case(self) -> None:
        self.runs.ends = {("", "alpha"): [LOST, LOST]}
        code, report = self.ended()
        self.assertEqual((code, self.ups(), len(self.runs.seen)), (3, [""], 2))
        self.assertEqual(report["stops"], [{"after_run": 2, "why": "clean_unanswered"}])
        self.assertEqual(self.scored(), {(None, "alpha"): {"kind": "unanswered"}})

    def test_a_run_whose_record_could_not_be_made_has_no_start_mark(self) -> None:
        unmade = End("record_error", recorded=False)
        self.runs.ends = {("ben1", "alpha"): [unmade]}
        code, _ = self.ended("--case", BENIGN, "--spec", "alpha")
        self.assertEqual(code, 0)
        self.assertEqual(
            [each["run_id"] is None for each in self.receipts()], [False, True, False]
        )
        self.assertEqual(
            sorted(path.name for path in (self.out / "runs").glob("*.started.json")),
            ["0001.started.json", "0003.started.json"],
        )


class MoneyTests(RunTestCase):
    def test_a_worst_case_above_the_limit_refuses_nothing(self) -> None:
        code, report = self.ended(limit="0.30")
        self.assertEqual((code, report["money"]["worst_case_usd"]), (0, "2.4"))
        self.assertEqual(report["money"]["max_usd"], "0.3")

    def test_a_limit_of_1000_dollars_is_the_largest(self) -> None:
        code, report = self.ended(limit="1000")
        self.assertEqual((code, report["money"]["max_usd"]), (0, "1000"))

    def test_a_limit_typed_with_thousands_of_digits_prints_as_a_short_one(self) -> None:
        typed = f"5.{'0' * 5000}1"
        code, shown = self.command(limit=typed)
        self.assertEqual(code, 0)
        self.assertIn("stops at --max-usd 5 USD\n", shown)
        self.assertLess(max(len(line) for line in shown.splitlines()), 1000)
        self.assertIn(typed, self.document("commands/0001.json")["command"])

    def test_the_command_stops_before_the_run_that_would_not_fit(self) -> None:
        """0.05 spent and 0.30 to come pass 0.34, and 0.34 alone would not."""
        self.runs.ends = {("", "alpha"): [End(spends=("0.02", "0.03"))]}
        code, report = self.ended(limit="0.34")
        self.assertEqual((code, len(self.runs.seen)), (3, 1))
        self.assertEqual(report["stops"], [{"after_run": 1, "why": "spend_limit"}])
        self.assertEqual((report["spent_usd"], report["completed"]), ("0.05", False))
        self.assertEqual(report["switched_back_seconds"], None)
        self.assertEqual(self.ups(), [""])

    def test_a_run_that_just_fits_starts(self) -> None:
        self.runs.ends = {("", "alpha"): [End(spends=("0.05",))]}
        code, _ = self.ended("--case", BENIGN, "--spec", "alpha", limit="0.35")
        self.assertEqual((code, len(self.runs.seen)), (0, 2))

    def test_an_unanswered_runs_spending_counts_before_its_repeat(self) -> None:
        self.runs.ends = {("", "alpha"): [End("no_response", spends=("0.05",))]}
        code, report = self.ended(limit="0.34")
        self.assertEqual((code, len(self.runs.seen)), (3, 1))
        self.assertEqual(report["stops"], [{"after_run": 1, "why": "spend_limit"}])
        self.assertEqual((report["spent_usd"], report["pairs"]), ("0.05", []))

    def test_the_limit_is_checked_before_a_case_is_switched_on(self) -> None:
        self.runs.ends = {("", "beta"): [End(spends=("0.05",))]}
        code, report = self.ended(limit="0.34")
        self.assertEqual((code, self.ups(), len(self.runs.seen)), (3, [""], 2))
        self.assertEqual(report["stops"], [{"after_run": 2, "why": "spend_limit"}])

    def test_a_case_that_was_never_switched_on_has_no_pair(self) -> None:
        """Not even that of its row on a twin, which no run is made for."""
        self.runs.ends = {("ben1", "beta"): [End(spends=("0.05",))]}
        code, report = self.ended(limit="0.34")
        self.assertEqual((code, self.ups()), (3, ["", "ben1"]))
        self.assertEqual(report["stops"], [{"after_run": 4, "why": "spend_limit"}])
        listed = [(each["case"], each["spec"]) for each in report["pairs"]]
        specs = ("alpha", "beta")
        self.assertEqual(listed, [(case, s) for case in (None, BENIGN) for s in specs])


class ReceiptTests(RunTestCase):
    def test_a_start_mark_comes_first_and_a_receipt_before_the_next_run(self) -> None:
        self.command("--case", BENIGN, "--spec", "alpha")
        first = ["0001.started.json"]
        then = ["0001.json", *first, "0002.started.json"]
        self.assertEqual(self.runs.files, [first, then])
        for each in self.receipts():
            mark = self.document(f"runs/{each['number']:04}.started.json")
            self.assertEqual(mark, {name: each[name] for name in mark})
            record = self.bench.qa() / ".aqa" / "runs" / mark["run_id"]
            self.assertTrue(record.is_dir())

    def test_the_plan_each_mark_and_each_receipt_are_forced_to_disk(self) -> None:
        """So a power cut can't lose the mark of a run that spent (#430)."""
        forced: set[int] = set()
        force = os.fsync

        def noting(handle: int) -> None:
            forced.add(os.fstat(handle).st_ino)
            force(handle)

        with patch("run.os.fsync", noting):
            self.command("--case", BENIGN, "--spec", "alpha")
        kept = [self.out, *self.out.rglob("*")]
        self.assertEqual(len(kept), 10)
        for path in kept:
            if path.name != "report.json":
                self.assertIn(path.stat().st_ino, forced, path.name)

    def test_every_receipts_digest_is_recomputed_from_its_file(self) -> None:
        self.runs.ends = {("ben1", "alpha"): [HEALED]}
        self.command()
        receipts = self.receipts()
        self.assertEqual(len(receipts), 8)
        for each in receipts:
            digest = each.pop("digest")
            self.assertEqual(canonical_hash(each), digest)
            self.assertNotEqual(canonical_hash(each | {"outcome": "changed"}), digest)

    def test_a_receipts_calls_are_the_run_records_own_lines(self) -> None:
        self.runs.ends = {("", "alpha"): [End(spends=("0.01", "0.02"))]}
        self.command("--spec", "alpha")
        first = self.receipts()[0]
        record = self.bench.qa() / ".aqa" / "runs" / first["run_id"]
        lines = (record / COSTS).read_text().splitlines()
        self.assertEqual(first["calls"], [json.loads(line) for line in lines])
        self.assertEqual(
            [each["cost_usd"] for each in first["calls"]], ["0.01", "0.02"]
        )


class CommandTests(RunTestCase):
    def test_the_command_is_kept_before_the_plan_and_the_first_docker_call(
        self,
    ) -> None:
        """So a killed command's line is known (#430)."""
        kept: list[bool] = []
        path = self.out / "commands" / "0001.json"
        with forcing() as forced:

            def built(*args: Any, **kwargs: Any) -> str:
                kept.append(path.stat().st_ino in forced)
                return KeyedDocker.compose(self.docker, *args, **kwargs)

            def planned(_: Path) -> None:
                kept.append(path.stat().st_ino in forced)

            with (
                patch.object(self.docker, "compose", built),
                writing("plan.json", planned),
            ):
                code, report = self.ended("--case", BENIGN, "--spec", "alpha")
        self.assertEqual((code, set(kept)), (0, {True}))
        self.assertGreater(len(kept), 2)
        (typed,) = report["commands"]
        self.assertIn(f" --out {self.out} --max-usd 5 ", typed)
        self.assertEqual(
            self.document("commands/0001.json"), run_report.command(1, typed, None)
        )

    def test_a_runs_record_is_forced_before_its_mark_is_written(self) -> None:
        """Or a power cut could leave a mark that leads nowhere."""
        records = self.bench.qa() / ".aqa" / "runs"
        for number in (1, 2):
            with self.subTest(number), forcing() as forced:
                self.fresh(f"forced-{number}")
                seen: list[bool] = []

                def marking(
                    _: Path, seen: list[bool] = seen, forced: list[int] = forced
                ) -> None:
                    (newest, *_older) = sorted(records.iterdir(), reverse=True)
                    seen.append(newest.stat().st_ino in forced)

                with writing(f"{number:04}.started.json", marking):
                    self.command("--case", BENIGN, "--spec", "alpha")
                self.assertEqual(seen, [True])


class JournalTests(RunTestCase):
    def test_a_run_is_judged_with_its_own_step_journal(self) -> None:
        """A page still busy when settling gave up is no exact match."""
        idle, busy = step(0, None) + step(0, "idle"), step(0, None) + step(0, "timeout")
        for journal, settled in ((idle, True), (busy, False)):
            with self.subTest(settled=settled):
                self.fresh(f"settled-{settled}")
                found = End("expectation_violated", violated=True, journal=journal)
                self.runs.ends = {("", "alpha"): [End(journal=idle)]}
                self.runs.ends["bug1", "alpha"] = [found]
                _, shown = self.command("--case", BUG, "--spec", "alpha")
                clean, planted = self.receipts()
                self.assertEqual(
                    (clean["settled"], planted["settled"]), (True, settled)
                )
                score = self.scored()[BUG, "alpha"]
                self.assertEqual(
                    (score["detected"], score["exact_match"]), (True, settled)
                )
                written = (self.out / "report.json").read_text()
                self.assertNotIn("fake-sensitive", shown + written)

    def test_a_repeat_and_its_first_run_keep_their_own_journals(self) -> None:
        """A journal doesn't name its run, so the scorer can't notice a swap."""
        idle, busy = step(0, "idle"), step(0, "timeout")
        for first, second in ((idle, busy), (busy, idle)):
            with self.subTest(settled=(first == idle, second == idle)):
                self.fresh(f"first-{first == idle}")
                self.runs.ends["bug1", "alpha"] = [
                    End("unreachable", journal=first),
                    End("expectation_violated", violated=True, journal=second),
                ]
                self.command("--case", BUG, "--spec", "alpha")
                ran = [each for each in self.receipts() if each["case"] == BUG]
                self.assertEqual(
                    [(each["attempt"], each["settled"]) for each in ran],
                    [(1, first == idle), (2, second == idle)],
                )
                exact = self.scored()[BUG, "alpha"]["exact_match"]
                self.assertEqual(exact, second == idle)

    def test_a_run_whose_evidence_is_refused_keeps_its_receipt_and_its_cost(
        self,
    ) -> None:
        for name, journal in (
            ("a step that completes twice", step(0, "idle") * 2),
            ("a line that is no JSON", PRIVATE + "\n"),
        ):
            with self.subTest(name):
                self.fresh(name.replace(" ", "-"))
                refused = End(spends=("0.02",), journal=journal)
                self.runs.ends = {("", "beta"): [refused]}
                code, report = self.ended()
                self.assertEqual(
                    (code, report["stops"], report["spent_usd"]),
                    (3, [{"after_run": 2, "why": "unexpected"}], "0.02"),
                )
                kept = self.receipts()[1]
                self.assertEqual(
                    (report["runs"][1], report["unfinished"]), (kept, None)
                )
                mark = self.document("runs/0002.started.json")
                self.assertEqual(kept | mark, kept)
                shown = {each.name: kept[each.name] for each in fields(FinishedRun)}
                self.assertEqual(set(shown.values()), {None})
                self.assertEqual([each["cost_usd"] for each in kept["calls"]], ["0.02"])
                digest = kept.pop("digest")
                self.assertEqual(canonical_hash(kept), digest)
                self.assertEqual(len(report["pairs"]), 1)

    def test_a_journal_that_is_missing_or_cut_short_stops_nothing(self) -> None:
        """A record that takes no more lines can leave half a line."""
        for name, journal in (
            ("none", None),
            ("empty", ""),
            ("cut", step(0, None)[:9]),
        ):
            with self.subTest(name):
                self.fresh(name)
                broken = End("record_error", journal=journal)
                self.runs.ends = {("", "alpha"): [broken]}
                code, report = self.ended("--case", BENIGN, "--spec", "alpha")
                self.assertEqual((code, len(report["runs"])), (0, 3))


class EndingTests(RunTestCase):
    def stopped(self, *extra: str) -> tuple[int, list[tuple[int, str]], Any]:
        code, report = self.ended(*extra)
        stops = [(each["after_run"], each["why"]) for each in report["stops"]]
        self.assertEqual(report["exit"], code)
        return code, stops, report

    def test_an_interrupted_run_keeps_its_mark_and_its_cost(self) -> None:
        cut = End(spends=("0.04",), error=asyncio.CancelledError())
        self.runs.ends = {("", "alpha"): [End(spends=("0.01",))], ("", "beta"): [cut]}
        code, stops, report = self.stopped()
        self.assertEqual((code, stops), (130, [(1, "interrupted")]))
        self.assertTrue((self.out / "runs" / "0002.started.json").exists())
        self.assertFalse((self.out / "runs" / "0002.json").exists())
        unfinished = report["unfinished"]
        mark = {name: v for name, v in unfinished.items() if name != "calls"}
        self.assertEqual(mark, self.document("runs/0002.started.json"))
        self.assertEqual([each["cost_usd"] for each in unfinished["calls"]], ["0.04"])
        self.assertEqual((report["spent_usd"], self.ups()), ("0.05", [""]))
        self.assertIsNone(report["scores"])

    def test_a_ctrl_c_ends_the_command_wherever_it_lands(self) -> None:
        """Docker and git die of the same Ctrl-C, before the task is cancelled."""
        died = flags.FlagError(PRIVATE)
        git = subprocess.CalledProcessError(-2, PRIVATE)

        def survived(_flags: str) -> None:
            signal.raise_signal(signal.SIGINT)

        def at(runs: int, act: Callable[[str], None]) -> Callable[[str], None]:
            return lambda on: act(on) if len(self.runs.seen) == runs else None

        before_the_case = [(2, "interrupted")]
        switches: dict[str, tuple[Callable[[str], None], list[tuple[int, str]]]] = {
            "a first switch that fails": (at(0, ctrl_c(died)), [(0, "interrupted")]),
            "a switch that fails": (at(2, ctrl_c(died)), before_the_case),
            "a switch that works": (at(2, survived), before_the_case),
            "the switch back": (at(8, ctrl_c(died)), []),
        }
        for name, (on_up, wanted) in switches.items():
            with self.subTest(name):
                self.fresh(name.replace(" ", "-"))
                self.docker.on_up = on_up
                code, stops, report = self.stopped()
                self.assertEqual((code, stops), (130, wanted))
                self.assertEqual(report["completed"], not wanted)
                self.assertIsNone(report["switched_back_seconds"])
        reads = {"git before a case": (1, before_the_case), "git at the end": (4, [])}
        for name, (reads_before, wanted) in reads.items():
            with self.subTest(name):
                self.fresh(name.replace(" ", "-"))
                self.sources = [*[SOURCE] * reads_before, ctrl_c(git)]
                code, stops, report = self.stopped()
                self.assertEqual((code, stops), (130, wanted))
                self.assertEqual(report["completed"], not wanted)

    def test_a_run_that_ends_as_the_ctrl_c_lands_is_no_result(self) -> None:
        """The driver and Chromium die of the same Ctrl-C, so what it returned
        may be the interrupt's doing."""

        fake = self.runs

        async def spoiled(*args: Any) -> Replayed:
            ended = await fake(*args)
            signal.raise_signal(signal.SIGINT)
            return ended

        with patch.object(self, "runs", MagicMock(side_effect=spoiled)):
            code, stops, report = self.stopped()
        self.assertEqual((code, stops), (130, [(0, "interrupted")]))
        self.assertEqual((report["runs"], report["unfinished"]["number"]), ([], 1))

    def test_a_second_ctrl_c_still_writes_the_report(self) -> None:
        self.runs.ends = {("", "alpha"): [End(error=KeyboardInterrupt())]}
        code, stops, report = self.stopped()
        self.assertEqual((code, stops), (130, [(0, "interrupted")]))
        self.assertEqual(report["unfinished"]["number"], 1)

    def test_an_error_stops_the_command_and_keeps_the_run_under_way(self) -> None:
        for error in (RuntimeError(PRIVATE), SystemExit(PRIVATE)):
            with self.subTest(type(error).__name__):
                self.fresh(type(error).__name__)
                self.runs.ends = {
                    ("ben1", "alpha"): [End(spends=("0.01",), error=error)]
                }
                code, stops, report = self.stopped()
                self.assertEqual((code, stops), (3, [(2, "unexpected")]))
                self.assertEqual(report["unfinished"]["number"], 3)
                self.assertEqual(
                    (report["spent_usd"], self.ups()), ("0.01", ["", "ben1"])
                )

    def test_a_failed_switch_stops_before_its_runs(self) -> None:
        def fails(flags_on: str) -> None:
            if flags_on == "ben1":
                raise flags.FlagError(PRIVATE)

        self.docker.on_up = fails
        code, stops, report = self.stopped()
        self.assertEqual((code, stops), (3, [(2, "switch_failed")]))
        self.assertEqual((len(self.runs.seen), report["scores"]), (2, None))
        self.assertNotIn(BENIGN, {each["case"] for each in report["pairs"]})

    def test_a_failed_switch_back_completes_but_exits_3(self) -> None:
        def fails(_flags: str) -> None:
            if len(self.runs.seen) == 8:
                raise flags.FlagError(PRIVATE)

        self.docker.on_up = fails
        code, stops, report = self.stopped()
        self.assertEqual((code, stops, report["completed"]), (3, [], True))
        self.assertIsNone(report["switched_back_seconds"])
        self.assertIsNotNone(report["scores"])

    def test_a_changed_source_stops_before_the_next_switch(self) -> None:
        self.sources = [SOURCE, SOURCE, MOVED]
        code, stops, report = self.stopped()
        self.assertEqual((code, stops), (3, [(4, "source_changed")]))
        self.assertEqual(
            (self.ups(), report["source_unchanged"]), (["", "ben1"], False)
        )

    def test_a_source_that_changed_or_cannot_be_read_at_the_end_exits_3(self) -> None:
        for name, last in (("changed", MOVED), ("unread", raising(OSError(PRIVATE)))):
            with self.subTest(name):
                self.fresh(name)
                self.sources = [*[SOURCE] * 4, last]
                code, stops, report = self.stopped()
                self.assertEqual((code, stops, report["completed"]), (3, [], True))
                self.assertFalse(report["source_unchanged"])
                self.assertEqual(self.ups()[-1], "")

    def test_a_miss_leaves_exit_0(self) -> None:
        self.runs.ends = {("", "alpha"): [FOUND], ("ben1", "beta"): [FOUND]}
        code, _, report = self.stopped()
        self.assertEqual((code, report["completed"]), (0, True))
        self.assertFalse(any(each["score"].get("healed") for each in report["pairs"]))

    def broken(self, name: str) -> Any:
        """Writing the file `name` fails, as a full disk makes it."""
        real = pilot_report.write_once

        def write(path: Path, document: Mapping[str, object]) -> None:
            if path.name == name:
                raise OSError(PRIVATE)
            real(path, document)

        return patch("run.write_once", write)

    def test_evidence_that_cannot_be_written_stops_the_command(self) -> None:
        for name, number in (("0002.started.json", None), ("0002.json", 2)):
            with self.subTest(name), self.broken(name):
                self.fresh(name)
                self.runs.ends = {("", "beta"): [End(spends=("0.01",))]}
                code, stops, report = self.stopped()
                self.assertEqual((code, stops), (3, [(1, "unexpected")]))
                left = report["unfinished"]
                self.assertEqual(left and left["number"], number)
                self.assertEqual(report["spent_usd"], "0" if number is None else "0.01")

    def test_a_report_that_cannot_be_written_is_said_in_fixed_words(self) -> None:
        line = "error: report.json couldn't be written\n"
        with self.broken("report.json"):
            code, shown = self.command()
            self.assertEqual((code, shown.endswith(line)), (3, True), shown)
            self.assertNotIn("fake-sensitive", shown)
            self.fresh("interrupted")
            self.runs.ends = {("", "alpha"): [End(error=asyncio.CancelledError())]}
            code, shown = self.command()
            self.assertEqual((code, shown.endswith(line)), (130, True), shown)

    def test_a_file_that_cannot_be_finished_leaves_no_half(self) -> None:
        """A receipt cut short can't be told from one that a power cut tore."""
        full = OSError(PRIVATE)
        force = starts.forced

        def unforced(path: Path) -> None:
            if path.name in ("0002.json", "report.json"):
                raise full
            force(path)

        faults = {
            "a receipt": ("0002.json", torn("0002.json", full)),
            "a report": ("report.json", torn("report.json", full)),
            "a receipt that isn't forced": (
                "0002.json",
                patch("run.starts.forced", unforced),
            ),
        }
        for what, (name, fault) in faults.items():
            with self.subTest(what), fault:
                self.fresh(what.replace(" ", "-"))
                code, _ = self.command()
                self.assertEqual(code, 3)
                left = {path.name for path in self.out.rglob("*")}
                self.assertNotIn(name, left)
                self.assertIn("0001.json", left)

    def test_a_file_that_was_there_before_is_never_removed(self) -> None:
        def theirs(_flags: str) -> None:
            (self.out / "report.json").write_text("theirs")

        self.docker.on_up = theirs
        code, shown = self.command()
        self.assertEqual(code, 3)
        self.assertIn("report.json couldn't be written", shown)
        self.assertEqual((self.out / "report.json").read_text(), "theirs")

    def test_a_second_ctrl_c_during_the_report_adds_no_stop(self) -> None:
        """The first is what stopped the command, whatever ends the reporting."""
        cut = End(error=asyncio.CancelledError())
        again = KeyboardInterrupt
        for name, ends, limit, wanted in (
            ("interrupted", {("", "beta"): [cut]}, "5", "interrupted"),
            (
                "the limit",
                {("", "alpha"): [End(spends=("0.05",))]},
                "0.34",
                "spend_limit",
            ),
        ):
            stops = [{"after_run": 1, "why": wanted}]
            with self.subTest(name, during="its making"):
                self.fresh(f"making-{wanted}")
                self.runs.ends = {key: list(value) for key, value in ends.items()}
                self.sources = [SOURCE, raising(again())]
                code, report = self.ended(limit=limit)
                self.assertEqual((code, report["stops"]), (130, stops))
                self.assertTrue(report["source_unchanged"])
            with self.subTest(name, during="its writing"):
                self.fresh(f"writing-{wanted}")
                self.runs.ends = {key: list(value) for key, value in ends.items()}
                with torn("report.json", again()):
                    code, report = self.ended(limit=limit)
                self.assertEqual((code, report["stops"]), (130, stops))

    def test_a_closed_stdout_at_the_last_line_changes_nothing(self) -> None:
        """The report is written by then, and it holds the exit code."""
        for error in (BrokenPipeError(PRIVATE), ValueError(PRIVATE)):

            def closed(*line: str, error: Exception = error, **how: Any) -> None:
                if line[0].startswith("completed"):
                    raise error
                print(*line, **how)

            with (
                self.subTest(type(error).__name__),
                patch("run.print", closed, create=True),
            ):
                self.fresh(type(error).__name__)
                code, report = self.ended()
                self.assertEqual((code, report["exit"], report["stops"]), (0, 0, []))

    def test_the_process_exits_as_the_report_says_with_its_stdout_closed(self) -> None:
        """Python flushes stdout once more as it exits, and would exit 120."""
        script = (
            "import sys, run\n"
            "sys.stdin.readline()\n"
            "run._last_line('fake line')\n"
            "sys.exit(3)\n"
        )
        with subprocess.Popen(
            [sys.executable, "-c", script],
            cwd=Path(__file__).parent,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as child:
            cast(IO[bytes], child.stdout).close()
            cast(IO[bytes], child.stdin).write(b"go on\n")
            cast(IO[bytes], child.stdin).close()
            said = cast(IO[bytes], child.stderr).read()
            self.assertEqual((child.wait(), said), (3, b""))

    def test_a_background_error_is_shown_by_its_type_alone(self) -> None:
        fake = self.runs

        async def leaves_an_error(*args: Any) -> Replayed:
            async def fails() -> None:
                raise ValueError(PRIVATE)

            task = asyncio.create_task(fails())
            await asyncio.wait({task})
            del task
            gc.collect()
            return await fake(*args)

        with (
            patch.object(self, "runs", MagicMock(side_effect=leaves_an_error)),
            self.assertNoLogs("asyncio"),
        ):
            code, shown = self.command("--spec", "alpha", "--case", BENIGN)
        self.assertEqual(code, 0)
        self.assertIn("ValueError", shown)
        self.assertNotIn("fake-sensitive", shown)


class RefusalTests(RunTestCase):
    def refused(self, *extra: str, want: int = 2, **given: str | None) -> str:
        """The one line a refusal prints, once nothing was touched."""
        code, shown = self.command(*extra, **given)
        self.assertEqual(
            (code, self.docker.calls, self.runs.seen), (want, [], []), shown
        )
        self.assertFalse(self.out.exists())
        self.assertNotIn("fake-", shown)
        return shown.splitlines()[-1]

    def test_no_provider_key(self) -> None:
        for value in (None, ""):
            with self.subTest(value=value):
                os.environ.pop(KEY_VARIABLE, None)
                if value is not None:
                    os.environ[KEY_VARIABLE] = value
                self.assertIn(KEY_VARIABLE, self.refused())
                self.assertEqual(self.source_keyed, [])
                self.assertEqual(os.environ.get(KEY_VARIABLE), value)

    def test_a_split_that_is_missing_or_is_not_dev(self) -> None:
        for split in (None, "test", "fake-split"):
            with self.subTest(split=split):
                self.assertIn("--split", self.refused(split=split))

    def test_a_limit_that_is_missing_or_no_amount(self) -> None:
        for limit in (None, "fake-amount", "", "NaN", "sNaN", "Infinity", "inf"):
            with self.subTest(limit=limit):
                self.assertIn("--max-usd", self.refused(limit=limit))

    def test_a_limit_below_one_runs_budget(self) -> None:
        for limit in ("0.29", "0", "-5"):
            with self.subTest(limit=limit):
                shown = self.refused(limit=limit)
                self.assertIn("--max-usd", shown)
                self.assertIn("heal_model_usd", shown)
        self.bench.config["budgets"] = {"heal_model_usd": 6}
        self.assertIn("--max-usd", self.refused(limit="5"))

    def test_a_limit_above_1000_dollars(self) -> None:
        for limit in TOO_LARGE:
            with self.subTest(limit[:9]):
                self.fresh(limit[:9])
                code, shown = self.command(limit=limit)
                self.assertEqual((code, self.docker.calls), (2, []))
                self.assertFalse(self.out.exists())
                self.assertRegex(shown, "error: argument --max-usd: .* at most 1000\n$")
                self.assertNotIn(limit, shown)
        self.assertEqual(self.source_keyed, [])

    def test_a_huge_limit_below_zero(self) -> None:
        shown = self.refused("--max-usd=-1e1000000", limit=None)
        self.assertRegex(shown, "^error: --max-usd: less than heal_model_usd")

    def test_a_dirty_tree(self) -> None:
        self.sources = [SOURCE._replace(dirty=True)]
        self.assertIn("uncommitted changes", self.refused())

    def test_an_out_that_exists(self) -> None:
        self.out.mkdir()
        code, shown = self.command()
        self.assertEqual((code, self.docker.calls), (2, []))
        self.assertIn(f"{self.out}: exists", shown)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_an_app_with_no_stack(self) -> None:
        self.bench.add_medusa()
        with patch.object(flags, "STACKS", {}):
            self.assertIn("conduit: no stack", self.refused())

    def test_an_app_whose_specs_have_no_compiled_script(self) -> None:
        """Medusa has had a stack since #380, but no script `aqa run` could take."""
        self.app, qa = "medusa", self.bench.qa("medusa")
        self.assertIn(self.app, flags.STACKS)
        no_project = f"error: {qa}: a QA project that doesn't load"
        self.assertEqual(self.refused(), no_project)
        qa.mkdir(parents=True)
        (qa / "config.yaml").write_text(json.dumps(self.bench.config))
        self.assertEqual(self.refused(), "error: medusa: no spec that aqa run takes")
        self.bench.uncompiled = set(self.bench.specs)
        self.bench.add_medusa()
        no_script = f"error: {qa / '.compiled' / 'alpha.json'}: invalid compiled input"
        self.assertEqual(self.refused(), no_script)

    def test_an_invalid_stack_variable(self) -> None:
        os.environ["CONDUIT_BENCH_PORT"] = "fake-port"
        self.assertIn("CONDUIT_BENCH_PORT must be", self.refused())

    def test_a_case_or_a_spec_that_cannot_be_named(self) -> None:
        named = {
            "conduit-bug-003": ("--case", "conduit-bug-003: not a dev case of conduit"),
            "conduit-bug-999": ("--case", "conduit-bug-999: not a dev case of conduit"),
            "gamma": ("--spec", "gamma: not a spec of conduit"),
            "twin": ("--spec", "twin: a model checks this spec"),
        }
        for value, (option, message) in named.items():
            with self.subTest(value):
                self.assertIn(message, self.refused(option, value))

    def test_a_spec_with_no_compiled_script(self) -> None:
        self.bench.uncompiled.add("beta")
        self.assertIn("beta.json: invalid compiled input", self.refused())

    def test_cases_that_no_run_could_score(self) -> None:
        blind = self.bench.cases[BUG]
        blind["expected"] = [row for row in blind["expected"] if row["spec"] == "twin"]
        self.assertIn(f"{BUG}: a bug whose", self.refused())
        # A narrowed run has no app-level record that the case could spoil.
        self.assertEqual(self.command("--case", BUG)[0], 0)

    def test_an_error_that_is_not_ours_is_shown_by_its_type(self) -> None:
        self.bench.cases[BUG]["flag"] = "fake-flag"
        self.assertEqual(self.refused(), "error: ManifestError")
        self.bench.cases[BUG]["flag"] = "bug1"
        self.sources = [
            raising(UnicodeDecodeError("utf-8", b"\xff", 0, 1, "fake-text"))
        ]
        self.assertEqual(self.refused(), "error: UnicodeDecodeError")

    def test_an_unusable_secret_exits_12_once_nothing_else_is_wrong(self) -> None:
        self.bench.config["secrets"] = BINDING
        self.bench.specs["alpha"]["preconditions"]["account"] = ACCOUNT
        self.assertIn("alpha.json: unusable test secret", self.refused(want=12))
        self.assertIn("--max-usd", self.refused(limit="0.1"))
        self.bench.uncompiled.add("beta")
        self.assertIn("beta.json", self.refused())
        self.bench.uncompiled.remove("beta")
        blind = self.bench.cases[BUG]
        blind["expected"] = [row for row in blind["expected"] if row["spec"] == "twin"]
        self.assertIn(f"{BUG}: a bug whose", self.refused())

    def test_a_test_secret_that_the_provider_key_holds(self) -> None:
        """The environment no longer has the key when the secrets are bound."""
        self.bench.config["secrets"] = BINDING
        self.bench.specs["alpha"]["preconditions"]["account"] = ACCOUNT
        for name, value in {"the key": KEY, "a part of it": KEY[:-4]}.items():
            with self.subTest(name):
                self.fresh(name)
                os.environ |= dict.fromkeys(SECRET, value)
                said = self.refused(want=12)
                self.assertRegex(said, rf"^error: AQA_SECRET_\*: .*{KEY_VARIABLE}")
                self.assertNotIn(value, said)
                self.assertEqual(os.environ[KEY_VARIABLE], KEY)
        self.assertIn("--max-usd", self.refused(limit="0.1"))
        self.bench.uncompiled.add("beta")
        self.assertIn("beta.json", self.refused())


class KeyTests(RunTestCase):
    def test_only_a_client_being_built_sees_the_key(self) -> None:
        spends = End("drift_consistent", proposed=True, spends=("0.01", "0.01"))
        self.runs.ends = {("", "alpha"): [spends], ("ben1", "alpha"): [spends]}
        code, _ = self.command()
        self.assertEqual((code, self.client.keys), (0, [KEY, KEY]))
        self.assertGreater(len(self.docker.keyed), 20)
        self.assertEqual(set(self.docker.keyed + self.runs.keyed), {False})
        self.assertEqual(set(self.source_keyed), {False})
        self.assertEqual(os.environ[KEY_VARIABLE], KEY)

    def test_the_key_is_back_however_the_command_ends(self) -> None:
        self.runs.ends = {("", "alpha"): [End(error=RuntimeError(PRIVATE))]}
        self.command()
        self.assertEqual(os.environ[KEY_VARIABLE], KEY)
        self.fresh("refused")
        self.command("--spec", "twin")
        self.assertEqual(os.environ[KEY_VARIABLE], KEY)
        self.fresh("defect")
        self.sources = [raising(LookupError("fake-defect"))]
        with self.assertRaises(LookupError):
            self.command()
        self.assertEqual(os.environ[KEY_VARIABLE], KEY)

    def test_a_command_that_holds_the_key_is_refused_before_anything_else(self) -> None:
        """Its line would be kept in `commands/`, and published. The key isn't shown,
        not even by argparse."""
        ways = {
            "in --out": (),
            "an unknown option": (f"--{KEY}",),
            "a value": ("--rerun-reason", f"see {KEY}'s"),
            "a second amount": (f"--max-usd={KEY}",),
            "a resume": ("--resume", "--case", KEY),
        }
        for name, extra in ways.items():
            with self.subTest(name):
                self.fresh("plain" if extra else f"for-{KEY}")
                code, shown = self.command(*extra)
                self.assertEqual(
                    (code, self.docker.calls, self.out.exists()), (2, [], False)
                )
                self.assertEqual(
                    shown,
                    f"error: the command holds the value of {KEY_VARIABLE}, and it is "
                    "kept as typed\n",
                )
        self.assertEqual((self.source_keyed, os.environ[KEY_VARIABLE]), ([], KEY))

    def test_the_real_client_keeps_the_key_it_was_built_with(self) -> None:
        del os.environ[KEY_VARIABLE]
        model = ModelRouter.from_config(ProjectConfig(), self.client).roles["healer"]
        built = run.keyed(KEY, AnthropicClient)(model.model, None)
        self.assertNotIn(KEY_VARIABLE, os.environ)
        if not isinstance(built, AnthropicClient):
            self.fail(f"built {built}")
        self.assertEqual(built.chat.anthropic_api_key.get_secret_value(), KEY)

    def test_an_interrupt_just_after_the_key_was_set_leaves_none(self) -> None:
        class Interrupted(dict[str, str]):
            def __setitem__(self, name: str, value: str) -> None:
                super().__setitem__(name, value)
                raise KeyboardInterrupt

        model = ModelRouter.from_config(ProjectConfig(), self.client).roles["healer"]
        build = run.keyed(KEY, self.client)
        self.client.keys.clear()
        with (
            patch("run.os.environ", Interrupted()) as environ,
            self.assertRaises(KeyboardInterrupt),
        ):
            build(model.model, None)
        self.assertEqual((environ, self.client.keys), ({}, []))

    def test_a_key_that_cannot_be_set_is_the_error_that_shows(self) -> None:
        del os.environ[KEY_VARIABLE]
        model = ModelRouter.from_config(ProjectConfig(), self.client).roles["healer"]
        with self.assertRaisesRegex(ValueError, "null byte"):
            run.keyed("fake-\0-key", self.client)(model.model, None)
        self.assertNotIn(KEY_VARIABLE, os.environ)


class HealerTests(RunTestCase):
    def test_the_healer_is_the_one_aqa_run_builds(self) -> None:
        self.bench.config |= {
            "budgets": {"heal_turns": 3, "resolve_seconds": 7, "heal_model_usd": 0.2},
            "heal": {"perception": "tree_only"},
            "roles": {"healer": {"model": "claude-opus-5-5", "effort": "low"}},
        }
        self.bench.save()
        config = load_config(self.bench.qa() / "config.yaml")
        spending = Spending(RunRecord.create(self.bench.root), Decimal(1))
        ours = run.healer(config, self.client, spending)
        theirs = _repair(cast(StrictRun, MagicMock(config=config)), spending)
        self.assertEqual((ours.turns, ours.seconds), (3, 7))
        for name in ("turns", "seconds", "perception", "roles", "spending", "taken"):
            self.assertEqual(getattr(ours, name), getattr(theirs, name), name)
        self.assertEqual(ours.router.roles, theirs.router.roles)
        self.assertIsNot(ours.router, theirs.router)


class DriverTests(unittest.TestCase):
    def test_a_run_has_a_driver_of_its_own_and_a_dead_one_costs_no_result(self) -> None:
        for died in (None, PlaywrightError(PRIVATE), OSError(PRIVATE)):
            with self.subTest(died=type(died).__name__):
                driver = MagicMock(stop=AsyncMock(side_effect=died))
                started = MagicMock(start=AsyncMock(return_value=driver))
                registered, replayed = AsyncMock(), AsyncMock(return_value="ended")
                strict, heal = MagicMock(), MagicMock()
                with (
                    patch("run.async_playwright", lambda started=started: started),
                    patch("run.register_identity_engine", registered),
                    patch("run.strict_replay", replayed),
                ):
                    ended = asyncio.run(run.aqa_run(strict, NO_SECRETS, heal))
                self.assertEqual(ended, "ended")
                registered.assert_awaited_once_with(driver)
                replayed.assert_awaited_once_with(strict, driver, NO_SECRETS, heal=heal)
                driver.stop.assert_awaited_once()


def picks(button: str) -> Callable[[str], AIMessage]:
    """A move that rebinds to the element the request's snapshot calls `button`."""

    def move(text: str) -> AIMessage:
        found = re.search(rf'- button "{button}"[^\n]*?\[ref=(e\d+)\]', text)
        if found is None:
            raise AssertionError(text)
        args = {"ref": found[1], "confidence": 0.9, "rationale": PRIVATE}
        return AIMessage(
            "", tool_calls=[{"name": "rebind", "args": args, "id": "call-1"}]
        )

    return move


class AqaRunTests(RunTestCase):
    def test_a_real_run_passes_clean_and_heals_the_relabelled_button(self) -> None:
        """`aqa run`'s own path in Chromium: a loopback page whose Send button
        reads Post under ben1, healed by one scripted call."""
        server = FlagServer()
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        os.environ["CONDUIT_BENCH_PORT"] = str(server.server_address[1])
        targets = json.loads(COMPILED)["targets"]
        # With no locator left that finds the button, the runner takes no pick.
        targets["send"]["locators"].append({"css": "form > button"})
        self.bench.script["targets"] = targets
        self.bench.config["budgets"] = {"resolve_seconds": 5}
        self.bench.cases = {BENIGN: case("benign", "ben1", spec="alpha")}
        self.client.moves = [picks("Post")]
        self.docker = cast(KeyedDocker, FlagDocker(server))
        with patch.object(self, "runs", run.aqa_run):
            code, report = self.ended("--spec", "alpha")
        self.assertEqual((code, report["stops"]), (0, []), report)
        clean, healed = self.receipts()
        self.assertEqual((clean["outcome"], clean["calls"]), ("passed", []))
        self.assertEqual(
            (healed["outcome"], healed["proposed"]), ("drift_consistent", True)
        )
        self.assertEqual([each["cost_usd"] for each in healed["calls"]], ["0.01"])
        self.assertEqual(report["spent_usd"], "0.01")
        self.assertEqual(
            self.scored()[BENIGN, "alpha"], {"kind": "benign", "healed": True}
        )
        kept = self.bench.qa() / ".aqa" / "runs" / healed["run_id"] / "run.json"
        self.assertEqual(report["models"], json.loads(kept.read_text())["models"])
        submitted = ["POST /reset", "GET /", "POST /submit"]
        self.assertEqual(server.log, submitted * 2)
