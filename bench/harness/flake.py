"""Measure how often an app's specs flake, and how long a replay takes, on the clean
app (#375; TESTING.md §5, ADR-0015).

Each replay is one strict replay of a spec's committed script, and any model client is
refused while they run (`no_client`). Every input is admitted before anything changes,
no case is switched on, and a run that stops is void. flake_report.py has the files
and the figures; bench/README.md, *Flake and replay time*, what they leave out.

Run: uv run python bench/harness/flake.py conduit --out DIR
     uv run python bench/harness/flake.py conduit --out DIR --diagnostic
     [--repeat N] [--spec ID ...]
"""

import argparse
import asyncio
import os
import shlex
import shutil
import signal
import sys
import time
from collections.abc import Awaitable, Callable, Collection, Iterator, Sequence
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, NamedTuple, NoReturn
from unittest.mock import patch

import anthropic
import flags
import flake_report
import manifest
import roster
import run_inputs
import starts
from anthropic._base_client import AsyncAPIClient, SyncAPIClient
from aqa_core.project import SpecError
from aqa_runner.anthropic_client import KEY_VARIABLE, AnthropicClient
from aqa_runner.locator_generation import register_identity_engine
from aqa_runner.model_router import ModelRouter
from aqa_runner.redaction import Redactor
from aqa_runner.strict_replay import Replayed, StrictRun, strict_replay
from flake_report import FULL_REPEAT, TIMED, TIMING_SAMPLES, Kind, Progress, Size, Start
from langchain_anthropic import ChatAnthropic
from machine import ReadMachine, read_machine
from pilot import FAILURES, ReadSource, Source
from pilot_inputs import UnusableSecretError
from pilot_report import write_once
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright
from roster import Roster
from run import StoppedError, _interrupted, _kept, _stopping, _typed
from run_inputs import Selection
from run_report import Json, stamp

type Single = Callable[[StrictRun, Redactor], Awaitable[Replayed]]

# Every class that a model client of ours is built through, then the two that every
# client of the Anthropic SDK inherits from. They are private there, so the import has
# no fallback, and test_flake.py finds a client that no longer has either.
CLIENTS: Final[tuple[type, ...]] = (
    ModelRouter,
    AnthropicClient,
    ChatAnthropic,
    anthropic.Anthropic,
    anthropic.AsyncAnthropic,
    SyncAPIClient,
    AsyncAPIClient,
)


class ClientBuiltError(Exception):
    """A model client was asked for where none may be built."""


@dataclass
class Watch:
    """How many model clients anything in this process has asked for."""

    built: int = 0


@contextmanager
def no_client() -> Iterator[Watch]:
    """Refuse and count every model client, so that none exists and nothing can be
    spent. One client counts once: the first constructor it reaches raises. It can't
    see another process, or a provider called without CLIENTS."""
    watch = Watch()

    def refuse(*_: object, **__: object) -> NoReturn:
        watch.built += 1
        raise ClientBuiltError

    with ExitStack() as patches:
        for client in CLIENTS:
            # ChatAnthropic inherits its `__init__`. mock takes ours off again, where
            # writing the inherited one back would leave a copy behind.
            patches.enter_context(patch.object(client, "__init__", refuse))
        yield watch


async def replay_once(run: StrictRun, scan: Redactor) -> Replayed:
    """One strict replay of one spec, with no healer and no verifier, on a Playwright
    driver of its own: failing to stop it changes nothing."""
    playwright = await async_playwright().start()
    try:
        await register_identity_engine(playwright)
        return await strict_replay(run, playwright, scan)
    finally:
        with suppress(OSError, PlaywrightError):
            await playwright.stop()


class Tools(NamedTuple):
    """What the command acts through and reads by. The tests give fakes."""

    docker: flags.Docker = flags.LocalDocker()
    source: ReadSource = starts.read_source
    single: Single = replay_once
    machine: ReadMachine = read_machine
    roster: Callable[[Path], Roster] = roster.load


@dataclass
class Run:
    """One command's run: `execute` replays on the clean app, `finish` writes the
    report. `timed` are the designated specs among `runs`."""

    root: Path
    out: Path
    app: str
    runs: tuple[StrictRun, ...]
    timed: tuple[StrictRun, ...]
    repeat: int
    start: Source
    plan: Json
    tools: Tools
    progress: Progress
    watch: Watch = field(default_factory=Watch)
    code: int | None = None

    async def execute(self) -> int:
        """Both passes, up to a stop. The report is written in the loop, so a hung
        shutdown can't lose it."""
        asyncio.get_running_loop().set_exception_handler(_typed)
        try:
            with _stopping("unexpected"):
                await self._planned()
            self.progress.completed = True
        except StoppedError as stopped:
            self.stop(stopped.why)
        return self.finish()

    async def _planned(self) -> None:
        with _stopping("switch_failed"):
            flags.build(self.root, self.app, self.tools.docker)
        timing = TIMING_SAMPLES if self.timed else 0
        for number in range(1, timing + 1):
            self._unchanged()
            for run in self.timed:
                self._switch()
                for kind in TIMED:
                    await self._replay(kind, number, run)
        self._switch()
        for number in range(1, self.repeat + 1):
            self._unchanged()
            for run in self.runs:
                await self._replay("flake", number, run)
        self._check_clients()

    async def _replay(self, kind: Kind, round_: int, run: StrictRun) -> None:
        """One replay, and its receipt before anything else starts. It is never made
        again, however it ends."""
        self._check_clients()
        spec, progress = run.spec.frontmatter.id, self.progress
        scan = run_inputs.scan_of(self.runs)
        start = Start(len(progress.receipts) + 1, kind, round_, spec)
        progress.unfinished = start
        # A replay that returns as the Ctrl-C lands may have ended because of it.
        with _stopping("unexpected"):
            began = time.monotonic()
            replayed = await self.tools.single(run, scan)
            took = time.monotonic() - began
        # No client was asked for before it, so every one was during it.
        receipt = flake_report.receipt(start, replayed, took, self.watch.built)
        write_once(self.out / "runs" / f"{start.number:04}.json", receipt)
        progress.receipts.append(receipt)
        progress.unfinished = None
        print(
            f"{kind} {round_}  {spec}  {replayed.outcome}  {replayed.seconds:.1f} s",
            flush=True,
        )

    def _check_clients(self) -> None:
        """The count decides, since what asked for a client can swallow its error."""
        if self.watch.built:
            raise ClientBuiltError

    def _unchanged(self) -> None:
        if self._source() != self.start:
            raise StoppedError("source_changed")

    def _source(self) -> Source:
        return self.tools.source(self.root, self.out)

    def _switch(self) -> None:
        """Recreate the app clean. No flag is ever given, so no case is switched on."""
        with _stopping("switch_failed"):
            flags.switch(self.root, self.app, (), self.tools.docker)

    def stop(self, why: flake_report.Why) -> None:
        """Note why the command ends here: a model client before any error that it
        ended in, but an interrupt first."""
        client = self.watch.built and why != "interrupted"
        self.progress.stop("client_built" if client else why)

    def finish(self) -> int:
        """Read the source again, then write the report, once.

        A Ctrl-C counts until the command stops listening to it, which is just before
        it looks for one (ADR-0015's #470 amendment). So none can land between that
        look, the report and the exit code, and the two always agree."""
        if self.code is not None:
            return self.code
        progress = self.progress
        try:
            with _stopping("unexpected"):
                moved = any(stop["why"] == "source_changed" for stop in progress.stops)
                progress.source_unchanged = self._source() == self.start and not moved
        except StoppedError as stopped:
            progress.interrupted = progress.interrupted or stopped.why == "interrupted"
        progress.ended_at = stamp(datetime.now(UTC))
        path = self.out / "report.json"
        # This runs the handler of any that is still waiting, and drops each later one.
        heard = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            progress.interrupted = progress.interrupted or _interrupted()
            self._count_clients()
            _kept(path, flake_report.report_document(self.plan, progress))
            self.code = flake_report.exit_code(progress)
        finally:
            # The loop can still hang as it closes, and a Ctrl-C has to end that.
            signal.signal(signal.SIGINT, heard)
        why = ", ".join(str(stop["why"]) for stop in progress.stops)
        ending = "completed" if progress.completed else f"stopped ({why})"
        print(f"{ending}, exit {self.code}: {path}")
        return self.code

    def _count_clients(self) -> None:
        """Note the count, and why the command ends here when it is above 0 and no
        stop says so yet: the last read of the source can ask for a client too."""
        progress = self.progress
        progress.clients_built = self.watch.built
        noted = any(stop["why"] == "client_built" for stop in progress.stops)
        if progress.clients_built and not noted:
            progress.completed = False
            progress.stop("client_built")


def _prepare(args: argparse.Namespace, tools: Tools) -> Run:
    """Every input admitted before anything changes, or a refusal: one of our
    ValueErrors, or an error whose type alone is shown. An unusable test secret
    comes last, since it has an exit code of its own."""
    root, out, app = args.root, args.out, args.app
    typed = {"flake.py": Path(sys.argv[0]), "--out": out}
    starts.admit(root, "flake.py", typed)
    if not args.diagnostic:
        _undiagnosed(args)
    start = tools.source(root, out)
    if start.dirty:
        raise ValueError(f"{root}: uncommitted changes, so no report could cite it")
    # The guard asks for both hash files too, but a flake run reads no split.
    starts.nothing_hidden(root, out)
    if out.exists():
        raise ValueError(f"{out}: exists")
    if app not in flags.STACKS:
        raise ValueError(f"{app}: no stack for this app")
    stack = flags.stack_for(app)
    planned = tools.roster(root)
    # A split picks cases alone, and none of them is switched on here.
    selection = run_inputs.select(root, app, "dev", (), args.spec)
    if not args.diagnostic:
        _whole(selection, planned.specs[app])
    machine = tools.machine()
    runs = run_inputs.strict_runs(selection, stack)
    designated = planned.ten_step_specs[app]
    timed = tuple(run for run in runs if run.spec.frontmatter.id in designated)
    steps = {run.spec.frontmatter.id: len(run.script.steps) for run in timed}
    size = Size(args.repeat, args.diagnostic, steps)
    hashes = run_inputs.hashes(root, runs)
    plan = flake_report.plan_document(selection, start, size, hashes, machine)
    _open(out, plan)
    print(
        f"{app}, clean{', diagnostic' if args.diagnostic else ''}: {len(timed)} specs "
        f"timed {TIMING_SAMPLES} times cold and back to back, then {len(runs)} specs "
        f"replayed {args.repeat} times",
        flush=True,
    )
    return Run(
        root=root,
        out=out,
        app=app,
        runs=runs,
        timed=timed,
        repeat=args.repeat,
        start=start,
        plan=plan,
        tools=tools,
        progress=Progress(commands=[args.command]),
    )


def _undiagnosed(args: argparse.Namespace) -> None:
    """Refuse what would let the operator choose a figure's total or its specs."""
    if args.repeat != FULL_REPEAT:
        raise ValueError(
            f"--repeat: a full run has {FULL_REPEAT}, so any other needs --diagnostic"
        )
    if args.spec:
        raise ValueError(
            "--spec: a full run has every spec, so naming one needs --diagnostic"
        )


def _whole(selection: Selection, listed: Collection[str]) -> None:
    """Refuse an app whose specs aren't its share of the benchmark's 30: its figures
    would read as that."""
    differ = sorted(set(selection.specs) ^ set(listed))
    if differ:
        raise ValueError(
            f"{selection.app}: a full run needs exactly the roster's specs, and these "
            f"differ: {', '.join(differ)}"
        )


def _open(out: Path, plan: Json) -> None:
    """Make `--out` with the plan in it. A failure leaves no `--out`."""
    out.mkdir(parents=True)
    try:
        (out / "runs").mkdir()
        write_once(out / "plan.json", plan)
    except OSError:
        shutil.rmtree(out)
        raise


def _count(text: str) -> int:
    with suppress(ValueError):
        if (count := int(text)) >= 1:
            return count
    raise argparse.ArgumentTypeError("must be a whole number from 1")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Measure an app's flake and replay time on the clean app."
    )
    parser.add_argument("app")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeat", type=_count, default=FULL_REPEAT, metavar="N")
    parser.add_argument(
        "--diagnostic",
        action="store_true",
        help="allow --repeat and --spec, and leave every figure out of the report",
    )
    parser.add_argument("--spec", action="append", default=[], metavar="ID")
    return parser


def main(
    argv: Sequence[str] | None = None,
    root: Path = manifest.REPO_ROOT,
    tools: Tools | None = None,
) -> int:
    typed = sys.argv[1:] if argv is None else argv
    args = _parser().parse_args(typed)
    args.command = shlex.join([sys.argv[0], *typed])
    args.root = root
    # Out of the environment that git, Docker and Playwright's driver inherit.
    key = os.environ.pop(KEY_VARIABLE, None)
    try:
        return _main(args, Tools() if tools is None else tools)
    finally:
        if key is not None:
            os.environ[KEY_VARIABLE] = key


def _main(args: argparse.Namespace, tools: Tools) -> int:
    try:
        run = _prepare(args, tools)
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
    with no_client() as run.watch:
        return _ended(run)


def _ended(run: Run) -> int:
    """The exit code of `run`, however it ends."""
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
