"""The browser session every run uses, for explore and replay alike: a fresh
browser launched through the sandbox check, with an empty environment, the
run's browser settings, all its traffic through routing and the run's egress
proxy, no service workers, and an accessibility snapshot whose element refs
the agent's tools act on (ADR-0025, ADR-0026 and its 2026-10-01 and
2026-10-02 amendments). It observes and acts only on documents from the
run's allowed origins (#44, ADR-0026's amendment on document origins)."""

import asyncio
import re
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Literal, overload

from aqa_core.browser import BrowserSettings
from aqa_core.compiled import NetworkNone, NetworkSeen, Target
from playwright.async_api import Browser, ElementHandle, Error, FloatRect, Frame, Page

from aqa_runner import keys, settling, snapshot_refs
from aqa_runner.binding import label_for_click
from aqa_runner.bound_secrets import BoundSecret
from aqa_runner.contrast import READ_STYLES, ContrastRefusedError, lowest_ratio
from aqa_runner.document_origins import (
    DocumentChangedError,
    PolicyEvent,
    PolicyEventError,
    PolicyEventKind,
    Popup,
    Records,
    document_origin,
    frame_origin,
    frames_off_origin,
    isolated_origin,
    navigable_origin,
)
from aqa_runner.egress import EgressPolicy
from aqa_runner.egress_proxy import EgressProxy
from aqa_runner.invariants import Observers
from aqa_runner.locators import (
    READ_TEXT,
    UNOCCLUDED,
    Absent,
    Resolved,
    Shown,
    StepUse,
    Unresolved,
    Use,
    rendered_text,
    resolve_every,
)
from aqa_runner.locators import resolve as resolve_target
from aqa_runner.page_scripts import (
    CELLS,
    CELLS_FREE,
    CLICK_HEARD,
    CONTAINS,
    FILL,
    SERVICE_WORKERS_REFUSED,
    TRANSFORMED,
)
from aqa_runner.pixel_diff import PixelDiffRefusedError
from aqa_runner.redaction import NO_SECRETS, Redacted, Redactor
from aqa_runner.routing import install_routes
from aqa_runner.sandbox import (
    HOST_FIXES,
    OTHER_FIX,
    Chromium,
    SandboxUnavailableError,
    close_while_raising,
    launch,
)
from aqa_runner.secret_fields import (
    SecretNotFilledError,
    SecretRefusedError,
    describe_field,
    field_matches,
)
from aqa_runner.settling import ConsoleEntry, NetworkEntry, Settled, Traffic, Window

# The settings every run uses unless the caller passes its own (ADR-0025).
PINNED_SETTINGS = BrowserSettings()

# An element's rendered text, or nothing when the page doesn't render it,
# worked out in one evaluation so the page can't change between the two.
# Rendered as Playwright 1.63 judges an element visible, as far as one script
# can: a box of some size and a computed visibility of `visible` (`hidden`,
# `display: none` on it or an ancestor, and a detached element leave no box).
# Unlike Playwright, an element with `display: contents` counts as having no
# box. Only HTML elements have rendered text: any other, such as SVG's, raises,
# as Playwright's innerText does, since its text content holds what the page
# hides (a `<tspan visibility="hidden">`, a `<title>`).
RENDERED_TEXT = f"""(element) => {{
    if (!(element instanceof HTMLElement)) {{
        throw new Error(`text_of reads HTML elements only: <${{element.localName}}> isn't one`);
    }}
    const box = element.getBoundingClientRect();
    const shown = box.width > 0 && box.height > 0 &&
        getComputedStyle(element).visibility === "visible";
    return shown ? ({READ_TEXT})(element) : "";
}}"""

# Whether an element with the focus stands for nothing focused: the body, or
# the document's root.
NOTHING_FOCUSED = """(element) =>
    element === element.ownerDocument.body ||
    element === element.ownerDocument.documentElement"""

MODIFIERS = keys.MODIFIERS
one_key = keys.one_key
press_keys = keys.press_keys

# A ref this session gives.
SESSION_REF = re.compile(r"e([1-9][0-9]{0,17})")


class RefError(LookupError):
    """A ref that names nothing now: one from an older snapshot, one never
    given, or one whose element has left the page."""


class UnsupportedVisualFrameError(RuntimeError):
    """A child document cannot establish its ancestors' visibility or occlusion."""


class BrowserSession:
    """The browser one attempt or replay of a run uses: a fresh Chromium
    process and its page. Open it with `open_browser_session`, which launches
    it.

    Playwright's own refs can name a different element in a later snapshot
    (LAB_NOTES, 2026-10-01), so the session gives every element ref a number it
    never gives again and resolves only the current snapshot's. Playwright
    resolves a ref against the latest accessibility snapshot of its frame, so
    every accessibility snapshot of the page goes through `snapshot`, and
    snapshots and lookups take turns.

    Every observation and action first checks that the page is on one of
    the run's allowed origins, from `policy`, and an action that the frame
    it acts in is too; otherwise it records a policy event in
    `policy_events` and raises `PolicyEventError`. `navigate` checks the URL
    it goes to instead, so it is the way back. A snapshot leaves out the
    content of every frame that isn't on one of them. Every page another page
    opens is recorded in `popups` and closed, and is a policy event too when
    it isn't on one of them.

    Each action returns the settle window of the requests it starts, which
    `settle` waits on (`aqa_runner.settling`).

    `page` remains public for tests. Production observations outside this
    module use `observing_page`, whose checks and lock cover the observation."""

    def __init__(
        self,
        page: Page,
        policy: EgressPolicy,
        invariant_observers: Observers,
        redactor: Redactor,
        *,
        settings: BrowserSettings,
        browser: Browser,
    ) -> None:
        self.page = page
        self._redactor = redactor
        # The settings the page runs under and its browser, which a
        # screenshot's render copies and opens a context in (`aqa_runner.screenshots`).
        self.settings = settings
        self.browser = browser
        self._secret_filled = False
        self._policy = policy
        # What each invariant saw on the page, from before its first
        # navigation (`aqa_runner.invariants.Observers.watch`).
        self.invariant_observers = invariant_observers
        self._refs_given = 0
        self._current: dict[str, str] = {}
        self._turn = asyncio.Lock()
        self.policy_events: Records[PolicyEvent] = Records()
        # Every navigation of any of the page's frames, same-document ones
        # included, and every frame removed from it
        # (https://playwright.dev/python/docs/api/class-page#page-event-frame-navigated).
        self._frame_changes = 0
        page.on("framenavigated", self._count_frame_change)
        page.on("framedetached", self._count_frame_change)
        self.popups: Records[Popup] = Records()
        # Every page opened in the context from now on, popups of popups
        # included (https://playwright.dev/python/docs/api/class-browsercontext#browser-context-event-page).
        page.context.on("page", self._close_popup)
        # Before the page's first navigation: `open_browser_session` hands
        # over a blank page.
        self._traffic = Traffic(page, redactor)
        # The egress proxy this session hears (`watch`); whether the next
        # window opens with it holding every write, and whether this session
        # switched its hold on (`hold_writes`).
        self._egress: EgressProxy | None = None
        self._hold_asked = False
        self._holding = False
        # https://playwright.dev/python/docs/api/class-page#page-event-crash
        self._crashed = False
        page.on("crash", self._note_crash)

    @property
    def redactor(self) -> Redactor:
        """The scan for all secrets bound to this run."""
        return self._redactor

    @property
    def secret_filled(self) -> bool:
        """Whether `fill_secret` has handed the page a test secret's value
        in this session, whether or not the field kept it (SECURITY §5)."""
        return self._secret_filled

    @property
    def tunnelled(self) -> bool:
        """Whether a tunnel (https or a WebSocket), whose requests and
        messages the egress proxy can't read or hold, may be open in this
        session: true from the first CONNECT the proxy told it of and didn't
        hold, for the rest of the session (`settling.Traffic.tunnelled`)."""
        return self._traffic.tunnelled

    @property
    def document_changes(self) -> int:
        """How many times any of the page's frames has navigated or been
        removed: a part described before the count moved is void."""
        return self._frame_changes

    @asynccontextmanager
    async def observing_page(
        self, *, record_refusal: bool = True
    ) -> AsyncIterator[Page]:
        """Observe the allowed page under the session lock. A frame change
        discards the completed observation with `DocumentChangedError`.
        Without `record_refusal`, a page off the allowed origins raises the
        same `PolicyEventError` but isn't added to `policy_events`, as for
        `snapshot`."""
        async with self._turn:
            changes = self._frame_changes
            await self._require_allowed_page(record_refusal=record_refusal)
            yield self.page
            await self._require_allowed_page(record_refusal=record_refusal)
            if self._frame_changes != changes:
                raise DocumentChangedError

    async def holds_frame_left_out(self) -> bool:
        """Whether the allowed page holds, at any depth, a frame on none of
        the run's allowed origins: one whose content `snapshot` leaves out,
        and a screenshot of the live page would show. Every frame Chromium
        reports counts, an `<embed>`'s or an `<object>`'s too, and its origin
        is `frame_origin`'s, which the page's scripts can't forge."""
        async with self._turn:
            await self._require_allowed_page()
            for frame in self.page.frames:
                if frame.parent_frame is None:
                    continue
                if await frame_origin(frame) not in self._policy.allowed_origins:
                    return True
            return False

    async def snapshot(self, *, record_refusal: bool = True) -> Redacted:
        """The page's accessibility snapshot in Playwright's AI mode
        (https://playwright.dev/python/docs/api/class-page#page-aria-snapshot),
        with this session's refs and secrets redacted. It retires every earlier
        snapshot's refs, and page text that imitates a ref reads `(ref=…`.
        A frame on an origin the run doesn't allow shows only its iframe's
        line, with no ref (`LEFT_OUT`). Without `record_refusal`, a page off
        the allowed origins raises the same `PolicyEventError`, its event
        scanned, but isn't added to `policy_events`: evidence's own look
        leaves the run's result as it was (`aqa_runner.evidence`).

        If any frame navigates or is removed between the page's check and the
        last frame's, the snapshot could hold a document no check saw, so it
        is discarded and `DocumentChangedError` raised: the caller takes
        another. With no change, the page is the document its check saw."""
        async with self._turn:
            # Retired before the call: Playwright may store this snapshot, and
            # resolve refs against it, even if the call never returns.
            self._current = {}
            # Counted from before the page's check, so a navigation during it
            # counts too.
            changes = self._frame_changes
            await self._require_allowed_page(record_refusal=record_refusal)
            taken = await self.page.aria_snapshot(mode="ai")
            try:
                left_out = await self._frames_left_out(taken)
            except Error as error:
                # Playwright's general error type: here, an iframe whose frame
                # was removed with its parent's ("Invalid frame in aria-ref
                # selector"). Any other is raised as it is.
                if self._frame_changes == changes:
                    raise
                raise DocumentChangedError from error
            # Playwright reports a navigation before the result of anything
            # that ran in the new document, so a snapshot of it shows here.
            if self._frame_changes != changes:
                raise DocumentChangedError
            pruned = snapshot_refs.prune_frames(taken, left_out=left_out)
            text, refs = snapshot_refs.renumber(
                self.redactor.redact(pruned), first=self._refs_given + 1
            )
            self._refs_given += len(refs)
            scanned = self.redactor.redact(text)
            present = {match[1] for match in re.finditer(r"\[ref=(e[0-9]+)\]", scanned)}
            self._current = {ref: own for ref, own in refs.items() if ref in present}
            return scanned

    async def locate(self, ref: str) -> ElementHandle:
        """The element `ref` names in the current snapshot, held: it never
        becomes another element, and acting on it fails once it has left the
        page. Any other ref raises `RefError`, so no string but a current ref
        reaches a selector. The element's frame must be on one of the run's
        allowed origins too, or it is a policy event."""
        async with self._turn:
            await self._require_allowed_page()
            playwright_ref = self._current.get(ref)
            if playwright_ref is None:
                given = SESSION_REF.fullmatch(ref)
                if given is not None and int(given[1]) <= self._refs_given:
                    raise RefError(
                        f"{ref!r} is from an older snapshot: a ref acts only on "
                        "the snapshot that gave it, so take a new snapshot"
                    )
                raise RefError(f"{ref[:40]!r} isn't a ref in the current snapshot")
            gone = RefError(f"{ref!r} names an element that has left the page")
            try:
                # Playwright's built-in aria-ref selector engine. It isn't in
                # Playwright's public docs; the session's tests pin its
                # behavior on 1.63.
                found = await self.page.query_selector(f"aria-ref={playwright_ref}")
            except Error as error:
                if self.page.is_closed():
                    raise  # the page itself has gone, not the ref's element
                # Playwright's general error type: here, a ref whose frame has
                # gone ("Invalid frame in aria-ref selector"), as the main
                # frame's does when it leaves a page that isn't about:blank.
                raise gone from error
            if found is None:
                raise gone
            frame = await found.owner_frame()
            if frame is None:  # an element of a document that is in no frame
                raise gone
            await self._require_allowed(frame, "frame")
        return found

    async def navigate(self, url: str) -> Window:
        """Load `url`, an absolute URL on one of the run's allowed origins. Any
        other is a policy event (kind `navigation`), refused before anything
        is requested. The current page needn't be on an allowed origin:
        navigating is the way back after a policy event. The page it lands
        on, after any redirects, is checked as every page is. A network
        failure raises Playwright's `Error` as it is; the egress gate's
        records tell an egress block from an infrastructure failure.

        Returns the settle window of the requests it starts, as every action
        does: a refused action starts none."""
        async with self._turn:
            origin = navigable_origin(url)
            if origin not in self._policy.allowed_origins:
                raise self._refuse(PolicyEvent("navigation", url, origin))
            window = self._next_window()
            # https://playwright.dev/python/docs/api/class-page#page-goto
            await self.page.goto(url)
            await self._require_allowed_page()
            return window

    async def reload(self) -> Window:
        """Reload the page, which must be on one of the run's allowed origins,
        and check the page it lands on."""
        async with self._turn:
            await self._require_allowed_page()
            window = self._next_window()
            # https://playwright.dev/python/docs/api/class-page#page-reload
            await self.page.reload()
            await self._require_allowed_page()
            return window

    async def click(self, element: ElementHandle, use: StepUse = "click") -> Window:
        """Click `element`, from `locate` or `resolve`, once the page and the
        element's frame are checked, and Playwright will check what its click
        hits. A radio or checkbox that is hidden under its own label is
        clicked through that label (`binding.label_for_click`), once the label
        is checked the same way; Playwright's `Error` says the click didn't
        reach the control, and nothing is clicked again. For the use "action",
        a step's a repair inserted (`locators.use_of`), only `element` is ever
        clicked."""
        async with self._turn:
            await self._require_actionable(element)
            await self._require_hit_check(element)
            label = await label_for_click(element) if use == "click" else None
            if label is not None:
                try:
                    return await self._click_through(label, element)
                finally:
                    await label.dispose()
            window = self._next_window()
            # https://playwright.dev/python/docs/api/class-elementhandle#element-handle-click
            await element.click()
            return window

    async def fill(self, element: ElementHandle, value: str) -> Window:
        """Fill `element` with `value`, once the page and the element's frame
        are checked. The value goes in inside the element's own document, in
        one script, and is read back; Playwright's `Error` (whose message
        never holds the value) says the element didn't take it.

        Not Playwright's own fill: it focuses the field, then inserts the
        text with the page's keyboard in a second call, into whichever frame
        has the focus by then, and another origin's frame can take it."""
        async with self._turn:
            await self._require_actionable(element)
            window = self._next_window()
            if not await element.evaluate(FILL, value):
                raise Error(
                    "fill: the element didn't take the value: it takes no text, "
                    "or its page changed the value"
                )
            return window

    async def secret_refusal(self, element: ElementHandle, secret: BoundSecret) -> None:
        """Check the binding without filling, before an intent is recorded.
        A passed check never replaces the checks inside `fill_secret`."""
        async with self._turn:
            if not self.redactor.covers(secret):
                raise ValueError(
                    f"fill_secret refused {secret.name}: the session redactor does not cover it"
                )
            failed = False
            try:
                await self._require_secret_binding(element, secret)
            except Error:
                failed = True
            if failed:
                raise SecretNotFilledError(
                    f"fill_secret: {secret.name} wasn't filled: the field takes no "
                    "text, its page changed the value, or the page broke or closed "
                    "during the fill or its checks"
                )

    async def fill_secret(self, element: ElementHandle, secret: BoundSecret) -> Window:
        """Fill `element` with `secret`'s value, as `fill` fills, once the page
        and the element's frame are checked as for every action, and only
        where its binding allows (ADR-0026, Test secrets; SECURITY §5): the
        page is on one of its destinations, its document too, not sandboxed
        onto an opaque origin; the element's frame and every frame around it
        are on the page's own origin, each reached by its parent; and the
        element is the field the binding names. Otherwise
        `SecretRefusedError`, before anything is filled. The session redactor
        must cover the name and value too, or this raises `ValueError`.

        Any other failure, of a check or of the fill, raises
        `SecretNotFilledError`, Playwright's `Error` type with a message of
        ours, and keeps nothing of Playwright's: the page's own scripts can
        throw back this value, or one filled before."""
        async with self._turn:
            if not self.redactor.covers(secret):
                raise ValueError(
                    f"fill_secret refused {secret.name}: the session redactor does not cover it"
                )
            try:
                window = await self._fill_where_bound(element, secret)
            except Error:
                # Playwright's general error type: the page broke a check or
                # the fill, or went. Its message can hold what the page's
                # scripts threw, which can be a secret's value, so it is
                # dropped here, unbound, and the error below has no context
                # to show it.
                window = None
            if window is None:
                raise SecretNotFilledError(
                    f"fill_secret: {secret.name} wasn't filled: the field takes no "
                    "text, its page changed the value, or the page broke or closed "
                    "during the fill or its checks"
                )
            return window

    async def select(self, element: ElementHandle, option: str) -> Window:
        """Select the option of `element` whose value or label is `option`,
        once the page and the element's frame are checked. The pointer moves
        onto the list first, as a person's would, so what an earlier click
        opened under it closes (ADR-0025's #448 amendment). Where it can't move
        (`_move_onto`), the option is selected without that."""
        async with self._turn:
            frame = await self._require_actionable(element)
            window = self._next_window()
            await self._move_onto(element, frame)
            # A string matches an option's value or its label:
            # https://playwright.dev/python/docs/api/class-elementhandle#element-handle-select-option
            await element.select_option(option)
            return window

    async def press(self, key: str) -> Window:
        """Press `key` on the keyboard, once the page, the frame whose document
        has the focus, where the key goes, and the element with the focus are
        checked: the element mustn't contain a frame off the allowed origins,
        into which Tab would move the focus. With nothing focused (the body
        or the root has the focus), the key goes to the page.

        `key` is one key, with only modifiers held down before it (`Shift+A`,
        `ControlOrMeta+a`); anything else raises `ValueError`. A key held
        down, such as Tab in `Tab+a`, could move the focus, and the next key
        would follow it unchecked; and Playwright leaves the held keys down
        when the last is empty (`Shift+`)."""
        if not one_key(key):
            raise ValueError(
                f"press takes one key, with only modifiers held before it "
                f"({', '.join(sorted(MODIFIERS))}): {key[:40]!r} isn't that"
            )
        async with self._turn:
            await self._require_allowed_page()
            focus = await self._focus()
            if focus is None:
                # Where the key goes can't be told: refused if it could be a
                # frame off the allowed origins.
                foreign = await self._foreign_frame(self.page.main_frame)
                if foreign is not None:
                    raise self._refuse(PolicyEvent("frame", *foreign))
            else:
                frame, focused = focus
                try:
                    await self._require_allowed(frame, "frame")
                    if focused is not None and not await focused.evaluate(
                        NOTHING_FOCUSED
                    ):
                        await self._require_no_foreign_frame(focused, frame)
                finally:
                    if focused is not None:
                        await focused.dispose()
            window = self._next_window()
            # https://playwright.dev/python/docs/api/class-keyboard#keyboard-press
            await self.page.keyboard.press(key)
            return window

    def limit_waits(self, *, action_seconds: float, navigation_seconds: float) -> None:
        """Bound how long an action waits (for its element to be actionable,
        or an option to appear) and how long `navigate` and `reload` wait,
        in seconds, instead of Playwright's 30 s for each. A wait holds the
        session's lock.
        https://playwright.dev/python/docs/api/class-page#page-set-default-timeout
        https://playwright.dev/python/docs/api/class-page#page-set-default-navigation-timeout"""
        self.page.set_default_timeout(action_seconds * 1000)
        self.page.set_default_navigation_timeout(navigation_seconds * 1000)

    def windows(self) -> tuple[Window, ...]:
        """Every settle window in this session, starting before navigation."""
        return tuple(self._traffic.windows)

    def watch(self, egress: EgressProxy) -> None:
        """Hear each write request `egress`'s open phase reads, in the window
        of the latest action (`aqa_runner.settling.Traffic.proxied`), held or
        not. Only a window opened after this is `heard` (ADR-0025's #54
        amendment). The first write the proxy holds stops the invariant
        observers, in the same call: Chromium's console entry for it, and
        whatever the page does about its failure, are the hold's doing, not
        the app's (ADR-0024's #332 amendment). `egress` is the proxy whose
        hold `hold_writes` switches."""
        egress.watch(self._proxied)
        self._egress = egress
        self._traffic.heard = True

    def _proxied(self, method: bytes, held: bool) -> None:
        self._traffic.proxied(method, held)
        if held:
            self.invariant_observers.stop()

    def hold_writes(self, holding: bool) -> None:
        """Whether the next action's settle window opens with the egress
        proxy `watch` gave holding every write (`EgressProxy.hold_writes`),
        from the same moment, so no write the proxy reads falls between the
        two. Not `holding`, no later window asks for it, and a hold this
        session switched on ends: the replay lifts it so only after a step a
        repair inserted that passed its judgment, and otherwise keeps it
        (`keep_hold`). Only a step a repair inserted asks for one (ADR-0024's
        #332 and #335 amendments)."""
        self._hold_asked = holding
        if not holding and self._holding:
            self._holding = False
            self._watched().hold_writes(False)

    def keep_hold(self) -> None:
        """Withdraw what `hold_writes` asked for, so no later window opens
        held, and leave a hold this session already switched on as it is:
        on until the egress proxy's phase ends, which ends it, after this
        session has closed (ADR-0024's #335 amendment). A write held
        meanwhile joins the latest window, as any does."""
        self._hold_asked = False

    def _next_window(self) -> Window:
        """A new settle window (`Traffic.next_window`), which every request
        from now on joins, and, when `hold_writes` asked for it, the egress
        proxy holding every write from now on: nothing awaits between the
        two."""
        window = self._traffic.next_window()
        if self._hold_asked:
            self._watched().hold_writes(True)
            self._holding = True
        return window

    def _watched(self) -> EgressProxy:
        if self._egress is None:
            raise RuntimeError("the session watches no egress proxy to hold writes")
        return self._egress

    def console_log(self, window: Window) -> Records[ConsoleEntry]:
        """`window`'s console messages as they stand now
        (`aqa_runner.settling.Traffic.console_log`). It reads what the
        session recorded, not the page, so the page isn't checked."""
        return self._traffic.console_log(window)

    async def network_log(self, window: Window) -> Records[NetworkEntry]:
        """`window`'s network log as it stands now
        (`aqa_runner.settling.Traffic.network_log`). It reads what the
        session recorded, not the page, so the page isn't checked."""
        return await self._traffic.network_log(window)

    async def network_held(self, check: NetworkNone | NetworkSeen) -> bool:
        """Whether this session's responses establish `check`, read from
        their complete methods and URLs, which the windows hold scanned
        (`aqa_runner.settling.Traffic`)."""
        return await self._traffic.network_held(check)

    async def settle(self, window: Window) -> Settled:
        """Wait until the action whose settle window is `window` has settled
        (`aqa_runner.settling.settle`): `"idle"` once its requests have
        finished and the page has been quiet, `"timeout"` once
        `settling.SETTLE_SECONDS` have passed. Each look at the page is an
        observation, so a page off the allowed origins raises
        `PolicyEventError`; nothing else the session raises is caught, and a
        navigation meanwhile counts as the page changing."""
        return await settling.settle(window, self._dom_changed)

    @overload
    async def resolve(
        self,
        target: Target,
        use: StepUse | Literal["assertion"],
        *,
        every: bool = ...,
    ) -> Resolved | Unresolved: ...

    @overload
    async def resolve(
        self,
        target: Target,
        use: Literal["negative_check"],
        *,
        every: Literal[False] = ...,
    ) -> Resolved | Absent | Unresolved: ...

    @overload
    async def resolve(
        self, target: Target, use: Literal["negative_check"], *, every: bool
    ) -> Resolved | Shown | Absent | Unresolved: ...

    async def resolve(
        self, target: Target, use: Use, *, every: bool = False
    ) -> Resolved | Shown | Absent | Unresolved:
        """`target`'s element for `use`, as `aqa_runner.locators.resolve`
        (or `resolve_every`, when `every`) finds it: an observation, so the
        page is checked before and after. If any frame navigated or was
        removed meanwhile, what the lookup saw may be another document's, even
        when the page is back on an allowed origin: it is discarded, a
        resolved element let go, and `DocumentChangedError` raised, as
        `snapshot` does. The caller owns a resolved element's handle."""
        look = resolve_every if every else resolve_target
        async with self._turn:
            changes = self._frame_changes
            await self._require_allowed_page()
            try:
                found = await look(self.page, target, use)
            except Error as error:
                # A navigation inside a held region breaks its release.
                if self._frame_changes == changes:
                    raise
                raise DocumentChangedError from error
            await self._require_allowed_page()
            if self._frame_changes != changes:
                if isinstance(found, Resolved):
                    await found.element.dispose()
                raise DocumentChangedError
            return found

    async def unoccluded(
        self, element: ElementHandle, min_size: tuple[int, int], in_viewport: bool
    ) -> bool:
        """Read the size, viewport and first-rect hit test without scrolling.
        After origin checks, refuse child-frame targets: their own document's
        geometry cannot establish the containing page's visibility or occlusion.
        Supported observations use one evaluation in the page's world."""
        async with self._turn:
            frame = await self._require_allowed_element(element)
            if frame is not self.page.main_frame:
                raise UnsupportedVisualFrameError(
                    "visible_unoccluded does not support elements inside frames"
                )
            return bool(await element.evaluate(UNOCCLUDED, [min_size, in_viewport]))

    async def contrast(self, element: ElementHandle) -> float:
        """The lowest WCAG contrast ratio of `element`'s text, as
        `contrast_min` reads it (`aqa_runner.contrast`), without scrolling.
        After the origin checks, a child-frame target is refused, as
        `unoccluded` refuses one; then one evaluation in the page's world
        reads computed styles and the hit test, and the runner works out
        the rest, or raises `ContrastRefusedError` for a case styles can't
        settle."""
        async with self._turn:
            frame = await self._require_allowed_element(element)
            if frame is not self.page.main_frame:
                raise ContrastRefusedError("frame")
            return lowest_ratio(await element.evaluate(READ_STYLES))

    async def box(self, element: ElementHandle) -> FloatRect | None:
        """`element`'s box, as `pixel_diff` crops it (`aqa_runner.pixel_diff`),
        in CSS pixels relative to the viewport, or None for an element that
        has none, without scrolling. After the origin checks, a child-frame
        target is refused, as `unoccluded` refuses one. Playwright 1.63 reads
        it from DevTools' box model (`DOM.getBoxModel`), so no page script
        reads it and the page can't override it, as it could
        `getBoundingClientRect`
        (https://playwright.dev/python/docs/api/class-elementhandle#element-handle-bounding-box)."""
        async with self._turn:
            frame = await self._require_allowed_element(element)
            if frame is not self.page.main_frame:
                raise PixelDiffRefusedError("frame")
            return await element.bounding_box()

    async def text_of(self, element: ElementHandle) -> Redacted:
        """`element`'s rendered text, as `text_in_target` reads it, once the
        page and the element's frame are checked: its innerText, or nothing
        for an element the page doesn't render, whose innerText would be its
        text content (`RENDERED_TEXT` says which elements count as rendered).
        One evaluation in the page's world decides both, so it is the page's
        word, as everything a page renders is. The element is held, so it
        can't read a document that replaced its own."""
        async with self._turn:
            await self._require_allowed_element(element)
            text = await element.evaluate(RENDERED_TEXT)
            return self.redactor.redact(text if isinstance(text, str) else "")

    async def visible_text(self) -> Redacted:
        """The page's rendered text, as `text_visible` reads it: its body's,
        as `text_of` reads an element's, empty when the page has no body.
        Only the page's own document: rendered text never enters a frame,
        an allowed origin's included.

        An observation, so the page is checked before and after. If any
        frame navigated or was removed meanwhile, the text may be another
        document's, even when the page is back on an allowed origin, so it
        is discarded and `DocumentChangedError` raised, as `resolve` does."""
        async with self._turn:
            changes = self._frame_changes
            await self._require_allowed_page()
            # https://playwright.dev/python/docs/api/class-page#page-query-selector
            body = await self.page.query_selector("body")
            if body is None:
                text = ""
            else:
                try:
                    text = await rendered_text(body)
                finally:
                    await body.dispose()
            await self._require_allowed_page()
            if self._frame_changes != changes:
                raise DocumentChangedError
            return self.redactor.redact(text)

    async def url(self) -> Redacted:
        """The page's URL, once the page is checked: an observation, as
        `url_matches` makes it."""
        async with self._turn:
            await self._require_allowed_page()
            return self.redactor.redact(self.page.url)

    async def _frames_left_out(self, snapshot: str) -> set[str]:
        """Playwright's refs of the iframes in `snapshot` whose frame isn't on
        one of the run's allowed origins. Each resolves, as Playwright's own
        snapshot does to add a frame's content below its iframe, to the
        iframe element and its content frame."""
        left_out = set()
        for ref in snapshot_refs.iframe_refs(snapshot):
            iframe = await self.page.query_selector(f"aria-ref={ref}")
            if iframe is None:  # the iframe has left the page
                left_out.add(ref)
                continue
            try:
                frame = await iframe.content_frame()
            finally:
                await iframe.dispose()
            if (
                frame is None
                or await frame_origin(frame) not in self._policy.allowed_origins
            ):
                left_out.add(ref)
        return left_out

    async def _dom_changed(self) -> bool:
        """Whether the page's document changed since the last look, which
        runs a script in the page, once the page is checked. The script runs
        in the page's world, so the answer is the page's word."""
        async with self._turn:
            await self._require_allowed_page()
            try:
                return bool(await self.page.evaluate(settling.DOM_CHANGED))
            except Error:
                # Playwright's general error type: here, a navigation replaced
                # the document mid-look, or the page's own scripts broke the
                # look. Either is the page's doing, and whether it changed
                # can't be told, so it counts as changing. A closed or
                # crashed page is not.
                if self.page.is_closed() or self._crashed:
                    raise
                return True

    def _note_crash(self, _: Page) -> None:
        self._crashed = True

    def _count_frame_change(self, _: Frame) -> None:
        self._frame_changes += 1

    async def _close_popup(self, popup: Page) -> None:
        """Record a page that another page opened, and close it: the session
        observes and acts on its own page only. Playwright reports the popup
        once it has navigated to its first URL, and its opener even when the
        page asked for none. A blank popup is on no origin the session can
        know: Playwright names the page that opened it, not the frame, which
        may be a subresource host's."""
        url = popup.url
        opener = await popup.opener()
        self.popups.add(
            Popup(
                self._scanned_url(url),
                None if opener is None else self._scanned_url(opener.url),
            )
        )
        origin = document_origin(url, None)
        if origin not in self._policy.allowed_origins:
            self._record(PolicyEvent("popup", url, origin))
        await popup.close()

    async def _click_through(
        self, label: ElementHandle, control: ElementHandle
    ) -> Window:
        """Click `label`, `control`'s own, checked as every clicked element is,
        and prove that `control` received a click: the settle window, or
        Playwright's `Error` when it received none. A click that fails, or is
        cut off, waits for nothing more of the page: the browser's driver, not
        the page, answers when a handle is let go of."""
        listening = await control.evaluate_handle(CLICK_HEARD)
        # Asked before the click, so a page that leaves its document as the
        # control is clicked has answered. The one step it runs here sends it.
        heard = asyncio.ensure_future(listening.evaluate("({ heard }) => heard"))
        heard.add_done_callback(lambda ended: ended.cancelled() or ended.exception())
        try:
            await asyncio.sleep(0)
            # Last before the click, since adding the listener ran the page's
            # own `addEventListener`.
            await self._require_actionable(label)
            await self._require_hit_check(label)
            window = self._next_window()
            await label.click()
            # Playwright's general error type: the document has gone, so what
            # it answered by then stands.
            with suppress(Error):
                await listening.evaluate("({ stop }) => stop()")
            with suppress(Error):
                if await heard is True:
                    return window
        finally:
            heard.cancel()
            await listening.dispose()
        raise Error("click: the click on the control's label didn't reach the control")

    async def _move_onto(self, element: ElementHandle, frame: Frame) -> None:
        """Move the pointer, with no button pressed, onto the first of nine
        points of `element` where the page's hit test finds it (`CELLS_FREE`).
        It stays where it is when none does, when `element` has no box, when
        Playwright's `Error` says that the page broke or went, and when `frame`,
        `element`'s own, isn't the page's: that frame's hit test can't see what
        the page draws over it. Nothing is scrolled or tried again.

        The page's script says only which points are free. Where they are comes
        from DevTools, as `box` reads it."""
        if frame is not self.page.main_frame:
            return
        with suppress(Error):
            free = str(await element.evaluate(CELLS_FREE))
            box = await element.bounding_box()
            if box is None or "1" not in free[: len(CELLS)]:
                return
            column, row = CELLS[free.index("1")]
            # https://playwright.dev/python/docs/api/class-mouse#mouse-move
            await self.page.mouse.move(
                box["x"] + box["width"] * column / 6,
                box["y"] + box["height"] * row / 6,
            )

    async def _fill_where_bound(
        self, element: ElementHandle, secret: BoundSecret
    ) -> Window | None:
        """`fill_secret`'s checks, then its fill: the fill's settle window, or
        None when the field didn't take the value."""
        await self._require_secret_binding(element, secret)
        window = self._next_window()
        # Before the page has it: a fill that fails partway can leave part of it.
        self._secret_filled = True
        filled = await element.evaluate(FILL, secret.value.get_secret_value())
        return window if filled else None

    async def _require_secret_binding(
        self, element: ElementHandle, secret: BoundSecret
    ) -> None:
        frame = await self._require_actionable(element)
        page = await frame_origin(self.page.main_frame)
        origins = secret.destination.origins
        if page not in origins:
            raise SecretRefusedError(
                secret.name,
                "destination",
                f"fill_secret refused {secret.name}: the page is on {page}, "
                f"which isn't one of its destinations: {', '.join(origins)}",
            )
        if (document := await isolated_origin(self.page)) != page:
            raise SecretRefusedError(
                secret.name,
                "document_origin",
                f"fill_secret refused {secret.name}: the page's document is on "
                f"{document or 'an opaque origin (sandboxed)'}, though its URL is on {page}",
            )
        if (outside := await frames_off_origin(frame, page)) is not None:
            raise SecretRefusedError(
                secret.name,
                "frame_origin",
                f"fill_secret refused {secret.name}: the field is in {outside}, "
                f"not on the page's origin, {page}",
            )
        if not await field_matches(frame, element, secret.destination.field):
            raise SecretRefusedError(
                secret.name,
                "field",
                f"fill_secret refused {secret.name}: the field isn't "
                f"{describe_field(secret.destination.field)}",
            )

    async def _require_actionable(self, element: ElementHandle) -> Frame:
        """Record and raise a policy event unless the page, and the frame of
        `element`, are on the run's allowed origins, and `element` contains
        no frame that isn't, at any depth; that frame otherwise. An element
        in no frame is on none.

        An action lands wherever the browser draws at the point it uses:
        Playwright's hit check accepts the element or any descendant, and
        every point over a frame hits the frame's element, so a click on an
        element around another origin's frame lands in that frame."""
        frame = await self._require_allowed_element(element)
        await self._require_no_foreign_frame(element, frame)
        return frame

    async def _require_allowed_element(self, element: ElementHandle) -> Frame:
        """Record and raise a policy event unless the page, and the frame of
        `element`, are on the run's allowed origins; that frame otherwise.
        An element in no frame is on none."""
        await self._require_allowed_page()
        frame = await element.owner_frame()
        if frame is None:
            raise self._refuse(PolicyEvent("frame", "", None))
        await self._require_allowed(frame, "frame")
        return frame

    async def _require_hit_check(self, element: ElementHandle) -> None:
        """Record and raise a policy event if Playwright's click on `element`
        would check nothing it hits while the page has a frame off the
        allowed origins, which could be drawn at the click's point.

        Playwright 1.63 makes no hit check for an element in a frame whose
        element, or one around it, is transformed (`_checkFrameIsHitTarget`
        and `describeIFrameStyle`): the click lands in whatever is drawn at
        its point."""
        frame = await element.owner_frame()
        while frame is not None and frame.parent_frame is not None:
            owner = await frame.frame_element()
            try:
                transformed = await owner.evaluate(TRANSFORMED)
            finally:
                await owner.dispose()
            if transformed:
                foreign = await self._foreign_frame(self.page.main_frame)
                if foreign is not None:
                    raise self._refuse(PolicyEvent("frame", *foreign))
                return
            frame = frame.parent_frame

    async def _require_no_foreign_frame(
        self, element: ElementHandle, frame: Frame
    ) -> None:
        """Record and raise a policy event if `element`, in `frame`, contains a
        frame, at any depth, that isn't on one of the run's allowed origins."""
        for child in frame.child_frames:
            foreign = await self._foreign_frame(child)
            if foreign is None:
                continue
            owner = await child.frame_element()
            try:
                inside = await element.evaluate(CONTAINS, owner)
            finally:
                await owner.dispose()
            if inside:
                raise self._refuse(PolicyEvent("frame", *foreign))

    async def _foreign_frame(self, frame: Frame) -> tuple[str, str | None] | None:
        """The URL and origin of the first frame, `frame` or one inside it,
        that isn't on one of the run's allowed origins; None when all are."""
        origin = await frame_origin(frame)
        if origin not in self._policy.allowed_origins:
            return frame.url, origin
        for child in frame.child_frames:
            if (foreign := await self._foreign_frame(child)) is not None:
                return foreign
        return None

    async def _focus(self) -> tuple[Frame, ElementHandle | None] | None:
        """Where a key would go, asking only documents on the run's allowed
        origins, from the page down: the frame, and its focused element when
        that is no frame's element; None when that can't be told.

        It descends into the allowed child frame whose document has the
        focus (`document.hasFocus()`). Where none has, the focus is in the
        frame itself, unless its focused element is a frame's: then in that
        frame, which isn't allowed, and so isn't asked. Chromium can leave a
        document's `activeElement` on a frame that lost the focus to a
        sibling, so `activeElement` alone can't lead the way down, and when
        it names an allowed frame without the focus, the focus is somewhere
        no allowed document says."""
        frame = self.page.main_frame
        while (child := await self._focused_child(frame)) is not None:
            frame = child
        focused = await frame.evaluate_handle("document.activeElement")
        element = focused.as_element()
        if element is None:
            await focused.dispose()
            return frame, None
        child = await element.content_frame()
        if child is None:
            return frame, element
        await element.dispose()
        if await frame_origin(child) in self._policy.allowed_origins:
            return None
        return child, None

    async def _focused_child(self, frame: Frame) -> Frame | None:
        """The child frame of `frame` on an allowed origin whose document has
        the focus, if one has."""
        for child in frame.child_frames:
            if await frame_origin(child) not in self._policy.allowed_origins:
                continue
            if await child.evaluate("document.hasFocus()") is True:
                return child
        return None

    async def _require_allowed_page(self, *, record_refusal: bool = True) -> None:
        await self._require_allowed(
            self.page.main_frame, "document", record_refusal=record_refusal
        )

    async def _require_allowed(
        self, frame: Frame, kind: PolicyEventKind, *, record_refusal: bool = True
    ) -> None:
        """Raise a `PolicyEventError` of `kind` unless `frame` is on one of
        the run's allowed origins; its event is recorded with `record_refusal`."""
        origin = await frame_origin(frame)
        if origin in self._policy.allowed_origins:
            return
        raise self._refuse(PolicyEvent(kind, frame.url, origin), record=record_refusal)

    def _refuse(self, event: PolicyEvent, *, record: bool = True) -> PolicyEventError:
        """The error to raise for `event`, which holds it scanned, and records
        it first unless `record` is false."""
        return PolicyEventError(self._record(event) if record else self._scanned(event))

    def _record(self, event: PolicyEvent) -> PolicyEvent:
        """Record `event`, scanned, and return what was recorded."""
        recorded = self._scanned(event)
        self.policy_events.add(recorded)
        return recorded

    def _scanned(self, event: PolicyEvent) -> PolicyEvent:
        """`event`, decided on its raw URL and origin, with both scanned
        (ADR-0026's A2 amendment)."""
        return PolicyEvent(
            event.kind,
            self._scanned_url(event.url),
            None if event.origin is None else self._scanned_url(event.origin),
        )

    def _scanned_url(self, url: str) -> str:
        return settling.recorded_url(self.redactor, url)


@asynccontextmanager
async def open_browser_session(
    chromium: Chromium,
    *,
    egress: EgressProxy,
    settings: BrowserSettings = PINNED_SETTINGS,
    redactor: Redactor = NO_SECRETS,
) -> AsyncIterator[BrowserSession]:
    """Launch a fresh browser through the sandbox check (`launched_browser`),
    open one page with `settings`, downloads and service workers refused,
    and every request through routing and `egress`, the run's egress proxy
    (`prepared_session`), and close the browser, its temporary profile with
    it, when the session ends."""
    # an egress proxy that isn't serving fails here, before a launch;
    # prepared_session reads the URL again as it uses it
    _ = egress.url
    async with (
        launched_browser(chromium) as browser,
        prepared_session(
            browser, egress=egress, settings=settings, redactor=redactor
        ) as session,
    ):
        yield session


@asynccontextmanager
async def launched_browser(chromium: Chromium) -> AsyncIterator[Browser]:
    """A fresh browser launched through the sandbox check, closed when this
    ends. A launch or check that fails is a `SandboxUnavailableError`. While
    an error or a cancellation propagates, a close that fails only because
    Playwright's driver has gone leaves it to go on (#204)."""
    try:
        browser = await launch(chromium)
    except (Error, KeyError, ValueError, OSError) as error:
        raise SandboxUnavailableError(
            "Chromium could not be launched or its sandbox checked "
            f"({type(error).__name__}). {HOST_FIXES.get(sys.platform, OTHER_FIX)}"
        ) from error
    try:
        yield browser
    except BaseException:
        await close_while_raising(browser)
        raise
    await browser.close()


@asynccontextmanager
async def prepared_session(
    browser: Browser,
    *,
    egress: EgressProxy,
    settings: BrowserSettings = PINNED_SETTINGS,
    redactor: Redactor = NO_SECRETS,
) -> AsyncIterator[BrowserSession]:
    """The session of one new page in a new context of `browser`, as
    `open_browser_session` prepares it. A Playwright `Error` as it is
    prepared, Chromium exiting after its check included, is a
    `SandboxUnavailableError` naming its class only (#204). The context
    closes once the session has ended normally; an error or a cancellation
    leaves it to the browser's close, so no close of it takes their place."""
    proxy = egress.url
    try:
        width, height = settings.viewport
        # https://playwright.dev/python/docs/api/class-browser#browser-new-context
        # A new context, never a persistent one. Playwright accepts downloads
        # unless told not to.
        context = await browser.new_context(
            timezone_id=settings.timezone,
            locale=settings.locale,
            viewport={"width": width, "height": height},
            device_scale_factor=settings.device_scale_factor,
            color_scheme=settings.color_scheme,
            accept_downloads=False,
            # The only way out, loopback included. Playwright adds
            # `<-loopback>` itself unless its driver's environment, the
            # runner's, sets PLAYWRIGHT_DISABLE_FORCED_CHROMIUM_PROXIED_LOOPBACK;
            # naming it here makes that variable irrelevant (ADR-0026
            # amendment, 2026-10-01).
            # https://playwright.dev/python/docs/api/class-browser#browser-new-context-option-proxy
            proxy={"server": proxy, "bypass": "<-loopback>"},
            # A service worker's requests bypass routing.
            # https://playwright.dev/python/docs/api/class-browser#browser-new-context-option-service-workers
            service_workers="block",
        )
        # https://playwright.dev/python/docs/api/class-browsercontext#browser-context-add-init-script
        await context.add_init_script(SERVICE_WORKERS_REFUSED)
        # Before the first page, so routing sees every request a page makes.
        await install_routes(context, egress.policy, egress.blocked_attempts)
        page = await context.new_page()
        # Before the page's first navigation.
        observers = await Observers.watch(page, egress.policy)
    except Error as error:
        raise SandboxUnavailableError(
            "Chromium's session couldn't be prepared after its sandbox check "
            f"({type(error).__name__})"
        ) from error
    session = BrowserSession(
        page, egress.policy, observers, redactor, settings=settings, browser=browser
    )
    session.watch(egress)  # before any window of a step opens
    yield session
    await context.close()
