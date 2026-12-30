"""A render that shows a document its scrub didn't walk gives no picture (#499,
ADR-0034's 2026-12-25 amendment): one in an `<object>` or an `<embed>`, or one
that was still loading. Real Chromium, with every page in one browser session;
OCR reads nothing here, so only the rule can withhold."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from aqa_runner import ocr, screenshots
from aqa_runner.browser_session import BrowserSession
from aqa_runner.redaction import Redactor
from aqa_runner.screenshots import ScreenshotWithheldError, take_screenshot
from playwright.async_api import Frame, Page, Route

from packages.runner.tests.document_fixtures import Sites, browsing, serving_sites
from packages.runner.tests.screenshot_pages import (
    MARKED,
    MARKER,
    RED_VALUE,
    bound,
    element,
    green_pixels,
    red_pixels,
    scratch_page,
    secret,
)

UNSCRUBBED = "the render shows a document that wasn't scrubbed"
MISMATCHED = (
    "the snapshot's fields, frames, options and editable elements don't match "
    "its render's"
)

HTML = "<!doctype html><meta charset=utf-8>"
LOOK = "color:#f00;background:#fff;font:bold 24px sans-serif"
SIZE = "width=600 height=120"
GROUPS = "value.match(/.{1,4}/g).join(' ')"


def echoing(markup: str, script: str) -> str:
    """A document that echoes the value its page sends it by `script`, then
    says so."""
    return (
        f"{markup}<script>addEventListener('message', ({{data: value}}) => {{"
        f" {script}; echo.dataset.shown = ''; }})</script>"
    )


# What the pages below hold in another element, by its name in a URL. The scrub
# finds a value only where it is whole, so it leaves each echo.
DOCUMENTS = {
    "groups": echoing(
        f'<div id=echo contenteditable style="{LOOK}"></div>',
        f"echo.textContent = {GROUPS}",
    ),
    "split": echoing(
        f'<p id=echo style="{LOOK}"></p>',
        "echo.innerHTML = `<b>${value.slice(0, 6)}</b><i>${value.slice(6)}</i>`",
    ),
    "attribute": echoing(
        f'<input id=echo style="{LOOK}">', f"echo.setAttribute('value', {GROUPS})"
    ),
    "nested": f"<embed src=/held/groups type=text/html {SIZE}><script>"
    "addEventListener('message', ({data}) => window[0].postMessage(data, '*'))"
    "</script>",
    "plain": f'<p style="{LOOK}">Plain</p>',
}
GREEN_SQUARE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">'
    '<rect width="20" height="20" fill="#0f0"/></svg>'
)
# The style sheets that a shadow root here links: an archive keeps those,
# though not a shadow root's own <style>.
SHEETS = {
    "back.css": "::slotted(*) { visibility: visible !important }",
    "late.css": (
        "@keyframes show { to { visibility: visible } }"
        " div { visibility: hidden; animation: show 0s 1000s forwards }"
    ),
}
OBJECT = f"<object data=/held/groups type=text/html {SIZE}></object>"


def slotted(sheet: str, shadow: str) -> str:
    """The echoing object in a host whose shadow root has `shadow` and links
    `sheet`."""
    return (
        f"<div id=host>{OBJECT}</div><script>host.attachShadow({{mode: 'open'}})"
        f".innerHTML = '<link rel=stylesheet href=/held/{sheet}>{shadow}'</script>"
    )


ECHOES = {
    "an object, in groups": OBJECT,
    "an object, split": f"<object data=/held/split type=text/html {SIZE}></object>",
    "an embed, in groups": f"<embed src=/held/groups type=text/html {SIZE}>",
    "an embed, split": f"<embed src=/held/split type=text/html {SIZE}>",
    "an object, in a field's attribute": (
        f"<object data=/held/attribute type=text/html {SIZE}></object>"
    ),
    "an embed in a frame": f"<iframe src=/held/nested {SIZE}></iframe>",
    # A picture shows an endless animation as if it weren't there, and any
    # other at its end, so it draws each of these.
    "an object an endless animation hides": (
        "<style>@keyframes hide { from, to { visibility: hidden } }"
        f" object {{ animation: hide 1s infinite }}</style>{OBJECT}"
    ),
    "an object a delayed animation shows": (
        "<style>@keyframes show { to { visibility: visible } }"
        " object { visibility: hidden; animation: show 0s 1000s forwards }"
        f"</style>{OBJECT}"
    ),
    "an object a slot's animated parent shows": slotted(
        "late.css", "<div><slot></slot></div>"
    ),
    # `window[0]` is no frame of a shadow root's, so the page sends it the
    # value itself.
    "an object an animated host shows": (
        "<style>@keyframes show { to { visibility: visible } }"
        " #host { visibility: hidden; animation: show 0s 1000s forwards }</style>"
        "<div id=host></div><script>"
        f"host.attachShadow({{mode: 'open'}}).innerHTML = '{OBJECT}';"
        " f.addEventListener('input', () => host.shadowRoot.querySelector('object')"
        ".contentWindow.postMessage(f.value, '*'))</script>"
    ),
}
SVG = "<object data=/held/square.svg type=image/svg+xml></object>"
# An SVG's own animation, which nothing puts at its end for a picture, around
# an object that its shadow root's sheet shows whatever the object's style says.
SET = (
    "<svg width=600 height=120><g>"
    '<set attributeName="display" to="none" begin="0s" dur="1000s"/>'
    "<foreignObject width=600 height=120>"
    f"{slotted('back.css', '<slot></slot>')}"
    "</foreignObject></g></svg>"
)
DRAWN_FRAME = "<iframe src=/held/square.svg></iframe>"

# Pages whose every document was walked or isn't drawn, each with how much
# green its picture shows. A frame that isn't drawn holds red text.
KEPT = {
    "a PNG in an object": (
        "<object data=/held/square.png type=image/png></object>",
        2 * MARKED,
    ),
    "a sandboxed frame with a transition": (
        (
            "<style>* { transition: all 1000s }</style>"
            f"<iframe sandbox src=/held/plain {SIZE}></iframe>"
        ),
        MARKED,
    ),
    "a frame in a sandboxed frame": (
        f'<iframe sandbox {SIZE} srcdoc="<iframe src=/held/plain></iframe>"></iframe>',
        MARKED,
    ),
    "a frame no slot shows": (
        (
            f"<div id=host><iframe src=/held/plain {SIZE}></iframe></div><script>"
            "host.attachShadow({mode: 'open'}).innerHTML = '<p>Shadow</p>'</script>"
        ),
        MARKED,
    ),
    # A document's names and a form's controls stand in for their own
    # properties, so a script that reads those reads what the page put there.
    "a frame beside a form named host": (
        f"{DRAWN_FRAME}<form name=host></form>",
        2 * MARKED,
    ),
    "a frame beside an image named host": (
        f"{DRAWN_FRAME}<img name=host>",
        2 * MARKED,
    ),
    "a frame beside a frame named host": (
        f"{DRAWN_FRAME}<iframe name=host srcdoc></iframe>",
        2 * MARKED,
    ),
    "a frame in a form with a parentNode": (
        f"<form><input name=parentNode>{DRAWN_FRAME}</form>",
        2 * MARKED,
    ),
    "a frame in a form with an assignedSlot": (
        f"<form><input name=assignedSlot>{DRAWN_FRAME}</form>",
        2 * MARKED,
    ),
    "a frame beside images named for what is read": (
        f"{DRAWN_FRAME}<img name=readyState><img name=getAnimations>",
        2 * MARKED,
    ),
    "a sandboxed frame with an image named replaceChildren": (
        '<iframe sandbox srcdoc="<img name=replaceChildren>"></iframe>',
        MARKED,
    ),
}

# Each page's markup, and which of its documents is still loading.
LOADING = {
    "the page": ("<p>Plain</p>", 0),
    "a frame": ('<iframe srcdoc="<p>Plain</p>"></iframe>', 1),
}

# What became of a page's picture: "taken", or why it was withheld, then how
# many of its pixels are red and green.
type Outcome = tuple[str, int, int]


@asynccontextmanager
async def serving(sites: Sites) -> AsyncIterator[tuple[BrowserSession, Page]]:
    """A browser session whose pages get `DOCUMENTS`, `SHEETS` and a green
    square at `/held/`, and a page to count pixels in."""
    async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
        scratch = await scratch_page(session)
        await scratch.set_content(f"<body style='margin:0'>{GREEN_SQUARE}")
        png = await scratch.screenshot(clip={"x": 0, "y": 0, "width": 20, "height": 20})

        async def fulfil(route: Route) -> None:
            name = route.request.url.split("/held/")[1]
            if name == "square.png":
                await route.fulfill(body=png, content_type="image/png")
            elif name == "square.svg":
                await route.fulfill(body=GREEN_SQUARE, content_type="image/svg+xml")
            elif name in SHEETS:
                await route.fulfill(body=SHEETS[name], content_type="text/css")
            else:
                await route.fulfill(
                    body=HTML + DOCUMENTS[name], content_type="text/html"
                )

        await session.page.context.route("**/held/*", fulfil)
        yield session, scratch


async def filled(session: BrowserSession, sites: Sites, markup: str) -> None:
    """A page of `markup` that sends its field to its first document, with the
    red value filled."""
    body = (
        f"{HTML}{MARKER}<label>Secret <input id=f></label>{markup}"
        "<script>f.addEventListener('input', () => {"
        " window[0]?.postMessage(f.value, '*') })</script>"
    )

    async def fulfil(route: Route) -> None:
        await route.fulfill(body=body, content_type="text/html")

    await session.page.route("**/holder", fulfil)
    await session.navigate(f"{sites.app}/holder")
    await session.fill_secret(await element(session, "#f"), secret(sites, "RED"))
    await session.page.unroute("**/holder")


async def outcome(
    session: BrowserSession, scratch: Page, *, check_text: bool = False
) -> Outcome:
    try:
        png = (await take_screenshot(session, check_text=check_text)).png
    except ScreenshotWithheldError as withheld:
        return str(withheld), 0, 0
    return "taken", await red_pixels(scratch, png), await green_pixels(scratch, png)


def loading_at_restore(patch: pytest.MonkeyPatch, place: int) -> None:
    """Has the render's document at `place` still load when `RESTORE` runs:
    the part of it that shows the value comes just after."""
    evaluate = Page.evaluate

    async def evaluated(page: Page, expression: str, arg: object = None) -> object:
        if expression != screenshots.RESTORE:
            return await evaluate(page, expression, arg)
        document = page.frames[place]
        await document.evaluate(
            "() => { const held = document.documentElement.outerHTML;"
            " document.open();"
            " document.write(held.replace('</body></html>', '')); }"
        )
        reply: object = await evaluate(page, expression, arg)
        await document.evaluate(
            "(rest) => { document.write(rest); document.close(); }",
            f'<p style="{LOOK}"><b>{RED_VALUE[:6]}</b><i>{RED_VALUE[6:]}</i></p>',
        )
        return reply

    patch.setattr(Page, "evaluate", evaluated)


def set_before_the_picture(patch: pytest.MonkeyPatch) -> None:
    """Has the render's SVG reach its `<set>` just before the picture."""
    take_picture = Page.screenshot

    async def after_the_set(page: Page, **options: Any) -> bytes:
        await page.evaluate("document.querySelector('svg').setCurrentTime(2000)")
        return await take_picture(page, **options)

    patch.setattr(Page, "screenshot", after_the_set)


async def captured(sites: Sites) -> dict[str, Outcome]:
    """What became of the picture of each page here."""
    found: dict[str, Outcome] = {}
    async with serving(sites) as (session, scratch):
        for name, markup in {**ECHOES, "a set": SET}.items():
            await filled(session, sites, markup)
            await session.page.frames[-1].wait_for_selector(
                "[data-shown]", state="attached"
            )
            with pytest.MonkeyPatch.context() as patch:
                if name == "a set":
                    set_before_the_picture(patch)
                found[name] = await outcome(session, scratch)
        # The text check's own reason is another.
        await filled(session, sites, OBJECT)
        await session.page.frames[-1].wait_for_selector(
            "[data-shown]", state="attached"
        )
        found["a picture whose text is checked"] = await outcome(
            session, scratch, check_text=True
        )
        for name, markup in {
            "an SVG in an object": SVG,
            **{name: markup for name, (markup, _) in KEPT.items()},
        }.items():
            await filled(session, sites, markup)
            found[name] = await outcome(session, scratch)
        for name, (markup, place) in LOADING.items():
            await filled(session, sites, markup)
            with pytest.MonkeyPatch.context() as patch:
                loading_at_restore(patch, place)
                found[f"{name}, still loading"] = await outcome(session, scratch)
        markup, _ = KEPT["a frame in a sandboxed frame"]
        await filled(session, sites, markup)
        for script in ("DRAWN", "EMPTY"):
            with pytest.MonkeyPatch.context() as patch:
                # Where nothing runs it, the page keeps its picture.
                patch.setattr(
                    screenshots, script, "() => { throw new Error() }", raising=False
                )
                found[f"{script}, failing"] = await outcome(session, scratch)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(Frame, "parent_frame", None)
            found["a parent that isn't listed"] = await outcome(session, scratch)
    return found


@pytest.fixture(scope="module")
def outcomes() -> Iterator[dict[str, Outcome]]:
    with pytest.MonkeyPatch.context() as patch, serving_sites(patch) as sites:
        patch.setattr(ocr, "spells_a_value", lambda _png, _redactor: False)
        yield asyncio.run(captured(sites))


@pytest.mark.parametrize("name", ECHOES)
def test_a_value_in_another_elements_document_withholds_the_picture(
    outcomes: dict[str, Outcome], name: str
) -> None:
    assert outcomes[name] == (UNSCRUBBED, 0, 0)


def test_a_picture_whose_text_is_checked_keeps_to_the_rule(
    outcomes: dict[str, Outcome],
) -> None:
    assert outcomes["a picture whose text is checked"] == (UNSCRUBBED, 0, 0)


# An SVG in an <object> is a document, though a PNG there isn't. Hiding it would
# give a check a blank to judge.
def test_an_object_that_shows_an_svg_withholds_the_picture(
    outcomes: dict[str, Outcome],
) -> None:
    assert outcomes["an SVG in an object"] == (UNSCRUBBED, 0, 0)


@pytest.mark.parametrize("name", KEPT)
def test_a_page_whose_every_drawn_document_was_walked_keeps_its_picture(
    outcomes: dict[str, Outcome], name: str
) -> None:
    _, green = KEPT[name]
    assert outcomes[name] == ("taken", 0, green)


def test_a_document_that_isnt_drawn_isnt_drawn_later_either(
    outcomes: dict[str, Outcome],
) -> None:
    assert outcomes["a set"] == ("taken", 0, MARKED)


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("DRAWN, failing", "a DevTools call or the render failed"),
        ("EMPTY, failing", "a DevTools call or the render failed"),
        ("a parent that isn't listed", UNSCRUBBED),
    ],
)
def test_a_rule_that_cant_be_asked_withholds_the_picture(
    outcomes: dict[str, Outcome], name: str, reason: str
) -> None:
    assert outcomes[name] == (reason, 0, 0)


@pytest.mark.parametrize("name", LOADING)
def test_a_document_still_loading_withholds_the_picture(
    outcomes: dict[str, Outcome], name: str
) -> None:
    assert outcomes[f"{name}, still loading"] == (MISMATCHED, 0, 0)
