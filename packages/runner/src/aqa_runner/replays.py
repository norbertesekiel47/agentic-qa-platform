"""One replay of a compiled script in a run (#237): the spec's reset hook,
sent through the run's egress gate before anything is opened, then the
script replayed in what the caller opens once the reset has passed,
first-match or with every locator. Explore's confirmation and the bench
pilot replay through here, each opening its own browser, proxy and record
(`explore._confirming`, `pilot_replay._opened`)."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path

from aqa_core.compiled import CompiledScript
from aqa_core.config import ProjectConfig
from aqa_core.spec import Spec
from playwright.async_api import Browser, BrowserType

from aqa_runner import executor
from aqa_runner.egress import EgressGate
from aqa_runner.egress_proxy import EgressProxy
from aqa_runner.evaluation import KeepCrop, Verify
from aqa_runner.repairs import Repair
from aqa_runner.reset import reset
from aqa_runner.run_record import RunRecord


@dataclass(frozen=True)
class Replaying:
    """What a replay is for and goes through: the spec and project config,
    the run's start origin (`aqa_core.project.start_origin`), and the run's
    egress gate, which sends the reset and every request the replay makes;
    the screenshots its evidence saves, which only `strict_replay` asks
    for: one at each step that drifts or fails (#251), and with
    `before_screenshots`, the page as each step that fails found it (#314;
    `executor.RunSetup`); in a verified replay, the verifier each
    `model_verify` check goes to (#256); the spec root whose
    `.compiled/baselines/` holds each `pixel_diff` check's baseline, which
    only `strict_replay` gives: explore's confirmation and the bench pilot
    have no baselines place (#324); whether each `model_verify` check is
    confirmed by its target's binding alone, with no verifier, which only
    explore's confirmation asks for (#370); and what takes each `pixel_diff`
    check's crop as its first baseline, which only explore's confirmation
    gives (#369)."""

    spec: Spec
    config: ProjectConfig
    start: str
    gate: EgressGate
    screenshots: bool = False
    before_screenshots: bool = False
    verify: Verify | None = None
    spec_root: Path | None = None
    binding_only: bool = False
    first_crop: KeepCrop | None = None


@dataclass(frozen=True)
class Opened:
    """What a caller opened for its replay once the reset passed: the
    Chromium the replay launches its browser from, or a browser launched for
    it (`executor.replay`'s `chromium`); the egress proxy on the run's gate,
    with its phase open; and the record the replay writes."""

    chromium: BrowserType | Browser
    proxy: EgressProxy
    record: RunRecord


async def replay_run(
    script: CompiledScript,
    replaying: Replaying,
    opening: Callable[[], AbstractAsyncContextManager[Opened]],
    *,
    every_locator: bool,
    repair: Repair | None = None,
) -> executor.RunResult:
    """Send the spec's reset hook, when it has one, through the run's gate
    within `resolve_seconds` (`aqa_runner.reset.reset`), then enter
    `opening()` and replay `script` in what it yields (`executor.replay`):
    with every locator at each use when `every_locator`, else first-match,
    with a drift handed to `repair` when given (#242, #244), with the
    screenshots `replaying` asks for, as only `strict_replay`'s does: one in
    the evidence of a step that drifts or fails (#251), and with
    `replaying.before_screenshots`, the "before" of a step that fails (#314);
    with each `model_verify` check handed to the verifier `replaying`
    has, if any (#256), or, with `replaying.binding_only`, confirmed by its
    target's binding alone (#370); and with each `pixel_diff` check's
    baseline read below `replaying.spec_root`, if it has one (#324), or its
    crop handed to `replaying.first_crop`, if given (#369).
    A failed reset raises `ResetFailedError` before `opening` is entered, so
    no browser starts before the reset passed. What replay raises reaches
    `opening`'s exit, so the caller can tell it before what it opened
    closes."""
    spec, config, start = replaying.spec, replaying.config, replaying.start
    hook = spec.frontmatter.preconditions.reset
    if hook is not None:
        seconds = config.budgets.resolve_seconds
        await reset(replaying.gate, hook, start, seconds=seconds)
    async with opening() as opened:
        return await executor.replay(
            script,
            executor.RunSetup(
                spec,
                config,
                start,
                opened.record,
                repair,
                replaying.screenshots,
                replaying.before_screenshots,
                replaying.verify,
                replaying.spec_root,
                replaying.binding_only,
                replaying.first_crop,
            ),
            chromium=opened.chromium,
            proxy=opened.proxy,
            gate=replaying.gate,
            every_locator=every_locator,
        )
