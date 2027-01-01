"""Tests for verified.py: the command that runs an app's twin specs in verified mode,
under a spending limit of its own (#485).

Each command is typed at the root of a throwaway Git repository. Docker, the reading of
the source but in `SourceTests`, the model client and, but for `RealReplayTests`, the
replays are faked. A faked replay makes a real run record and prices its calls through
the real verifier's router. `RealReplayTests` makes one verified replay of a loopback
page in Chromium, with a scripted model.

Run: uv run pytest bench/harness/test_verified.py
"""

import asyncio
import gc
import json
import os
import re
import signal
import subprocess
import threading
import unittest
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import (
    AbstractContextManager,
    chdir,
    contextmanager,
    nullcontext,
    redirect_stderr,
    redirect_stdout,
    suppress,
)
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import flags
import langsmith
import manifest
import metrics
import results
import roster
import run_inputs
import run_report
import starts
import verified
import verified_report
from aqa_cli.replay import _verifier
from aqa_core.model_costs import CostRecord
from aqa_core.spec import canonical_hash
from aqa_runner.anthropic_client import KEY_VARIABLE, _usage
from aqa_runner.chat_client import Reply
from aqa_runner.model_turns import Spending
from aqa_runner.redaction import NO_SECRETS, Redactor
from aqa_runner.replay_result import Stop
from aqa_runner.run_record import COSTS, STEPS, RunRecord
from aqa_runner.strict_replay import Replayed, StrictRun
from aqa_runner.verification import VerifierStop
from aqa_runner.verifier import VerifierVerdict
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.tools import BaseTool
from pilot import Source
from pilot_inputs import UnusableSecretError
from pilot_report import write_once
from pydantic import BaseModel
from scoring import UNANSWERED, finished_run
from test_flake_report import MACHINE, keys
from test_overlays import (
    HAIKU,
    MATRIX,
    OPUS,
    UNCHANGED,
    UNKNOWN,
    UNVERIFIED,
    VERIFIERS,
    NotingClient,
    lay,
    recorded,
)
from test_pilot import FlagDocker, FlagServer, case
from test_pilot_replay import ACCOUNT, BINDING, COMPILED, SECRET
from test_run import (
    KEY,
    MOVED,
    PRICED,
    PRIVATE,
    SOURCE,
    TOO_LARGE,
    KeyedDocker,
    ctrl_c,
    raising,
    step,
)
from test_run import MODEL as SONNET
from test_run_inputs import MODEL, Bench
from test_scoring import Went, document, ended, journal, script
from test_starts import Repo, record
from test_verified_report import priced
from verified import Tools

# The twins in ID order, and the one case of each. The cases are in another order.
EARLY, LATE, MIDDLE = "early-model", "late-model", "middle-model"
TWINS = (EARLY, LATE, MIDDLE)
CASES = {
    "conduit-bug-001": MIDDLE,
    "conduit-bug-002": LATE,
    "conduit-bug-004": EARLY,
}


def twin_script(*, beside: bool = False) -> dict[str, Any]:
    """What a twin's script has besides another one's: a second expectation, which a
    `model_verify` check establishes, and `beside` it a `contrast_min` one."""
    script = json.loads(COMPILED)
    listed = {"subject": "send button", "claim": "look", "assertions": ["a1"]}
    script["coverage"]["expectations"].append({"expect_index": 1, **listed})
    check = {"id": "a1", "expect_index": 1, "check": "model_verify", "target": "send"}
    script["assertions"].append(check)
    if beside:
        script["coverage"]["expectations"][-1]["assertions"].append("a2")
        contrast = {"id": "a2", "check": "contrast_min", "min_ratio": 3}
        script["assertions"].append(check | contrast)
    return {name: script[name] for name in ("coverage", "assertions")}


class TwinBench(Bench):
    """A `Bench` with three compiled twins, each with a row under one dev bug. The
    first bug has a row on `alpha` too, which no model checks."""

    def __init__(self, test: unittest.TestCase) -> None:
        super().__init__(test)
        self.specs = {"alpha": self.specs["alpha"]}
        for twin in TWINS:
            self.specs[twin] = json.loads(json.dumps(self.specs["alpha"]))
            self.specs[twin]["expect"].append(MODEL)
        self.uncompiled = set()
        self.script |= {"steps": []}
        self.cases |= {
            case_id: case("bug", f"bug{case_id[-1]}", spec=twin, expect=[1])
            for case_id, twin in CASES.items()
        }
        shared = {"spec": "alpha", "verdict": "expectation_violated", "expect": [0]}
        self.cases["conduit-bug-001"]["expected"].insert(0, shared)
        # Whether a contrast check stands beside each model's.
        self.beside = False

    def save_project(self, app: str) -> None:
        super().save_project(app)
        made = twin_script(beside=self.beside)
        for path in (self.qa(app) / ".compiled").glob("*-model.json"):
            path.write_text(json.dumps(json.loads(path.read_text()) | made))


def planned(twins: Mapping[str, tuple[str, ...]]) -> roster.Roster:
    """The committed roster, with these as its twins, each with its cases. Medusa has
    none, as in the committed one."""
    text = (manifest.REPO_ROOT / roster.ROSTER).read_text()
    rows = tuple(
        roster.Twin(id=twin, app="conduit", twin_of="alpha", cases=cases, batch="#381")
        for twin, cases in twins.items()
    )
    return roster.parse(text).model_copy(update={"twin_specs": rows})


@dataclass(frozen=True)
class End:
    """How a faked verified replay ends.

    - `failed`: the expectations that ended `expectation_violated`.
    - `model`: the verdict of the model's check when `failed` and `outcome` don't say
      it, None when it has none.
    - `beside`: the verdict of the contrast check beside it, in a script that has one.
    - `also`: more of the document's verdicts, such as an invariant's.
    - `spends`: what each of its verifier's responses costs.
    - `extra`: responses that its verifier wouldn't make, priced after those.
    - `lost`: calls it sends after those that no priced response answers, and that
      nothing but the client tells of, as `strict_replay` hides an `OSError`.
    - `stops`: its verifier's own stops, whatever `outcome` is.
    - `error`: what it raises in place of an outcome, once it has spent.
    - `recorded`: whether its record could be made.
    - `journal`: what its step journal holds, None when it wrote none.
    - `document`: what its document says in place of the right thing.
    """

    outcome: str = "passed"
    failed: tuple[int, ...] = ()
    spends: tuple[str, ...] = ("0.01",)
    extra: tuple[CostRecord, ...] = ()
    lost: int = 0
    stops: tuple[VerifierStop, ...] = ()
    error: BaseException | None = None
    recorded: bool = True
    journal: str | None = None
    document: Mapping[str, object] = field(default_factory=dict)
    model: str | None = "as it ended"
    beside: str = "pass"
    also: tuple[Mapping[str, object], ...] = ()


FOUND = End("expectation_violated", (1,))
UNSURE, LOST = End("inconclusive"), End("unreachable")
# The contrast check failed, and the model's check said that nothing was wrong.
CONTRAST = End("expectation_violated", model="pass", beside="expectation_violated")


class FakeReplays:
    """Stands in for one verified replay, ending as `ends` says for the flag that is on
    and the spec, in turn, and passing when it says nothing more. `seen` has the flag and
    the spec of each."""

    def __init__(self, docker: KeyedDocker, client: NotingClient, out: Path) -> None:
        self.docker, self.client, self.out = docker, client, out
        self.ends: dict[tuple[str, str], list[End]] = {}
        self.seen: list[tuple[str, str]] = []
        self.files: list[list[str]] = []
        self.scans: list[Redactor] = []
        self.keyed: list[bool] = []

    async def __call__(
        self, strict: StrictRun, scan: Redactor, verify: verified.VerifyFactory
    ) -> Replayed:
        spec_id = strict.spec.frontmatter.id
        self.seen.append((self.docker.bench_flags, spec_id))
        self.scans.append(scan)
        self.keyed.append(KEY_VARIABLE in os.environ)
        self.files.append(sorted(path.name for path in (self.out / "runs").iterdir()))
        ends = self.ends.get(self.seen[-1], [])
        end = ends.pop(0) if ends else End()
        if not end.recorded:
            found = self.document(spec_id, end, (), strict)
            return Replayed("record_error", found, None, 0.5)
        record = RunRecord.create(strict.root).redacting(scan)
        if end.journal is not None:
            (record.path / STEPS).write_text(end.journal)
        budget = Decimal(str(strict.config.budgets.verified_model_usd))
        spending = Spending(record, budget)
        verifying = verify(spending, lambda: False)
        for usd in end.spends:
            self.client.usd = usd
            asked = [HumanMessage(PRIVATE)]
            await verifying.router.call(
                "verifier", "verified", asked, spend=spending.spend()
            )
        for each in end.extra:
            spending.priced(each)
        for _ in range(end.lost):
            self.client.moves = [raising(ConnectionResetError(PRIVATE))]
            with suppress(ConnectionResetError):
                await verifying.router.call(
                    "verifier", "verified", [HumanMessage(PRIVATE)]
                )
        verifying.stops += [Stop(each, scan.redact(PRIVATE)) for each in end.stops]
        if end.error is not None:
            raise end.error
        found = self.document(spec_id, end, spending.calls, strict)
        return Replayed(cast(Any, end.outcome), found, record.path, 2.5)

    def document(
        self, spec_id: str, end: End, calls: Sequence[CostRecord], strict: StrictRun
    ) -> dict[str, object]:
        def on(index: int) -> dict[str, object]:
            unsure = end.outcome == "inconclusive" and index == 1
            said = "expectation_violated" if index in end.failed else "pass"
            verdict: str | None = "inconclusive" if unsure else said
            if index == 1 and end.model != "as it ended":
                verdict = end.model
            if index == 2:
                verdict = end.beside
            verifier = {"rationale": PRIVATE, "evidence_refs": [PRIVATE]}
            return {
                "assertion": f"a{index}",
                "verdict": verdict,
                "reason": PRIVATE,
                "verifier": verifier,
            }

        total = run_report.total(each.cost_usd for each in calls)
        judged = [on(index) for index, _ in enumerate(strict.script.assertions)]
        right: dict[str, object] = {
            "mode": "verified",
            "spec_id": spec_id,
            "outcome": end.outcome,
            "reasons": [PRIVATE],
            "verdicts": [
                *(each for each in judged if each["verdict"] is not None),
                *end.also,
            ],
            "verified_cost_usd": str(total),
        }
        return right | dict(end.document)


class JudgingClient(NotingClient):
    """A verifier that finds the expectation met, citing the two references that its
    request gives."""

    async def call(
        self,
        messages: Sequence[BaseMessage],
        _tools: Sequence[BaseTool],
        _schema: type[BaseModel] | None,
    ) -> Reply:
        ((shot, element),) = re.findall(
            r"<evidence>\nscreenshot: (\S+)\nelement: (e[0-9]+)\n</evidence>",
            messages[-1].text,
        )
        verdict = VerifierVerdict(
            verdict="pass",
            evidence_refs=(shot, element),
            confidence=0.9,
            rationale=PRIVATE,
        )
        said = AIMessage(verdict.model_dump_json())
        reply = await super().call(messages, _tools, _schema)
        return replace(reply, message=said, parsed=verdict)


class FailingClient(JudgingClient):
    """A `JudgingClient` whose first call ends in `failure`, in place of a reply."""

    def __init__(self, failure: Callable[[], object]) -> None:
        super().__init__()
        self.failures = [failure]

    async def call(
        self,
        messages: Sequence[BaseMessage],
        _tools: Sequence[BaseTool],
        _schema: type[BaseModel] | None,
    ) -> Reply:
        while self.failures:
            self.failures.pop()()
        return await super().call(messages, _tools, _schema)


class RefusingClient(NotingClient):
    """Its first response is a refusal."""

    refused = False

    async def call(
        self,
        messages: Sequence[BaseMessage],
        _tools: Sequence[BaseTool],
        _schema: type[BaseModel] | None,
    ) -> Reply:
        reply = await super().call(messages, _tools, _schema)
        first, self.refused = not self.refused, True
        return replace(reply, refused=first, complete=not first)


class VerifiedTestCase(unittest.TestCase):
    """Commands typed at the root of `repo`. `code` and `modules` stand in for where
    their code was loaded from, which here is really this repository."""

    def setUp(self) -> None:
        self.bench, self.repo = TwinBench(self), Repo(self)
        self.root = self.bench.root = self.repo.root
        self.bench.config["models"] = PRICED
        os.environ[KEY_VARIABLE] = KEY
        self.code = {place: self.root / place for place in starts.running()}
        self.enterContext(patch("starts.running", lambda: self.code))
        self.modules: dict[Path, Path | None] = {
            place: self.root / place for place in starts.modules()
        }
        self.enterContext(patch("starts.modules", lambda: self.modules))
        self.enterContext(patch("sys.argv", ["bench/harness/verified.py"]))
        # Nothing here has to outlive a power cut, and asking the drive takes a while.
        self.enterContext(patch("starts.fcntl", SimpleNamespace()))
        self.enterContext(chdir(self.root))
        # What each read of the source finds, or a function that finds it or raises.
        self.sources: list[Source | Callable[[], Source]] = []
        self.source_keyed: list[bool] = []
        self.twins: dict[str, tuple[str, ...]] = {
            twin: (case_id,) for case_id, twin in CASES.items()
        }
        self.app = "conduit"
        self.fresh("out")
        # A router switches LangSmith's tracing off for the whole process.
        self.addCleanup(langsmith.configure, enabled=None, client=None)

    def fresh(self, name: str) -> None:
        """A new `--out`, on a stack and a model that nothing has touched."""
        self.out = self.root / name
        self.docker, self.client = KeyedDocker(), NotingClient()
        self.replays = FakeReplays(self.docker, self.client, self.out)

    def source(self, _root: Path, _out: Path) -> Source:
        """The next of `sources`, then the source as it was."""
        self.source_keyed.append(KEY_VARIABLE in os.environ)
        found = self.sources.pop(0) if self.sources else SOURCE
        return found if isinstance(found, Source) else found()

    def tools(self) -> Tools:
        return Tools(
            self.docker,
            self.source,
            self.client,
            self.replays,
            lambda: MACHINE,
            lambda _root: planned(self.twins),
        )

    def command(self, *extra: str, limit: str | None = "5") -> tuple[int, str]:
        """The exit code and what was printed. However it ends, no variable and no
        signal's handler is changed by it."""
        self.bench.save()
        argv = [self.app, "--out", str(self.out.relative_to(self.root))]
        argv += [] if limit is None else ["--max-usd", limit]
        before = dict(os.environ), signal.getsignal(signal.SIGINT)
        shown = StringIO()
        with redirect_stdout(shown), redirect_stderr(shown):
            try:
                code = verified.main([*argv, *extra], self.root, self.tools())
            except SystemExit as error:  # argparse refuses this way
                code = cast(int, error.code)
        after = dict(os.environ), signal.getsignal(signal.SIGINT)
        self.assertEqual(after, before)
        # What verified.py refuses isn't the test split's.
        self.assertNotIn("error: --split test", shown.getvalue())
        return code, shown.getvalue()

    def ended(self, *extra: str, limit: str = "5") -> tuple[int, Any]:
        code, shown = self.command(*extra, limit=limit)
        self.assertTrue((self.out / "report.json").exists(), shown)
        report = self.document("report.json")
        self.assertEqual(report["exit"], code)
        self.assertEqual(report["runs"], self.receipts())
        return code, report

    def stopped(
        self, *extra: str, limit: str = "5"
    ) -> tuple[int, list[tuple[int, str]], Any]:
        """A command that measured nothing."""
        code, report = self.ended(*extra, limit=limit)
        self.assertIsNone(report["table"])
        stops = [(each["after_run"], each["why"]) for each in report["stops"]]
        return code, stops, report

    def document(self, name: str) -> Any:
        return json.loads((self.out / name).read_text())

    def receipts(self) -> list[Any]:
        paths = sorted((self.out / "runs").iterdir())
        return [json.loads(path.read_text()) for path in paths]

    def costs(self, receipt: Any) -> list[str]:
        return [call["cost_usd"] for call in receipt["calls"]]

    def ups(self) -> list[str]:
        return [env["BENCH_FLAGS"] for _, env in self.docker.up_calls()]


class LimitTests(VerifiedTestCase):
    """No run starts unless what was spent and one whole budget fit in the limit."""

    def test_the_limit_is_reached_before_a_first_run(self) -> None:
        self.replays.ends = {("", EARLY): [End(spends=("0.2", "0.05"))]}
        code, stops, report = self.stopped(limit="0.549")
        self.assertEqual((code, stops), (3, [(1, "spend_limit")]))
        self.assertEqual(self.replays.seen, [("", EARLY)])
        self.assertEqual((report["spent_usd"], report["unfinished"]), ("0.25", None))
        self.assertFalse(report["completed"])

    def test_a_run_that_just_fits_starts(self) -> None:
        self.replays.ends = {("", EARLY): [End(spends=("0.2", "0.05"))]}
        _, stops, _ = self.stopped(limit="0.55")
        self.assertEqual((stops, len(self.replays.seen)), ([(2, "spend_limit")], 2))

    def test_the_limit_is_reached_before_a_repeat(self) -> None:
        """What a run that gave no answer spent counts."""
        lost = End("unreachable", spends=("0.2",))
        self.replays.ends = {("", EARLY): [lost]}
        code, stops, report = self.stopped(limit="0.49")
        self.assertEqual((code, stops), (3, [(1, "spend_limit")]))
        self.assertEqual((len(self.replays.seen), report["spent_usd"]), (1, "0.2"))
        self.assertEqual(report["pairs"], [])

    def test_the_limit_is_reached_before_a_cases_switch(self) -> None:
        self.replays.ends = {("", MIDDLE): [End(spends=("0.1",))]}
        code, stops, report = self.stopped(limit="0.41")
        self.assertEqual((code, stops), (3, [(3, "spend_limit")]))
        # Its flag was never set, and no run started.
        self.assertEqual((self.ups(), len(self.replays.seen)), ([""], 3))
        self.assertEqual((report["spent_usd"], len(report["pairs"])), ("0.12", 3))

    def test_a_worst_case_above_the_limit_refuses_nothing(self) -> None:
        code, report = self.ended(limit="0.4")
        self.assertEqual((code, report["money"]["worst_case_usd"]), (0, "1.8"))

    def test_the_first_line_and_the_plan_have_the_planned_runs_and_the_worst_case(
        self,
    ) -> None:
        _, shown = self.command(limit="5.00")
        self.assertEqual(
            shown.splitlines()[0],
            "conduit, verified: 6 planned runs, worst case 1.8 USD, stops at --max-usd "
            "5 USD",
        )
        self.assertEqual(
            self.document("plan.json")["money"],
            {
                "verified_model_usd": "0.3",
                "planned_runs": 6,
                "worst_case_usd": "1.8",
                "max_usd": "5",
            },
        )

    def test_a_limit_below_one_runs_budget_is_refused(self) -> None:
        for limit in ("0.29", "0", "-5", "-1e1000000"):
            with self.subTest(limit):
                code, shown = self.command(f"--max-usd={limit}", limit=None)
                self.assertEqual((code, self.docker.calls), (2, []))
                self.assertEqual(
                    shown,
                    "error: --max-usd: less than verified_model_usd, what one run may "
                    f"spend ({self.bench.qa() / 'config.yaml'})\n",
                )
                self.assertFalse(self.out.exists())
        self.bench.config["budgets"] = {"verified_model_usd": 6}
        self.assertEqual(self.command()[0], 2)

    def test_a_limit_that_is_missing_or_no_amount_or_above_1000_is_refused(
        self,
    ) -> None:
        for limit in (None, "", "fake-amount", "nan", "sNaN", "inf", *TOO_LARGE):
            with self.subTest(limit=str(limit)[:9]):
                code, shown = self.command(limit=limit)
                self.assertEqual((code, self.docker.calls), (2, []))
                self.assertIn("--max-usd", shown.splitlines()[-1])
                self.assertFalse(self.out.exists())
        self.assertEqual(self.source_keyed, [])


class UnknownCostTests(VerifiedTestCase):
    """A verifier call that got no response may still be billed, and nobody priced
    it."""

    def test_it_stops_the_command_whatever_ending_the_run_has(self) -> None:
        endings = ("no_response", "non_resumable", "egress_blocked", "record_error")
        for outcome in endings:
            for flag, spec, after in (("", LATE, 2), ("bug1", MIDDLE, 4)):
                with self.subTest(outcome, flag=flag):
                    self.fresh(f"{outcome}-{after}")
                    silent = End(outcome, spends=("0.02",), stops=("no_response",))
                    self.replays.ends = {(flag, spec): [silent]}
                    code, stops, report = self.stopped()
                    self.assertEqual((code, stops), (3, [(after, "no_response")]))
                    # It isn't repeated, and what was priced is kept.
                    self.assertEqual(len(self.replays.seen), after)
                    kept = self.receipts()[-1]
                    self.assertEqual(
                        (kept["outcome"], kept["number"]), (outcome, after)
                    )
                    self.assertEqual(self.costs(kept), ["0.02"])
                    spent = Decimal("0.01") * (after - 1) + Decimal("0.02")
                    self.assertEqual(report["spent_usd"], str(spent))
                    self.assertEqual(len(report["pairs"]), after - 1)

    def test_it_comes_before_evidence_that_is_refused_and_an_unplanned_call(
        self,
    ) -> None:
        silent = End("no_response", stops=("no_response",))
        for name, end in {
            "a document": replace(silent, document={"outcome": "fake-outcome"}),
            "a journal": replace(silent, journal=PRIVATE + "\n"),
            "a cost": replace(silent, document={"verified_cost_usd": "9"}),
            "a call": replace(silent, extra=(priced(role="healer"),)),
        }.items():
            with self.subTest(name):
                self.fresh(name.replace(" ", "-"))
                self.replays.ends = {("", EARLY): [end]}
                code, stops, _ = self.stopped()
                self.assertEqual((code, stops), (3, [(1, "no_response")]))


class UnpricedTests(VerifiedTestCase):
    """The command counts each call that it sends, so one that no priced response
    answers stops it, though the verifier says nothing of it (#486)."""

    def unpriced(self, calls: int, run: int | None) -> dict[str, object]:
        return {"calls": calls, "run": run, "note": verified_report.UNPRICED}

    def test_a_lost_call_stops_the_command_whatever_the_run_ends_in(self) -> None:
        for name, end in {
            "an answer": End(lost=1),
            "a finding": replace(FOUND, lost=1),
            "no answer": End("record_error", lost=1),
            "a refused document": End(lost=1, document={"outcome": "fake-outcome"}),
            "a refused journal": End(lost=1, journal=PRIVATE + "\n"),
            "another cost": End(lost=1, document={"verified_cost_usd": "9"}),
            "an unplanned call": End(lost=2, extra=(priced(role="healer"),)),
        }.items():
            for flag, spec, after in (("", LATE, 2), ("bug1", MIDDLE, 4)):
                with self.subTest(name, flag=flag):
                    self.fresh(f"{name.replace(' ', '-')}-{after}")
                    self.replays.ends = {(flag, spec): [end]}
                    code, stops, report = self.stopped()
                    self.assertEqual((code, stops), (3, [(after, "no_response")]))
                    self.assertEqual(report["unpriced"], self.unpriced(1, after))
                    # It has its receipt, with what was priced, and no repeat.
                    self.assertEqual(len(self.replays.seen), after)
                    self.assertEqual(self.costs(self.receipts()[-1])[0], "0.01")
                    self.assertIsNone(report["unfinished"])

    def test_one_that_raises_in_place_of_an_outcome_stops_it_too(self) -> None:
        """It has no receipt, as any such run."""
        self.replays.ends = {("", LATE): [End(lost=1, error=ValueError(PRIVATE))]}
        code, stops, report = self.stopped()
        self.assertEqual((code, stops), (3, [(1, "no_response")]))
        self.assertEqual(report["unpriced"], self.unpriced(1, 2))
        self.assertEqual((len(report["runs"]), len(self.replays.seen)), (1, 2))
        self.assertEqual(report["unfinished"]["number"], 2)
        self.assertEqual(self.costs(report["unfinished"]), ["0.01"])

    def test_every_lost_call_of_the_run_is_counted(self) -> None:
        self.replays.ends = {("", EARLY): [End(lost=2)]}
        code, _, report = self.stopped()
        self.assertEqual((code, report["unpriced"]), (3, self.unpriced(2, 1)))

    def test_a_refusal_and_its_fallback_are_two_calls_and_two_responses(self) -> None:
        self.bench.config["roles"] = {"verifier": {"fallback": OPUS}}
        self.client = self.replays.client = RefusingClient()
        code, report = self.ended()
        self.assertEqual((code, report["stops"]), (0, []))
        calls = [(each["model"], each["status"]) for each in report["runs"][0]["calls"]]
        self.assertEqual(calls, [(SONNET, "refusal"), (OPUS, "ok")])
        self.assertEqual(report["unpriced"], self.unpriced(0, None))
        self.assertIsNotNone(report["table"])

    def test_an_interrupt_wins_and_the_report_still_says_that_a_call_was_sent(
        self,
    ) -> None:
        for lost, run in ((1, 2), (0, None)):
            for error in (asyncio.CancelledError(), KeyboardInterrupt()):
                name = f"{type(error).__name__}-{lost}"
                with self.subTest(name):
                    self.fresh(name)
                    cut = End(lost=lost, error=error)
                    self.replays.ends = {("", LATE): [cut]}
                    code, stops, report = self.stopped()
                    self.assertEqual((code, stops), (130, [(1, "interrupted")]))
                    self.assertEqual(report["unpriced"], self.unpriced(lost, run))

    def test_a_completed_report_has_the_count_and_the_sentence_too(self) -> None:
        code, report = self.ended()
        self.assertEqual((code, report["completed"]), (0, True))
        self.assertEqual(report["unpriced"], self.unpriced(0, None))


class EvidenceTests(VerifiedTestCase):
    def test_a_cost_line_that_is_not_on_disk_is_repeated_like_any_lost_run(
        self,
    ) -> None:
        """Its response is priced and counted."""
        unwritten = End("record_error", spends=("0.04",), stops=("record_error",))
        self.replays.ends = {("", EARLY): [unwritten]}
        code, report = self.ended()
        self.assertEqual((code, len(self.replays.seen)), (0, 7))
        self.assertEqual(report["pairs"][0]["runs"], [1, 2])
        self.assertEqual(report["table"]["cost_usd"], "0.1")

    def test_a_document_that_states_another_cost_stops_the_command(self) -> None:
        for name, stated in (("more", "0.02"), ("none", "0"), ("absent", None)):
            with self.subTest(name):
                self.fresh(name)
                wrong = End(document={"verified_cost_usd": stated})
                self.replays.ends = {("", LATE): [wrong]}
                code, stops, report = self.stopped()
                self.assertEqual((code, stops), (3, [(2, "unexpected")]))
                self.assertEqual(self.costs(self.receipts()[1]), ["0.01"])
                self.assertEqual(report["spent_usd"], "0.02")

    def test_a_response_that_the_plan_does_not_name_stops_the_command(self) -> None:
        for name, call in {
            "role": priced(role="healer"),
            "mode": priced(mode="heal"),
            "model": priced(model=OPUS),
        }.items():
            with self.subTest(name):
                self.fresh(name)
                self.replays.ends = {("", LATE): [End(extra=(call,))]}
                code, stops, report = self.stopped()
                self.assertEqual((code, stops), (3, [(2, "unplanned_call")]))
                self.assertEqual(self.costs(self.receipts()[1]), ["0.01", "0.01"])
                self.assertEqual(report["spent_usd"], "0.03")

    def test_a_document_or_a_journal_that_the_scorer_refuses_keeps_its_receipt(
        self,
    ) -> None:
        for name, end in {
            "mode": End(document={"mode": "run"}),
            "outcome": End(document={"outcome": "fake-outcome"}),
            "journal": End(journal=step(0, "idle") * 2),
        }.items():
            with self.subTest(name):
                self.fresh(name)
                self.replays.ends = {("", LATE): [end]}
                code, stops, report = self.stopped()
                self.assertEqual((code, stops), (3, [(2, "unexpected")]))
                kept = self.receipts()[1]
                self.assertEqual((kept["outcome"], report["unfinished"]), (None, None))
                self.assertIsNone(kept["model_checks"])
                self.assertEqual(self.costs(kept), ["0.01"])
                digest = kept.pop("digest")
                self.assertEqual(canonical_hash(kept), digest)
                self.assertEqual(len(report["pairs"]), 1)


class FullRunTests(VerifiedTestCase):
    def test_each_twin_runs_once_on_the_clean_app_and_once_under_its_own_case(
        self,
    ) -> None:
        code, report = self.ended()
        self.assertEqual((code, report["completed"], report["stops"]), (0, True, []))
        clean = [("", twin) for twin in TWINS]
        under = [("bug1", MIDDLE), ("bug2", LATE), ("bug4", EARLY)]
        self.assertEqual(self.replays.seen, clean + under)
        self.assertEqual(self.ups(), ["", "bug1", "bug2", "bug4", ""])
        built = [args for _, args, _ in self.docker.calls if args[0] == "build"]
        self.assertEqual(len(built), 1)
        self.assertEqual(self.docker.calls[0][1][0], "build")
        self.assertEqual(
            [(each["case"], each["spec"], each["attempt"]) for each in self.receipts()],
            [
                *[(None, twin, 1) for twin in TWINS],
                *[(case_id, twin, 1) for case_id, twin in CASES.items()],
            ],
        )

    def test_a_case_with_two_twins_runs_both_and_a_twin_runs_under_each_of_its_cases(
        self,
    ) -> None:
        row = {"spec": EARLY, "verdict": "expectation_violated", "expect": [1]}
        self.bench.cases["conduit-bug-001"]["expected"].append(row)
        self.twins[EARLY] = ("conduit-bug-004", "conduit-bug-001")
        code, report = self.ended()
        self.assertEqual((code, report["money"]["planned_runs"]), (0, 7))
        under = [("bug1", EARLY), ("bug1", MIDDLE), ("bug2", LATE), ("bug4", EARLY)]
        self.assertEqual(self.replays.seen[3:], under)
        self.assertEqual(report["table"]["detected"]["total"], 3)

    def test_the_table_has_what_the_model_caught_and_what_every_response_cost(
        self,
    ) -> None:
        self.replays.ends = {
            ("", LATE): [End("expectation_violated", (1,), ("0.1", "0.02"))],
            ("", MIDDLE): [End("unreachable", spends=("0.03",)), End()],
            # Only the first names its row's expectation, and the second another one.
            ("bug1", MIDDLE): [FOUND],
            ("bug2", LATE): [End("expectation_violated", (0,))],
            ("bug4", EARLY): [End("expectation_violated", (0, 1))],
        }
        code, report = self.ended()
        table = report["table"]
        self.assertEqual((code, len(report["runs"])), (0, 7))
        figures = {
            "detected": metrics.wilson(2, 3),
            "exact_match": metrics.wilson(1, 3),
            "false_positives": metrics.wilson(1, 3),
        }
        for name, figure in figures.items():
            self.assertEqual(table[name], json.loads(json.dumps(asdict(figure))), name)
        costs = ["0.01", "0.12", "0.03", "0.01", "0.01", "0.01", "0.01"]
        self.assertEqual(
            table["cost_by_run"],
            [{"number": n, "cost_usd": cost} for n, cost in enumerate(costs, 1)],
        )
        calls = [Decimal(cost) for each in report["runs"] for cost in self.costs(each)]
        self.assertEqual(Decimal(table["cost_usd"]), sum(calls))
        self.assertEqual((table["cost_usd"], report["spent_usd"]), ("0.2", "0.2"))
        scores = {(each["case"], each["spec"]): each for each in report["pairs"]}
        self.assertEqual(scores[None, MIDDLE]["runs"], [3, 4])
        self.assertTrue(scores[None, LATE]["score"]["finding"])
        self.assertFalse(scores["conduit-bug-002", LATE]["score"]["detected"])

    def test_a_contrast_check_beside_the_models_is_shown_and_counts_nowhere(
        self,
    ) -> None:
        """ADR-0015's #546 amendment."""
        self.bench.beside = True
        self.replays.ends = {
            ("", EARLY): [replace(FOUND, spends=("0.02",))],
            ("", LATE): [CONTRAST],
            ("bug1", MIDDLE): [CONTRAST],
            ("bug2", LATE): [replace(CONTRAST, failed=(1,), model="as it ended")],
        }
        code, report = self.ended()
        self.assertEqual(code, 0)
        table = report["table"]
        figures: dict[str, metrics.Rate | metrics.Count] = {
            # The contrast check caught bug 1 alone, and bug 4 passed.
            "detected": metrics.wilson(1, 3),
            "exact_match": metrics.wilson(1, 3),
            # One clean run is the model's false alarm, and one the contrast check's.
            "false_positives": metrics.wilson(1, 3),
            "no_verdict": metrics.Count(0, 3),
            "no_verdict_clean": metrics.Count(0, 3),
        }
        for name, figure in figures.items():
            self.assertEqual(table[name], json.loads(json.dumps(asdict(figure))), name)
        passed = {"expect": 1, "verdict": "pass", "failed_beside": False}
        found = passed | {"verdict": "expectation_violated"}
        beside = {"failed_beside": True}
        self.assertEqual(
            [(each["outcome"], each["model_checks"]) for each in report["runs"]],
            [
                ("expectation_violated", [found]),
                ("expectation_violated", [passed | beside]),
                ("passed", [passed]),
                ("expectation_violated", [passed | beside]),
                ("expectation_violated", [found | beside]),
                ("passed", [passed]),
            ],
        )
        # The run says that its expectation failed, whichever check of it did.
        self.assertEqual(report["runs"][3]["failed_expectations"], [1])
        scores = {(each["case"], each["spec"]): each for each in report["pairs"]}
        self.assertEqual(scores[None, LATE]["score"]["finding"], False)
        self.assertEqual(scores[None, EARLY]["score"]["finding"], True)

    def test_the_table_counts_the_runs_where_the_model_gave_no_verdict(self) -> None:
        """A contrast check that failed beside a model's check makes no answer of it."""
        self.bench.beside = True
        self.replays.ends = {
            ("", EARLY): [replace(CONTRAST, model="inconclusive")],
            ("", MIDDLE): [LOST, replace(CONTRAST, model=None)],
            ("bug1", MIDDLE): [replace(CONTRAST, model="inconclusive")],
            ("bug2", LATE): [LOST, LOST],
            ("bug4", EARLY): [replace(CONTRAST, model=None)],
        }
        code, report = self.ended()
        self.assertEqual((code, len(report["runs"])), (0, 8))
        table = report["table"]
        self.assertEqual(table["no_verdict"], {"count": 3, "total": 3})
        self.assertEqual(table["no_verdict_clean"], {"count": 2, "total": 3})
        for name in ("detected", "exact_match", "false_positives"):
            self.assertEqual((table[name]["count"], table[name]["total"]), (0, 3), name)
        verdicts = [each["model_checks"][0]["verdict"] for each in report["runs"]]
        self.assertEqual(
            verdicts,
            [
                "inconclusive",
                "pass",
                "pass",
                None,
                "inconclusive",
                "pass",
                "pass",
                None,
            ],
        )

    def test_every_document_is_whole_before_anything_else_starts(self) -> None:
        def ready(_flags: str) -> None:
            self.assertTrue((self.out / "plan.json").exists())

        self.docker.on_up = ready
        code, report = self.ended()
        self.assertEqual(code, 0)
        numbered = [f"{number:04}.json" for number in range(1, 7)]
        self.assertEqual(self.replays.files, [numbered[:n] for n in range(6)])
        names = sorted(path.name for path in self.out.iterdir())
        self.assertEqual(names, ["plan.json", "report.json", "runs"])
        plan = self.document("plan.json")
        self.assertEqual({name: report[name] for name in plan}, plan)
        self.assertEqual((plan["kind"], plan["split"]), ("verified", "dev"))
        self.assertEqual(plan["specs"], {"selected": [*TWINS]})
        self.assertEqual(plan["cases"], {"selected": [*CASES]})
        self.assertEqual(plan["machine"], MACHINE._asdict())
        self.assertFalse({"partial", "perception", "freeze"} & plan.keys())
        self.assertNotIn("scores", report)

    def test_the_last_line_says_what_was_spent_and_each_run_has_a_line(self) -> None:
        code, shown = self.command()
        self.assertEqual(code, 0)
        _, *runs, last = shown.splitlines()
        self.assertEqual(runs[0], f"clean  {EARLY}  passed  2.5 s  0.01 USD")
        self.assertEqual(runs[3], f"conduit-bug-001  {MIDDLE}  passed  2.5 s  0.01 USD")
        self.assertEqual(last, "completed, 0.06 USD spent, exit 0: out/report.json")
        report = self.document("report.json")
        typed = "bench/harness/verified.py conduit --out out --max-usd 5"
        self.assertEqual(report["commands"], [typed])

    def test_no_case_of_the_test_split_is_ever_on(self) -> None:
        code, report = self.ended()
        self.assertEqual(code, 0)
        held = {
            case_id
            for case_id, each in self.bench.cases.items()
            if each["split"] == "test"
        }
        self.assertEqual(held, {"conduit-bug-003"})
        self.assertFalse(held & {each["case"] for each in report["runs"]})
        for _, _, env in self.docker.calls:
            self.assertNotIn("tst1", env.get("BENCH_FLAGS", ""))

    def test_the_replays_scan_for_every_twins_secrets(self) -> None:
        os.environ |= SECRET
        self.bench.config["secrets"] = BINDING
        self.bench.specs[LATE]["preconditions"]["account"] = ACCOUNT
        self.assertEqual(self.ended()[0], 0)
        (value,) = SECRET.values()
        self.assertEqual({scan.spells(value) for scan in self.replays.scans}, {True})


class RepeatTests(VerifiedTestCase):
    """ADR-0015's #259 rules, over a verified run."""

    def test_a_run_with_no_answer_is_repeated_once_and_the_repeat_scored(self) -> None:
        for outcome in sorted(UNANSWERED - {"no_response"}):
            with self.subTest(outcome):
                self.fresh(outcome)
                self.replays.ends = {("bug1", MIDDLE): [End(outcome), FOUND]}
                code, report = self.ended()
                self.assertEqual((code, len(self.replays.seen)), (0, 7))
                self.assertEqual(report["pairs"][3]["runs"], [4, 5])
                self.assertTrue(report["pairs"][3]["score"]["detected"])
                again = report["runs"][4]
                self.assertEqual(again["attempt"], 2)
                self.assertEqual(again["repeats"], {"number": 4, "outcome": outcome})
                self.assertEqual(report["table"]["cost_usd"], "0.07")

    def test_two_with_no_answer_are_a_miss_under_a_case(self) -> None:
        self.replays.ends = {("bug1", MIDDLE): [LOST, LOST, FOUND]}
        code, report = self.ended()
        self.assertEqual((code, len(self.replays.seen)), (0, 7))
        self.assertFalse(report["pairs"][3]["score"]["detected"])
        self.assertEqual(report["table"]["detected"]["total"], 3)

    def test_two_with_no_answer_on_the_clean_app_stop_the_command(self) -> None:
        self.replays.ends = {("", LATE): [LOST, LOST]}
        code, stops, report = self.stopped()
        self.assertEqual((code, stops), (3, [(3, "clean_unanswered")]))
        self.assertEqual(report["pairs"][1]["score"], {"kind": "unanswered"})
        self.assertEqual((self.ups(), report["spent_usd"]), ([""], "0.03"))

    def test_a_run_with_no_record_costs_nothing_and_is_repeated(self) -> None:
        lost = End("record_error", recorded=False)
        self.replays.ends = {("", EARLY): [lost]}
        code, report = self.ended()
        self.assertEqual((code, len(report["runs"])), (0, 7))
        first = report["runs"][0]
        self.assertEqual((first["run_id"], first["calls"]), (None, []))

    def test_inconclusive_is_an_answer(self) -> None:
        """A miss under a case, and no finding on the clean app."""
        self.replays.ends = {("", LATE): [UNSURE], ("bug2", LATE): [UNSURE]}
        code, report = self.ended()
        self.assertEqual((code, len(self.replays.seen)), (0, 6))
        self.assertEqual(report["table"]["false_positives"]["count"], 0)
        self.assertFalse(report["pairs"][4]["score"]["detected"])


class RefusalTestCase(VerifiedTestCase):
    def refused(
        self, line: str, *extra: str, want: int = 2, limit: str | None = "5"
    ) -> None:
        """The command does nothing but print `line`."""
        existed = self.out.exists()
        code, shown = self.command(*extra, limit=limit)
        self.assertEqual((code, shown), (want, f"error: {line}\n"))
        touched = self.docker.calls, self.replays.seen, self.client.keys
        self.assertEqual(touched, ([], [], []))
        self.assertEqual(self.out.exists(), existed)


class RefusalTests(RefusalTestCase):
    def test_the_only_options_are_the_limit_the_folder_and_an_overlay(self) -> None:
        for option in ("--split", "--resume", "--root", "--case", "--spec", "--repeat"):
            for value in ("dev", "test"):
                with self.subTest(option, value=value):
                    code, shown = self.command(option, value)
                    self.assertEqual((code, self.docker.calls), (2, []))
                    self.assertIn(f"unrecognized arguments: {option}", shown)
                    self.assertFalse(self.out.exists())
        self.assertEqual(self.source_keyed, [])
        text = StringIO()
        with redirect_stdout(text), self.assertRaises(SystemExit) as left:
            verified.main(["--help"], self.root, self.tools())
        self.assertEqual(left.exception.code, 0)
        options = set(re.findall(r"--?[a-z][a-z-]*", text.getvalue().split("app")[-1]))
        self.assertEqual(options, {"-h", "--help", "--max-usd", "--out", "--overlay"})

    def test_code_that_is_not_this_checkouts_and_an_absolute_path(self) -> None:
        self.sources = [SOURCE._replace(dirty=True)]
        place = Path("bench/harness/scoring.py")
        foreign = (
            "the code that runs isn't this checkout's, so the commit in the report "
            "wouldn't be the one that made the numbers"
        )
        with patch.dict(self.code, {place: Path("/nowhere") / place}):
            self.refused(f"{place}: {foreign}")
        with patch("sys.argv", ["bench/harness/run.py"]):
            self.refused(f"bench/harness/verified.py: {foreign}")
        self.refused(
            "--out: must be a relative path, since the command is published as typed",
            "--out",
            str(self.root / "given"),
        )
        self.assertEqual(self.source_keyed, [])

    def test_a_tree_that_no_report_could_cite(self) -> None:
        self.sources = [SOURCE._replace(dirty=True)]
        self.refused(f"{self.root}: uncommitted changes, so no report could cite it")

    def test_an_out_that_exists(self) -> None:
        self.out.mkdir()
        self.refused("out: exists")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_an_app_with_no_stack_or_no_twin(self) -> None:
        self.app = "shop"
        self.refused("shop: no stack for this app")
        self.app = "medusa"
        self.refused("medusa: no twin in the roster")
        self.app = "conduit"
        os.environ["CONDUIT_BENCH_PORT"] = "fake-port"
        code, shown = self.command()
        self.assertEqual((code, self.docker.calls), (2, []))
        self.assertIn("error: CONDUIT_BENCH_PORT must be", shown)
        self.assertNotIn("fake-port", shown)

    def test_a_project_a_roster_or_a_manifest_that_does_not_load(self) -> None:
        real = self.tools()._replace(roster=roster.load)
        with patch.object(self, "tools", lambda: real):
            self.refused("RosterError")
        self.bench.cases["conduit-bug-001"]["flag"] = "fake-flag"
        self.refused("ManifestError")
        (self.bench.qa() / "config.yaml").write_text("budgets: fake-amount")
        with patch.object(self.bench, "save"):
            self.refused(f"{self.bench.qa()}: a QA project that doesn't load")

    def test_a_twin_with_no_script(self) -> None:
        self.bench.uncompiled.add(LATE)
        script_path = self.bench.qa() / ".compiled" / f"{LATE}.json"
        self.refused(f"{script_path}: invalid compiled input")

    def test_an_unusable_secret_exits_12_once_nothing_else_is_wrong(self) -> None:
        self.bench.config["secrets"] = BINDING
        self.bench.specs[LATE]["preconditions"]["account"] = ACCOUNT
        script_path = self.bench.qa() / ".compiled" / f"{LATE}.json"
        self.refused(f"{script_path}: unusable test secret", want=12)
        code, _ = self.command(limit="0.1")
        self.assertEqual(code, 2)

    def test_an_error_that_is_not_ours_is_shown_by_its_type(self) -> None:
        wrong = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "fake-text")
        self.sources = [raising(wrong)]
        self.refused("UnicodeDecodeError")
        unsafe = self.tools()._replace(machine=raising(OSError(PRIVATE)))
        with patch.object(self, "tools", lambda: unsafe):
            self.refused("OSError")

    def test_a_plan_that_cannot_be_written_leaves_nothing(self) -> None:
        with patch("run.write_once", raising(OSError(PRIVATE))):
            self.refused("OSError")


class TwinRuleTests(RefusalTestCase):
    """ADR-0022's 2026-12-23 amendment: a twin runs under its own dev bugs alone. And
    ADR-0015's #546 amendment: its row names what a model checks, and nothing else."""

    UNLIKE = (
        "conduit: the roster's twins have to be its visual: model specs, and these "
        "differ: "
    )
    UNPAIRED = (
        "conduit: a twin's cases in the manifest have to be the roster's, and these "
        "differ: "
    )
    UNFIT = "conduit: a twin runs only under a dev bug, and these cases aren't one: "
    UNFOUND = "conduit: a twin's row has to be expectation_violated, and these aren't: "
    UNMODELLED = (
        "conduit: a twin's row has to name visual: model expectations and nothing else, "
        "and these don't: "
    )

    def test_a_twin_with_no_spec_file(self) -> None:
        self.twins["gone-model"] = ("conduit-bug-001",)
        self.refused(self.UNLIKE + "gone-model")

    def test_a_modelled_spec_that_is_not_in_the_roster(self) -> None:
        del self.twins[LATE], self.twins[EARLY]
        self.refused(self.UNLIKE + f"{EARLY}, {LATE}")

    def test_a_twin_that_no_model_checks(self) -> None:
        self.bench.specs[LATE]["expect"][1] = {"text": "Title looks right"}
        self.refused(self.UNLIKE + LATE)

    def test_a_twin_under_a_case_that_is_not_its_own(self) -> None:
        row = {"spec": EARLY, "verdict": "expectation_violated", "expect": [1]}
        for case_id in ("conduit-bug-001", "conduit-bug-003"):
            with self.subTest(case_id):
                self.bench.cases[case_id]["expected"].append(row)
                self.refused(self.UNPAIRED + f"{case_id} with {EARLY}")
                self.bench.cases[case_id]["expected"].pop()
        healed = {"spec": EARLY, "verdict": "drift_consistent"}
        self.bench.cases["conduit-benign-001"]["expected"].append(healed)
        self.refused(self.UNPAIRED + f"conduit-benign-001 with {EARLY}")

    def test_a_case_that_does_not_list_its_twin(self) -> None:
        self.twins[EARLY] = ("conduit-bug-004", "conduit-bug-002", "conduit-bug-009")
        self.refused(
            self.UNPAIRED
            + f"conduit-bug-002 with {EARLY}, conduit-bug-009 with {EARLY}"
        )
        self.twins[EARLY] = ()
        self.refused(self.UNPAIRED + f"conduit-bug-004 with {EARLY}")

    def test_a_test_split_case_and_a_benign_one_are_refused_though_both_agree(
        self,
    ) -> None:
        held = {"spec": EARLY, "verdict": "expectation_violated", "expect": [1]}
        healed = {"spec": EARLY, "verdict": "drift_consistent"}
        for case_id, row in (("conduit-bug-003", held), ("conduit-benign-001", healed)):
            with self.subTest(case_id):
                self.bench.cases[case_id]["expected"].append(row)
                self.twins[EARLY] = ("conduit-bug-004", case_id)
                self.refused(self.UNFIT + case_id)
                self.bench.cases[case_id]["expected"].pop()

    def test_a_row_that_expects_a_heal(self) -> None:
        """No verified replay heals, so it could only be a miss."""
        row = {"spec": MIDDLE, "verdict": "drift_consistent"}
        self.bench.cases["conduit-bug-001"]["expected"][1] = row
        self.refused(self.UNFOUND + f"conduit-bug-001 with {MIDDLE}")

    def test_a_row_that_names_an_invariant(self) -> None:
        """Only the model's own check counts, so it could detect nothing."""
        for row in (
            {"spec": MIDDLE, "verdict": "expectation_violated"},
            {"spec": MIDDLE, "verdict": "expectation_violated", "expect": [1]},
        ):
            with self.subTest(row):
                named = row | {"invariants": ["http_5xx"]}
                self.bench.cases["conduit-bug-001"]["expected"][1] = named
                self.refused(self.UNMODELLED + f"conduit-bug-001 with {MIDDLE}")

    def test_a_row_that_names_an_expectation_no_model_checks(self) -> None:
        for expect in ([0], [0, 1]):
            with self.subTest(expect):
                for case_id in ("conduit-bug-002", "conduit-bug-004"):
                    (row,) = self.bench.cases[case_id]["expected"]
                    row["expect"] = expect
                self.refused(
                    self.UNMODELLED
                    + f"conduit-bug-002 with {LATE}, conduit-bug-004 with {EARLY}"
                )

    def test_another_apps_twins_and_cases_are_not_asked(self) -> None:
        self.bench.save_project("medusa")
        other = case("bug", "med1", spec=EARLY, expect=[1])
        self.bench.cases["medusa-bug-001"] = other | {
            "app": "medusa",
            "family": "medusa-med1",
        }
        self.assertEqual(self.ended()[0], 0)
        self.assertNotIn("med1", self.ups())

    def test_the_committed_twins_obey_it(self) -> None:
        """What a real run would make, and could spend."""
        root = manifest.REPO_ROOT
        chosen = verified.select(root, "conduit", roster.load(root), None)
        self.assertEqual(
            [(case.id, [row.spec for row in case.expected]) for case in chosen.cases],
            [
                ("conduit-bug-005", ["login-model"]),
                ("conduit-bug-012", ["update-settings-model"]),
                ("conduit-bug-025", ["failed-sign-in-model"]),
            ],
        )
        money = verified_report.money_for(chosen, Decimal(5))
        self.assertEqual((money.planned_runs, money.worst_case), (6, Decimal("1.80")))


class OverlayTests(RefusalTestCase):
    def setUp(self) -> None:
        super().setUp()
        lay(self.root)

    def test_each_changes_the_verifiers_model_and_nothing_else(self) -> None:
        config = self.bench.qa() / "config.yaml"
        for name, (_, model) in VERIFIERS.items():
            with self.subTest(name):
                self.fresh(name)
                code, shown = self.command("--overlay", name)
                self.assertEqual(code, 0, shown)
                first = f"conduit, verified, overlay {name}: 6 planned runs, "
                self.assertTrue(shown.startswith(first), shown)
                report = self.document("report.json")
                self.assertEqual(report["overlay"], recorded(self.root, name))
                self.assertEqual(report["models"]["verifier"]["model"], model)
                self.assertEqual(self.client.models, [model] * 6)
                called = {
                    call["model"] for each in report["runs"] for call in each["calls"]
                }
                self.assertEqual(called, {model})
                self.assertEqual(json.loads(config.read_text()), self.bench.config)
        self.fresh("baseline")
        self.assertEqual(self.ended()[0], 0)
        baseline = self.document("plan.json")
        self.assertEqual(baseline["overlay"], None)
        self.assertEqual(baseline["models"]["verifier"]["model"], SONNET)
        other = self.root / "verifier-opus" / "plan.json"
        plan = json.loads(other.read_text())
        differs = {name for name in plan if plan[name] != baseline[name]}
        self.assertEqual(differs, {"overlay", "models"})

    def test_a_heals_overlay_is_refused(self) -> None:
        for name, (key, _) in MATRIX.items():
            with self.subTest(name):
                self.refused(
                    f"bench/overlays/{name}.yaml: {key}: {UNVERIFIED}",
                    "--overlay",
                    name,
                )

    def test_a_name_that_is_not_listed_is_refused_and_not_shown(self) -> None:
        self.refused(UNKNOWN, "--overlay", "../fake-path")

    def test_an_overlay_that_changes_nothing_is_refused(self) -> None:
        self.bench.config["roles"] = {"verifier": {"model": HAIKU}}
        self.refused(
            f"bench/overlays/verifier-haiku.yaml: roles.verifier.model: {UNCHANGED}",
            "--overlay",
            "verifier-haiku",
        )


class KeyTests(RefusalTestCase):
    def test_only_a_client_being_built_sees_the_key(self) -> None:
        self.assertEqual(self.ended()[0], 0)
        self.assertEqual(self.client.keys, [KEY] * 6)
        seen = self.docker.keyed + self.replays.keyed + self.source_keyed
        self.assertEqual(set(seen), {False})
        self.assertGreater(len(self.docker.keyed), 20)
        self.assertEqual(os.environ[KEY_VARIABLE], KEY)

    def test_the_key_is_back_however_the_command_ends(self) -> None:
        for name, error in (
            ("defect", RuntimeError(PRIVATE)),
            ("interrupt", KeyboardInterrupt()),
        ):
            self.fresh(name)
            self.replays.ends = {("", EARLY): [End(error=error)]}
            self.command()
            self.assertEqual(os.environ[KEY_VARIABLE], KEY)
        self.fresh("refused")
        self.sources = [SOURCE._replace(dirty=True)]
        self.assertEqual(self.command()[0], 2)
        self.assertEqual(os.environ[KEY_VARIABLE], KEY)
        self.sources = [raising(LookupError("fake-defect"))]
        with self.assertRaises(LookupError):
            self.command()
        self.assertEqual(os.environ[KEY_VARIABLE], KEY)

    def test_a_key_that_is_not_set_is_refused(self) -> None:
        for value in (None, ""):
            with self.subTest(value=value):
                os.environ.pop(KEY_VARIABLE, None)
                if value is not None:
                    os.environ[KEY_VARIABLE] = value
                self.refused(f"{KEY_VARIABLE}: not set, and the verifier needs it")
        self.assertEqual(self.source_keyed, [])

    def test_a_command_that_holds_the_key_is_refused_before_anything_else(self) -> None:
        for name, extra in {
            "in --out": (),
            "an unknown option": (f"--{KEY}",),
            "an amount": (f"--max-usd={KEY}",),
            "an overlay": ("--overlay", KEY),
        }.items():
            with self.subTest(name):
                self.fresh("plain" if extra else f"for-{KEY}")
                self.refused(
                    f"the command holds the value of {KEY_VARIABLE}, and it is kept "
                    "as typed",
                    *extra,
                )
        self.assertEqual(self.source_keyed, [])

    def test_a_test_secret_that_the_key_holds_exits_12(self) -> None:
        """Docker and git inherit the test secrets."""
        self.bench.config["secrets"] = BINDING
        self.bench.specs[LATE]["preconditions"]["account"] = ACCOUNT
        (name,) = SECRET
        os.environ[name] = KEY
        self.refused(
            f"AQA_SECRET_*: a test secret's value is in {KEY_VARIABLE} too, and "
            "Docker, git and Playwright's driver inherit the test secrets",
            want=12,
        )


class EndingTests(VerifiedTestCase):
    def test_a_changed_source_stops_before_a_cases_switch(self) -> None:
        for reads, after in ((1, 3), (3, 5)):
            with self.subTest(reads):
                self.fresh(f"after-{after}")
                self.sources = [*[SOURCE] * reads, MOVED]
                code, stops, report = self.stopped()
                self.assertEqual((code, stops), (3, [(after, "source_changed")]))
                self.assertEqual(len(self.ups()), reads)
                # It is as it was again by now, and still changed under the run.
                self.assertFalse(report["source_unchanged"])

    def test_a_source_that_changes_under_the_last_case_leaves_no_table(self) -> None:
        for name, last in (("changed", MOVED), ("unread", raising(OSError(PRIVATE)))):
            with self.subTest(name):
                self.fresh(name)
                self.sources = [*[SOURCE] * 4, last]
                code, stops, report = self.stopped()
                self.assertEqual((code, stops, report["completed"]), (3, [], True))
                self.assertEqual((self.sources, len(report["runs"])), ([], 6))

    def test_a_failed_switch_or_build_stops_the_command(self) -> None:
        def second(on: str) -> None:
            if on == "bug2":
                raise flags.FlagError(PRIVATE)

        self.docker.on_up = second
        code, stops, _ = self.stopped()
        self.assertEqual((code, stops), (3, [(4, "switch_failed")]))
        self.fresh("build")
        with patch("flags.build", raising(flags.FlagError(PRIVATE))):
            code, stops, _ = self.stopped()
        self.assertEqual((code, stops), (3, [(0, "switch_failed")]))

    def test_a_failed_switch_back_leaves_no_table(self) -> None:
        def last(on: str) -> None:
            if not on and len(self.replays.seen) == 6:
                raise flags.FlagError(PRIVATE)

        self.docker.on_up = last
        code, stops, report = self.stopped()
        self.assertEqual((code, stops, report["completed"]), (3, [], True))
        self.assertIsNone(report["switched_back_seconds"])

    def test_a_ctrl_c_during_a_run_leaves_it_unfinished_with_what_it_cost(self) -> None:
        for error in (asyncio.CancelledError(), KeyboardInterrupt()):
            with self.subTest(type(error).__name__):
                self.fresh(type(error).__name__)
                cut = End(spends=("0.02", "0.03"), error=error)
                self.replays.ends = {("bug1", MIDDLE): [cut]}
                code, stops, report = self.stopped()
                self.assertEqual((code, stops), (130, [(3, "interrupted")]))
                unfinished = report["unfinished"]
                self.assertEqual(self.costs(unfinished), ["0.02", "0.03"])
                named = {name: unfinished[name] for name in ("number", "case", "spec")}
                self.assertEqual(
                    named, {"number": 4, "case": "conduit-bug-001", "spec": MIDDLE}
                )
                runs = self.bench.qa() / ".aqa" / "runs"
                self.assertTrue((runs / unfinished["run_id"]).is_dir())
                self.assertEqual(report["spent_usd"], "0.08")

    def test_a_ctrl_c_during_a_call_that_got_no_response_is_the_interrupts(
        self,
    ) -> None:
        cut = End(error=asyncio.CancelledError(), stops=("no_response",))
        self.replays.ends = {("", LATE): [cut]}
        code, stops, _ = self.stopped()
        self.assertEqual((code, stops), (130, [(1, "interrupted")]))

    def test_a_run_that_ends_as_the_ctrl_c_lands_counts_neither_way(self) -> None:
        fake = self.replays

        async def spoiled(*args: Any) -> Replayed:
            found = await fake(*args)
            signal.raise_signal(signal.SIGINT)
            return found

        with patch.object(self, "replays", MagicMock(side_effect=spoiled)):
            code, stops, report = self.stopped()
        self.assertEqual((code, stops), (130, [(0, "interrupted")]))
        self.assertEqual((report["runs"], report["spent_usd"]), ([], "0.01"))
        self.assertEqual(self.costs(report["unfinished"]), ["0.01"])

    def test_a_ctrl_c_during_a_switch_or_the_last_read_ends_in_130(self) -> None:
        """Docker and git die of the same Ctrl-C, before the task is cancelled."""

        def third(on: str) -> None:
            if on == "bug2":
                ctrl_c(flags.FlagError(PRIVATE))()

        self.docker.on_up = third
        code, stops, report = self.stopped()
        self.assertEqual((code, stops), (130, [(4, "interrupted")]))
        self.assertIsNone(report["unfinished"])
        self.fresh("back")
        self.docker.on_up = lambda on: (
            None if on or not self.replays.seen else ctrl_c(flags.FlagError(PRIVATE))()
        )
        code, stops, report = self.stopped()
        self.assertEqual((code, stops, report["completed"]), (130, [], True))
        self.fresh("last")
        git = subprocess.CalledProcessError(-2, PRIVATE)
        self.sources = [*[SOURCE] * 4, ctrl_c(git)]
        code, stops, report = self.stopped()
        self.assertEqual((code, stops, report["completed"]), (130, [], True))

    @contextmanager
    def at_the_moment(self, *, before: bool) -> Iterator[None]:
        """A Ctrl-C just before the command stops listening to it, or two just after,
        of which the second would raise."""
        real = signal.signal

        def wrapped(number: int, handler: Any) -> Any:
            if (number, handler) != (signal.SIGINT, signal.SIG_IGN):
                return real(number, handler)
            if before:
                signal.raise_signal(number)
            heard = real(number, handler)
            for _ in range(0 if before else 2):
                signal.raise_signal(number)
            return heard

        with patch("signal.signal", wrapped):
            yield

    def test_a_ctrl_c_counts_up_to_the_moment_the_report_is_made(self) -> None:
        def noted(when: datetime) -> str:
            signal.raise_signal(signal.SIGINT)
            return run_report.stamp(when)

        # A second one raises at once, and the command finishes the run again.
        raised = [KeyboardInterrupt(), "2026-12-25T10:00:00Z"]
        landings: dict[str, tuple[int, AbstractContextManager[object]]] = {
            "noted": (130, patch("verified.stamp", noted)),
            "raised": (130, patch("verified.stamp", side_effect=raised)),
            "before": (130, self.at_the_moment(before=True)),
            "after": (0, self.at_the_moment(before=False)),
        }
        for name, (want, landing) in landings.items():
            with self.subTest(name):
                self.fresh(name)
                with landing:
                    code, shown = self.command()
                report = self.document("report.json")
                self.assertEqual((code, report["exit"]), (want, want))
                self.assertEqual(report["table"] is None, want == 130)
                self.assertEqual(
                    shown.splitlines()[-1],
                    f"completed, 0.06 USD spent, exit {want}: {name}/report.json",
                )

    def test_an_error_in_place_of_an_outcome_stops_the_command(self) -> None:
        for error in (RuntimeError(PRIVATE), SystemExit(PRIVATE)):
            for silent in (False, True):
                name = f"{type(error).__name__}-{silent}"
                with self.subTest(name):
                    self.fresh(name)
                    stops: Any = ("no_response",) if silent else ()
                    self.replays.ends = {("", LATE): [End(error=error, stops=stops)]}
                    code, found, report = self.stopped()
                    # What nobody priced is worth more to know than the error.
                    why = "no_response" if silent else "unexpected"
                    self.assertEqual((code, found), (3, [(1, why)]))
                    self.assertEqual(report["unfinished"]["number"], 2)
                    self.assertEqual(report["spent_usd"], "0.02")

    @contextmanager
    def broken(self, name: str, *, half: bool = False) -> Iterator[None]:
        """Writing the file `name` fails, as a full disk makes it: at once, or with
        `half` of it written."""

        def write(path: Path, document: Mapping[str, object]) -> None:
            if path.name != name:
                return write_once(path, document)
            if half:
                path.write_text(json.dumps(document, sort_keys=True)[:-2])
            raise OSError(PRIVATE)

        with patch("run.write_once", write):
            yield

    def test_a_receipt_that_cannot_be_written_stops_the_command(self) -> None:
        for silent, why in ((False, "unexpected"), (True, "no_response")):
            with self.subTest(why), self.broken("0002.json"):
                self.fresh(why)
                stops: Any = ("no_response",) if silent else ()
                self.replays.ends = {("", LATE): [End(stops=stops)]}
                code, found, report = self.stopped()
                self.assertEqual((code, found), (3, [(1, why)]))
                self.assertEqual(self.costs(report["unfinished"]), ["0.01"])
                self.assertEqual(report["spent_usd"], "0.02")

    def test_a_report_that_cannot_be_written_is_said_in_fixed_words(self) -> None:
        cancelled = End(error=asyncio.CancelledError())
        for half in (False, True):
            for want, ends in ((3, []), (130, [cancelled])):
                with (
                    self.subTest(want, half=half),
                    self.broken("report.json", half=half),
                ):
                    self.fresh(f"{want}-{half}")
                    self.replays.ends = {("bug4", EARLY): [*ends]}
                    code, shown = self.command()
                    self.assertEqual(
                        (code, shown.splitlines()[-1]),
                        (want, "error: report.json couldn't be written"),
                    )
                    self.assertFalse((self.out / "report.json").exists())
                    self.assertNotIn("fake-sensitive", shown)
                    for each in (self.document("plan.json"), *self.receipts()):
                        self.assertNotIn("table", set(keys(each)))


class VerifierTests(RefusalTestCase):
    def test_the_verifier_is_the_one_aqa_replay_builds(self) -> None:
        self.bench.config |= {
            "budgets": {"resolve_seconds": 7, "verified_model_usd": 0.2},
            "roles": {"verifier": {"model": OPUS, "effort": "low"}},
        }
        self.bench.save()
        chosen = verified.select(self.root, "conduit", planned(self.twins), None)
        stack = flags.stack_for("conduit")
        strict = run_inputs.strict_runs(chosen, stack, mode="verified")[0]
        spending = Spending(RunRecord.create(self.root), Decimal(1))

        def interrupted() -> bool:
            return False

        ours = verified.verifier(strict, self.client, spending, interrupted)
        theirs = _verifier(strict, spending, interrupted)
        self.assertEqual((ours.seconds, ours.spec), (7, strict.spec))
        for name in ("spending", "spec", "script", "interrupted", "seconds", "stops"):
            self.assertEqual(getattr(ours, name), getattr(theirs, name), name)
        self.assertEqual(ours.router.roles, theirs.router.roles)
        self.assertIsNot(ours.router, theirs.router)

    def test_a_replay_has_a_driver_of_its_own_and_no_healer(self) -> None:
        driver, verify = object(), MagicMock()
        replayed = AsyncMock(return_value="ended")
        strict, scan = cast(StrictRun, object()), NO_SECRETS
        with (
            patch("verified.own_driver", lambda: nullcontext(driver)),
            patch("verified.strict_replay", replayed),
        ):
            found = asyncio.run(verified.replay_once(strict, scan, verify))
        self.assertEqual(found, "ended")
        replayed.assert_awaited_once_with(strict, driver, scan, verify=verify)


class PrivacyTests(VerifiedTestCase):
    def written(self, shown: str) -> str:
        files = [path for path in self.out.rglob("*") if path.is_file()]
        return shown + "".join(path.read_text() for path in files)

    def test_nothing_a_run_showed_or_was_told_leaves_its_record(self) -> None:
        """The verifier's reply, the page's text and each reason hold `PRIVATE`."""
        os.environ |= SECRET
        self.bench.config["secrets"] = BINDING
        self.bench.specs[LATE]["preconditions"]["account"] = ACCOUNT
        silent = End("no_response", stops=("no_response",))
        ends = {
            "completed": End(journal=step(0, "idle")),
            "stopped": End(error=RuntimeError(PRIVATE)),
            "silent": silent,
        }
        for name, end in ends.items():
            with self.subTest(name):
                self.fresh(name)
                self.replays.ends = {("", EARLY): [LOST], ("bug4", EARLY): [end]}
                _, shown = self.command()
                self.assertEqual(len(self.receipts()), 6 + (name != "stopped"))
                for private in ("fake-sensitive", "http", KEY, *SECRET.values()):
                    self.assertNotIn(private, self.written(shown))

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
            code, shown = self.command(limit="0.3")
        self.assertEqual(code, 3)
        self.assertIn("ValueError", shown)
        self.assertNotIn("fake-sensitive", shown)


class SourceTests(RefusalTestCase):
    """The real tree check, in a throwaway repository."""

    def setUp(self) -> None:
        super().setUp()
        self.bench.save()
        self.repo.commit()
        self.fresh(".scratch/out")

    def tools(self) -> Tools:
        return super().tools()._replace(source=starts.read_source)

    def test_a_completed_run_is_no_start_and_no_result(self) -> None:
        """A run of the test split alone writes a start record, and `results.py write`
        takes the report by `--verified` alone."""
        head = self.repo.git("rev-parse", "HEAD").strip()
        folder = self.root / starts.STARTS
        folder.mkdir(parents=True)
        for app in ("conduit", "medusa"):
            found = record(head, app)
            (folder / found.name).write_bytes(found.content)
        before = {path: path.read_bytes() for path in folder.iterdir()}
        code, report = self.ended()
        self.assertEqual((code, report["commit"]), (0, head))
        self.assertEqual({p: p.read_bytes() for p in folder.iterdir()}, before)
        kept = {path for path in self.root.rglob("*") if ".git" not in path.parts}
        out = str(self.out)
        for given in ((out,), (out, "--flake", out), ("--flake", out, "--", out)):
            with self.subTest(given), redirect_stderr(StringIO()) as shown:
                argv = ("write", "--root", str(self.root), *given)
                self.assertEqual(results.main(argv), 2, shown.getvalue())
        after = {path for path in self.root.rglob("*") if ".git" not in path.parts}
        self.assertEqual(after, kept)

    def test_a_change_and_one_that_git_was_told_not_to_show(self) -> None:
        config = (self.bench.qa() / "config.yaml").relative_to(self.root).as_posix()
        self.bench.config["budgets"] = {"resolve_seconds": 5}
        self.refused(f"{self.root}: uncommitted changes, so no report could cite it")
        self.repo.git("update-index", "--skip-worktree", "--", config)
        # It comes before an `--out` that exists.
        self.out.mkdir(parents=True)
        self.refused(
            f"{config}: Git was told not to show its changes (skip-worktree or "
            "assume-unchanged)"
        )


class RealReplayTests(VerifiedTestCase):
    def test_a_real_verified_replay_of_a_loopback_page(self) -> None:
        """The command with its own replay, in Chromium. One run's cost leaves less
        than another's budget, so it ends after one."""
        server = FlagServer()
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        os.environ["CONDUIT_BENCH_PORT"] = str(server.server_address[1])
        self.docker = cast(KeyedDocker, FlagDocker(server))
        self.client = JudgingClient()
        with patch.object(self, "replays", verified.replay_once):
            code, stops, report = self.stopped(limit="0.30")
        self.assertEqual((code, stops), (3, [(1, "spend_limit")]), report)
        (receipt,) = report["runs"]
        self.assertEqual((receipt["outcome"], receipt["spec"]), ("passed", EARLY))
        self.assertTrue(receipt["complete"])
        kept = self.bench.qa() / ".aqa" / "runs" / receipt["run_id"]
        read = {
            name: json.loads((kept / f"{name}.json").read_text())
            for name in ("run", "replay")
        }
        (call,) = receipt["calls"]
        self.assertEqual(call["cost_usd"], "0.01")
        self.assertEqual(json.loads((kept / COSTS).read_text()), call)
        self.assertEqual(read["replay"]["verified_cost_usd"], report["spent_usd"])
        self.assertEqual(read["replay"]["mode"], "verified")
        planned_model = report["models"]["verifier"]["model"]
        self.assertEqual((call["model"], self.client.models), (SONNET, [SONNET]))
        self.assertEqual(read["run"]["models"]["verifier"]["model"], planned_model)
        self.assertEqual(server.log, ["POST /reset", "GET /"])
        # The verifier's rationale is in the run's own record, and nowhere else.
        self.assertIn(PRIVATE, (kept / "replay.json").read_text())
        for path in (path for path in self.out.rglob("*") if path.is_file()):
            for private in (PRIVATE, "http", "Title"):
                self.assertNotIn(private, path.read_text())

    def failed(self, failure: Callable[[], object]) -> Any:
        """What the report says of a command whose first call ends in `failure`, and
        whose every other one is answered: its table by the cost in it."""
        self.maxDiff = None
        server = FlagServer()
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        os.environ["CONDUIT_BENCH_PORT"] = str(server.server_address[1])
        self.docker = cast(KeyedDocker, FlagDocker(server))
        self.client = FailingClient(failure)
        with patch.object(self, "replays", verified.replay_once):
            code, report = self.ended()
        unpriced = report.get("unpriced", {})
        return {
            "exit": code,
            "stops": [(each["after_run"], each["why"]) for each in report["stops"]],
            "runs": [
                (each["number"], each["attempt"], each["outcome"])
                for each in report["runs"]
            ],
            "table": report["table"] and report["table"]["cost_usd"],
            "unpriced": (unpriced.get("calls"), unpriced.get("run")),
        }

    def test_a_first_call_whose_connection_is_reset_ends_the_command(self) -> None:
        """`strict_replay` calls it a `record_error`, which is repeated otherwise."""
        self.assertEqual(
            self.failed(raising(ConnectionResetError(PRIVATE))),
            {
                "exit": 3,
                "stops": [(1, "no_response")],
                "runs": [(1, 1, "record_error")],
                "table": None,
                "unpriced": (1, 1),
            },
        )

    def test_a_first_response_without_usage_counts_ends_the_command(self) -> None:
        """The adapter's own reading of one, which `strict_replay` lets through. Such a
        run has no outcome, so it has no receipt."""
        self.assertEqual(
            self.failed(lambda: _usage(AIMessage(PRIVATE))),
            {
                "exit": 3,
                "stops": [(0, "no_response")],
                "runs": [],
                "table": None,
                "unpriced": (1, 1),
            },
        )


class AdmissionModeTests(unittest.TestCase):
    """The admission that `run_inputs.strict_runs` asks for: strict, unless told."""

    def setUp(self) -> None:
        self.bench = TwinBench(self)

    def selected(self, *specs: str) -> run_inputs.Selection:
        self.bench.save()
        project = run_inputs.project_of(self.bench.root, "conduit")
        return run_inputs.Selection(
            app="conduit",
            split="dev",
            project=project,
            cases=(),
            specs=specs,
            omitted_cases=(),
            omitted_specs=(),
            model_checked=(),
            partial=False,
        )

    def test_a_twin_is_admitted_as_verified_alone(self) -> None:
        stack, chosen = flags.stack_for("conduit"), self.selected(*TWINS)
        with self.assertRaisesRegex(ValueError, "early-model.json: invalid pilot"):
            run_inputs.strict_runs(chosen, stack)
        runs = run_inputs.strict_runs(chosen, stack, mode="verified")
        self.assertEqual([each.spec.frontmatter.id for each in runs], [*TWINS])
        self.assertEqual(runs[0].script.assertions[1].check, "model_verify")

    def test_verified_admission_refuses_all_else_that_strict_does(self) -> None:
        stack = flags.stack_for("conduit")
        self.bench.config["secrets"] = BINDING
        self.bench.specs[LATE]["preconditions"] |= {"account": ACCOUNT}
        with self.assertRaises(UnusableSecretError):
            run_inputs.strict_runs(self.selected(*TWINS), stack, mode="verified")
        self.bench.uncompiled.add(MIDDLE)
        with self.assertRaisesRegex(ValueError, "middle-model.json: invalid compiled"):
            run_inputs.strict_runs(self.selected(*TWINS), stack, mode="verified")
        os.environ["CONDUIT_BENCH_PORT"] = "4110"
        self.bench.config["base_url"] = "http://127.0.0.1:4110"
        with self.assertRaisesRegex(ValueError, "base_url is not the stack's origin"):
            run_inputs.strict_runs(
                self.selected(EARLY), flags.stack_for("conduit"), mode="verified"
            )


class VerifiedDocumentTests(unittest.TestCase):
    """What `scoring.finished_run` reads of a verified replay's document, which the
    runner itself made here."""

    def test_a_verified_document_shows_what_a_runs_does(self) -> None:
        for went in (Went(), Went(checks={"a1": "failed"}, violated=("http_5xx",))):
            with self.subTest(went):
                made = document(went, mode="verified")
                self.assertNotIn("heal_proposal", made)
                found = finished_run(made, script(), journal(went), mode="verified")
                self.assertEqual(found, ended(went))
                self.assertFalse(found.proposed)

    def test_a_proposal_that_a_verified_replay_cannot_make_is_not_read(self) -> None:
        made = document(mode="verified") | {"heal_proposal": {"id": "fake-id"}}
        found = finished_run(made, script(), journal(), mode="verified")
        self.assertFalse(found.proposed)

    def test_each_mode_refuses_the_others_document(self) -> None:
        for given in ("run", "strict"):
            with self.subTest(given):
                with self.assertRaises(ValueError) as raised:
                    finished_run(
                        document(mode=given), script(), journal(), mode="verified"
                    )
                self.assertEqual(
                    str(raised.exception), "sign-in: the document's mode isn't verified"
                )
        made = document(mode="verified") | {"heal_proposal": None}
        with self.assertRaises(ValueError) as raised:
            finished_run(made, script(), journal())
        self.assertEqual(
            str(raised.exception), "sign-in: the document's mode isn't run"
        )


if __name__ == "__main__":
    unittest.main()
