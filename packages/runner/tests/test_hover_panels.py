"""A `select` moves the pointer onto its list first, as a person's would, so a
panel that an earlier click opened under the pointer closes (#448; ADR-0025's #448
amendment): in the session, in explore and in a strict replay, with the lists it
never moves to, the write that a hover sends, and the gaps that stay. The page is
`tests/fixtures/pages/hover/cart.html`, in real Chromium, with scripted calls and no
provider."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Final, NamedTuple

import pytest
from aqa_core.compiled import Target
from aqa_core.config import ProjectConfig
from aqa_runner.browser_session import BrowserSession, open_browser_session
from aqa_runner.document_origins import PolicyEventError
from aqa_runner.egress_proxy import EgressProxy
from aqa_runner.executor import replay
from aqa_runner.locators import Resolved, Unresolved
from aqa_runner.navigator import AssertCheck, Click, Finish, Select
from aqa_runner.navigator_tools import Attempt, Finished
from aqa_runner.settling import Window
from playwright.async_api import ElementHandle, Mouse, async_playwright

from packages.runner.tests import executor_fixtures as fx
from packages.runner.tests.document_fixtures import until
from packages.runner.tests.egress_fixtures import gate
from packages.runner.tests.navigator_fixtures import on_app, ref
from packages.runner.tests.pilot_pages import in_session, put
from packages.runner.tests.test_held_values import checking
from packages.runner.tests.test_navigator_checks import BY, COMPILED, refs

_FILE = Path(__file__).resolve().parents[3] / "tests/fixtures/pages/hover/cart.html"
CART: Final = _FILE.read_text()
# In standards mode, as the fixture app serves it.
PAGE: Final = f"<!doctype html>{CART}"

# What each page adds to the fixture page, and whether its panel is still open once
# the option is chosen.
MOVED_ONTO: Final = {
    "the page as it is": ("", False),
    "a label over the list's center": (
        """<script>quantity.insertAdjacentHTML("afterend", `<label style="position:
        absolute; left: 27px; top: 12px; width: 90px; height: 20px"></label>`)</script>""",
        False,
    ),
    "a list that never stops moving": (
        """<style>#quantity { animation: sway 0.5s linear infinite alternate }
        @keyframes sway { to { transform: translateX(40px) } }</style>""",
        False,
    ),
    "a list inside the open panel": ("<script>panel.append(quantity)</script>", True),
    "a page that lies about where the list is": (
        """<script>
        const far = { left: Infinity, top: Infinity, width: 5, height: 5 };
        Element.prototype.getClientRects = () => [far];
        Document.prototype.elementFromPoint = () => quantity;
        </script>""",
        False,
    ),
}
# What each page adds that leaves the pointer no point of the list to go to.
NOWHERE: Final = {
    "the open panel covers the whole page": (
        "<style>#panel { width: 100vw; height: 100vh }</style>"
    ),
    "a page that finds the list at a tenth point alone": """<script>
        const real = Array.prototype[Symbol.iterator];
        Array.prototype[Symbol.iterator] = function () {
            return real.call(this.length === 9 ? this.concat([[3, 3]]) : this);
        };
        let asked = 0;
        Document.prototype.elementFromPoint = () => (++asked > 9 ? quantity : null);
        </script>""",
    "a page that makes the answer arrive as nothing": """<script>
        const real = Object.is;
        Object.is = (one, other) =>
            (other === undefined && /^[01]{9}$/.test(one)) || real(one, other);
        </script>""",
    "a page whose hit test throws": """<script>
        Document.prototype.elementFromPoint = () => { throw new Error("no"); };
        </script>""",
}
FRAMED: Final = (
    '<iframe srcdoc="<select><option>1</option><option>3</option></select>"></iframe>'
)
# The list's own tip, over the field below it.
TIP: Final = """<style>#tip { display: none; position: absolute; z-index: 1; left: 0;
    top: 48px; width: 200px; height: 80px; background: khaki }
    #quantity:hover + #tip { display: block }</style><script>
    quantity.insertAdjacentHTML("afterend", '<div id="tip">Up to 3</div>')</script>"""

NOT_ACTIONABLE: Final = Unresolved(("not actionable",))
WRITTEN: Final = "what the page says of the gift"
WRAPPED: Final = "Wrapped as a gift"


async def the(session: BrowserSession, name: str) -> ElementHandle:
    element = await session.page.query_selector(f"#{name}")
    assert element is not None
    return element


def target(testid: str) -> Target:
    return Target.model_validate(
        {"semantic": "the control", "locators": [{"testid": testid}]}
    )


async def opened(session: BrowserSession, page: str) -> None:
    """Load `page` and open its panel with a click on the header's link."""
    session.limit_waits(action_seconds=2, navigation_seconds=5)
    await put(session, page)
    link = await session.page.query_selector("#cart > a")
    assert link is not None
    await session.click(link)
    assert await is_open(session)


async def is_open(session: BrowserSession) -> bool:
    return await (await the(session, "panel")).is_visible()


@contextmanager
def noting_moves(session: BrowserSession) -> Iterator[list[int]]:
    """For each `Mouse.move` in the block, how many settle windows the session has
    opened in the block by then. A click moves the pointer without one."""
    before = len(session.windows())
    moves: list[int] = []
    move = Mouse.move

    async def noted(mouse: Mouse, x: float, y: float) -> None:
        moves.append(len(session.windows()) - before)
        await move(mouse, x, y)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Mouse, "move", noted)
        yield moves


class Chosen(NamedTuple):
    """What a `select` of "3" leaves: the option its list holds, whether the pointer
    is on the list, whether the panel is open, and the pointer's moves
    (`noting_moves`)."""

    option: str
    hovered: bool
    panel_open: bool
    moves: list[int]


async def chosen(session: BrowserSession, element: ElementHandle) -> Chosen:
    with noting_moves(session) as moves:
        await session.select(element, "3")
    hovered = await element.evaluate("(element) => element.matches(':hover')")
    return Chosen(await element.input_value(), hovered, await is_open(session), moves)


def test_a_select_moves_the_pointer_onto_its_list() -> None:
    async def scenario(session: BrowserSession) -> None:
        found = {}
        for name, (more, _) in MOVED_ONTO.items():
            await opened(session, PAGE + more)
            found[name] = await chosen(session, await the(session, "quantity"))
        assert found == {
            name: Chosen("3", hovered=True, panel_open=still_open, moves=[1])
            for name, (_, still_open) in MOVED_ONTO.items()
        }

        await opened(session, PAGE)
        button = await the(session, "wrap")
        assert not await session.unoccluded(button, (1, 1), True)
        await session.select(await the(session, "quantity"), "3")
        assert await session.unoccluded(button, (1, 1), True)
        await session.click(button)
        assert await (await the(session, "wrapped")).inner_text() == WRAPPED

    in_session(scenario)


def test_a_click_under_the_old_panel_is_explored_then_replays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(fx.PAGES, "cart", CART)
    monkeypatch.setattr(fx, "replay", partial(replay, every_locator=True))
    config = ProjectConfig.model_validate({"budgets": {"resolve_seconds": 1}})

    async def scenario(attempt: Attempt) -> tuple[list[str], Finished]:
        told = []
        for role, name, call in (
            ("link", "Cart", partial(Click, meaning="the header's way to the cart")),
            ("combobox", "Quantity", partial(Select, meaning="the count", option="3")),
            ("button", "Wrap as a gift", partial(Click, meaning="the gift's button")),
        ):
            acted = await attempt.act(call(ref=ref(attempt, role, name)))
            told.append(str(acted.text))
            await attempt.observe()
        written = refs(attempt, "- paragraph")[-1]
        await attempt.check(AssertCheck(check_id="a1", ref=written))
        return told, await attempt.finish(Finish(steps=(1, 2, 3)), lambda: BY)

    with fx.serving_app() as app:
        told, finished = on_app(
            app,
            tmp_path,
            scenario,
            page="/page/cart",
            plan=checking(WRITTEN, text=WRAPPED),
            config=config,
        )
        assert not [each for each in told if "did not run" in each]
        assert finished.text == COMPILED
        assert finished.script is not None
        spec = fx.a_spec(tmp_path, config, start_url="/page/cart")
        run = fx.run(app, tmp_path, finished.script, config=config, spec=spec)

    assert run.result.outcome == "passed"
    assert [each.outcome for each in run.result.assertions] == ["pass"]
    # The hover's request came inside the select's step, in explore and in the replay.
    hovers = [lines[-1] for _, path, lines in app.records if path == "/did/hover"]
    assert [(line["seq"], line["state"]) for line in hovers] == [(2, "intent")] * 2
    assert ("GET", "/did/hover") in fx.paths(run.result.steps[2].window)


def test_a_select_the_pointer_cant_reach_is_made_all_the_same() -> None:
    unmoved = Chosen("3", hovered=False, panel_open=True, moves=[])

    async def scenario(session: BrowserSession) -> None:
        found = {}
        for name, more in NOWHERE.items():
            await opened(session, PAGE + more)
            found[name] = await chosen(session, await the(session, "quantity"))
        assert found == dict.fromkeys(NOWHERE, unmoved)

        await opened(session, PAGE + FRAMED)
        framed = await session.page.frames[1].query_selector("select")
        assert framed is not None
        assert await chosen(session, framed) == unmoved

        # Off the allowed origins it is refused, and the pointer stays too.
        await session.page.goto("about:blank")
        await session.page.set_content(PAGE)
        with noting_moves(session) as moves, pytest.raises(PolicyEventError):
            await session.select(await the(session, "quantity"), "3")
        assert moves == []

    in_session(scenario)


def test_a_write_the_lists_hover_sends_is_held_for_an_inserted_select(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write = "fetch('/write/hover', {method: 'POST'})"
    page = CART.replace("fetch('/did/hover')", write)
    assert write in page
    monkeypatch.setitem(fx.PAGES, "cart", page)
    move = Mouse.move

    async def scenario(app: fx.App) -> Window:
        async with (
            async_playwright() as playwright,
            EgressProxy(gate(allowed=(app.origin,))) as proxy,
            open_browser_session(playwright.chromium, egress=proxy) as session,
        ):

            async def until_read(mouse: Mouse, x: float, y: float) -> None:
                """Move, then wait until the proxy has read the hover's write, so
                that a hold which only starts after the move comes too late."""
                await move(mouse, x, y)
                await until(
                    lambda: any(each.held or each.wrote for each in session.windows())
                )

            monkeypatch.setattr(Mouse, "move", until_read)
            await session.navigate(f"{app.origin}/page/cart")
            # As replay asks before a step that a repair inserted.
            session.hold_writes(True)
            return await session.select(await the(session, "quantity"), "3")

    with fx.serving_app() as app:
        window = asyncio.run(scenario(app))

    assert (window.held, window.wrote) == (True, False)
    assert app.bodies == []


def test_a_tip_that_opens_on_the_list_covers_the_next_field() -> None:
    async def scenario(session: BrowserSession) -> tuple[object, object]:
        await opened(session, PAGE + TIP)
        before = await session.resolve(target("note-input"), "fill")
        await session.select(await the(session, "quantity"), "3")
        return before, await session.resolve(target("note-input"), "fill")

    before, after = in_session(scenario)

    assert isinstance(before, Resolved)
    assert after == NOT_ACTIONABLE


def test_a_fill_leaves_the_pointer_where_it_was() -> None:
    async def scenario(session: BrowserSession) -> tuple[bool, object]:
        await opened(session, PAGE)
        await session.fill(await the(session, "note"), "Water twice a week")
        under = await session.resolve(target("wrap-button"), "click")
        return await is_open(session), under

    assert in_session(scenario) == (True, NOT_ACTIONABLE)
