"""The page's own text, checked with its picture (`take_screenshot` with
`check_text`, #369, SECURITY §5): a page that draws a bound value is withheld
even when OCR reads nothing in the picture, however the page draws it, in the
page or in a frame, before any `fill_secret` and, in groups the scrub doesn't
look past, after one; and the live page can't change between the picture and
the text. Real Chromium; OCR reads nothing here, so only the text can
withhold."""

import asyncio
import html
import json
from collections.abc import Callable, Iterator
from itertools import batched
from typing import Any
from urllib.parse import quote, unquote

import pytest
from aqa_runner import ocr, screenshots
from aqa_runner.browser_session import BrowserSession
from aqa_runner.redaction import NO_SECRETS, Redactor
from aqa_runner.screenshots import ScreenshotWithheldError, take_screenshot
from playwright.async_api import CDPSession, Error, Page, Route

from packages.runner.tests.document_fixtures import (
    Sites,
    browsing,
    serving_sites,
)
from packages.runner.tests.screenshot_pages import (
    RED_VALUE,
    UNBOUND,
    bound,
    red_filled,
    serve_cases,
)

SPELLED = "the page's text spells a bound value"
UNREAD = "the text of the page and its every frame can't be read"
MOVED = "the render moved on from the document that was scrubbed"
OVERDUE = "the page's snapshot, its scrub or its render took over {} s"

type Send = Callable[..., Any]


@pytest.fixture
def sites(monkeypatch: pytest.MonkeyPatch) -> Iterator[Sites]:
    with serving_sites(monkeypatch) as served:
        yield served


@pytest.fixture(autouse=True)
def misread(monkeypatch: pytest.MonkeyPatch) -> None:
    """OCR that reads no value, as it reads some of any (SECURITY §5)."""
    monkeypatch.setattr(ocr, "spells_a_value", lambda _png, _redactor: False)


def framed(markup: str, *attributes: str) -> str:
    return f'<iframe {" ".join(attributes)} srcdoc="{html.escape(markup)}"></iframe>'


def rooted(mode: str, value: str) -> str:
    """A `mode` shadow root whose text is `value`."""
    content = json.dumps(f"<p>{value}</p>")
    return (
        "<div id=host></div><script>document.querySelector('#host')"
        f".attachShadow({{mode: '{mode}'}}).innerHTML = {content}</script>"
    )


# A page's markup for each way it can draw a value as text.
DRAWN: dict[str, Callable[[str], str]] = {
    "text": lambda value: f"<p>{value}</p>",
    "text in pieces": lambda value: f"<b>{value[:4]}</b><i>{value[4:]}</i>",
    "text in groups": lambda value: (
        f"<p>{value[:4]} {value[4:8]}</p><p>{value[8:]}</p>"
    ),
    "text a letter a cell": lambda value: (
        f"<table><tr>{''.join(f'\n <td>{each}</td>' for each in value)}</table>"
    ),
    "text cut off": lambda value: f"<p style='width:40px;overflow:hidden'>{value}</p>",
    "hidden text": lambda value: f"<p hidden>{value}</p>",
    "a field's value": lambda value: f'<input value="{value}">',
    "a field's value a script set": lambda value: (
        f"<input id=f><script>document.querySelector('#f').value = '{value}'</script>"
    ),
    "a text area's value": lambda value: f"<textarea>{value}</textarea>",
    "a button's value": lambda value: f'<input type=submit value="{value}">',
    "a placeholder": lambda value: f'<input placeholder="{value}">',
    "a missing image's alt": lambda value: f'<img src="/none.png" alt="{value}">',
    "an option": lambda value: f"<select><option>{value}</select>",
    "an option's label": lambda value: f'<select><option label="{value}"></select>',
    "a style sheet's content": lambda value: (
        f"<style>p::before {{ content: '{value}' }}</style><p></p>"
    ),
    "an attribute a style sheet draws": lambda value: (
        f"<style>p::after {{ content: attr(data-x) }}</style><p data-x='{value}'></p>"
    ),
    "two attributes a style sheet draws": lambda value: (
        "<style>p::after { content: attr(data-x) attr(data-y) }</style>"
        f"<p data-x='{value[:4]}' data-y='{value[4:]}'></p>"
    ),
    "an open shadow root": lambda value: rooted("open", value),
    "a closed shadow root": lambda value: rooted("closed", value),
    "a frame": lambda value: framed(f"<p>{value}</p>"),
    "a frame's field": lambda value: framed(f'<input value="{value}">'),
    "a frame in a frame": lambda value: framed(framed(f"<p>{value}</p>")),
    "a sandboxed frame": lambda value: framed(f"<p>{value}</p>", "sandbox"),
    "another allowed origin's frame": lambda value: (
        f'<iframe src="OTHER/drawn?{value}"></iframe>'
    ),
}

# Where a page holds a value and draws none of it.
UNDRAWN: dict[str, Callable[[str], str]] = {
    "a script": lambda value: f"<script>window.held = '{value}'</script>",
    "a comment": lambda value: f"<!-- {value} -->",
    "a link's address": lambda value: f'<a href="/{value}">Account</a>',
    "a name": lambda value: f'<p id="{value}" class="{value}">Account</p>',
}


async def outcome(session: BrowserSession, *, check_text: bool = True) -> str:
    """Why the page's picture is withheld, or "taken"."""
    try:
        await take_screenshot(session, check_text=check_text)
    except ScreenshotWithheldError as withheld:
        return str(withheld)
    return "taken"


async def serve(session: BrowserSession, sites: Sites, body: str) -> None:
    """Load `body` in the session, `OTHER` in it another allowed origin,
    whose `/drawn` draws its query."""

    async def fulfil(route: Route) -> None:
        url = route.request.url
        served = (
            f"<p>{unquote(url.split('?', 1)[1])}</p>"
            if "/drawn?" in url
            else body.replace("OTHER", sites.other)
        )
        await route.fulfill(
            body=f"<!doctype html><meta charset=utf-8>{served}",
            content_type="text/html; charset=utf-8",
        )

    await session.page.unroute_all()
    await session.page.route("**/drawn**", fulfil)
    await session.navigate(f"{sites.app}/drawn")


def outcomes(
    sites: Sites,
    pages: dict[str, Callable[[str], str]],
    value: str,
    *,
    filled: bool = False,
) -> dict[str, str]:
    """What became of the picture of each of `pages`, with `value` in it, in a
    session that has filled a secret, when `filled`."""

    async def scenario() -> dict[str, str]:
        found = {}
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            if filled:
                await serve_cases(session.page, sites.other)
                await red_filled(session, sites)
            for name, page in pages.items():
                await serve(session, sites, page(value))
                found[name] = await outcome(session)
        return found

    return asyncio.run(scenario())


def test_a_value_the_page_draws_as_text_withholds_its_picture(sites: Sites) -> None:
    assert outcomes(sites, DRAWN, RED_VALUE) == dict.fromkeys(DRAWN, SPELLED)


# The same pages with a value no secret binds, and pages that hold a bound
# one where it isn't drawn.
@pytest.mark.parametrize(
    ("pages", "value"), [(DRAWN, UNBOUND), (UNDRAWN, RED_VALUE)], ids=["drawn", "not"]
)
def test_a_page_that_draws_no_bound_value_keeps_its_picture(
    sites: Sites, pages: dict[str, Callable[[str], str]], value: str
) -> None:
    assert outcomes(sites, pages, value) == dict.fromkeys(pages, "taken")


# After a fill the picture is a render, and its scrub cuts a value out only
# where it is whole (ADR-0034). In threes, since a render empties a field that
# shares four characters in a row with the value. An element that is `hidden`
# isn't in the render at all.
@pytest.mark.parametrize(
    ("value", "found"),
    [
        (RED_VALUE, dict.fromkeys(DRAWN, SPELLED) | {"hidden text": "taken"}),
        (UNBOUND, dict.fromkeys(DRAWN, "taken")),
    ],
    ids=["bound", "not"],
)
def test_a_value_drawn_in_groups_after_a_fill_withholds_its_picture(
    sites: Sites, value: str, found: dict[str, str]
) -> None:
    grouped = " ".join("".join(group) for group in batched(value, 3, strict=False))

    assert outcomes(sites, DRAWN, grouped, filled=True) == found


# A render runs no script, but a `<meta>` refresh loads it anew, without what
# our own script emptied in it. Here it lands just before the picture, which is
# withheld whether the text was checked or not (#452).
@pytest.mark.parametrize("check_text", [True, False], ids=["asked", "not"])
def test_a_render_that_moves_on_from_its_text_withholds_its_picture(
    sites: Sites, monkeypatch: pytest.MonkeyPatch, *, check_text: bool
) -> None:
    picture = Page.screenshot

    async def refreshed(page: Page, **options: Any) -> bytes:
        await page.reload()
        return await picture(page, **options)

    async def scenario() -> str:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await serve_cases(session.page, sites.other)
            await red_filled(session, sites)
            monkeypatch.setattr(Page, "screenshot", refreshed)
            return await outcome(session, check_text=check_text)

    assert asyncio.run(scenario()) == MOVED


def sending(monkeypatch: pytest.MonkeyPatch, answer: Callable[..., Any]) -> None:
    """Have `answer` make each DevTools call, given what makes it, its method
    and its parameters."""
    send = CDPSession.send

    async def answered(
        devtools: CDPSession, method: str, params: dict[str, Any] | None = None
    ) -> object:
        return await answer(lambda: send(devtools, method, params), method)

    monkeypatch.setattr(CDPSession, "send", answered)


# A page that asks the app for a word, and takes `value` away with `callback`
# when it comes.
def clearing(callback: str, value: str = RED_VALUE) -> str:
    return f"""<p id=shown>{value}</p><script>
        const shown = document.querySelector("#shown");
        fetch("/go").then({callback});
    </script>"""


SCRIPT = "() => { shown.remove(); }"
# The browser's own function, with no statement of the page's to stop at.
NATIVE = "Element.prototype.remove.bind(shown)"


# The word comes between the picture and the text's reading. Held, the page
# takes the value away only once both are taken.
@pytest.mark.parametrize(
    ("body", "found"),
    [
        (clearing(SCRIPT), SPELLED),
        (clearing(NATIVE), SPELLED),
        (f'<iframe src="OTHER/drawn?{quote(clearing(SCRIPT))}"></iframe>', SPELLED),
        (clearing(SCRIPT, UNBOUND), "taken"),
    ],
    ids=["script", "native", "in another origin's frame", "unbound"],
)
def test_the_page_cant_change_between_its_picture_and_its_text(
    sites: Sites, monkeypatch: pytest.MonkeyPatch, body: str, found: str
) -> None:
    async def scenario() -> str:
        pictured, gone = asyncio.Event(), asyncio.Event()

        async def go(route: Route) -> None:
            await pictured.wait()
            await route.fulfill(body="go")
            gone.set()

        async def answer(send: Send, method: str) -> object:
            reply = await send()
            if method == "Page.captureScreenshot":
                pictured.set()
                await gone.wait()
                # Longer than a page that isn't held takes to run the answer.
                await asyncio.sleep(0.5)
            return reply

        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await session.page.context.route("**/go", go)
            await serve(session, sites, body)
            sending(monkeypatch, answer)
            became = await outcome(session)
            # Let go, the page goes on from where it was, and has lost nothing.
            await session.page.frames[-1].wait_for_function("!shown.isConnected")
            return became

    assert asyncio.run(scenario()) == found


# DevTools can fail to take a live picture under load (#337): the next attempt
# holds the page and reads its text anew.
@pytest.mark.parametrize(
    ("value", "found"), [(RED_VALUE, SPELLED), (UNBOUND, "taken")], ids=["bound", "not"]
)
def test_a_picture_taken_again_is_checked_again(
    sites: Sites, monkeypatch: pytest.MonkeyPatch, value: str, found: str
) -> None:
    pictures: list[object] = []

    async def answer(send: Send, method: str) -> object:
        if method == "Page.captureScreenshot":
            pictures.append(method)
            if len(pictures) == 1:
                raise Error(screenshots.UNCAPTURED)
        return await send()

    async def scenario() -> str:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await serve(session, sites, f"<p>{value}</p>")
            sending(monkeypatch, answer)
            return await outcome(session)

    assert asyncio.run(scenario()) == found
    assert len(pictures) == 2


# A capture that fails while the page is held lets it go too.
def test_a_picture_that_fails_leaves_the_page_running(
    sites: Sites, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(screenshots, "CAPTURE_SECONDS", 1)

    async def answer(send: Send, method: str) -> object:
        # Never answered, as when the browser is stuck.
        return await (
            asyncio.Event().wait() if method == "Page.captureScreenshot" else send()
        )

    async def scenario() -> tuple[str, object]:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await serve(session, sites, "<p>Account</p>")
            sending(monkeypatch, answer)
            became = await outcome(session)
            async with asyncio.timeout(10):
                return became, await session.page.evaluate("1 + 1")

    assert asyncio.run(scenario()) == (OVERDUE.format(1), 2)


# The page is busy for good, so it neither stops nor answers when it is let
# go: the capture still ends, within its bound and the same again.
def test_a_page_that_never_answers_withholds_its_picture_within_the_bound(
    sites: Sites, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(screenshots, "CAPTURE_SECONDS", 0.5)

    async def scenario() -> str:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await serve(session, sites, "<p>Account</p>")
            await session.page.evaluate("setTimeout(() => { for (;;) {} }, 50)")
            await asyncio.sleep(0.2)
            async with asyncio.timeout(10):
                return await outcome(session)

    assert asyncio.run(scenario()) == OVERDUE.format(0.5)


def frame_unseen(reply: dict[str, Any]) -> None:
    # As for a frame in a process of its own.
    reply["documents"].pop()


# The page takes such a frame away as soon as it goes on. The frames counted are
# those there as the text is read, so the text is what withholds the picture,
# and not only the session, which discards a look during which a frame goes.
def test_a_frame_gone_once_the_page_goes_on_still_withholds_its_picture(
    sites: Sites, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> tuple[str, int]:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:

            async def answer(send: Send, method: str) -> object:
                reply = await send()
                if method == "DOMSnapshot.captureSnapshot":
                    frame_unseen(reply)
                if method == "Debugger.disable":
                    frame = session.page.locator("iframe")
                    await frame.evaluate("(frame) => frame.remove()")
                return reply

            await serve(session, sites, framed("<p>Account</p>"))
            sending(monkeypatch, answer)
            return await outcome(session), len(session.page.frames)

    assert asyncio.run(scenario()) == (UNREAD, 1)


def text_missing(reply: dict[str, Any]) -> None:
    del reply["documents"][0]["nodes"]["nodeValue"]


# Chromium gives each document both kinds of values, fields or none.
def input_values_missing(reply: dict[str, Any]) -> None:
    del reply["documents"][0]["nodes"]["inputValue"]


def area_values_missing(reply: dict[str, Any]) -> None:
    del reply["documents"][0]["nodes"]["textValue"]


def text_out_of_range(reply: dict[str, Any]) -> None:
    reply["documents"][0]["layout"]["text"].append(len(reply["strings"]))


def text_before_the_first(reply: dict[str, Any]) -> None:
    reply["documents"][0]["layout"]["text"].append(-2)


def nodes_out_of_step(reply: dict[str, Any]) -> None:
    reply["documents"][0]["nodes"]["parentIndex"].pop()


def a_name_without_a_value(reply: dict[str, Any]) -> None:
    reply["documents"][0]["nodes"]["attributes"][0].append(0)


@pytest.mark.parametrize(
    "change",
    [
        frame_unseen,
        text_missing,
        input_values_missing,
        area_values_missing,
        text_out_of_range,
        text_before_the_first,
        nodes_out_of_step,
        a_name_without_a_value,
    ],
)
def test_a_page_whose_text_cant_all_be_read_withholds_its_picture(
    sites: Sites,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[dict[str, Any]], None],
) -> None:
    async def answer(send: Send, method: str) -> object:
        reply = await send()
        if method == "DOMSnapshot.captureSnapshot":
            change(reply)
        return reply

    async def scenario() -> str:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await serve(session, sites, framed("<p>Account</p>"))
            sending(monkeypatch, answer)
            return await outcome(session)

    assert asyncio.run(scenario()) == UNREAD


LIVE = ["Page.captureScreenshot"]


RENDER = [
    "Page.getLayoutMetrics",
    "Page.captureSnapshot",
    "DOMSnapshot.captureSnapshot",
]


# Only a run that binds a secret reads the page's text, and only when asked;
# before a fill it holds the page for it, and after one it reads the render's.
# A render's one more snapshot is taken unasked, in strict replay too: only the
# browser's own tree shows a closed shadow root (#516).
@pytest.mark.parametrize(
    ("binds", "check_text", "filled", "sent"),
    [
        (True, False, False, LIVE),
        (False, True, False, LIVE),
        (True, True, True, [*RENDER, "DOMSnapshot.captureSnapshot"]),
        (True, False, True, [*RENDER, "DOMSnapshot.captureSnapshot"]),
    ],
    ids=["unasked", "no secret", "filled", "filled, unasked"],
)
def test_every_other_capture_asks_devtools_what_it_did(
    sites: Sites,
    monkeypatch: pytest.MonkeyPatch,
    *,
    binds: bool,
    check_text: bool,
    filled: bool,
    sent: list[str],
) -> None:
    asked: list[str] = []

    async def answer(send: Send, method: str) -> object:
        asked.append(method)
        return await send()

    async def scenario() -> str:
        redactor = Redactor(bound(sites.app)) if binds else NO_SECRETS
        async with browsing(sites, redactor=redactor) as session:
            await serve_cases(session.page, sites.other)
            await session.navigate(f"{sites.app}/shot/plain")
            if filled:
                await red_filled(session, sites)
            sending(monkeypatch, answer)
            return await outcome(session, check_text=check_text)

    assert asyncio.run(scenario()) == "taken"
    assert asked == sent
