"""The seam between a replay and its repair (ADR-0024's #242 and #244
amendments): what a drift hands over, every check of the script a repair
offers, and the record of each handoff. The executor decides when something
drifted; `Handing` does the rest."""

import asyncio
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Final, Literal

from aqa_core.compiled import (
    ByRole,
    Click,
    CompiledScript,
    Fill,
    FillSecret,
    PositiveCheck,
    Press,
    Select,
    Step,
    Target,
)
from aqa_core.config import ProjectConfig
from aqa_core.heal_patch import heal_patch_problems, pointer
from aqa_core.project import SpecError, parse_compiled
from aqa_core.spec import Spec
from playwright.async_api import ElementHandle, Error, Page
from pydantic_core import PydanticSerializationError

from aqa_runner import reasons
from aqa_runner.admission import Targeted, admissible
from aqa_runner.binding import (
    clicked_by,
    is_among,
    is_button,
    label_controls,
    label_for_click,
    labelled_control,
    may_press,
    same_element,
)
from aqa_runner.bound_secrets import BoundSecret
from aqa_runner.browser_session import BrowserSession
from aqa_runner.document_origins import DocumentChangedError, PolicyEventError
from aqa_runner.evaluation import MARGIN_SECONDS, bounded
from aqa_runner.evidence import Shot
from aqa_runner.keys import clicking_key, may_click
from aqa_runner.locators import Miss, Resolved, StepUse, resolve
from aqa_runner.reasons import UnansweredError
from aqa_runner.redaction import Redacted, Redactor
from aqa_runner.run_record import RefusedWriteError, RunRecord, require_clean
from aqa_runner.secret_fields import SecretNotFilledError, SecretRefusedError
from aqa_runner.settling import Settled, Window

# Why a step through a rebound target didn't run, in fixed words (ADR-0024's
# #244 amendment): the page chooses what its elements say, never these.
_OTHER_ROLE: Final = (
    "a repair rebound this step's target to an element without its committed "
    "role, so the step did not run"
)
_OTHER_ROLE_CHECKED: Final = (
    "a repair may bind this check's target only to an element with its committed role"
)
_TAKES_NO_TEXT: Final = (
    "a repair rebound this step's target to an element that takes no text, so "
    "the step did not run"
)
_NOT_A_SELECT: Final = (
    "a repair rebound this step's target to an element that is no select "
    "control, so the step did not run"
)
_UNANCHORED: Final = (
    "a repair rebound this step's target to an element no committed locator "
    "finds alone, so the step did not run"
)
_ANOTHERS: Final = (
    "a repair rebound this step's target to a hidden control that another click "
    "of the script finds too, so the step did not run"
)
_A_KEYS: Final = (
    "a repair rebound this step's target to a hidden control that a key the "
    "script presses may click, so the step did not run"
)
_OF_ANOTHER_CLICK: Final = (
    "a repair rebound this step's target to an element whose click may press what "
    "another click of the script presses, so the step did not run"
)
_OF_A_KEY: Final = (
    "a repair rebound this step's target to an element whose click may press what a "
    "key the script presses may click, so the step did not run"
)
_BROKE: Final = (
    "the page broke the checks on this step's rebound target, so it did not run"
)
# Why a step through a target a repair added didn't run (ADR-0024's #246
# amendment, slice 2), in fixed words.
_UNVOUCHED: Final = (
    "a repair added this step's target, which only a replay-safe click a repair "
    "inserted acts through, so the step did not run"
)
# Why a step a repair inserted failed once it settled, in fixed words
# (ADR-0024's #246 amendment), each missing piece of evidence in this order.
# Three are explore's words for the same evidence (`aqa_core.compiler`).
_UNSHOWN: Final = "a repair inserted this step, and it didn't show it changed nothing: "
_BUSY: Final = "settle: the page was still busy when settling's wait ran out"
_UNHEARD: Final = (
    "network: the egress proxy didn't hear every write from the step's dispatch on"
)
_WROTE: Final = "network: a write request"
# A write the egress proxy held while the step ran (ADR-0024's #332 amendment).
_HELD: Final = (
    "network: a write request, held by the egress proxy, so it never reached the app"
)
_TUNNEL: Final = (
    "network: an encrypted or WebSocket connection was open, which the egress "
    "proxy can't read"
)
_NAVIGATED: Final = "page: the page's main frame navigated"
_UNKEPT: Final = "settle: the step kept no settle window or settling to read"
# Why a step a repair inserted didn't run once the session had a tunnel open,
# in fixed words (ADR-0024's #335 amendment).
_TUNNELLED: Final = (
    "a repair inserted this step while an encrypted or WebSocket connection was "
    "open, which the egress proxy can't read or hold, so the step did not run"
)


@dataclass(frozen=True)
class StepAt:
    """A drifted step: its target didn't resolve, so nothing was dispatched."""

    step: Targeted

    @property
    def key(self) -> str:
        """What its record is named by: `repairs/<seq>.json`."""
        return str(self.step.seq)

    @property
    def target(self) -> str:
        return self.step.target


@dataclass(frozen=True)
class AssertionAt:
    """A drifted positive check, and its index in the script's assertions."""

    index: int
    check: PositiveCheck

    @property
    def key(self) -> str:
        """What its record is named by, since a check's id may hold `/`:
        `repairs/assertion-<index>.json`."""
        return f"assertion-{self.index}"

    @property
    def target(self) -> str:
        return self.check.target


# Where a replay paused for its repair.
type At = StepAt | AssertionAt


@dataclass(frozen=True)
class OtherClick:
    """A target that clicks of the committed script other than the step judged act
    through: `bound`, the target as committed and, when a repair rebound it, as it
    is bound now; `counted`, whether the script doesn't say of one of those clicks
    that it presses the judged step's own control (`_one_control`); and `own`,
    whether the judged step acts through it too."""

    bound: tuple[Target, ...]
    counted: bool
    own: bool


@dataclass(frozen=True)
class OtherSteps:
    """What the committed script's steps but the one judged may press an element
    with, each in step order (`other_steps`): the targets of its clicks, once
    each, and its press steps. No other kind of step clicks anything by itself."""

    clicks: tuple[OtherClick, ...]
    presses: tuple[Press, ...]

    @property
    def clicked(self) -> tuple[Target, ...]:
        """What every other click may find its element with."""
        return tuple(target for click in self.clicks for target in click.bound)

    @property
    def apart(self) -> tuple[Target, ...]:
        """The same, of the counted clicks through a target not the step's own."""
        return tuple(
            target
            for click in self.clicks
            if click.counted and not click.own
            for target in click.bound
        )

    @property
    def along(self) -> bool:
        """Whether a counted click acts through the judged step's own target,
        which its rebind moves along with it."""
        return any(click.counted and click.own for click in self.clicks)

    @property
    def pressed(self) -> tuple[str, ...]:
        """The key of each press step."""
        return tuple(step.key for step in self.presses)

    @property
    def effects(self) -> tuple[str, ...]:
        """The keys pressed as a side effect."""
        return tuple(step.key for step in self.presses if step.side_effect)


@dataclass(frozen=True)
class Drift:
    """Where a replay paused, for its repair: a deep copy of what drifted;
    whether that is a step an earlier repair inserted; a deep copy of what the
    committed script's other steps may press, as committed and as an earlier
    repair of the run bound them (`other_steps`); each locator's miss, which says
    whether its target is covered (`covered`); a deep copy of the script in use,
    the committed one or an earlier repair's, so an edit to any of them reaches
    nothing replay holds; the live session, which the repair observes through and
    dispatches nothing with; and whether something has interrupted the run by
    now."""

    at: At
    inserted: bool
    others: OtherSteps
    misses: tuple[Miss, ...]
    script: CompiledScript
    session: BrowserSession
    interrupted: Callable[[], bool]


def covered(drift: Drift) -> StepAt | None:
    """`drift`'s step when its target is covered, or None (ADR-0024's #335
    amendment): every locator found it, and none could act on it, as under a
    dialog. A disabled target, or one hidden by CSS, that every locator finds
    misses the same way. A check's target is never covered, since only an
    action needs its element actionable."""
    at = drift.at
    if not isinstance(at, StepAt) or not drift.misses:
        return None
    return at if all(miss == "not actionable" for miss in drift.misses) else None


@dataclass(frozen=True)
class ModelReported:
    """What a model said of its own pick: not calibrated, and never what
    decides a verdict (CONTEXT.md, "Verdict")."""

    confidence: float
    rationale: Redacted


@dataclass(frozen=True)
class Basis:
    """A repair's account of what it offers, each text scanned by the repair:
    why it gave up, or what it bound; what its model said of that, if a model
    picked it; a stop of the whole run it hit, if any; the folder of the run
    record its own files are in, if it wrote any; and what became of the
    screenshot its first look at the page asked for, if it took one (#251),
    which `repairs/<key>.json` doesn't hold."""

    said: Redacted
    model_reported: ModelReported | None = None
    stop: Literal["no_response", "record_error"] | None = None
    record: str | None = None
    shot: Shot | None = None


@dataclass(frozen=True)
class Offer:
    """What a repair offers for a drift: the whole script to go on with, and
    its account of it. The script it was handed gives up, and what drifted
    stays drifted."""

    script: CompiledScript
    basis: Basis | None = None


# What a replay hands a drift to.
type Repair = Callable[[Drift], Awaitable[Offer]]


@dataclass(frozen=True)
class Repaired:
    """One drift's repair, as `repairs/<at.key>.json` records it: what
    drifted and its misses; why replay refused the script offered, each
    problem scanned, none when it was taken; and the script the run went on
    with, as replay parsed it, None when refused. A repair that offers the
    script it was handed gives up: neither problems nor a script. `basis` is
    the repair's account of what it offered."""

    at: At
    misses: tuple[Miss, ...]
    problems: tuple[Redacted, ...]
    script: CompiledScript | None
    basis: Basis | None = None


@dataclass(frozen=True)
class Handing:
    """One run's handoffs to its repair: the repair; `committed`, replay's
    own copy of the script it was given, which nothing handed to a repair
    holds, since the session holds its browser settings; what the checks and
    the record need; whether something interrupted the run; and each handoff
    so far, in order."""

    repair: Repair
    committed: CompiledScript
    record: RunRecord
    config: ProjectConfig
    spec: Spec
    session: BrowserSession
    interrupted: Callable[[], bool]
    repaired: list[Repaired] = field(default_factory=list)

    def handed(self, at: At) -> bool:
        """Whether `at` has had its one repair."""
        return any(repaired.at.key == at.key for repaired in self.repaired)

    async def hand(
        self,
        at: At,
        misses: tuple[Miss, ...],
        in_use: CompiledScript,
        ran: Sequence[Step],
    ) -> Repaired:
        """Give the repair a `Drift` for `at`, with deep copies of it and of
        `in_use`, then check and record what it offers (`_checked`). What the
        repair raises leaves as any failure of the run does. A target a step in
        `ran` acted through goes to no repair and is recorded as refused: no
        offer could change it (`_ran_problems`), so nothing is spent asking."""
        if at.target in _acted_through(ran):
            problem = (
                f"/targets/{pointer(at.target)}: a step that already ran acted "
                "through this target, so it goes to no repair"
            )
            repaired = self._refused(at, misses, [problem])
        else:
            offered = await self.repair(
                Drift(
                    deepcopy(at),
                    isinstance(at, StepAt)
                    and all(step.seq != at.step.seq for step in self.committed.steps),
                    deepcopy(other_steps(self.committed, at, in_use.targets)),
                    misses,
                    in_use.model_copy(deep=True),
                    self.session,
                    self.interrupted,
                )
            )
            repaired = await self._checked(at, misses, offered, in_use, ran)
        self.repaired.append(repaired)
        return repaired

    async def _checked(
        self,
        at: At,
        misses: tuple[Miss, ...],
        offered: Offer,
        in_use: CompiledScript,
        ran: Sequence[Step],
    ) -> Repaired:
        """The repair of `at`, whose repair offered `offered`, recorded in
        `repairs/<at.key>.json`, which keeps every non-printable character as
        JSON's escape, so a locator a page wrote one into reads back exact
        (ADR-0024's #350 amendment): taken, as the loader reads its JSON, once
        nothing refuses it, or given up, with neither problems nor a script,
        when the loader reads it as `in_use`, the script the repair was
        handed a copy of. The first of these to find problems refuses it, and
        each problem is scanned: its JSON, which must hold only values its
        fields' types allow (refused unquoted) and no bound value's spelling;
        the loader's rules, which a `model_copy` skips; the heal-patch
        validator, against `committed`; what ran stays as it ran
        (`_ran_problems`), since the run goes on after it; replay's own
        admission (`admissible`), the one `aqa heal apply` runs, so an added
        target, which carries no contract, is refused when a subject row
        governs its meaning (ADR-0024's #332 amendment); and the
        record, which checks the document as written and refuses one that
        spells a bound value, so nothing runs that isn't recorded. The
        refusal is recorded through the same check, which raises
        `RefusedWriteError` when the document still spells a value once its
        problems are scanned: a miss or a scan's marker can. The validator
        searches text checks' patterns in a child process, so it runs off the
        loop, which keeps the proxy serving."""
        record = self.record
        name = f"repairs/{at.key}.json"
        clean = require_clean(record.redactor, name)
        problems: Sequence[str]
        try:
            # A field of a type `model_copy` let through makes the serializer
            # warn, quoting its value: raised here, and its text never kept.
            text = offered.script.model_dump_json(warnings="error")
            # Before any problem names a part of it: a validator's pointer
            # escapes `/` and `~` (RFC 6901), a spelling no scan finds.
            clean(text)
            patched = parse_compiled(text, self.config, source=Path(name))
            if patched.model_dump(mode="json") == in_use.model_dump(mode="json"):
                gave_up = Repaired(at, misses, (), None, offered.basis)
                record.write(
                    name,
                    _repair_record(gave_up),
                    check=clean,
                    escape_unprintable=True,
                )
                return gave_up
            problems = await asyncio.to_thread(
                heal_patch_problems, self.committed, patched
            )
            if not problems:
                problems = _ran_problems(patched, in_use, ran, at)
            if not problems:
                admissible(patched, self.spec, self.config)
                taken = Repaired(at, misses, (), patched, offered.basis)
                record.write(
                    name, _repair_record(taken), check=clean, escape_unprintable=True
                )
                return taken
        except PydanticSerializationError:
            problems = [
                f"{name}: a field holds a value its type doesn't allow, so it isn't read"
            ]
        except SpecError as error:
            problems = error.problems
        except RefusedWriteError as error:
            # What it said may be what the record refused, so none of it stays.
            return self._refused(at, misses, [str(error)])
        return self._refused(at, misses, problems, offered.basis)

    def _refused(
        self,
        at: At,
        misses: tuple[Miss, ...],
        problems: Sequence[str],
        basis: Basis | None = None,
    ) -> Repaired:
        """`at`'s repair refused, each of `problems` scanned, and recorded, with
        the repair's account of what it offered, if it gave one."""
        name = f"repairs/{at.key}.json"
        redactor = self.record.redactor
        scanned = tuple(redactor.redact(problem) for problem in problems)
        refused = Repaired(at, misses, scanned, None, basis)
        self.record.write(
            name,
            _repair_record(refused),
            check=require_clean(redactor, name),
            escape_unprintable=True,
        )
        return refused


@dataclass(frozen=True)
class Acting:
    """A step whose target a repair rebound: the step; its use
    (`locators.use_of`); and what the script's other steps may press
    (`other_steps`)."""

    step: Targeted
    use: StepUse
    others: OtherSteps


@dataclass(frozen=True)
class Judged:
    """What `rebind_refusal` says of a rebound target's element: why it is
    refused, or None; and whether, when it looked, a click on it went to its
    label, which is the only click that may still go to one."""

    refused: Redacted | None
    through_label: bool = False


def other_steps(
    committed: CompiledScript, at: At, in_use: Mapping[str, Target]
) -> OtherSteps:
    """What each step of the `committed` script but the one `at` is may press an
    element with, when the run's script binds its targets as `in_use` does: an
    earlier repair may have bound another click to the element judged now. A click
    a repair inserted is no step of the committed script, so it isn't counted."""
    own = at.step if isinstance(at, StepAt) else None
    clicks = [
        step
        for step in committed.steps
        if isinstance(step, Click) and (own is None or step.seq != own.seq)
    ]
    counted = {
        step.target
        for step in clicks
        if own is None or not _one_control(committed, own, step)
    }
    return OtherSteps(
        clicks=tuple(
            OtherClick(
                _bound(committed, in_use, name), name in counted, name == at.target
            )
            for name in dict.fromkeys(step.target for step in clicks)
        ),
        presses=tuple(step for step in committed.steps if isinstance(step, Press)),
    )


def _one_control(committed: CompiledScript, own: Targeted, other: Click) -> bool:
    """Whether the `committed` script says that `own` and `other` press one
    control: they share a target, or their targets have the same locators, in the
    same order, under the same contract. It never says so of a replay-safe `own`
    and a side-effect `other`, whose flags say that the two clicks differ. A step
    a repair inserted has no committed target to say it with."""
    if other.side_effect and not own.side_effect:
        return False
    mine = committed.targets.get(own.target)
    its = committed.targets[other.target]
    return mine is not None and (
        other.target == own.target
        or (its.locators, its.contract) == (mine.locators, mine.contract)
    )


def _bound(
    committed: CompiledScript, in_use: Mapping[str, Target], name: str
) -> tuple[Target, ...]:
    """The target `name`: as `committed`, then as `in_use` has it when a repair of
    the run rebound it."""
    if in_use[name] == committed.targets[name]:
        return (committed.targets[name],)
    return committed.targets[name], in_use[name]


async def rebind_refusal(
    session: BrowserSession,
    acting: Acting | None,
    element: ElementHandle,
    committed: Target,
    *,
    secret: BoundSecret | None,
    budget: float,
) -> Judged:
    """Whether the step `acting` may act on `element`, the element a target a
    repair rebound now resolves to, or why not, read before its intent, so a
    refusal leaves nothing unresolved and the run stays resumable (ADR-0024's
    #244 amendment): the role `committed`, the target as committed, says, when
    its locators name one; a `fill` or `fill_secret` needs an editable element,
    and a `select` a select control; a side-effect or `fill_secret` step, or a
    click that would go through a label, needs the anchor (`_found_alone`); such a
    click needs a control that no key the script presses may click
    (`_a_key_may_click`) and no other click of it finds (`_another_finds`), and
    any other click an element whose click presses nothing that another step does
    (`_pressed_again`); and a `fill_secret` needs its binding
    (`BrowserSession.secret_refusal`), last, since it holds the session's lock
    itself. It keeps a test secret from the wrong element and a repair from
    acting on one the committed locators can't vouch for. A look that raises
    or that the page doesn't answer refuses it too, with a reason from the
    run's closed vocabulary (`aqa_runner.reasons`) or fixed words. With nothing
    `acting`, `element` is for a check's target, and only its role is read."""
    redactor = session.redactor
    refused: str | None = None
    through_label = False
    try:
        async with session.observing_page() as page:
            refused, through_label = await cut_off(
                _look(page, acting, element, committed), budget
            )
        if refused is None and secret is not None:
            # Safe under `bounded` only because this call lets go of what it
            # holds with `dispose`, which a busy page answers. A hold released
            # by a read would need `cut_off`, but `cut_off` would leave
            # `session._turn` held by the abandoned task.
            await bounded(session.secret_refusal(element, secret), budget)
    except (
        PolicyEventError,
        DocumentChangedError,
        UnansweredError,
        SecretRefusedError,
        SecretNotFilledError,
    ) as error:
        return Judged(reasons.reason(error, redactor))
    except Error:
        # Playwright's general error type: the page broke a read, or closed.
        refused = _BROKE
    if refused is not None:
        return Judged(redactor.redact(refused))
    return Judged(None, through_label)


def added_target_refusal(
    step: Targeted, *, inserted: bool, redactor: Redactor
) -> Redacted | None:
    """Why `step`, whose target the committed script lacks, one a repair added,
    may not act through it, or None, read before its intent (ADR-0024's #246
    amendment, slice 2): no committed binding vouches for the element, so only a
    `click` with `side_effect: false` that a repair `inserted` may. The
    heal-patch validator already refuses every other such step, so this fails
    closed behind it, scanned with `redactor`."""
    if isinstance(step, Click) and not step.side_effect and inserted:
        return None
    return redactor.redact(_UNVOUCHED)


def tunnelled_refusal(session: BrowserSession, *, inserted: bool) -> Redacted | None:
    """Why a step a repair `inserted` may not run on `session`, or None, read
    right before its intent, with no `await` between, so a refusal leaves
    nothing to resolve (ADR-0024's #335 amendment): the session already has a
    tunnel open (`BrowserSession.tunnelled`), whose bytes the egress proxy
    can't read or hold, so the step's write could reach the app. A committed
    step is never refused this way. Scanned with the session's redactor."""
    if inserted and session.tunnelled:
        return session.redactor.redact(_TUNNELLED)
    return None


async def _look(
    page: Page, acting: Acting | None, element: ElementHandle, committed: Target
) -> tuple[str | None, bool]:
    """The checks that read the page, and whether a click on `element` goes to
    its label: the element's role, its kind for the step's action, the anchor,
    and the script's other steps. Each reads the element as it is now: a page
    can change it while a repair works, and any repair can offer it."""
    refused = await _unfit(page, acting, element, committed)
    if refused is not None or acting is None:
        return refused, False
    label = await label_for_click(element) if acting.use == "click" else None
    if label is not None:
        await label.dispose()
    through_label = label is not None
    refused = await _unvouched(
        page, acting, element, committed, through_label=through_label
    )
    return refused, through_label


async def _unfit(
    page: Page, acting: Acting | None, element: ElementHandle, committed: Target
) -> str | None:
    """Why `element` isn't the kind of element the step or check needs."""
    role = next(
        (each.role for each in committed.locators if isinstance(each, ByRole)), None
    )
    if role is not None and not await is_among(page.get_by_role(role), element):
        return _OTHER_ROLE_CHECKED if acting is None else _OTHER_ROLE
    if acting is None:
        return None
    step = acting.step
    if isinstance(step, Fill | FillSecret) and not await _editable(element):
        return _TAKES_NO_TEXT
    if isinstance(step, Select) and not await is_among(
        page.locator("css=select"), element
    ):
        return _NOT_A_SELECT
    return None


async def _unvouched(
    page: Page,
    acting: Acting,
    element: ElementHandle,
    committed: Target,
    *,
    through_label: bool,
) -> str | None:
    """Why the committed script doesn't vouch for `element`. A step with a side
    effect, one that fills a secret and a click that goes `through_label` need
    the anchor. Such a click also needs a control that no key the script presses
    may click and no other click finds: that step would press it again
    (ADR-0025's #409 amendment). Every other `Click` step, whatever its use, needs
    an element whose click may press nothing that another step does (its #442
    amendment)."""
    step = acting.step
    anchored = step.side_effect or isinstance(step, FillSecret) or through_label
    if anchored and not await _found_alone(page, element, committed, acting.use):
        return _UNANCHORED
    if through_label and await _a_key_may_click(element, acting.others.pressed):
        return _A_KEYS
    if through_label and await _another_finds(page, element, acting.others.clicked):
        return _ANOTHERS
    if isinstance(step, Click) and not through_label:
        return await _pressed_again(page, element, acting.others)
    return None


async def _pressed_again(
    page: Page, element: ElementHandle, others: OtherSteps
) -> str | None:
    """Why a click on `element` may press what another step of the script does, so
    that it would be pressed twice, or None (ADR-0025's #442 amendment). A press
    step names no element, so what a click on `element` may press may be what a
    side-effect key clicks, by its kind (`binding.clicked_by`), and a label's
    control may be what any key clicks, as when a click goes through a label. A
    click of the step's own target moves `along` with it, so one still to come
    presses `element` whatever its committed locators find, and nothing records
    what one already made did press."""
    for key in {kind for key in others.effects if (kind := clicking_key(key))}:
        if await clicked_by(element, key):
            return _OF_A_KEY
    controls = await label_controls(element)
    try:
        for control in controls:
            if await _a_key_may_click(control, others.pressed):
                return _OF_A_KEY
    finally:
        for control in controls:
            await control.dispose()
    if others.along or await _another_finds(page, element, others.apart):
        return _OF_ANOTHER_CLICK
    return None


async def _editable(element: ElementHandle) -> bool:
    """Whether `element` takes text now. Playwright raises for a kind that
    never can, which is the same answer."""
    try:
        return await element.is_editable()
    except Error:
        return False


async def _found_alone(
    page: Page, element: ElementHandle, committed: Target, use: StepUse
) -> bool:
    """The anchor: whether some committed locator, alone, still finds `element`
    for `use`, the step's, inside the target's region when it has a contract."""
    return await _any_alone(page, committed, use, partial(same_element, element))


async def _a_key_may_click(control: ElementHandle, keys: tuple[str, ...]) -> bool:
    """Whether one of `keys` may click `control` (`keys.may_click`), whatever has
    the focus when its step runs, which nothing says now. `Enter` clicks a
    `<button>`, and never a native radio or checkbox."""
    clicking = {key for key in keys if may_click(key)}
    if clicking == {"Enter"}:
        return await is_button(control)
    return bool(clicking)


async def _another_finds(
    page: Page, element: ElementHandle, others: tuple[Target, ...]
) -> bool:
    """Whether some locator of one of `others`, alone, finds an element whose click
    may press what a click on `element` may (`binding.may_press`). Each locator
    counts, not the target they make: a step that drifted too may be healed by the
    one that still finds its control. Each looks as for an assertion, as in
    `found_by_the_script`: an element that is covered now may not be when its
    step runs, and nothing on the page is scrolled to."""
    for target in others:
        if await _any_alone(
            page, target, "assertion", partial(may_press, other=element)
        ):
            return True
    return False


async def _any_alone(
    page: Page,
    target: Target,
    use: StepUse | Literal["assertion"],
    fits: Callable[[ElementHandle], Awaitable[bool]],
) -> bool:
    """Whether some locator of `target`, alone, finds for `use` an element that
    `fits`, inside the target's region when it has a contract."""
    for locator in target.locators:
        alone = target.model_copy(update={"locators": (locator,)})
        found = await resolve(page, alone, use)
        if isinstance(found, Resolved):
            try:
                if await fits(found.element):
                    return True
            finally:
                await found.element.dispose()
    return False


async def found_by_the_script(
    page: Page, element: ElementHandle, script: CompiledScript
) -> Literal["element", "control"] | None:
    """What some locator of a target of `script`, alone, under that target's
    own contract, finds for an assertion, which needs it attached, not
    actionable (ADR-0024's #335 amendment): `element` itself, or the control of
    the label that `element` is, or sits in (`binding.labelled_control`), since
    a committed click may act on a control hidden under its label (ADR-0025's
    #409 amendment). None when no locator finds either. A heal adds a target
    only for an element none finds, so it never names a committed target's
    element under a new name, never clicks the label of a control one names,
    and never picks the covered target itself."""
    control = await labelled_control(element)
    try:
        for target in script.targets.values():
            for locator in target.locators:
                alone = target.model_copy(update={"locators": (locator,)})
                found = await resolve(page, alone, "assertion")
                if isinstance(found, Resolved):
                    try:
                        if await same_element(element, found.element):
                            return "element"
                        if control is not None and await same_element(
                            control, found.element
                        ):
                            return "control"
                    finally:
                        await found.element.dispose()
    finally:
        if control is not None:
            await control.dispose()
    return None


def inserted_failure(
    window: Window | None, settled: Settled | None, redactor: Redactor
) -> Redacted | None:
    """Why a step a repair inserted, whose action's settle window is `window`
    and whose settling ended `settled`, didn't show it changed nothing, or None
    when it did (ADR-0024's #246 amendment): settling ended `idle`, the egress
    proxy heard every write from the window's opening on and read none, no
    tunnel was open, and the page's main frame didn't navigate. A write the
    proxy held, as it holds each one the step sends (ADR-0024's #332
    amendment), fails it too, in words of its own; a write it let go on,
    which a working hold leaves none of, keeps the plain words, so a hold
    missed still fails closed. Each that fails is named, scanned with
    `redactor`, the session's. A step that kept no window or no settling
    fails with that alone, since nothing else can be read: missing evidence
    never passes it. Only the step's own window counts: the one before
    belongs to the step that opened it, and later ones open after the next
    step ran."""
    if window is None or settled is None:
        return redactor.redact(_UNSHOWN + _UNKEPT)
    unshown = [
        phrase
        for phrase, holds in (
            (_BUSY, settled != "idle"),
            (_UNHEARD, not window.heard),
            (_WROTE, window.wrote),
            (_HELD, window.held),
            (_TUNNEL, window.tunnelled),
            (_NAVIGATED, window.navigated),
        )
        if holds
    ]
    return redactor.redact(_UNSHOWN + "; ".join(unshown)) if unshown else None


async def cut_off[T](look: Coroutine[Any, Any, T], budget: float) -> T:
    """`look`'s result, or `UnansweredError` when the page hasn't answered
    within `budget` seconds and `MARGIN_SECONDS` past them. `evaluation.bounded`
    waits for a look it cancels to finish, and a look that holds an element or
    a region lets go of it with one more read, which a page that stopped
    answering never answers (`binding.same_element`, `binding.held_region`). So
    `look` runs as a task of its own, which nothing waits for once it is cut
    off; it ends when the session's browser closes."""
    seconds = budget + MARGIN_SECONDS
    task = asyncio.ensure_future(look)
    # So a look cut off that ends in an error logs nothing when it ends.
    task.add_done_callback(lambda ended: ended.cancelled() or ended.exception())
    try:
        await asyncio.wait({task}, timeout=seconds)
    finally:
        task.cancel()
    if not task.done():
        raise UnansweredError(seconds)
    return task.result()


def _acted_through(ran: Sequence[Step]) -> set[str]:
    """The targets `ran`, the steps that ran, acted through."""
    return {
        step.target
        for step in ran
        if isinstance(step, Click | Fill | FillSecret | Select)
    }


def _ran_problems(
    patched: CompiledScript, in_use: CompiledScript, ran: Sequence[Step], at: At
) -> list[str]:
    """Why `patched` changes what ran, `ran` as `in_use` holds its steps. The
    validator reads only the committed script, so this also keeps an earlier
    repair's inserted steps that ran as they ran: what the record holds as run
    must be what ran. Every step has run by the time an assertion drifts, so
    its repair inserts none. A target a step acted through stays as that step
    found it, compared with `in_use`, so an earlier repair's binding may stay:
    otherwise the run's script would hold locators no step ran through."""
    kept = patched.steps[: len(ran)]
    if [step.seq for step in kept] != [step.seq for step in ran]:
        return ["/steps: a repair inserts no step before a step that already ran"]
    problems = [
        f"/steps/{index}: a repair rewrites no step that already ran"
        for index, (now, was) in enumerate(zip(kept, ran, strict=True))
        if now.model_dump(mode="json") != was.model_dump(mode="json")
    ]
    if isinstance(at, AssertionAt) and len(patched.steps) > len(ran):
        problems.append(
            "/steps: an assertion's repair inserts no step: every step has run"
        )
    problems.extend(
        (
            f"/targets/{pointer(name)}: a repair rebinds no target a step that "
            "already ran acted through"
        )
        for name in sorted(_acted_through(ran))
        if patched.targets[name] != in_use.targets[name]
    )
    return problems


def _repair_record(repaired: Repaired) -> dict[str, object]:
    at, script, basis = repaired.at, repaired.script, repaired.basis
    subject = (
        {"seq": at.step.seq} if isinstance(at, StepAt) else {"assertion": at.check.id}
    )
    return {
        **subject,
        "misses": list(repaired.misses),
        "problems": list(repaired.problems),
        "script": None
        if script is None
        else script.model_dump(mode="json", exclude_none=True),
        **({} if basis is None else {"basis": _basis_record(basis)}),
    }


def _basis_record(basis: Basis) -> dict[str, object]:
    reported = basis.model_reported
    return {
        "said": basis.said,
        "model_reported": None
        if reported is None
        else {"confidence": reported.confidence, "rationale": reported.rationale},
        "stop": basis.stop,
    }
