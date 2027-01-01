"""Run one split of an app's cases through `aqa run`'s path and score it: every spec
on the clean app, then under each case's flag (#428; TESTING.md §5, ADR-0015).

Each run is one `aqa run` of one spec, and `scoring.py` judges it. Every input is
admitted before anything changes, and no run starts unless its whole budget fits
in what is left of `--max-usd`. The test split runs only behind its guard
(`starts.py`, #374). bench/README.md, *Benchmark run*, has the files, the exit codes
and what a stopped run leaves.

Run: uv run python bench/harness/run.py conduit --split dev --max-usd 5 --out DIR
     [--case ID ...] [--spec ID ...] [--overlay NAME]
     uv run python bench/harness/run.py conduit --split test --max-usd USD --out DIR
     --content-hash HASH [--rerun-reason TEXT]
     either, typed again with --resume, goes on with the run that stopped in DIR (#430)
"""

import argparse
import asyncio
import json
import os
import shlex
import shutil
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from contextlib import ExitStack, asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Final, NamedTuple

import flags
import freeze
import manifest
import resume
import run_inputs
import run_report
import starts
from aqa_core.config import Effort, ProjectConfig
from aqa_core.model_costs import CostRecord
from aqa_core.model_roles import RoutedModel
from aqa_core.project import SpecError
from aqa_runner.anthropic_client import KEY_VARIABLE, AnthropicClient
from aqa_runner.bound_secrets import PREFIX
from aqa_runner.chat_client import ChatClient, ClientFactory
from aqa_runner.heal import Healing
from aqa_runner.locator_generation import register_identity_engine
from aqa_runner.model_router import ModelRouter
from aqa_runner.model_turns import Spending
from aqa_runner.redaction import Redactor
from aqa_runner.run_record import STEPS
from aqa_runner.strict_replay import Replayed, StrictRun, strict_replay
from machine import ReadMachine, read_machine
from manifest import Case
from metrics import CleanRun
from pilot import FAILURES, ReadSource, Source, git_source
from pilot_inputs import UnusableSecretError
from pilot_report import write_once
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Playwright, async_playwright
from run_inputs import Selection
from run_report import Json, Money, Progress, Record, Setting, Start, Why, usd
from scoring import FinishedRun, PairRuns, finished_run, score, score_pair
from starts import StartRecord

# The largest `--max-usd`, far above any run's worst case. It catches a slip in the
# typing, and allows no spending (ADR-0015's #457 amendment).
MAX_USD: Final = 1000

# What builds one run's healer, once the run has its record.
type HealFactory = Callable[[Spending], Healing]
type Single = Callable[[StrictRun, Redactor, HealFactory], Awaitable[Replayed]]


@asynccontextmanager
async def own_driver() -> AsyncIterator[Playwright]:
    """A Playwright driver for one run alone, with our selector engines: one that dies
    can't spoil the next run, and failing to stop it changes nothing."""
    playwright = await async_playwright().start()
    try:
        await register_identity_engine(playwright)
        yield playwright
    finally:
        with suppress(OSError, PlaywrightError):
            await playwright.stop()


async def aqa_run(run: StrictRun, scan: Redactor, heal: HealFactory) -> Replayed:
    """One `aqa run` of one spec, on a Playwright driver of its own."""
    async with own_driver() as playwright:
        return await strict_replay(run, playwright, scan, heal=heal)


def healer(config: ProjectConfig, client: ClientFactory, spending: Spending) -> Healing:
    """One run's healer, from the config values `aqa run` reads
    (`aqa_cli.run._repair`)."""
    return Healing(
        ModelRouter.from_config(config, client),
        spending,
        config.budgets.heal_turns,
        config.budgets.resolve_seconds,
        config.heal.perception,
    )


def keyed(key: str, client: ClientFactory) -> ClientFactory:
    """`client`, with the provider key in the environment only while it builds
    one. Building doesn't await, so no process can start meanwhile and inherit it."""

    def build(model: RoutedModel, effort: Effort | None) -> ChatClient:
        try:
            os.environ[KEY_VARIABLE] = key
            return client(model, effort)
        finally:
            os.environ.pop(KEY_VARIABLE, None)

    return build


def with_key(
    typed: Sequence[str],
    parser: argparse.ArgumentParser,
    role: str,
    command: Callable[[argparse.Namespace, str], int],
) -> int:
    """The exit code of `command`, given what `parser` reads in `typed` and the provider
    key, which `role` calls its model with. The key is out of the environment that git,
    Docker and Playwright's driver inherit until `command` ends, however it ends. A
    command line that holds it is refused, and so is a key that isn't set."""
    key = os.environ.get(KEY_VARIABLE)
    # Before argparse, which quotes what it refuses.
    if key and any(key in each for each in (sys.argv[0], *typed)):
        print(
            f"error: the command holds the value of {KEY_VARIABLE}, and it is kept as "
            "typed",
            file=sys.stderr,
        )
        return 2
    args = parser.parse_args(typed)
    if not key:
        print(
            f"error: {KEY_VARIABLE}: not set, and the {role} needs it", file=sys.stderr
        )
        return 2
    del os.environ[KEY_VARIABLE]
    try:
        return command(args, key)
    finally:
        os.environ[KEY_VARIABLE] = key


def refuse_spelled(key: str, runs: Sequence[StrictRun]) -> None:
    """Refuse a test secret of `runs` that the provider key holds. `bound_secrets` looks
    for such a value in the environment, which `key` has left."""
    if run_inputs.scan_of(runs).spells(key):
        raise UnusableSecretError(
            f"{PREFIX}*: a test secret's value is in {KEY_VARIABLE} too, and Docker, "
            "git and Playwright's driver inherit the test secrets"
        )


class StoppedError(Exception):
    """The command stops here, before every planned run has ended."""

    def __init__(self, why: Why) -> None:
        super().__init__(why)
        self.why = why


def _interrupted() -> bool:
    """Whether a Ctrl-C has asked this task to end. Docker, git and the driver die
    of the same one, and can fail before the cancellation gets here."""
    try:
        task = asyncio.current_task()
    except RuntimeError:  # the loop has ended, and main says why
        return False
    return task is not None and task.cancelling() > 0


@contextmanager
def _stopping(why: Why) -> Iterator[None]:
    """Any error as a StoppedError(`why`), keeping none of its text; or, whether or
    not the block failed, `interrupted` once a Ctrl-C has asked for the end."""
    try:
        yield
    except StoppedError:
        raise
    except asyncio.CancelledError as error:
        raise StoppedError("interrupted") from error
    except Exception as error:
        raise StoppedError("interrupted" if _interrupted() else why) from error
    if _interrupted():
        raise StoppedError("interrupted")


class Tools(NamedTuple):
    """What the command acts through. The tests give fakes."""

    docker: flags.Docker
    source: ReadSource
    client: ClientFactory
    single: Single
    machine: ReadMachine


@dataclass
class Run:
    """One command's run: `execute` changes the app, `finish` writes the report.

    A resumed command walks the runs that ended before it too: `kept` has what they
    showed, and `earlier` what they cost."""

    root: Path
    out: Path
    selection: Selection
    runs: tuple[StrictRun, ...]
    start: Source
    money: Money
    plan: Json
    tools: Tools
    progress: Progress = field(default_factory=Progress)
    kept: tuple[FinishedRun, ...] = ()
    earlier: Decimal = Decimal(0)
    # How many runs were walked, the kept ones first.
    walked: int = 0
    # The case that is switched on, None for the clean app: () before the first
    # switch. And how long that switch took, until a run's receipt has it.
    on: tuple[Case | None, ...] = ()
    switched: float | None = None
    # Every run's spend, the one under way included.
    spendings: list[Spending] = field(default_factory=list)
    # The start mark of the run under way, and its spend.
    under_way: tuple[Json, Spending] | None = None
    code: int | None = None

    async def execute(self) -> int:
        """Every planned run, then the switch back to the clean app, up to a stop.
        The report is written in the loop, so a hung shutdown can't lose it."""
        asyncio.get_running_loop().set_exception_handler(_typed)
        try:
            with _stopping("unexpected"):
                await self._planned()
            self.progress.completed = True
            self.progress.switched_back = self._switch(None)
        except StoppedError as stopped:
            self.progress.stop(stopped.why)
        return self.finish()

    async def _planned(self) -> None:
        app, cases = self.selection.app, self.selection.cases
        pairs: list[PairRuns] = []
        for case in (None, *cases):
            pairs += await self._state(case)
        if not self.selection.partial:
            twins = self.selection.model_checked
            found = score(app, cases, pairs, model_checked=twins)
            self.progress.scores = run_report.scores(found)

    async def _state(self, case: Case | None) -> list[PairRuns]:
        """Every selected spec's pair with `case` switched on, or on the clean app. A
        state whose runs are all kept isn't switched on."""
        if self.walked >= len(self.kept):
            self._turn_to(case)
        if case is not None:
            self.progress.pairs.extend(
                run_report.model_checked(case.id, row.spec)
                for row in case.expected
                if row.spec in self.selection.model_checked
            )
        return [await self._pair(case, run) for run in self.runs]

    def _turn_to(self, case: Case | None) -> None:
        """Have `case`'s flag on alone, or the clean app. The command's first switch
        follows the one build."""
        if self.on == (case,):
            return
        if case is not None:
            # Both before the switch, so a stop never follows a wasted one.
            self._affordable()
            if self._source() != self.start:
                raise StoppedError("source_changed")
        if not self.on:
            with _stopping("switch_failed"):
                flags.build(self.root, self.selection.app, self.tools.docker)
        self.switched, self.on = self._switch(case), (case,)

    async def _pair(self, case: Case | None, run: StrictRun) -> PairRuns:
        """`run`, and its one repeat when it gave no answer (`scoring.UNANSWERED`),
        scored."""
        case_id, first = None if case is None else case.id, self.walked
        ended = [await self._ended(case, run)]
        if not ended[0].answered:
            repeats = self.progress.receipts[first]
            ended.append(await self._ended(case, run, repeats))
        pair = PairRuns(case_id, tuple(ended))
        numbers = [first + number for number, _ in enumerate(ended, 1)]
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
        twins = self.selection.model_checked
        return score(self.selection.app, (), (pair,), model_checked=twins).clean[0]

    async def _ended(
        self, case: Case | None, run: StrictRun, repeats: Json | None = None
    ) -> FinishedRun:
        """One run, its start mark written before it acts and its receipt before
        anything else starts. A kept one has both, and isn't made again."""
        self.walked += 1
        if self.walked <= len(self.kept):
            return self.kept[self.walked - 1]
        self._turn_to(case)
        self._affordable()
        case_id, number = None if case is None else case.id, self.walked
        attempt = 1 if repeats is None else 2
        start = Start(number, case_id, run.spec.frontmatter.id, attempt)
        # Without a run record, nothing calls the healer's factory.
        marked, calls = run_report.mark(start, None), list[CostRecord]()

        def heal(spending: Spending) -> Healing:
            nonlocal marked, calls
            marked = run_report.mark(start, spending.record.run_id)
            # Or a power cut could leave a mark that leads to no record.
            starts.forced(spending.record.path)
            _kept(self.out / "runs" / f"{number:04}.started.json", marked)
            calls = spending.calls
            self.spendings.append(spending)
            self.under_way = (marked, spending)
            return healer(run.config, self.tools.client, spending)

        # A run that returns as the Ctrl-C lands may have ended because of it.
        with _stopping("unexpected"):
            replayed = await self.tools.single(run, run_inputs.scan_of(self.runs), heal)
        finished: FinishedRun | None = None
        try:
            finished = _judged(replayed, run)
        finally:
            # A refused document or journal stops the command, but the run ended
            # and may have spent money, so its receipt comes first.
            receipt = run_report.receipt(
                marked,
                finished,
                calls,
                seconds=replayed.seconds,
                switch_seconds=self.switched,
                repeats=repeats,
            )
            _kept(self.out / "runs" / resume.numbered(number), receipt)
            self.progress.receipts.append(receipt)
            self.under_way = self.switched = None
        cost = usd(run_report.total(call.cost_usd for call in calls))
        print(
            f"{case_id or 'clean'}  {start.spec}  {finished.outcome}  "
            f"{replayed.seconds:.1f} s  {cost} USD",
            flush=True,
        )
        return finished

    @property
    def _spent(self) -> Decimal:
        calls = (call for spending in self.spendings for call in spending.calls)
        return run_report.total([self.earlier, *(call.cost_usd for call in calls)])

    def _affordable(self) -> None:
        if not self.money.fits(self._spent):
            raise StoppedError("spend_limit")

    def _source(self) -> Source:
        return self.tools.source(self.root, self.out)

    def _switch(self, case: Case | None) -> float:
        """Switch to `case`'s flag alone, or to the clean app: how long the whole
        call took, its checks included."""
        flag_ids = () if case is None else (case.flag,)
        with _stopping("switch_failed"):
            began = time.monotonic()
            flags.switch(self.root, self.selection.app, flag_ids, self.tools.docker)
            return time.monotonic() - began

    def finish(self) -> int:
        """Read the source again, then write the report, once."""
        if self.code is not None:
            return self.code
        progress = self.progress
        try:
            with _stopping("unexpected"):
                moved = any(stop["why"] == "source_changed" for stop in progress.stops)
                progress.source_unchanged = self._source() == self.start and not moved
        except StoppedError as stopped:
            progress.interrupted = progress.interrupted or stopped.why == "interrupted"
        if self.under_way is not None:
            marked, spending = self.under_way
            calls = run_report.costs(spending.calls)
            progress.unfinished = marked | {"calls": calls}
        progress.spent = self._spent
        progress.ended_at = run_report.stamp(datetime.now(UTC))
        path = self.out / "report.json"
        _kept(path, run_report.report_document(self.plan, progress))
        self.code = run_report.exit_code(progress)
        why = ", ".join(str(stop["why"]) for stop in progress.stops)
        ending = "completed" if progress.completed else f"stopped ({why})"
        _last_line(
            f"{ending}, {usd(progress.spent)} USD spent, exit {self.code}: {path}"
        )
        return self.code


def _judged(replayed: Replayed, run: StrictRun) -> FinishedRun:
    """What `replayed` showed. Only here are a run's document and journal read."""
    return finished_run(replayed.document, run.script, _journal(replayed.record))


def _journal(record: Path | None) -> list[dict[str, object]]:
    """Each line of the run's `steps.jsonl`: none without a record, or when the run
    ended before its first step. A record that took no more lines can leave the
    last one cut short, with no newline, which says nothing."""
    if record is None:
        return []
    try:
        text = (record / STEPS).read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    *lines, _cut = text.split("\n")
    return [json.loads(line) for line in lines]


def _last_line(text: str) -> None:
    """Print `text`, once the report is written. With nobody left to read it, nothing
    changes, the exit code included: Python flushes stdout again as it exits, and
    would exit 120."""
    with suppress(OSError, ValueError):
        try:
            print(text, flush=True)
        except OSError:
            with Path(os.devnull).open("wb") as nowhere:
                os.dup2(nowhere.fileno(), sys.stdout.fileno())


def _kept(path: Path, document: Json) -> None:
    """Write `document` once and force it to disk, with the directories that lead
    to it, as a run record's journals are: a resumed run counts on it (#430). One
    that can't be finished, whatever the reason, leaves no file: half of one would
    look like what a power cut tore."""
    there = path.exists()
    try:
        write_once(path, document)
        starts.forced(path)
    except BaseException:
        if not there:
            path.unlink(missing_ok=True)
        raise


def _typed(_: asyncio.AbstractEventLoop, report: dict[str, Any]) -> None:
    """A background task's error by its type: asyncio's own handler prints its
    text, which can quote a page or a path."""
    name = type(report.get("exception")).__name__
    print(f"error in a background task: {name}", file=sys.stderr)


def _prepare(args: argparse.Namespace, tools: Tools, key: str) -> Run:
    """Every input admitted before anything changes, or a refusal: one of our
    ValueErrors, or an error whose type alone is shown. An unusable test secret
    comes last of what every run refuses, since it has an exit code of its own."""
    root, out, app = args.root, args.out, args.app
    start, earlier = _guarded(args, tools)
    stopped = _stopped(args) if args.resume else None
    if stopped is None and out.exists():
        raise ValueError(f"{out}: exists")
    if app not in flags.STACKS:
        raise ValueError(f"{app}: no stack for this app")
    stack = flags.stack_for(app)
    selection = run_inputs.select(
        root, app, args.split, args.case, args.spec, overlay=args.overlay
    )
    money = run_report.money_for(selection, args.max_usd)
    if not money.fits(Decimal(0)):
        raise ValueError(
            "--max-usd: less than heal_model_usd, what one run may spend "
            f"({selection.project.root / 'config.yaml'})"
        )
    if not selection.partial:
        run_inputs.rehearse(selection)
    setting = Setting(tools.machine(), freeze.committed(root), args.rerun_reason)
    runs = run_inputs.strict_runs(selection, stack)
    refuse_spelled(key, runs)
    hashes = run_inputs.hashes(root, runs)
    plan = run_report.plan_document(selection, start, money, hashes, setting)
    run = Run(root, out, selection, runs, start, money, plan, tools)
    if stopped is not None:
        _go_on(args, run, stopped)
        return run
    _open(args, plan, earlier)
    laid = "" if args.overlay is None else f", overlay {args.overlay}"
    print(
        f"{app}, {args.split} split{laid}{', partial' if selection.partial else ''}: "
        f"{money.planned_runs} planned runs, worst case {usd(money.worst_case)} USD, "
        f"expected limit {usd(money.expected_limit)} USD, "
        f"stops at --max-usd {usd(money.limit)} USD",
        flush=True,
    )
    run.progress.commands.append(args.command)
    return run


def _stopped(args: argparse.Namespace) -> dict[str, Any]:
    """The plan of the run in `--out`, which is this command's alone from now on. On
    the test split that run also gives its reason."""
    args.held.enter_context(resume.locked(args.out))
    plan = resume.stopped_plan(args.out)
    if args.split == "test":
        args.rerun_reason = plan.get("rerun_reason")
    return plan


def _go_on(args: argparse.Namespace, run: Run, stopped: dict[str, Any]) -> None:
    """Have `run` go on with the one that `stopped` is the plan of, once it is the same
    run and all that it left fits together."""
    out, qa = args.out, run.selection.project.root
    resume.same_plan(out, stopped, run.plan)
    record = _started(args, run)
    found = resume.read(out, stopped, qa)
    if record is not None:
        _still_whole(out, found, record, qa)
    if found.missing and not run.money.fits(found.spent):
        raise ValueError(
            "--max-usd: less than the run has spent and one more run may spend"
        )
    _started(args, run)  # Another command can have started the app since.
    _take_up(out, found, args.command)
    run.plan, run.kept, run.earlier = stopped, found.finished, found.spent
    run.progress = Progress(
        receipts=found.receipts,
        stops=found.stops,
        commands=[*found.commands, args.command],
    )
    print(
        f"resumed after run {len(found.receipts)}, {usd(found.spent)} USD already "
        f"spent, stops at --max-usd {usd(run.money.limit)} USD",
        flush=True,
    )


def _started(args: argparse.Namespace, run: Run) -> StartRecord | None:
    """The start record that `run` goes on under, None on dev."""
    if args.split == "dev":
        return None
    with starts.refusing():
        return starts.resumed(args.root, run.plan)


def _still_whole(
    out: Path, found: resume.Stopped, record: StartRecord, qa: Path
) -> None:
    """Refuse a test run whose source changed, or that went on without `out`."""
    if found.stops[-1]["why"] == "source_changed":
        raise ValueError(
            f"{out / 'report.json'}: source_unchanged: false, so no commit has the "
            "numbers of this run"
        )
    resume.nothing_newer(out, found, record.started_at, qa)


def _take_up(out: Path, found: resume.Stopped, typed: str) -> None:
    """Write what this command has to before it runs anything: its line, then the
    receipt of the run that was cut short, then the earlier report under another name.
    One that fails undoes those before it. A kill between two of them leaves an `--out`
    that can be resumed."""
    number = len(found.commands) + 1
    line, report = out / "commands" / resume.numbered(number), out / "report.json"
    receipt = out / "runs" / resume.numbered(len(found.receipts))
    aside = found.aside
    undo: list[Callable[[], object]] = []
    try:
        _kept(line, run_report.command(number, typed, found.stops[-1]))
        undo.append(line.unlink)
        if found.closing is not None:
            _kept(receipt, found.closing)
            undo.append(receipt.unlink)
        if aside is not None:
            report.rename(aside)
            undo.append(lambda: aside.rename(report))
            starts.forced(aside)
    except (OSError, ValueError):
        for each in reversed(undo):
            each()
        raise


def _guarded(
    args: argparse.Namespace, tools: Tools
) -> tuple[Source, tuple[StartRecord, ...]]:
    """A clean source that a report can cite. On the test split, also the app's
    earlier runs, once the guard lets it run (again), or go on."""
    if args.resume and args.rerun_reason is not None:
        raise ValueError("--rerun-reason: not with --resume")
    if args.split == "dev":
        if args.rerun_reason is not None:
            raise ValueError("--rerun-reason: only with --split test")
        if args.content_hash is not None:
            raise ValueError("--content-hash: only with --split test")
        return _clean(args, tools), ()
    with starts.refusing():
        starts.admit(args.root, "run.py", args.typed)
        if args.case or args.spec:
            raise ValueError("--case and --spec: the test split runs whole")
        # An empty name counts as given.
        if args.overlay is not None:
            raise ValueError(
                "--overlay: the test split runs on the committed config alone"
            )
        content_hash = starts.stated(args.content_hash)
        source = _clean(args, tools)
        return source, starts.guard(
            args.root,
            args.out,
            args.app,
            args.rerun_reason,
            content_hash=content_hash,
            resume=args.resume,
        )


def _clean(args: argparse.Namespace, tools: Tools) -> Source:
    source = tools.source(args.root, args.out)
    if source.dirty:
        raise ValueError(
            f"{args.root}: uncommitted changes, so no report could cite it"
        )
    return source


def _open(
    args: argparse.Namespace, plan: Json, earlier: tuple[StartRecord, ...]
) -> None:
    """Make `--out` with this command and the plan in it. On the test split the start
    record comes last, and once it is in place the run counts. A failure leaves no
    `--out`."""
    out, record = args.out, None
    if args.split == "test":
        with starts.refusing():
            record = starts.next_record(plan, earlier, datetime.now(UTC))
    out.mkdir(parents=True)
    try:
        args.held.enter_context(resume.locked(out))
        for name in ("commands", "runs"):
            (out / name).mkdir()
        first = run_report.command(1, args.command, None)
        _kept(out / "commands" / resume.numbered(1), first)
        _kept(out / "plan.json", plan)
        if record is not None:
            with starts.refusing():
                starts.claim(args.root, record)
    except (OSError, ValueError):
        shutil.rmtree(out)
        raise


def _split(text: str) -> str:
    if text not in ("dev", "test"):
        raise argparse.ArgumentTypeError("must be dev or test")
    return text


def _amount(text: str) -> Decimal:
    """An amount in dollars, up to `MAX_USD`. An infinite one would switch the limit
    off, and a huge one can't be printed."""
    with suppress(InvalidOperation):
        amount = Decimal(text)
        if amount.is_finite() and amount <= MAX_USD:
            return amount
    raise argparse.ArgumentTypeError(
        f"must be an amount in US dollars, such as 5, and at most {MAX_USD}"
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run an app's dev or test split through aqa run's path and score it."
    )
    parser.add_argument("--root", type=Path)
    parser.add_argument("app")
    parser.add_argument("--split", type=_split, required=True, metavar="dev|test")
    parser.add_argument("--max-usd", type=_amount, required=True, metavar="USD")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", action="append", default=[], metavar="ID")
    parser.add_argument("--spec", action="append", default=[], metavar="ID")
    parser.add_argument(
        "--overlay",
        metavar="NAME",
        help="run one ablation configuration of bench/overlays/, on dev alone",
    )
    parser.add_argument(
        "--content-hash",
        metavar="HASH",
        help="which frozen benchmark --split test is to run, so that no slip starts it: "
        f"the first 12 to 64 characters of the hash in {freeze.CONTENT_HASH}",
    )
    parser.add_argument(
        "--rerun-reason",
        metavar="TEXT",
        help="why an app's test split runs again: one line, which is published",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="go on with the run that stopped in --out, making none of its runs again",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    docker: flags.Docker | None = None,
    source: ReadSource | None = None,
    client: ClientFactory = AnthropicClient,
    single: Single = aqa_run,
    *,
    machine: ReadMachine = read_machine,
) -> int:
    typed = sys.argv[1:] if argv is None else argv

    def command(args: argparse.Namespace, key: str) -> int:
        args.command = shlex.join([sys.argv[0], *typed])
        # What the test split refuses an absolute path in: the default isn't typed.
        started = Path(sys.argv[0])
        args.typed = {"run.py": started, "--root": args.root, "--out": args.out}
        args.root = args.root or manifest.REPO_ROOT
        read = source or (git_source if args.split == "dev" else starts.read_source)
        docked = docker or flags.LocalDocker()
        tools = Tools(docked, read, keyed(key, client), single, machine)
        with ExitStack() as args.held:  # `--out`'s lock, once it is taken
            return _main(args, tools, key)

    return with_key(typed, _parser(), "healer", command)


def _main(args: argparse.Namespace, tools: Tools, key: str) -> int:
    try:
        run = _prepare(args, tools, key)
    except (
        ValueError,
        flags.FlagError,
        manifest.ManifestError,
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
                run.progress.stop("interrupted")
            except SystemExit:
                run.progress.stop("unexpected")
            return run.finish()
    except StoppedError:
        print("error: report.json couldn't be written", file=sys.stderr)
        return 130 if run.progress.interrupted else 3


if __name__ == "__main__":
    sys.exit(main())
