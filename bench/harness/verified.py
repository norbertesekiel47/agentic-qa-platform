"""Run an app's twin specs in verified mode, under a spending limit of their own, and
score them (#485; TESTING.md §5, ADR-0015's #485 amendment).

A twin is a copy of a spec whose visual expectation a model checks (`visual: model`),
which `aqa run`'s path refuses. Each runs once on the clean app and once under each of
its own cases, all of the dev split. Every input is admitted before anything changes, and
no run starts unless its whole budget fits in what is left of `--max-usd`.
verified_report.py has the money and the files; bench/README.md, *The twins, in verified
mode*, the refusals, the stops and the exit codes.

Run: uv run python bench/harness/verified.py conduit --max-usd 5 --out DIR
     [--overlay NAME]
"""

import argparse
import asyncio
import shlex
import shutil
import signal
import sys
import time
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

import flags
import manifest
import overlays
import roster
import run_inputs
import run_report
import starts
import verified_report
from aqa_core.config import Effort
from aqa_core.model_costs import CostRecord
from aqa_core.model_roles import RoutedModel
from aqa_core.project import SpecError
from aqa_runner.anthropic_client import AnthropicClient
from aqa_runner.chat_client import ChatClient, ClientFactory, Reply
from aqa_runner.model_router import ModelRouter
from aqa_runner.model_turns import Spending
from aqa_runner.redaction import Redactor
from aqa_runner.replay_result import Stop
from aqa_runner.strict_replay import Replayed, StrictRun, strict_replay
from aqa_runner.verification import Verifying
from langchain_core.messages import BaseMessage
from langchain_core.tools import BaseTool
from machine import ReadMachine, read_machine
from manifest import VIOLATED, Case
from metrics import CleanRun
from pilot import FAILURES, ReadSource, Source
from pilot_inputs import UnusableSecretError
from pydantic import BaseModel
from roster import Roster, Twin
from run import (
    StoppedError,
    _amount,
    _interrupted,
    _journal,
    _kept,
    _last_line,
    _stopping,
    _typed,
    keyed,
    own_driver,
    refuse_spelled,
    with_key,
)
from run_inputs import Selection
from run_report import Json, Money, Record, Start, stamp, usd
from scoring import FinishedRun, PairRuns, finished_run, score, score_pair
from verified_report import Progress, Unpriced, Why

# What builds one run's verifier, once the run has its record.
type VerifyFactory = Callable[[Spending, Callable[[], bool]], Verifying]
type Single = Callable[[StrictRun, Redactor, VerifyFactory], Awaitable[Replayed]]


async def replay_once(
    run: StrictRun, scan: Redactor, verify: VerifyFactory
) -> Replayed:
    """One verified replay of one spec, with no healer, on a Playwright driver of its
    own."""
    async with own_driver() as playwright:
        return await strict_replay(run, playwright, scan, verify=verify)


def verifier(
    run: StrictRun,
    client: ClientFactory,
    spending: Spending,
    interrupted: Callable[[], bool],
) -> Verifying:
    """One run's verifier, from the config values `aqa replay --mode verified` reads
    (`aqa_cli.replay._verifier`)."""
    router = ModelRouter.from_config(run.config, client)
    seconds = run.config.budgets.resolve_seconds
    return Verifying(router, spending, run.spec, run.script, interrupted, seconds)


class Tools(NamedTuple):
    """What the command acts through and reads by. The tests give fakes."""

    docker: flags.Docker = flags.LocalDocker()
    source: ReadSource = starts.read_source
    client: ClientFactory = AnthropicClient
    single: Single = replay_once
    machine: ReadMachine = read_machine
    roster: Callable[[Path], Roster] = roster.load


@dataclass
class Started:
    """A run that has started. `verifier` is None until the run has its record, without
    which nothing can be spent. `sent` counts its calls to the verifier's model."""

    start: Start
    verifier: Verifying | None = None
    sent: int = 0

    @property
    def marked(self) -> Json:
        made = self.verifier
        run_id = None if made is None else made.spending.record.run_id
        return run_report.mark(self.start, run_id)

    @property
    def calls(self) -> list[CostRecord]:
        return [] if self.verifier is None else self.verifier.spending.calls

    @property
    def stops(self) -> list[Stop]:
        return [] if self.verifier is None else self.verifier.stops

    @property
    def unpriced(self) -> int:
        """How many of the calls it sent have no priced response, which the provider may
        bill. A refusal and its fallback are two calls and two priced responses."""
        return self.sent - len(self.calls)

    def counting(self, client: ClientFactory) -> ClientFactory:
        """`client`, each of whose calls counts as sent."""

        def build(model: RoutedModel, effort: Effort | None) -> ChatClient:
            return Counting(client(model, effort), self)

        return build


@dataclass
class Counting:
    """`client`, with each call counted in `started` just before it is sent. So it counts
    however it ends, a Ctrl-C included (#486)."""

    client: ChatClient
    started: Started

    async def call(
        self,
        messages: Sequence[BaseMessage],
        tools: Sequence[BaseTool],
        schema: type[BaseModel] | None,
    ) -> Reply:
        self.started.sent += 1
        return await self.client.call(messages, tools, schema)


@dataclass
class Run:
    """One command's run: `execute` changes the app, `finish` writes the report."""

    root: Path
    out: Path
    selection: Selection
    runs: tuple[StrictRun, ...]
    source: Source
    money: Money
    plan: Json
    tools: Tools
    progress: Progress
    # Every run so far, the one under way last. It has no receipt yet.
    started: list[Started] = field(default_factory=list)
    code: int | None = None

    async def execute(self) -> int:
        """Every planned run, then the switch back to the clean app, up to a stop. The
        report is written in the loop, so a hung shutdown can't lose it."""
        asyncio.get_running_loop().set_exception_handler(_typed)
        try:
            with _stopping("unexpected"):
                await self._planned()
            self.progress.completed = True
            self.progress.switched_back = self._switch(None)
        except StoppedError as stopped:
            self.stop(stopped.why)
        return self.finish()

    async def _planned(self) -> None:
        with _stopping("switch_failed"):
            flags.build(self.root, self.selection.app, self.tools.docker)
        self._switch(None)
        pairs = [await self._pair(None, run) for run in self.runs]
        cases = self.selection.cases
        for case in cases:
            # Both before the switch, so a stop never follows a wasted one.
            self._affordable()
            if self._read() != self.source:
                raise StoppedError("source_changed")
            self._switch(case)
            own = {row.spec for row in case.expected}
            runs = [run for run in self.runs if run.spec.frontmatter.id in own]
            pairs += [await self._pair(case, run) for run in runs]
        found = score(self.selection.app, cases, pairs, model_checked=())
        self.progress.table = verified_report.table(found, self.progress.receipts)

    async def _pair(self, case: Case | None, run: StrictRun) -> PairRuns:
        """`run`, and its one repeat when it gave no answer (`scoring.UNANSWERED`),
        scored."""
        ended = [await self._ended(case, run)]
        if not ended[0].answered:
            repeats = self.progress.receipts[-1]
            ended.append(await self._ended(case, run, repeats))
        case_id = None if case is None else case.id
        pair, last = PairRuns(case_id, tuple(ended)), len(self.started)
        numbers = range(last - len(ended) + 1, last + 1)
        unanswered = case is None and not ended[-1].answered
        scored: Record | None = None
        if case is not None:
            scored = score_pair(case, pair)
        elif not unanswered:
            scored = self._clean(pair)
        self.progress.pairs.append(
            run_report.pair(case_id, pair.spec_id, numbers, scored)
        )
        if unanswered:
            raise StoppedError("clean_unanswered")
        return pair

    def _clean(self, pair: PairRuns) -> CleanRun:
        """A clean pair's finding, by `score`'s own rule."""
        return score(self.selection.app, (), (pair,), model_checked=()).clean[0]

    async def _ended(
        self, case: Case | None, run: StrictRun, repeats: Json | None = None
    ) -> FinishedRun:
        """One run, its receipt written before anything else starts. It doesn't start
        unless its whole budget fits in the limit, and the command ends after one whose
        cost isn't known."""
        self._affordable()
        case_id = None if case is None else case.id
        attempt = 1 if repeats is None else 2
        number, spec_id = len(self.started) + 1, run.spec.frontmatter.id
        started = Started(Start(number, case_id, spec_id, attempt))
        self.started.append(started)

        def verify(spending: Spending, interrupted: Callable[[], bool]) -> Verifying:
            client = started.counting(self.tools.client)
            made = verifier(run, client, spending, interrupted)
            started.verifier = made
            return made

        # A run that returns as the Ctrl-C lands may have ended because of it.
        with _stopping("unexpected"):
            scan = run_inputs.scan_of(self.runs)
            replayed = await self.tools.single(run, scan, verify)
        finished: FinishedRun | None = None
        try:
            journal = _journal(replayed.record)
            finished = finished_run(
                replayed.document, run.script, journal, mode="verified"
            )
        finally:
            # A refused document or journal stops the command, but the run ended and
            # may have spent money, so its receipt comes first.
            receipt = run_report.receipt(
                started.marked,
                finished,
                started.calls,
                seconds=replayed.seconds,
                repeats=repeats,
            )
            _kept(self.out / "runs" / f"{number:04}.json", receipt)
            self.progress.receipts.append(receipt)
            fault = self._fault(started, replayed)
            if fault is not None:
                self.progress.stop(fault)
        if fault is not None:
            raise StoppedError("unexpected")  # `fault` is noted, and the first counts
        cost = usd(run_report.total(call.cost_usd for call in started.calls))
        print(
            f"{case_id or 'clean'}  {spec_id}  {finished.outcome}  "
            f"{replayed.seconds:.1f} s  {cost} USD",
            flush=True,
        )
        return finished

    def _fault(self, started: Started, replayed: Replayed) -> Why | None:
        """Why the command can't go on after this run's spending, None when it can."""
        stated = replayed.document.get("verified_cost_usd")
        return verified_report.spend_fault(
            self.plan, started.calls, started.stops, stated, started.unpriced
        )

    @property
    def _spent(self) -> Decimal:
        """Every priced response, those of the run under way included."""
        calls = (call for started in self.started for call in started.calls)
        return run_report.total(call.cost_usd for call in calls)

    @property
    def _unpriced(self) -> Unpriced:
        """The calls that nobody priced, of the run that has any."""
        for each in self.started:
            if each.unpriced > 0:
                return Unpriced(each.unpriced, each.start.number)
        return Unpriced()

    @property
    def _under_way(self) -> Started | None:
        ended = len(self.started) == len(self.progress.receipts)
        return None if ended else self.started[-1]

    def _affordable(self) -> None:
        if not self.money.fits(self._spent):
            raise StoppedError("spend_limit")

    def _read(self) -> Source:
        return self.tools.source(self.root, self.out)

    def _switch(self, case: Case | None) -> float:
        """Switch to `case`'s flag alone, or to the clean app: how long it took."""
        flag_ids = () if case is None else (case.flag,)
        with _stopping("switch_failed"):
            began = time.monotonic()
            flags.switch(self.root, self.selection.app, flag_ids, self.tools.docker)
            return time.monotonic() - began

    def stop(self, why: run_report.Why) -> None:
        """Note why the command ends here: a call of the run under way that nobody priced
        before any error that the run ended in, but an interrupt first."""
        cut = self._under_way
        lost = cut is not None and verified_report.lost(cut.unpriced, cut.stops)
        self.progress.stop("no_response" if lost and why != "interrupted" else why)

    def finish(self) -> int:
        """Read the source again, then write the report, once.

        A Ctrl-C counts until the command stops listening to it, which is just before
        it looks for one, as in `flake.Run.finish` (ADR-0015's #470 amendment). So none
        can leave a table beside another exit code."""
        if self.code is not None:
            return self.code
        progress = self.progress
        try:
            with _stopping("unexpected"):
                moved = any(stop["why"] == "source_changed" for stop in progress.stops)
                progress.source_unchanged = self._read() == self.source and not moved
        except StoppedError as stopped:
            progress.interrupted = progress.interrupted or stopped.why == "interrupted"
        if (cut := self._under_way) is not None:
            calls = run_report.costs(cut.calls)
            progress.unfinished = cut.marked | {"calls": calls}
        progress.spent, progress.unpriced = self._spent, self._unpriced
        progress.ended_at = stamp(datetime.now(UTC))
        path = self.out / "report.json"
        # This runs the handler of any that is still waiting, and drops each later one.
        heard = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            progress.interrupted = progress.interrupted or _interrupted()
            _kept(path, verified_report.report_document(self.plan, progress))
            self.code = run_report.exit_code(progress)
        finally:
            # The loop can still hang as it closes, and a Ctrl-C has to end that.
            signal.signal(signal.SIGINT, heard)
        why = ", ".join(str(stop["why"]) for stop in progress.stops)
        ending = "completed" if progress.completed else f"stopped ({why})"
        spent = verified_report.exact(progress.spent)
        _last_line(f"{ending}, {spent} USD spent, exit {self.code}: {path}")
        return self.code


def select(root: Path, app: str, listed: Roster, overlay: str | None) -> Selection:
    """`app`'s twins, each with the dev cases that `listed` has for it, once they obey the
    twin rule, and the project with the overlay of that name laid over its config."""
    twins = [twin for twin in listed.twin_specs if twin.app == app]
    if not twins:
        raise ValueError(f"{app}: no twin in the roster")
    # The dev split's cases come from here alone.
    whole = run_inputs.select(root, app, "dev", (), ())
    refuse_twins(app, twins, whole.model_checked, manifest.load(root).cases)
    specs = whole.model_checked
    rows = {
        case.id: tuple(row for row in case.expected if row.spec in specs)
        for case in whole.cases
    }
    project, laid = whole.project, None
    if overlay is not None:
        laid = overlays.read(root, overlay)
        config = overlays.laid(project.config, laid, whole.split, "verified")
        project = replace(project, config=config)
    return replace(
        whole,
        project=project,
        cases=tuple(
            replace(case, expected=rows[case.id])
            for case in whole.cases
            if rows[case.id]
        ),
        specs=specs,
        model_checked=(),
        overlay=laid,
    )


def refuse_twins(
    app: str,
    twins: Sequence[Twin],
    modelled: Collection[str],
    cases: Mapping[str, Case],
) -> None:
    """Refuse `app`'s `twins` unless each is a spec that a model checks and runs under
    its own dev bugs alone, where it finds a violation (ADR-0022's 2026-12-23 amendment).
    `cases` is the whole manifest, so that a twin under a case of the test split is
    refused too."""
    names = {twin.id for twin in twins}
    rows = [
        (case, row)
        for case in cases.values()
        for row in case.expected
        if case.app == app and row.spec in names
    ]
    listed = {f"{case_id} with {twin.id}" for twin in twins for case_id in twin.cases}
    found = {f"{case.id} with {row.spec}" for case, row in rows}
    for differ, what in (
        (
            names ^ set(modelled),
            "the roster's twins have to be its visual: model specs, and these differ",
        ),
        (
            listed ^ found,
            "a twin's cases in the manifest have to be the roster's, and these differ",
        ),
        (
            {case.id for case, _ in rows if (case.kind, case.split) != ("bug", "dev")},
            "a twin runs only under a dev bug, and these cases aren't one",
        ),
        (
            {f"{case.id} with {r.spec}" for case, r in rows if r.verdict != VIOLATED},
            "a twin's row has to be expectation_violated, and these aren't",
        ),
    ):
        if differ:
            raise ValueError(f"{app}: {what}: {', '.join(sorted(differ))}")


def _prepare(args: argparse.Namespace, tools: Tools, key: str) -> Run:
    """Every input admitted before anything changes, or a refusal: one of our
    ValueErrors, or an error whose type alone is shown. An unusable test secret comes
    last, since it has an exit code of its own."""
    root, out, app = args.root, args.out, args.app
    typed = {"verified.py": Path(sys.argv[0]), "--out": out}
    starts.admit(root, "verified.py", typed)
    source = tools.source(root, out)
    if source.dirty:
        raise ValueError(f"{root}: uncommitted changes, so no report could cite it")
    starts.nothing_hidden(root, out)
    if out.exists():
        raise ValueError(f"{out}: exists")
    if app not in flags.STACKS:
        raise ValueError(f"{app}: no stack for this app")
    stack = flags.stack_for(app)
    selection = select(root, app, tools.roster(root), args.overlay)
    money = verified_report.money_for(selection, args.max_usd)
    if not money.fits(Decimal(0)):
        raise ValueError(
            "--max-usd: less than verified_model_usd, what one run may spend "
            f"({selection.project.root / 'config.yaml'})"
        )
    machine = tools.machine()
    runs = run_inputs.strict_runs(selection, stack, mode="verified")
    refuse_spelled(key, runs)
    hashes = run_inputs.hashes(root, runs)
    plan = verified_report.plan_document(selection, source, money, hashes, machine)
    _open(out, plan)
    laid = "" if args.overlay is None else f", overlay {args.overlay}"
    print(
        f"{app}, verified{laid}: {money.planned_runs} planned runs, worst case "
        f"{usd(money.worst_case)} USD, stops at --max-usd {usd(money.limit)} USD",
        flush=True,
    )
    progress = Progress(commands=[args.command])
    return Run(root, out, selection, runs, source, money, plan, tools, progress)


def _open(out: Path, plan: Json) -> None:
    """Make `--out` with the plan in it. A failure leaves no `--out`."""
    out.mkdir(parents=True)
    try:
        (out / "runs").mkdir()
        _kept(out / "plan.json", plan)
    except OSError:
        shutil.rmtree(out)
        raise


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run an app's twin specs in verified mode and score them."
    )
    parser.add_argument("app")
    parser.add_argument(
        "--max-usd",
        type=_amount,
        required=True,
        metavar="USD",
        help="no run starts unless its whole budget fits in what is left of this",
    )
    parser.add_argument("--out", type=Path, required=True, metavar="DIR")
    parser.add_argument(
        "--overlay",
        metavar="NAME",
        help="run with another verifier's model, one of bench/overlays/",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    root: Path = manifest.REPO_ROOT,
    tools: Tools | None = None,
) -> int:
    typed = sys.argv[1:] if argv is None else argv
    given = Tools() if tools is None else tools

    def command(args: argparse.Namespace, key: str) -> int:
        args.command = shlex.join([sys.argv[0], *typed])
        args.root = root
        return _main(args, given._replace(client=keyed(key, given.client)), key)

    return with_key(typed, _parser(), "verifier", command)


def _main(args: argparse.Namespace, tools: Tools, key: str) -> int:
    try:
        run = _prepare(args, tools, key)
    except (
        ValueError,
        flags.FlagError,
        manifest.ManifestError,
        roster.RosterError,
        SpecError,
        *FAILURES,
    ) as error:
        # Ours name a path, an ID or a variable. Any other can quote its input, a
        # ValueError's subclass included.
        ours = (ValueError, UnusableSecretError, flags.StackVariableError)
        shown = str(error) if type(error) in ours else type(error).__name__
        print(f"error: {shown}", file=sys.stderr)
        return 12 if isinstance(error, UnusableSecretError) else 2
    try:
        with _stopping("unexpected"):
            try:
                return asyncio.run(run.execute())
            except KeyboardInterrupt:
                run.stop("interrupted")
            except SystemExit:
                run.stop("unexpected")
            return run.finish()
    except StoppedError:
        print("error: report.json couldn't be written", file=sys.stderr)
        return 130 if run.progress.interrupted else 3


if __name__ == "__main__":
    sys.exit(main())
