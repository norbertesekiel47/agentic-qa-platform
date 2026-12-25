"""Evaluating a compiled script's assertions on the page as it stands
(DATA_MODEL §7, Replay outcomes; ADR-0024's #48 amendment), a `model_verify`
check by the verifier a verified replay or an explore attempt gives
(`Evaluation.verify`, ADR-0024's #256 and #370 amendments), or, in explore's
confirmation, by its target's binding alone (`Evaluation.binding_only`), a
`pixel_diff` check against the baseline below
the spec root (`Evaluation.spec_root`, ADR-0025's #324 amendment), or, in
an explore attempt and its confirmation, by taking its crop alone
(`Evaluation.first_crop`, ADR-0024's #369 amendment), and the
bounded looks the executor shares with
it: a target looked for within the run's `resolve_seconds`, a look cut off
when the page stops answering."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal, assert_never, overload

from aqa_core.compiled import (
    Assertion,
    ContrastMin,
    ModelVerify,
    NetworkNone,
    NetworkSeen,
    NotVisible,
    PixelDiff,
    ProbeBaseline,
    ProbeEquals,
    ProbeEqualsBaseline,
    Target,
    TextInTarget,
    TextVisible,
    UrlMatches,
    VisibleUnoccluded,
)
from aqa_core.project import probe_url
from aqa_core.spec import Spec
from aqa_core.text import SearchTimeoutError
from PIL import Image
from playwright.async_api import ElementHandle, Error

from aqa_runner import network, probes, reasons
from aqa_runner.browser_session import BrowserSession, UnsupportedVisualFrameError
from aqa_runner.contrast import ContrastRefusedError
from aqa_runner.document_origins import DocumentChangedError, PolicyEventError
from aqa_runner.egress import EgressGate, EgressRefusedError, EgressUpstreamError
from aqa_runner.evidence import Shot, held_screenshot, text_checked_screenshot
from aqa_runner.locators import (
    Absent,
    Miss,
    Resolved,
    Shown,
    StepUse,
    Unresolved,
    Use,
)
from aqa_runner.pixel_diff import (
    PixelDiffRefusedError,
    Rectangle,
    baseline_pixels,
    crop_rectangle,
    enclosing,
    matches,
    page_crop,
    read_baseline,
)
from aqa_runner.reasons import Raised, UnansweredError
from aqa_runner.redaction import Redacted, Redactor
from aqa_runner.screenshots import Screenshot
from aqa_runner.text_search import text_matches, url_matches

# How often resolution looks again for a target that hasn't resolved.
LOOK_SECONDS = 0.1

# How long past an action's or a look's bound the executor waits for it
# before it stops waiting: Playwright's own error, which says what it waited
# for, comes first, and this catches what Playwright doesn't time, such as a
# page script that never returns while a field is filled.
MARGIN_SECONDS = 1

# What became of an assertion: its check held, or it didn't; no locator gave
# its target the match its use needs within `resolve_seconds`; its text
# search ran out of time, which establishes neither (DATA_MODEL §7); or it
# wasn't evaluated, since a step stopped the run first or a look at the page
# raised, or, for a `model_verify` check, the verifier wasn't asked or its
# reply decided nothing (`AssertionResult.verified` says why); or, for a
# `model_verify` check in explore's confirmation, its target resolved, which
# confirms its binding and never establishes the expectation, so is never a
# pass (ADR-0024's #370 amendment); or, for a `pixel_diff` check that explore
# takes a first baseline for, its target resolved and its crop was taken,
# compared with nothing, so never a pass either (ADR-0024's #369 amendment).
type AssertionOutcome = Literal[
    "pass",
    "failed",
    "binding_unresolved",
    "check_timed_out",
    "not_evaluated",
    "bound",
    "captured",
]

# The outcomes a run can pass with: a check that held, and the two that only
# explore gives, which establish nothing and are no failure.
UNFAILED: Final[frozenset[AssertionOutcome]] = frozenset({"pass", "bound", "captured"})

# Why a `model_verify` check reached with no verifier isn't evaluated: only
# `aqa replay --mode verified` and an explore attempt have one (ADR-0024's
# #256 and #370 amendments).
NO_VERIFIER: Final = "model_verify needs a verified replay"


@dataclass(frozen=True)
class VerifierSaid:
    """A verifier's reply that parsed, each text scanned and on one line: its
    verdict, the references it cites, and its own report, which decides
    nothing (CONTEXT.md, "Verdict")."""

    verdict: str
    evidence_refs: tuple[Redacted, ...]
    confidence: float
    rationale: Redacted


@dataclass(frozen=True)
class Verified:
    """What a `model_verify` check came to (ADR-0024's #256 amendment): its
    verdict, and the fixed reason of one the verifier didn't give; the
    verifier's reply, when it parsed; and the folder of the run record its
    evidence was saved in, with what became of that folder's screenshot,
    when it was saved."""

    verdict: Literal["pass", "expectation_violated", "inconclusive"]
    reason: str | None = None
    said: VerifierSaid | None = None
    folder: str | None = None
    shot: Shot | None = None


# What judges a `model_verify` check whose target resolved, in a verified
# replay or an explore attempt (`aqa_runner.verification`): given the
# session, the check and the element its target resolved to, which it doesn't
# dispose of.
type Verify = Callable[
    [BrowserSession, ModelVerify, ElementHandle], Awaitable[Verified]
]

# What saves a `pixel_diff` check's crop once the check failed or its
# baseline was refused (P7 to P11), given the check and the crop: only strict
# replay's run asks for one (`RunSetup.screenshots`, ADR-0033's #324
# amendment). Or what explore takes a first baseline with
# (`RunSetup.first_crop`, ADR-0024's #369 amendment).
type KeepCrop = Callable[[PixelDiff, Screenshot], object]

# The outcome each of a verifier's verdicts gives its check.
_VERIFIED: Final[Mapping[str, Literal["pass", "failed", "not_evaluated"]]] = {
    "pass": "pass",
    "expectation_violated": "failed",
    "inconclusive": "not_evaluated",
}


@dataclass(frozen=True)
class Evaluation:
    """What evaluating an assertion needs (`evaluate`): the script's targets;
    the spec and the run's start origin its probes are read from, through
    the run's egress gate; the run's `resolve_seconds`; the scan of every
    value the run binds; the probe baselines, captured into
    `baseline_values` as the run goes; whether every locator of a target
    must resolve at each use; in a verified replay or an explore attempt,
    the verifier a `model_verify` check goes to; whether, as in explore's
    confirmation, a `model_verify` check is confirmed by its target's
    binding alone, with no verifier (`binding_only`, ADR-0024's #370
    amendment); the spec root a `pixel_diff` check's
    baseline is read below, none in explore and the bench
    pilot, which have no baselines place; what saves a `pixel_diff`
    check's crop, in strict replay; and in an explore attempt and its
    confirmation, what each `pixel_diff` check's crop is handed to, compared
    with nothing (`first_crop`, ADR-0024's #369 amendment). Captured
    probe baselines stay in memory; they
    never enter a result or the run record. An evaluation that confirms
    only a binding with a verifier, or that both takes first baselines and
    reads some, is refused (`ValueError`)."""

    targets: Mapping[str, Target]
    spec: Spec
    start: str
    gate: EgressGate
    budget: float
    redactor: Redactor
    baseline_definitions: Mapping[str, ProbeBaseline] = field(default_factory=dict)
    baseline_values: dict[str, probes.JsonValue] = field(default_factory=dict)
    every_locator: bool = False
    verify: Verify | None = None
    binding_only: bool = False
    spec_root: Path | None = None
    keep_crop: KeepCrop | None = None
    first_crop: KeepCrop | None = None

    def __post_init__(self) -> None:
        if self.binding_only and self.verify is not None:
            raise ValueError(
                "an evaluation that confirms only a binding has no verifier"
            )
        if self.first_crop is not None and self.spec_root is not None:
            raise ValueError("an evaluation that takes first baselines reads none")

    @property
    def withheld(self) -> bool:
        """Whether reasons and invariants keep no page text and name no
        origin of ours: the run binds a test secret, filled or not. A
        result's other fields keep what ADR-0026's #50 D amendment lists."""
        return not self.redactor.empty

    def reason(self, error: Raised) -> Redacted:
        """`error` as a failed step's or an unevaluated assertion's reason
        (`aqa_runner.reasons`: scanned for every bound value, the ones the
        script never fills too). When the run binds a test secret,
        Playwright's message and every origin of ours are withheld for the
        whole run: a page can throw a value back split into pieces no scan
        finds, or choose the origin a refusal would name."""
        return reasons.reason(error, self.redactor)


@dataclass(frozen=True)
class AssertionResult:
    """One assertion. A `binding_unresolved` one has each locator's miss
    (none when no look finished). A `not_evaluated` one has `stopped_at`,
    the step that stopped the run before any assertion was evaluated, or
    `error`, what a look at the page raised (the rest after it aren't
    evaluated either). One whose target resolved, then passed, failed or
    timed out, has the index of the locator that resolved it. A
    `model_verify` check that was evaluated has what it came to,
    `verified`."""

    id: str
    outcome: AssertionOutcome
    misses: tuple[Miss, ...] = ()
    stopped_at: int | None = None
    error: str | None = None
    locator_index: int | None = None
    verified: Verified | None = None


async def evaluate(
    session: BrowserSession, check: Assertion, evaluation: Evaluation
) -> AssertionResult:
    """`check`'s outcome on the page as it stands (DATA_MODEL §7, Replay
    outcomes), evaluated once within `evaluation.budget`. First the page
    must answer one look (its visible text): a URL, a target's state,
    recorded traffic or a probe can be read from a page whose renderer has
    stopped, or that is on an origin the run doesn't allow, and none is
    evaluated then. A look that raises leaves `check` not evaluated, with
    the reason.

    `evaluation` must scan with `session`'s redactor, the run's, or this
    raises `ValueError`: its reasons withhold by that scan."""
    if evaluation.redactor is not session.redactor:
        raise ValueError("an evaluation scans with its session's redactor")
    budget = evaluation.budget
    try:
        await bounded(looked(session.visible_text, budget), budget)
        held = await _held(session, check, evaluation, budget)
    except SearchTimeoutError, probes.ProbeUnstableError:
        return AssertionResult(check.id, "check_timed_out")
    except (
        Error,
        PolicyEventError,
        DocumentChangedError,
        UnansweredError,
        probes.ProbeError,
        EgressRefusedError,
        EgressUpstreamError,
        network.WindowsOverflowError,
        network.UnrecordedRequestError,
        UnsupportedVisualFrameError,
        ContrastRefusedError,
        PixelDiffRefusedError,
    ) as error:
        return AssertionResult(
            check.id, "not_evaluated", error=evaluation.reason(error)
        )
    if isinstance(held, Unresolved):
        return AssertionResult(check.id, "binding_unresolved", held.misses)
    if isinstance(held, Verified):
        return AssertionResult(check.id, "not_evaluated", verified=held)
    if isinstance(held, _Located):
        return AssertionResult(
            check.id,
            held.outcome,
            locator_index=held.locator_index,
            verified=held.verified,
        )
    return AssertionResult(check.id, "pass" if held else "failed")


async def evaluate_each(
    session: BrowserSession, checks: list[Assertion], evaluation: Evaluation
) -> tuple[AssertionResult, ...]:
    """Every assertion, in order, each evaluated once (`evaluate`), as the
    last step left the page; each gets the run's `resolve_seconds` of its
    own. Once an assertion's look at the page raises, what remains isn't
    evaluated, and each says which assertion's look it was."""
    results: list[AssertionResult] = []
    raised: str | None = None
    for check in checks:
        if raised is not None:
            reason = evaluation.redactor.redact(
                f"not evaluated after {raised}'s look at the page raised"
            )
            results.append(AssertionResult(check.id, "not_evaluated", error=reason))
            continue
        result = await evaluate(session, check, evaluation)
        if result.error is not None:
            raised = check.id
        results.append(result)
    return tuple(results)


@dataclass(frozen=True)
class _Located:
    """A target's check once a locator resolved the target: its outcome,
    that locator's index, and, for a `model_verify` check, what the verifier
    came to."""

    outcome: Literal[
        "pass", "failed", "check_timed_out", "not_evaluated", "bound", "captured"
    ]
    locator_index: int
    verified: Verified | None = None


async def _held(
    session: BrowserSession,
    check: Assertion,
    evaluation: Evaluation,
    budget: float,
) -> bool | _Located | Unresolved | Verified:
    """Whether `check` holds, through the session's observations and the
    bounded text search, or the drift that kept its target from being found.
    What it looks at on the page takes at most `budget` seconds and
    `MARGIN_SECONDS` past them, but for the verifier's own look and call,
    which bound themselves (`aqa_runner.verification`)."""
    match check:
        case TextVisible() | TextInTarget():
            return await _text_held(session, check, evaluation)
        case UrlMatches(pattern=pattern):
            return await url_matches(pattern, await bounded(session.url(), budget))
        case NotVisible(target=name):
            return await bounded(_absent(session, evaluation, name), budget)
        case VisibleUnoccluded() | ContrastMin() | PixelDiff() | ModelVerify():
            return await _seen(session, evaluation, check)
        case NetworkNone() | NetworkSeen():
            return await session.network_held(check)
        case ProbeEquals() | ProbeEqualsBaseline():
            expected: probes.JsonValue
            if isinstance(check, ProbeEquals):
                path, expected = check.json_path, check.value
            else:
                path = evaluation.baseline_definitions[check.probe].json_path
                expected = evaluation.baseline_values[check.probe]
            value = await _read_probe(evaluation, check.probe, path)
            return probes.same(value, expected)
        case _:
            assert_never(check)


async def _seen(
    session: BrowserSession,
    evaluation: Evaluation,
    check: VisibleUnoccluded | ContrastMin | PixelDiff | ModelVerify,
) -> _Located | Unresolved | Verified:
    """A visual check of a target: deterministic (`visible_unoccluded`,
    `contrast_min`), bounded by the run's `resolve_seconds`; against its
    baseline (`_compared`), or taken as its first one
    (`Evaluation.first_crop`), whose capture has bounds of its own; or the
    verifier's (`_verified`)."""
    if isinstance(check, ModelVerify):
        return await _verified(session, evaluation, check)
    if isinstance(check, PixelDiff):
        if evaluation.first_crop is None:
            return await _compared(session, evaluation, check)
        crop = await _cropped(session, evaluation, check)
        if isinstance(crop, Unresolved):
            return crop
        evaluation.first_crop(check, crop.saved)
        return _Located("captured", crop.locator_index)
    return await bounded(_visual(session, evaluation, check), evaluation.budget)


async def _verified(
    session: BrowserSession, evaluation: Evaluation, check: ModelVerify
) -> _Located | Unresolved | Verified:
    """What the verifier came to on `check`'s target, resolved as a
    `text_in_target` target is; in explore's confirmation, `bound` once it
    resolved, with no evidence and no call (`Evaluation.binding_only`); the
    drift that kept it from being found, with no evidence and no call; or,
    with no verifier, why it isn't evaluated, never a pass."""
    if evaluation.verify is None and not evaluation.binding_only:
        return Verified("inconclusive", NO_VERIFIER)
    budget = evaluation.budget
    found = _answered(
        await bounded(look_for(session, evaluation, check.target, "assertion"), budget),
        budget,
    )
    if not isinstance(found, Resolved):
        return found
    try:
        if evaluation.verify is None:
            return _Located("bound", found.locator_index)
        verified = await evaluation.verify(session, check, found.element)
    finally:
        await found.element.dispose()
    return _Located(_VERIFIED[verified.verdict], found.locator_index, verified)


async def _text_held(
    session: BrowserSession, check: TextVisible | TextInTarget, evaluation: Evaluation
) -> bool | _Located | Unresolved:
    budget = evaluation.budget
    if isinstance(check, TextVisible):
        seen = await bounded(looked(session.visible_text, budget), budget)
        return await text_matches(check, seen)
    found = await bounded(_target_text(session, evaluation, check.target), budget)
    if isinstance(found, Unresolved):
        return found
    text, index = found
    try:
        held = await text_matches(check, text)
    except SearchTimeoutError:  # after resolution: the timeout keeps the index
        return _Located("check_timed_out", index)
    return _Located("pass" if held else "failed", index)


async def _visual(
    session: BrowserSession,
    evaluation: Evaluation,
    check: VisibleUnoccluded | ContrastMin,
) -> _Located | Unresolved:
    """A visual check of the element its target resolves to for
    "assertion" use, read through the session, then let go of."""
    found = _answered(
        await look_for(session, evaluation, check.target, "assertion"),
        evaluation.budget,
    )
    if not isinstance(found, Resolved):
        return found
    try:
        if isinstance(check, ContrastMin):
            held = await session.contrast(found.element) >= check.min_ratio
        else:
            held = await session.unoccluded(
                found.element, check.min_size_px, check.in_viewport
            )
    finally:
        await found.element.dispose()
    return _Located("pass" if held else "failed", found.locator_index)


@dataclass(frozen=True)
class _Crop:
    """A `pixel_diff` target's crop: its pixels, the page's screenshot and
    the rectangle they are from, and the index of the locator that found the
    target."""

    pixels: Image.Image
    page: Screenshot
    rectangle: Rectangle
    locator_index: int

    @property
    def saved(self) -> Screenshot:
        """The crop as a run saves it."""
        return self.page.cropped(self.rectangle)


async def _cropped(
    session: BrowserSession, evaluation: Evaluation, check: PixelDiff
) -> _Crop | Unresolved:
    """The crop of `check`'s target, resolved within the run's
    `resolve_seconds` as a `visible_unoccluded` target is, or the drift that
    kept it from being found; else the first case P1 to P6 met is raised.
    Its box is read before the page's masked screenshot is taken, within the
    capture's own bounds, and again after. Only for a first baseline is that
    screenshot withheld for the page's own text too (`text_checked_screenshot`)."""
    budget = evaluation.budget
    found = _answered(
        await bounded(look_for(session, evaluation, check.target, "assertion"), budget),
        budget,
    )
    if not isinstance(found, Resolved):
        return found
    viewport = session.settings.viewport
    try:
        box = await bounded(session.box(found.element), budget)
        rectangle = crop_rectangle(box, viewport)
        taken = (
            held_screenshot
            if evaluation.first_crop is None
            else text_checked_screenshot
        )
        shot = await taken(session)
        if isinstance(shot, str):
            raise PixelDiffRefusedError("withheld")
        if enclosing(await bounded(session.box(found.element), budget)) != rectangle:
            raise PixelDiffRefusedError("moved")
    finally:
        await found.element.dispose()
    pixels = page_crop(shot.png, viewport, rectangle)
    return _Crop(pixels, shot, rectangle, found.locator_index)


async def _compared(
    session: BrowserSession, evaluation: Evaluation, check: PixelDiff
) -> _Located | Unresolved:
    """`check`'s target compared with its baseline (`aqa_runner.pixel_diff`):
    the drift that kept it from being found, or whether its crop
    (`_cropped`) matched; else the first case P1 to P11 met is raised, and
    with no baselines place, P7 at once, before the target is looked for.
    With `evaluation.keep_crop`, a crop that failed or whose baseline was
    refused is saved."""
    if evaluation.spec_root is None:
        raise PixelDiffRefusedError("missing")
    crop = await _cropped(session, evaluation, check)
    if isinstance(crop, Unresolved):
        return crop
    try:
        data = read_baseline(
            evaluation.spec_root, check.baseline, check.baseline_sha256
        )
        held = matches(
            crop.pixels,
            baseline_pixels(data, crop.pixels.size),
            pixel_threshold=check.pixel_threshold,
            max_diff_ratio=check.max_diff_ratio,
        )
    except PixelDiffRefusedError:
        _keep(evaluation, check, crop)
        raise
    if not held:
        _keep(evaluation, check, crop)
    return _Located("pass" if held else "failed", crop.locator_index)


def _keep(evaluation: Evaluation, check: PixelDiff, crop: _Crop) -> None:
    if evaluation.keep_crop is not None:
        evaluation.keep_crop(check, crop.saved)


async def _read_probe(evaluation: Evaluation, name: str, path: str) -> probes.JsonValue:
    try:
        return await probes.read_stable(
            evaluation.gate, probe_url(evaluation.spec, name, evaluation.start), path
        )
    except ValueError:
        raise probes.ProbeError("the probe could not be read") from None


async def capture_baselines(evaluation: Evaluation, seq: int) -> None:
    for name, definition in evaluation.baseline_definitions.items():
        if definition.capture_before_seq == seq:
            evaluation.baseline_values[name] = await _read_probe(
                evaluation, name, definition.json_path
            )


async def bounded[T](look: Awaitable[T], budget: float) -> T:
    """`look`'s result, or `UnansweredError` when the page hasn't answered
    within `budget` seconds and `MARGIN_SECONDS` past them."""
    seconds = budget + MARGIN_SECONDS
    limit = asyncio.timeout(seconds)
    try:
        async with limit:
            return await look
    except TimeoutError:
        if not limit.expired():
            raise  # not the look's own limit
        raise UnansweredError(seconds) from None


async def looked[T](look: Callable[[], Awaitable[T]], budget: float) -> T:
    """`look`'s result, looked again while the page changes under the look,
    up to `budget` seconds; then the last change raises."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget
    while True:
        try:
            return await look()
        except DocumentChangedError:
            if loop.time() >= deadline:
                raise
        await asyncio.sleep(LOOK_SECONDS)


async def _target_text(
    session: BrowserSession, evaluation: Evaluation, name: str
) -> tuple[str, int] | Unresolved:
    """The rendered text of the target called `name` and the index of the
    locator that found it, or why it wasn't found within the evaluation's
    budget."""
    found = _answered(
        await look_for(session, evaluation, name, "assertion"), evaluation.budget
    )
    if not isinstance(found, Resolved):
        return found
    try:
        return await session.text_of(found.element), found.locator_index
    finally:
        await found.element.dispose()


def _answered[R: Resolved | Shown | Absent | Unresolved](found: R, budget: float) -> R:
    """`found`, unless no look at the page finished within `budget`: that
    is a page that didn't answer, not drift (every target has a locator, so
    a finished look leaves a miss)."""
    if isinstance(found, Unresolved) and not found.misses:
        raise UnansweredError(budget)
    return found


async def _absent(
    session: BrowserSession, evaluation: Evaluation, name: str
) -> bool | _Located | Unresolved:
    """Whether the target called `name` is absent: looked at once, so a
    target that is there fails at once (ADR-0024's #46 amendment), and only
    drift is waited out, within the evaluation's budget."""
    found = _answered(
        await look_for(session, evaluation, name, "negative_check"), evaluation.budget
    )
    if isinstance(found, Resolved):
        await found.element.dispose()
    if isinstance(found, Resolved | Shown):
        return _Located("failed", found.locator_index)
    return found if isinstance(found, Unresolved) else True


@overload
async def look_for(
    session: BrowserSession,
    evaluation: Evaluation,
    name: str,
    use: StepUse | Literal["assertion"],
) -> Resolved | Unresolved: ...


@overload
async def look_for(
    session: BrowserSession,
    evaluation: Evaluation,
    name: str,
    use: Literal["negative_check"],
) -> Resolved | Shown | Absent | Unresolved: ...


async def look_for(
    session: BrowserSession, evaluation: Evaluation, name: str, use: Use
) -> Resolved | Shown | Absent | Unresolved:
    """The element for `use` of the target called `name`, from all its
    locators when `evaluation.every_locator`, looked for every
    `LOOK_SECONDS` while it doesn't resolve, until the evaluation's budget
    has passed: then the last look's misses, or none when no look finished.

    Each look is cut off when the budget runs out, so a look that waits for
    good, as `is_enabled` can on an element moved into another document
    (ADR-0025's #52 amendment), can't hold the run. A look the page changed
    under (`DocumentChangedError`) is made again."""
    target, budget = evaluation.targets[name], evaluation.budget
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget
    last = Unresolved(())
    while loop.time() < deadline:
        limit = asyncio.timeout_at(deadline)
        try:
            async with limit:
                found = await (
                    session.resolve(target, use, every=True)
                    if evaluation.every_locator
                    else session.resolve(target, use)
                )
        except TimeoutError:
            if not limit.expired():
                raise  # not the budget's own limit
            break
        except DocumentChangedError:
            pass  # the page changed under the look: look again
        else:
            if not isinstance(found, Unresolved):
                return found
            last = found
        await asyncio.sleep(min(LOOK_SECONDS, max(0.0, deadline - loop.time())))
    return last
