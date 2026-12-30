"""A render that navigates gives no picture (#452, ADR-0034's 2026-12-24
amendment): a page's own `<meta>` refresh, which needs no script, loads a
render again, and what `RESTORE` and `DROP` emptied in it is back. Real
Chromium and a real refresh; OCR reads nothing here, so only the watch on the
render can withhold."""

import asyncio
from collections.abc import Callable, Iterator
from functools import partial
from typing import Any

import pytest
from aqa_runner import ocr, screenshots
from aqa_runner.browser_session import BrowserSession
from aqa_runner.redaction import Redactor
from aqa_runner.screenshots import ScreenshotWithheldError, take_screenshot
from playwright.async_api import Page, Route

from packages.runner.tests.document_fixtures import Sites, browsing, serving_sites
from packages.runner.tests.screenshot_pages import (
    MARKED,
    MARKER,
    bound,
    element,
    green_pixels,
    red_filled,
    red_pixels,
    refresh_after,
    refreshed,
    scratch_page,
    secret,
    serve_cases,
)

MOVED = "the render moved on from the document that was scrubbed"

LOOK = "color:#f00;background:#fff;font:bold 24px sans-serif"
EDITABLE = f'<div id=echo contenteditable style="{LOOK}"></div>'
GROUPS = "value.match(/.{1,4}/g).join(' ')"
# The three echoes of a filled value that the archive's scrub leaves, since it
# finds a value only where it is whole: an element, and the script that writes
# the value there. A render's last steps empty each.
ECHOES = {
    "in two elements": (
        EDITABLE,
        "echo.innerHTML = `<b>${value.slice(0, 6)}</b><i>${value.slice(6)}</i>`",
    ),
    "in groups": (EDITABLE, f"echo.textContent = {GROUPS}"),
    "in a field's attribute": (
        f'<input id=echo style="{LOOK}">',
        f"echo.setAttribute('value', {GROUPS})",
    ),
}

take_picture = Page.screenshot


@pytest.fixture
def sites(monkeypatch: pytest.MonkeyPatch) -> Iterator[Sites]:
    with serving_sites(monkeypatch) as served:
        yield served


@pytest.fixture(autouse=True)
def misread(monkeypatch: pytest.MonkeyPatch) -> None:
    """OCR that reads no value, as it reads some of any (SECURITY §5)."""
    monkeypatch.setattr(ocr, "spells_a_value", lambda _png, _redactor: False)


@pytest.fixture
def patient(monkeypatch: pytest.MonkeyPatch) -> None:
    """A bound that a slow host doesn't reach while a render waits for its
    refresh."""
    monkeypatch.setattr(screenshots, "CAPTURE_SECONDS", 60)


async def echoed(
    session: BrowserSession, sites: Sites, echo: str, extra: str = ""
) -> None:
    """A page that echoes its field into `echo`, with `extra` in its markup
    and the red value filled."""
    markup, script = ECHOES[echo]
    body = (
        f"<!doctype html><meta charset=utf-8>{extra}{MARKER}"
        f"<label>Secret <input id=f></label>{markup}"
        "<script>f.addEventListener('input', () => {"
        f" const value = f.value; {script} }})</script>"
    )

    async def fulfil(route: Route) -> None:
        await route.fulfill(body=body, content_type="text/html; charset=utf-8")

    await session.page.route("**/echo", fulfil)
    await session.navigate(f"{sites.app}/echo")
    await session.fill_secret(await element(session, "#f"), secret(sites, "RED"))


async def outcome(session: BrowserSession, *, check_text: bool = False) -> str:
    """Why the page's picture is withheld, or "taken"."""
    try:
        await take_screenshot(session, check_text=check_text)
    except ScreenshotWithheldError as withheld:
        return str(withheld)
    return "taken"


# The picture itself shows the value, so the refresh did undo the scrub.
@pytest.mark.usefixtures("patient")
@pytest.mark.parametrize("echo", ECHOES)
def test_a_refresh_that_undoes_the_scrub_withholds_the_picture(
    sites: Sites, monkeypatch: pytest.MonkeyPatch, echo: str
) -> None:
    pictures: list[bytes] = []

    async def after_a_refresh(page: Page, **options: Any) -> bytes:
        await refreshed(page)
        pictures.append(await take_picture(page, **options))
        return pictures[-1]

    async def scenario() -> tuple[str, bool]:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await echoed(session, sites, echo, refresh_after(1))
            monkeypatch.setattr(Page, "screenshot", after_a_refresh)
            became = await outcome(session)
            scratch = await scratch_page(session)
            return became, await red_pixels(scratch, pictures[0]) > 0

    assert asyncio.run(scenario()) == (MOVED, True)


# Neither brings the value back: a missing page is an error page, and a
# fragment is the same document. Each is a navigation all the same.
@pytest.mark.usefixtures("patient")
@pytest.mark.parametrize("to", ["/missing", "#echo"])
def test_a_refresh_to_another_place_withholds_the_picture(
    sites: Sites, monkeypatch: pytest.MonkeyPatch, to: str
) -> None:
    async def after_a_refresh(page: Page, **options: Any) -> bytes:
        await refreshed(page)
        return await take_picture(page, **options)

    async def scenario() -> str:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await echoed(session, sites, "in groups", refresh_after(1, to))
            monkeypatch.setattr(Page, "screenshot", after_a_refresh)
            return await outcome(session)

    assert asyncio.run(scenario()) == MOVED


# Chromium holds a capture while a navigation is pending, then captures the
# new document: nothing had moved when this picture was asked for.
@pytest.mark.usefixtures("patient")
def test_a_refresh_still_unanswered_when_the_picture_starts_withholds_it(
    sites: Sites, monkeypatch: pytest.MonkeyPatch
) -> None:
    pictures: list[bytes] = []

    async def before_the_answer(page: Page, **options: Any) -> bytes:
        asked, answer = asyncio.Event(), asyncio.Event()

        async def held(route: Route) -> None:
            asked.set()
            await answer.wait()
            await route.fulfill(
                body=f'<!doctype html><p style="{LOOK}">Zq7f akeS ECx</p>',
                content_type="text/html",
            )

        await page.route("**/*", held)
        await asked.wait()
        taking = asyncio.create_task(take_picture(page, **options))
        # One turn of the loop sends the capture, so the browser gets it
        # before the answer.
        await asyncio.sleep(0)
        answer.set()
        pictures.append(await taking)
        return pictures[-1]

    async def scenario() -> tuple[str, bool]:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await echoed(session, sites, "in groups", refresh_after(1))
            monkeypatch.setattr(Page, "screenshot", before_the_answer)
            became = await outcome(session)
            scratch = await scratch_page(session)
            return became, await red_pixels(scratch, pictures[0]) > 0

    assert asyncio.run(scenario()) == (MOVED, True)


@pytest.mark.parametrize("check_text", [False, True], ids=["unasked", "text checked"])
@pytest.mark.parametrize("after", ["RESTORE", "DROP", "picture"])
def test_a_render_that_navigates_at_any_point_withholds_its_picture(
    sites: Sites, monkeypatch: pytest.MonkeyPatch, *, after: str, check_text: bool
) -> None:
    evaluate = Page.evaluate

    async def evaluated(page: Page, expression: str, arg: object = None) -> object:
        reply: object = await evaluate(page, expression, arg)
        if expression == getattr(screenshots, after, None):
            await page.reload()
        return reply

    async def pictured(page: Page, **options: Any) -> bytes:
        png = await take_picture(page, **options)
        if after == "picture":
            await page.reload()
        return png

    async def scenario() -> str:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await serve_cases(session.page, sites.other)
            await red_filled(session, sites)
            monkeypatch.setattr(Page, "evaluate", evaluated)
            monkeypatch.setattr(Page, "screenshot", pictured)
            return await outcome(session, check_text=check_text)

    assert asyncio.run(scenario()) == MOVED


def test_a_frame_that_navigates_withholds_the_picture(
    sites: Sites, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def after_its_frame_moves(page: Page, **options: Any) -> bytes:
        _, frame = page.frames
        await frame.goto(frame.url)
        return await take_picture(page, **options)

    async def scenario() -> str:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await echoed(
                session, sites, "in groups", '<iframe srcdoc="<p>Plain</p>"></iframe>'
            )
            monkeypatch.setattr(Page, "screenshot", after_its_frame_moves)
            return await outcome(session)

    assert asyncio.run(scenario()) == MOVED


# Nothing promises that a navigation is reported before the picture that shows
# it. Here each report comes only with the page's next answer.
def test_a_navigation_reported_after_the_picture_withholds_it(
    sites: Sites, monkeypatch: pytest.MonkeyPatch
) -> None:
    reports: list[Callable[[], object]] = []
    on, evaluate = Page.on, Page.evaluate

    def held_back(page: Page, event: Any, handler: Callable[..., object]) -> None:
        assert event == "framenavigated"
        on(page, event, lambda frame: reports.append(partial(handler, frame)))

    async def answered(page: Page, expression: str, arg: object = None) -> object:
        reply: object = await evaluate(page, expression, arg)
        while reports:
            reports.pop()()
        return reply

    async def after_a_reload(page: Page, **options: Any) -> bytes:
        await page.reload()
        return await take_picture(page, **options)

    async def scenario() -> str:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await serve_cases(session.page, sites.other)
            await red_filled(session, sites)
            monkeypatch.setattr(Page, "on", held_back)
            monkeypatch.setattr(Page, "evaluate", answered)
            monkeypatch.setattr(Page, "screenshot", after_a_reload)
            return await outcome(session)

    assert asyncio.run(scenario()) == MOVED


# Such a render is loaded again and again, so what ends the capture varies.
@pytest.mark.parametrize("echo", ECHOES)
def test_a_refresh_at_once_gives_no_picture(sites: Sites, echo: str) -> None:
    async def scenario() -> str:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await echoed(session, sites, echo, refresh_after(0))
            return await outcome(session)

    assert asyncio.run(scenario()) != "taken"


@pytest.mark.parametrize("echo", ECHOES)
def test_the_same_pages_with_no_refresh_keep_their_pictures(
    sites: Sites, echo: str
) -> None:
    async def scenario() -> tuple[int, int]:
        async with browsing(sites, redactor=Redactor(bound(sites.app))) as session:
            await echoed(session, sites, echo)
            png = (await take_screenshot(session)).png
            scratch = await scratch_page(session)
            return await red_pixels(scratch, png), await green_pixels(scratch, png)

    assert asyncio.run(scenario()) == (0, MARKED)
