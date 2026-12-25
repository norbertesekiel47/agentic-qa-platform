"""Finding a target's element on the page for the use it is put to
(DATA_MODEL §7, Resolution per use; ADR-0025 and its amendments).

Each call is one look at the page. Waiting for a target to resolve, within
the run's `resolve_seconds`, is `evaluation.look_for`'s loop around it (#46),
which the executor and the assertions' evaluation share."""

import re
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, overload

from aqa_core.compiled import (
    ByCss,
    ByLabel,
    ByPlaceholder,
    ByRole,
    ByTestId,
    Click,
    Fill,
    FillSecret,
    Locator,
    Select,
    Target,
)
from aqa_core.schema import Contract
from aqa_core.text import normalize
from playwright.async_api import ElementHandle, Error, JSHandle, Page
from playwright.async_api import Locator as PlaywrightLocator

from aqa_runner.binding import (
    DOCUMENT,
    SHOWN,
    BindingMiss,
    HeldRegion,
    held_region,
    label_for_click,
    nearest,
    same_element,
)
from aqa_runner.page_scripts import FILLABLE

# What a step does to its target's element: click it, fill it or select in it,
# or, for a click a heal inserted, act on the element itself. Only a "click"
# may go through a control's label, and only a "fill" or a "select" may act on
# an element whose center is covered (`_free_enough`).
type StepUse = Literal["click", "fill", "select", "action"]
# What the target is for: an element a step acts on, an element an
# assertion checks, or an element a negative check (not_visible) expects
# not to see.
type Use = StepUse | Literal["assertion", "negative_check"]
# The use of each action that has a target, by the action's name. Replay and heal
# read it through `use_of`, and explore for each call.
USES: Final[Mapping[str, StepUse]] = {
    "click": "click",
    "fill": "fill",
    "fill_secret": "fill",
    "select": "select",
}

# Why one locator didn't give the match its use needs: the page's misses,
# then a contracted target's region misses (`aqa_runner.binding`). Under
# `resolve_every`, a locator that found an element the target's other
# locators don't all find is not unanimous. A negative check's zero or
# missing scope that no read could prove, the page having changed under the
# look, is page changed.
type Miss = (
    Literal[
        "no scope",
        "no match",
        "ambiguous",
        "not actionable",
        "not unanimous",
        "page changed",
    ]
    | BindingMiss
)


@dataclass(frozen=True)
class Resolved:
    """The element found, and the index of the locator that found it."""

    locator_index: int
    element: ElementHandle


@dataclass(frozen=True)
class Absent:
    """A negative check's result: the locator at this index found its scope
    and nothing inside it, and no locator found the element."""

    locator_index: int


@dataclass(frozen=True)
class Shown:
    """A negative check's failure under `resolve_every`: the locator at this
    index found a visible match (inside a held region, its part), one or
    several. It holds no element."""

    locator_index: int


@dataclass(frozen=True)
class Unresolved:
    """Drift: no locator gave the match the use needs. One miss per locator,
    in order."""

    misses: tuple[Miss, ...]


def acts(use: Use) -> bool:
    """Whether `use` is a step's, whatever the step does to the element."""
    return use not in ("assertion", "negative_check")


def use_of(step: Click | Fill | FillSecret | Select, *, inserted: bool) -> StepUse:
    """What `step` puts its target to (`USES`). A click a repair `inserted` needs
    the element itself: only a committed one goes through a label (ADR-0025's #409
    amendment)."""
    return "action" if inserted and isinstance(step, Click) else USES[step.action]


# A private-use glyph that Chromium puts into an accessible name, from an
# icon font's CSS ::before (LAB_NOTES, 2026-09-29): the Basic Multilingual
# Plane's range, or one of planes 15 and 16 as a surrogate pair. Playwright
# hands the pattern to JavaScript without the u flag, where a range above
# U+FFFF can't be written, so the pair matches code units (LAB_NOTES,
# 2026-10-02).
_GLYPH = "(?:[\\ue000-\\uf8ff]|[\\udb80-\\udbff][\\udc00-\\udfff])"
_GLYPHS = f"{_GLYPH}*"
_SPACE = f"(?:\\s|{_GLYPH})*\\s(?:\\s|{_GLYPH})*"
_ENDS = f"(?:\\s|{_GLYPH})*"


def _escaped(char: str) -> str:
    # \uXXXX means the same in Python's and JavaScript's regexes, so no
    # character of a name can be read as syntax: not a quote, a slash or the
    # >> Playwright splits selectors at. An astral character stays literal,
    # which both read as itself.
    if char.isascii() and char.isalnum():
        return char
    return f"\\u{ord(char):04x}" if ord(char) <= 0xFFFF else char


def name_pattern(name: str) -> str:
    """An anchored regex that matches an accessible name, as Playwright
    reports it, exactly when the name normalizes to `name` (written
    normalized, DATA_MODEL §7): private-use glyphs may sit anywhere, and a
    space in `name` may be any run of whitespace and glyphs."""
    parts: list[str] = []
    for index, char in enumerate(name):
        if char == " ":
            parts.append(_SPACE)
            continue
        if index > 0 and name[index - 1] != " ":
            parts.append(_GLYPHS)
        parts.append(_escaped(char))
    return f"^{_ENDS}{''.join(parts)}{_ENDS}$"


# What a held value's match reads past, as normalizing does
# (`aqa_core.text.normalize`): private-use glyphs, the soft hyphen and the
# zero-width space, which may sit anywhere; whitespace as `str.split` reads
# it, any run of which is one space; and a word character as Python's `\w`
# reads one, a letter, a digit or `_`. Each is written for JavaScript's u
# flag.
_IGNORED = r"[\p{Co}\u00ad\u200b]"
_BLANK = (
    "["
    + "".join(f"\\u{code:04x}" for code in range(0x10000) if chr(code).isspace())
    + "]"
)
_WORD = r"[\p{L}\p{N}_]"


def _folded(char: str) -> str:
    """`char` escaped (`_escaped`), or either it or what its case folding
    expands it to, such as ß and ss, which JavaScript's one-to-one folding
    never equates."""
    folded = char.casefold()
    if len(folded) == 1:
        return _escaped(char)
    return f"(?:{_escaped(char)}|{''.join(map(_escaped, folded))})"


def holding(value: str) -> str:
    """A JavaScript regex, as Playwright's text selectors write one, that
    finds `value` in an element's text where `aqa_core.text.has_text` would
    (ADR-0025's #58 amendment): as whole words, by Python's `\\w`, with any
    run of whitespace for a space, what normalizing strips allowed anywhere,
    and case ignored by the u flag's Unicode folding. That folding maps one
    character to one, so a page's ß never matches a value's ss: the scope
    finds fewer elements than `has_text`, never more. Every character but an
    ASCII letter or digit is escaped, as in `name_pattern`."""
    words = normalize(value)
    gap = f"{_IGNORED}*"
    space = f"(?:{_BLANK}|{_IGNORED})*{_BLANK}(?:{_BLANK}|{_IGNORED})*"
    parts: list[str] = []
    for index, char in enumerate(words):
        if char == " ":
            parts.append(space)
            continue
        if index and words[index - 1] != " ":
            parts.append(gap)
        parts.append(_folded(char))
    before = f"(?<!{_WORD}{gap})" if re.match(r"\w", words) else ""
    after = f"(?!{gap}{_WORD})" if re.match(r"\w", words[-1:]) else ""
    return f"/{before}{''.join(parts)}{after}/iu"


def css_query(root: Page | PlaywrightLocator, locator: ByCss) -> PlaywrightLocator:
    """The elements a css locator finds under `root`, with no scope: those its
    selector matches, sent as `css=<value>`, and, when it holds an earlier
    fill step's value, only those whose text holds that value
    (`holding`), as Playwright's text selectors read an element's text: its
    text nodes and its descendants', hidden ones included. The regex goes
    through `internal:has-text`, as `Locator.filter(has_text=...)` sends
    one, since a Python pattern can't carry the u flag.

    When it holds a row's text, only those that hold every run of it, each in
    their own text or in that of one element inside them, by the same match
    (ADR-0025's #434 amendment). Playwright joins the text of elements that
    touch with nothing between, so across the whole row a name's last word and
    the next element's first would be one word."""
    found = root.locator(f"css={locator.css}")
    if locator.holds_value is not None:
        found = found.locator(f"internal:has-text={holding(locator.holds_value.value)}")
    return _holding_each(found, locator.holds_text or ())


def _holding_each(found: PlaywrightLocator, texts: Sequence[str]) -> PlaywrightLocator:
    """Those of `found` that hold every one of `texts` (`css_query`)."""
    for words in texts:
        inside = found.page.locator("css=:scope, *")
        found = found.filter(has=inside.locator(f"internal:has-text={holding(words)}"))
    return found


def in_its_row(found: PlaywrightLocator, locator: Locator) -> PlaywrightLocator:
    """The one element `locator` `found`, when its scope holds a row's text,
    only if it is in no row inside that one (ADR-0025's #434 amendment): the
    nearest element around it that the scope's css matches holds every run too.
    The scope being the one element there that does, it is the scope, and not a
    row of the same css inside it, such as a reply in a comment. Ask it of an
    element found alone: of one in the row and one in a row inside it, nothing
    says which is meant."""
    scope = locator.scope
    if not isinstance(scope, ByCss) or scope.holds_text is None:
        return found
    around = found.page.locator(nearest(scope.css))
    return found.filter(has=_holding_each(around, scope.holds_text))


def _query(
    root: Page | PlaywrightLocator, locator: Locator, *, hidden: bool
) -> PlaywrightLocator:
    """Playwright's locator for one of ours, under `root`.
    https://playwright.dev/python/docs/locators (Playwright 1.63). `hidden`
    lets a role locator see elements the accessibility tree leaves out, as the
    other kinds always do."""
    match locator:
        case ByRole(role=role, name=name):
            # A compiled pattern, which Playwright matches against the name
            # with its whitespace already collapsed; None means any name.
            pattern = None if name is None else re.compile(name_pattern(name))
            return root.get_by_role(role, name=pattern, include_hidden=hidden)
        case ByLabel(label=label):
            return root.get_by_label(label, exact=True)
        case ByPlaceholder(placeholder=placeholder):
            return root.get_by_placeholder(placeholder, exact=True)
        case ByTestId(testid=testid):
            return root.get_by_test_id(testid)
        case ByCss():
            # Always the css engine: another engine's syntax is a parse
            # error, never a match, and the format refuses >> and any quote
            # left open (ADR-0025, "reading a compiled script").
            return css_query(root, locator)


def role_query(page: Page, locator: ByRole) -> PlaywrightLocator:
    """The elements that a role locator with no scope finds on the page, as
    resolving an action's or an assertion's target asks for them."""
    return _query(page, locator, hidden=False)


async def _scoped(
    root: Page | PlaywrightLocator,
    locator: Locator,
    held: HeldRegion | None,
    *,
    hidden: bool = False,
) -> PlaywrightLocator | Literal["no scope", "outside region"]:
    """`locator`'s query inside its scope under `root`, or `"no scope"` when
    the scope doesn't resolve to exactly one element there. A scope is judged
    as an assertion's target is, so it never sees hidden elements by role, and
    counted before it is asked whether it is in its own row (`in_its_row`), so
    that a row inside it that holds the same runs makes two.
    Inside a held region, each scope's element must be in it too: a `:scope`
    sibling selector can reach past the region root."""
    if locator.scope is None:
        return _query(root, locator, hidden=hidden)
    scope = await _scoped(root, locator.scope, held)
    if isinstance(scope, str):
        return scope
    if await scope.count() != 1:
        return "no scope"
    if held is not None:
        found = await scope.element_handles()
        try:
            if len(found) != 1:
                return "no scope"
            if not await held.contains(found[0]):
                return "outside region"
        finally:
            for element in found:
                await element.dispose()
    return _query(in_its_row(scope, locator.scope), locator, hidden=hidden)


# A wrapped link's bounding-box center can fall between its pieces, and
# document.elementFromPoint sees a shadow root's host. Both checks use the
# first non-empty rect through the element's own root. They run in the page's
# world, so a page can make the answer pass or fail, but not choose the element.
_HITS = """
    const hits = () => {
        const piece = [...element.getClientRects()].find(
            (rect) => rect.width > 0 && rect.height > 0
        );
        if (piece === undefined) return false;
        const hit = element.getRootNode().elementFromPoint(
            piece.left + piece.width / 2, piece.top + piece.height / 2
        );
        return hit !== null && element.contains(hit);
    };
"""

_RECEIVES_POINTER = (
    "(element) => {"
    + _HITS
    + """
    if (hits()) return true;
    element.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    return hits();
}"""
)

# How many free points a field whose center is covered needs, of eight (ADR-0025's
# #458 amendment).
_ENOUGH_FREE: Final = 4
# Whether that many points find `element`, each as the center does: the centers of
# the other cells when its first non-empty rect is cut three by three. The script
# holds the limit and answers yes or no, as the center's test does: a page can make a
# number that goes into a script or comes out of it arrive as nothing.
_POINTS_FREE = (
    f"(element) => {{ const enough = {_ENOUGH_FREE};"
    """
    const piece = [...element.getClientRects()].find(
        (rect) => rect.width > 0 && rect.height > 0
    );
    if (piece === undefined) return false;
    const root = element.getRootNode();
    let free = 0;
    for (const column of [1, 3, 5]) for (const row of [1, 3, 5]) {
        if (column === 3 && row === 3) continue;
        const hit = root.elementFromPoint(
            piece.left + piece.width * column / 6, piece.top + piece.height * row / 6
        );
        if (hit !== null && element.contains(hit)) free += 1;
    }
    return free >= enough;
}"""
)
_IS_SELECT = "(element) => element instanceof HTMLSelectElement"

UNOCCLUDED = (
    "(element, [minSize, inViewport]) => {"
    + _HITS
    + """
    const box = element.getBoundingClientRect();
    if (box.width < minSize[0] || box.height < minSize[1]) return false;
    if (inViewport && (box.left < 0 || box.top < 0 ||
        box.right > innerWidth || box.bottom > innerHeight)) return false;
    return hits();
}"""
)


async def _actionable(page: Page, element: ElementHandle, use: Use) -> bool:
    """Visible, enabled and receiving pointer events, judged now (ADR-0025,
    "resolving a target per use"): the same for every step that targets an
    element, but for a click on a radio or checkbox, which its own label may
    receive for it (`binding.label_for_click`), and a fill or a select, which a
    field whose center is covered takes while enough of it is free
    (`_free_enough`)."""
    try:
        shown = await element.is_visible() and await element.is_enabled()
        if shown and await element.evaluate(_RECEIVES_POINTER):
            return True
        if use == "click":
            return await _received_by_its_label(element)
        return shown and await _free_enough(element, use)
    except Error:
        # Playwright's general error type: here the element left the page
        # between two checks, a navigation replaced the document, or the
        # page's scripts broke the hit test. Each is the page's doing, so it
        # is drift. A closed page is not.
        if page.is_closed():
            raise
        return False


async def _free_enough(element: ElementHandle, use: Use) -> bool:
    """Whether the step can fill `element`, or select in it, and enough of the
    points around its covered center are free, where the scroll into view left it
    (ADR-0025's #458 amendment). Any other step needs the center."""
    if use == "fill":
        fits = await element.evaluate(FILLABLE) and await element.is_editable()
    elif use == "select":
        fits = await element.evaluate(_IS_SELECT)
    else:
        return False
    return bool(fits and await element.evaluate(_POINTS_FREE))


async def _received_by_its_label(control: ElementHandle) -> bool:
    """Whether `control` is enabled and a click on it goes to its label."""
    if not await control.is_enabled():
        return False
    label = await label_for_click(control)
    if label is None:
        return False
    await label.dispose()
    return True


def _miss(count: int) -> Miss:
    return "no match" if count == 0 else "ambiguous"


async def _match(
    page: Page, locator: Locator, use: Use, held: HeldRegion | None
) -> ElementHandle | Miss:
    """The one element `locator` finds for `use`, or why it doesn't. Inside
    a held region, the element must be its part, judged last."""
    negative = use == "negative_check"
    root = page if held is None else held.root
    query = await _scoped(root, locator, held, hidden=negative)
    if isinstance(query, str):
        return query
    if negative:
        # A negative check counts what is on screen: a role locator sees past
        # the accessibility tree (aria-hidden), and only visible matches
        # count, so a hidden element with the target's name can't stand in
        # for the visible one a fallback finds.
        query = query.locator(SHOWN)
    # Counted first, so a broad locator costs one call, not one per match.
    count = await query.count()
    if count != 1:
        return _miss(count)
    found = await in_its_row(query, locator).element_handles()
    if len(found) != 1:
        # The page changed between the two calls, or the one is in another row.
        for element in found:
            await element.dispose()
        return _miss(len(found))
    [element] = found
    if acts(use) and not await _actionable(page, element, use):
        await element.dispose()
        return "not actionable"
    if held is not None and not await held.bound(element):
        try:
            return await held.miss(element)
        finally:
            await element.dispose()
    return element


@overload
async def resolve(
    page: Page, target: Target, use: StepUse | Literal["assertion"]
) -> Resolved | Unresolved: ...


@overload
async def resolve(
    page: Page, target: Target, use: Literal["negative_check"]
) -> Resolved | Absent | Unresolved: ...


async def resolve(
    page: Page, target: Target, use: Use
) -> Resolved | Absent | Unresolved:
    """`target`'s element for `use`, from its locators in order. The caller
    owns a resolved element's handle and disposes of it.

    - An action needs the first unique match that is actionable. A click on
      a radio or checkbox that is hidden under its own label is, when that
      label takes the click for it; the element found is still the control.
      A field whose center is covered is, for a step that fills it or selects
      in it, when enough of it is free.
    - An assertion needs the first unique match; being attached is enough.
    - A negative check counts visible matches only, judged by the binding
      engine's own check (the engines must be registered,
      `register_identity_engine`), so it resolves to the first unique
      visible match. Only when no locator finds one, none finds
      several, and at least one finds no visible match in its scope is the
      element absent; otherwise it is drift. An unscoped locator's scope is
      the page. Outside a held region, absence takes each scoped locator's
      no match or no scope only once one more read, as `resolve_every`
      reads a zero, proves it; a page that changed under the look is page
      changed, which is drift.

    A target with a contract (ADR-0025's #53 P7b-II amendment) holds its
    region's one element for the call, and each locator looks inside the
    region selector's match. A found element must still be the held
    region's part, childless when the contract says leaf; absence needs one
    read proving the held region is still the selector's only match and
    shows no part. Otherwise the misses are the region's: no region,
    outside region, not the part, not a leaf. A missing or repeated region
    is drift for every use, never absence.

    A css value that isn't valid CSS raises Playwright's Error: the script is
    broken, which is not drift.
    """
    if target.contract is None:
        return await _resolve(page, target, use, None)
    return await _resolve_held(page, target, use, target.contract, _resolve)


@overload
async def resolve_every(
    page: Page, target: Target, use: StepUse | Literal["assertion"]
) -> Resolved | Unresolved: ...


@overload
async def resolve_every(
    page: Page, target: Target, use: Literal["negative_check"]
) -> Shown | Absent | Unresolved: ...


async def resolve_every(
    page: Page, target: Target, use: Use
) -> Resolved | Shown | Absent | Unresolved:
    """`target`'s element for `use` from every locator, each judged as
    `resolve` judges it, for a confirmation replay (DATA_MODEL §7; ADR-0025's
    #53 P11 amendment). A contracted target's region is held once for the
    call. The engines must be registered (`register_identity_engine`).

    - An action or an assertion resolves to the first locator's element only
      when every locator finds one and the binding engine says they are one
      node; otherwise a locator that missed keeps its miss and one that found
      an element is not unanimous.
    - A negative check fails (`Shown`) as soon as a locator finds a visible
      match, one or several; inside a held region, a visible match that is
      its part. A locator's zero counts only when the same read proves each
      of its scopes is one element (inside a held region, in it, while it is
      still the region). Absence needs every locator's zero and, for a
      contracted target, the region read; anything else is drift.
    """
    if target.contract is None:
        return await _every(page, target, use, None)
    return await _resolve_held(page, target, use, target.contract, _every)


async def _every(
    page: Page, target: Target, use: Use, held: HeldRegion | None
) -> Resolved | Shown | Absent | Unresolved:
    if use == "negative_check":
        return await _unseen(page, target, held)
    return await _agreed(page, target, use, held)


async def _agreed(
    page: Page, target: Target, use: Use, held: HeldRegion | None
) -> Resolved | Unresolved:
    """The first locator's element when every other locator finds that same
    node, each judged as `resolve` judges it; otherwise a locator that missed
    keeps its miss and one that found an element is not unanimous. Each other
    handle is released as soon as it is compared, so at most two are held
    whatever the number of locators; the first is released unless returned."""
    first = await _match(page, target.locators[0], use, held)
    agreed = not isinstance(first, str)
    misses: list[Miss] = [first if isinstance(first, str) else "not unanimous"]
    kept: Resolved | None = None
    try:
        for locator in target.locators[1:]:
            found = await _match(page, locator, use, held)
            if isinstance(found, str):
                agreed = False
                misses.append(found)
                continue
            try:
                agreed = (
                    agreed
                    and not isinstance(first, str)
                    and await same_element(first, found)
                )
            finally:
                await _let_go(found, sys.exception())
            misses.append("not unanimous")
        if agreed and not isinstance(first, str):
            kept = Resolved(0, first)
    finally:
        if kept is None and not isinstance(first, str):
            await _let_go(first, sys.exception())
    return kept or Unresolved(tuple(misses))


async def _unseen(
    page: Page, target: Target, held: HeldRegion | None
) -> Shown | Absent | Unresolved:
    misses: list[Miss] = []
    for index, locator in enumerate(target.locators):
        seen = await _seen(page, locator, held)
        if isinstance(seen, str):
            misses.append(seen)
        elif seen:
            return Shown(index)
        else:
            misses.append("no match")
    if set(misses) == {"no match"}:
        return await _absence(held, misses)
    return Unresolved(tuple(misses))


async def _seen(page: Page, locator: Locator, held: HeldRegion | None) -> bool | Miss:
    """True when `locator` finds a visible match (inside a held region, its
    part), False when it finds none, each decided by one utility-world count
    that also requires every scope, and the held region, to stand: a zero is
    never read where a scope or the region wasn't. Otherwise why neither,
    read again. No handle is taken."""
    stood, visible = _stood(page, locator, held)
    if stood is None:
        return await visible.count() > 0
    shown = visible if held is None else visible.locator(held.bound_part)
    if await stood.filter(has=shown).count():
        return True
    if await stood.filter(has_not=visible).count():
        return False
    return await _unstood(page, locator, held)


def _stood(
    page: Page, locator: Locator, held: HeldRegion | None
) -> tuple[PlaywrightLocator | None, PlaywrightLocator]:
    """A query that matches the page's root element exactly while each of
    `locator`'s scopes matches one element (inside a held region, one in the
    region, while it is still the region), and `locator`'s visible matches
    under its last scope. None for an unscoped locator on the page. Each
    filter is on the root element: Playwright's has and has-not skip a form
    whose control is named nodeType, and a scope or region may be one. Each
    filter's query starts at the document, so it reads the page as `_scoped`
    does, the root element included. The query is written from `:scope`,
    which is the root element at the page and the filtered element inside a
    filter, so `_proven` can read it inside a filter on the root."""
    scopes: list[Locator] = []
    level = locator.scope
    while level is not None:
        scopes.insert(0, level)
        level = level.scope
    if held is None and not scopes:
        return None, _query(page, locator, hidden=True).locator(SHOWN)
    stood = page.locator("css=:scope")
    path = page.locator(DOCUMENT)
    if held is not None:
        path = path.locator(held.root).locator(held.inside)
        stood = stood.filter(has=path)
    for scope in scopes:
        path = _query(path, scope, hidden=False)
        inside = path if held is None else path.locator(held.inside)
        stood = stood.filter(has=inside).filter(has_not=path.nth(1))
    return stood, _query(path, locator, hidden=True).locator(SHOWN)


async def _unstood(page: Page, locator: Locator, held: HeldRegion | None) -> Miss:
    """Why neither read held, read again: the region's or a scope's miss; a
    contracted locator's binding miss for a visible match that isn't the
    part; otherwise no scope, the page having changed between the reads."""
    if held is not None and not await held.contains(held.element):
        return "no region"
    root = page if held is None else held.root
    query = await _scoped(root, locator, held, hidden=True)
    if isinstance(query, str):
        return query
    visible = query.locator(SHOWN)
    if held is not None and await visible.count() and not await held.bound(visible):
        return await held.miss(visible)
    return "no scope"


async def _resolve_held[R: Resolved | Shown | Absent | Unresolved](
    page: Page,
    target: Target,
    use: Use,
    contract: Contract,
    look: Callable[[Page, Target, Use, HeldRegion | None], Awaitable[R]],
) -> R | Unresolved:
    """`look` at `target` inside its contract's region, held for the call."""
    drift = Unresolved(tuple("no region" for _ in target.locators))
    found: R | Unresolved = drift
    kept: R | Unresolved = drift
    region: JSHandle | None = None
    try:
        async with held_region(page, contract) as held:
            if held is not None:
                region = await held.element.evaluate_handle("(element) => element")
                found = await look(page, target, use, held)
        kept = found
    except Error:
        if region is None or not await _left(region):
            raise
    finally:
        released = False
        try:
            if region is not None:
                await _let_go(region, sys.exception())
            released = True
        finally:
            if isinstance(found, Resolved) and (found is not kept or not released):
                await _let_go(found.element, sys.exception())
    return kept


async def _let_go(handle: JSHandle, earlier: BaseException | None) -> None:
    """Dispose `handle`. A cancellation or other non-Exception already being
    raised stays the exception raised, this failure its cause (ADR-0025's
    P7b-I amendment)."""
    try:
        await handle.dispose()
    except BaseException as error:
        if isinstance(earlier, Exception | None):
            raise
        raise earlier from error


async def _left(region: JSHandle) -> bool:
    """Whether a held region's node left the page's document. Playwright
    refuses every utility-world query on a region another document adopted,
    with its own error, so this main-world read is the evidence that makes
    that drift. A page that lies here only chooses between drift and the
    error, never a binding or an absence."""
    return bool(
        await region.evaluate(
            "(region) => !region.isConnected || region.ownerDocument !== document"
        )
    )


async def _resolve(
    page: Page, target: Target, use: Use, held: HeldRegion | None
) -> Resolved | Absent | Unresolved:
    misses: list[Miss] = []
    for index, locator in enumerate(target.locators):
        found = await _match(page, locator, use, held)
        if isinstance(found, ElementHandle):
            return Resolved(index, found)
        misses.append(found)
    if (
        use == "negative_check"
        and "no match" in misses
        and set(misses) <= {"no scope", "no match"}
    ):
        if held is None:
            misses = await _proven(page, target, misses)
        if "page changed" not in misses:
            return await _absence(held, misses)
    return Unresolved(tuple(misses))


async def _proven(page: Page, target: Target, misses: list[Miss]) -> list[Miss]:
    """Each of `target`'s locators' no match or no scope as one more read
    proves it now, the read `resolve_every` decides a zero by: no match while
    each scope is one element with nothing visible in it, no scope while the
    scopes don't stand, and otherwise page changed. Each proof finds the
    page's root element, so a read that can't see it proves nothing. An
    unscoped locator's count already read the whole page."""
    proven: list[Miss] = []
    for locator, miss in zip(target.locators, misses, strict=True):
        stood, visible = _stood(page, locator, None)
        if stood is None:
            proven.append(miss)
            continue
        fallen = page.locator("css=:root").filter(has_not=stood)
        proof = stood.filter(has_not=visible) if miss == "no match" else fallen
        proven.append(miss if await proof.count() else "page changed")
    return proven


async def _absence(held: HeldRegion | None, misses: list[Miss]) -> Absent | Unresolved:
    """A negative check's verdict once no locator found a visible element:
    inside a held region, one read decides whether that is absence (P11's
    every-locator negatives reuse it)."""
    if held is None or await held.absent():
        return Absent(misses.index("no match"))
    # The held region contains itself only while it is still the region.
    shown: Miss = "not the part" if await held.contains(held.element) else "no region"
    return Unresolved(tuple(shown if miss == "no match" else miss for miss in misses))


# An element's rendered text, as a function of the element: its innerText,
# where CSS text-transform shows (LAB_NOTES, 2026-09-29), with a word break
# between two sibling element boxes, where an atomic inline box (inline-block,
# -flex, -grid, -table) sits beside another or beside a block, which innerText
# joins with nothing between, as it does Conduit's tag pills (ADR-0025's #58
# amendment). A box joins the text or the inline element beside it as it
# renders, so `un<b>believ</b>able` stays one word. An element with no atomic
# box inside reads as its innerText alone; around one, its own text nodes read
# as they render, a hidden element's left out, a `display: contents` child's
# children read as its parent's, and a block is a line of its own.
READ_TEXT = """(() => {
    const kind = (element) => {
        const display = getComputedStyle(element).display;
        if (display === "none" || display === "inline" || display === "contents") {
            return display;
        }
        return /^inline-(block|flex|grid|table)$/.test(display) ? "atomic" : "block";
    };
    const transformed = (text, style) =>
        style.textTransform === "uppercase" ? text.toUpperCase()
        : style.textTransform === "lowercase" ? text.toLowerCase()
        : style.textTransform === "capitalize"
            ? text.replace(/(^|\\s)(\\S)/g, (_, space, first) => space + first.toUpperCase())
        : text;
    // Each child's rendered text in order, with what it is: "text" for a
    // text node, a line break or an inline element, else its box's kind.
    const pieces = (element) => {
        const style = getComputedStyle(element);
        const found = [];
        for (const child of element.childNodes) {
            if (child.nodeType === Node.TEXT_NODE) {
                if (style.visibility === "visible") {
                    found.push(["text", transformed(child.data, style)]);
                }
            } else if (child instanceof HTMLElement) {
                const each = child.localName === "br" ? "br" : kind(child);
                if (each === "br") found.push(["text", "\\n"]);
                else if (each === "contents") found.push(...pieces(child));
                else if (each !== "none") {
                    found.push([each === "inline" ? "text" : each, read(child)]);
                }
            }
        }
        return found;
    };
    const read = (element) => {
        if (![...element.querySelectorAll("*")].some((each) => kind(each) === "atomic")) {
            return element.innerText;
        }
        let text = "";
        let last = null;
        for (const [each, words] of pieces(element)) {
            if (last === "block" || each === "block") text += last === null ? "" : "\\n";
            else if (last === "atomic" && each === "atomic") text += " ";
            text += words;
            last = each;
        }
        return text;
    };
    return read;
})()"""

# Only an HTML element has rendered text: any other, such as SVG's, raises,
# as Playwright's innerText does, since its text content holds what the page
# hides.
_RENDERED = f"""(element) => {{
    if (!(element instanceof HTMLElement)) throw new Error("Node is not an HTMLElement");
    return ({READ_TEXT})(element);
}}"""


async def rendered_text(element: ElementHandle) -> str:
    """The element's rendered text, which text checks compare (`READ_TEXT`).
    Playwright's general error for an element that isn't HTML."""
    text = await element.evaluate(_RENDERED)
    return text if isinstance(text, str) else ""
