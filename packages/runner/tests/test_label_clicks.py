"""A click on a radio or checkbox that is hidden under its own label is made on
that label (#409; ADR-0025's #409 amendment): which controls and which labels,
that the page can't choose the element, and the proof that the control received
the click; and which keys may click such a control. Each case is composed from the
fixture page `tests/fixtures/pages/labels/options.html`, in real Chromium through
the browser session."""

import asyncio
import re
from contextlib import suppress
from typing import Final

import pytest
from aqa_core.compiled import Target
from aqa_runner import browser_session
from aqa_runner.binding import label_for_click
from aqa_runner.browser_session import BrowserSession
from aqa_runner.document_origins import PolicyEventError
from aqa_runner.keys import may_click
from aqa_runner.locators import Resolved, Unresolved
from aqa_runner.settling import Window
from playwright.async_api import ElementHandle, Error, JSHandle

from packages.runner.tests.label_fixtures import (
    BY_CARD,
    EXPRESS,
    GIFT,
    KINDS,
    PAGE,
    UPDATES,
    Option,
    attributed,
    styled,
)
from packages.runner.tests.pilot_pages import ORIGIN, in_session, put

NOT_ACTIONABLE: Final = Unresolved(("not actionable",))

# Notes what each click event was sent to, by its id or else its tag, from the
# page's first listener on.
RECEIVED = """() => {
    window.received = [];
    addEventListener("click", (event) => {
        const [target] = event.composedPath();
        received.push(target.id || target.localName);
    }, true);
}"""
CHECKED = """(control) =>
    control.checked ?? control.getAttribute("aria-checked") === "true\""""


def option_target(option: Option) -> Target:
    return Target.model_validate(
        {"semantic": "the option to choose", "locators": option.locators()}
    )


def by_id(option: Option) -> Target:
    return Target.model_validate(
        {"semantic": "the option to choose", "locators": [{"css": f"#{option.id}"}]}
    )


async def shown(session: BrowserSession, html: str) -> None:
    """Load `html`, noting what each click event on it is sent to."""
    await put(session, html)
    await session.page.evaluate(RECEIVED)


async def control_of(session: BrowserSession, option: Option) -> ElementHandle:
    control = await session.page.query_selector(f"css=#{option.id}")
    assert control is not None
    return control


async def received(session: BrowserSession) -> list[str]:
    noted: list[str] = await session.page.evaluate("window.received")
    return noted


async def picked(
    session: BrowserSession, target: Target
) -> tuple[str | None, bool, list[str]]:
    """Click `target`'s element as a click step does: the id of the element it
    resolved to, whether that is checked now, and each click event's target."""
    found = await session.resolve(target, "click", every=True)
    assert isinstance(found, Resolved), found
    assert found.locator_index == 0
    await session.click(found.element)
    checked = await found.element.evaluate(CHECKED)
    return await found.element.get_attribute("id"), checked, await received(session)


# How a page hides a control and still names it, over the fixture's own way.
WAYS: Final = {
    "clip": "",
    "clip-path": "clip: auto; clip-path: inset(50%)",
    "off screen": "clip: auto; left: -9999px",
    "under its label's card": (
        "clip: auto; margin: 0; width: 20px; height: 20px; z-index: -1"
    ),
    # Playwright's snapshot gives these two no ref, so only a script that
    # already names them reaches them.
    "no box": "clip: auto; margin: 0; width: 0; height: 0; appearance: none",
    "no pointer events": (
        "clip: auto; margin: 0; width: 20px; height: 20px; pointer-events: none"
    ),
}
# The option inside its label, which no test here rewrites.
COLLECT: Final = Option("collect", "radio", "Collect in store", "", "")


@pytest.mark.parametrize("way", WAYS)
def test_a_click_step_picks_a_hidden_option_through_its_label(way: str) -> None:
    html = PAGE.replace("</style>", f".visually-hidden {{ {WAYS[way]} }}</style>", 1)

    async def scenario(session: BrowserSession) -> dict[str, object]:
        picks: dict[str, object] = {}
        for option in (EXPRESS, COLLECT, GIFT, BY_CARD, UPDATES):
            await shown(session, html)
            picks[option.id] = await picked(session, option_target(option))
        return picks

    # The element resolved is the control, and it received one click.
    assert in_session(scenario) == {
        each.id: (each.id, True, ["label", each.id])
        for each in (EXPRESS, COLLECT, GIFT, BY_CARD, UPDATES)
    }


def test_a_click_on_a_hidden_checkbox_flips_it_back() -> None:
    async def scenario(session: BrowserSession) -> list[bool]:
        states = []
        for option in (GIFT, UPDATES):
            await shown(session, PAGE)
            for _ in range(2):
                _, checked, _ = await picked(session, option_target(option))
                states.append(checked)
        return states

    assert in_session(scenario) == [True, False, True, False]


# A control drawn beside its label, which it doesn't touch.
DRAWN = "clip: auto; margin: 0; left: 340px; top: 0; width: 16px; height: 16px"
FAR_DOWN = '<div style="height: 3000px"></div>OPTION'


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_a_control_that_takes_the_click_itself_is_clicked_itself(
    option: Option,
) -> None:
    drawn = styled(option.control, DRAWN)

    async def scenario(session: BrowserSession) -> list[object]:
        await shown(session, option.page(control=drawn))
        seen: list[object] = [await picked(session, by_id(option))]
        # Below the fold, with nothing having scrolled to it since the page
        # loaded: it isn't at its own point yet, and it isn't hidden.
        await shown(session, option.page(control=drawn, around=FAR_DOWN))
        control = await control_of(session, option)
        await session.click(control)
        seen.append((await control.evaluate(CHECKED), await received(session)))
        return seen

    assert in_session(scenario) == [
        (option.id, True, [option.id]),
        (True, [option.id]),
    ]


PIXEL: Final = (
    "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
)


def label_text(option: Option, inner: str) -> str:
    """The option's label around `inner` instead of its name."""
    return option.label.replace(f">{option.name}<", f">{inner}<")


def refusals(option: Option) -> dict[str, str]:
    """Pages where a click on the option may not go through a label: why, and
    the page."""
    name, control, label = option.name, option.control, option.label
    named = attributed(control, f'aria-label="{name}"')
    in_a_shadow = (
        '<div id="host" style="display: block"></div><script>'
        'host.attachShadow({mode: "open"}).innerHTML = '
        "'<button type=button style=width:100%>Edit</button>';</script>"
    )
    slotted = (
        f'<div id="host">{control}{label}</div><script>'
        'host.attachShadow({mode: "open"}).innerHTML = '
        "'<div role=button><slot></slot></div>';</script>"
    )
    pages = {
        "no label": option.page(
            control=named, label=f'<div class="choice">{name}</div>'
        ),
        "only an aria-labelledby element": option.page(
            control=attributed(control, 'aria-labelledby="words"'),
            label=f'<div class="choice" id="words">{name}</div>',
        ),
        "two labels": option.page(label=label + label),
        "two labels, one hidden": option.page(
            label=f'{label}<label for="{option.id}" hidden>{name}</label>'
        ),
        "a label whose control is another": option.page(
            control=named,
            label=f'<label class="choice" for="other">{name}</label><input id="other">',
        ),
        "a label not displayed": option.page(label=styled(label, "display: none")),
        "a label not visible": option.page(label=styled(label, "visibility: hidden")),
        "a transparent label": option.page(label=styled(label, "opacity: 0")),
        "a clipped label": option.page(
            label=label.replace('class="choice"', 'class="visually-hidden"')
        ),
        "a label off screen": option.page(
            label=styled(label, "position: absolute; left: -9999px")
        ),
        "a label with no box of its own": option.page(
            label=styled(label, "display: contents")
        ),
        "a label no pointer reaches": option.page(
            label=styled(label, "pointer-events: none")
        ),
        "a label under a cover": option.page(
            around='OPTION<div style="position: fixed; inset: 0"></div>'
        ),
        "a disabled control": option.page(control=attributed(control, "disabled")),
        "a disabled fieldset": option.page(
            around="<fieldset disabled>OPTION</fieldset>"
        ),
        "aria-disabled": option.page(
            control=attributed(control, 'aria-disabled="true"')
        ),
        "a control not displayed": option.page(
            control=styled(control, "display: none")
        ),
        "a control not visible": option.page(
            control=styled(control, "visibility: hidden")
        ),
        "a link at the point": option.page(
            label=label_text(
                option, f'<a href="/other" style="display: block">{name}</a>'
            )
        ),
        "an SVG link at the point": option.page(
            label=label_text(
                option,
                '<svg style="display: block; width: 100%; height: 20px" '
                'xmlns:xlink="http://www.w3.org/1999/xlink"><a xlink:href="/other">'
                '<rect width="400" height="20" /></a></svg>',
            )
        ),
        "an image map at the point": option.page(
            label=label_text(
                option,
                f'<img src="{PIXEL}" usemap="#areas" style="display: block; '
                'width: 100%; height: 20px"><map name="areas"><area shape="default" '
                'href="/other"></map>',
            )
        ),
        "a button at the point": option.page(
            label=label_text(
                option, '<button type="button" style="width: 100%">Edit</button>'
            )
        ),
        "a button role at the point": option.page(
            label=label_text(
                option, '<span role="button" style="display: block">Edit</span>'
            )
        ),
        "a button in a shadow root at the point": option.page(
            label=label_text(option, in_a_shadow)
        ),
        "a label inside a link": option.page(
            around='<a href="/other" style="display: block">OPTION</a>'
        ),
        "a label inside a button role": option.page(
            around='<div role="button">OPTION</div>'
        ),
        "a label slotted into a button role": option.page(around=slotted),
        "a label inside another control's label": option.page(
            around='<label for="other">OPTION</label><input type="checkbox" id="other">'
        ),
        "a drawn control under a panel that leaves its label clear": option.page(
            control=styled(control, DRAWN),
            around='OPTION<div style="position: absolute; left: 330px; top: 0; '
            'width: 40px; height: 40px"></div>',
        ),
    }
    if option is EXPRESS:
        pages["a label inside a button"] = option.page(
            around='<button type="button">OPTION</button>'
        )
    return pages


async def refused(session: BrowserSession, option: Option) -> tuple[object, ...]:
    """What a click step's target resolves to, and, clicked all the same, each
    click event's target and whether the control is checked."""
    found = await session.resolve(by_id(option), "click")
    control = await control_of(session, option)
    with pytest.raises(Error):
        await session.click(control)
    return found, await received(session), await control.evaluate(CHECKED)


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_a_control_whose_label_may_not_take_its_click_is_not_actionable(
    option: Option,
) -> None:
    pages = refusals(option)

    async def scenario(session: BrowserSession) -> dict[str, object]:
        # A control that isn't clicked costs Playwright's wait for it.
        session.limit_waits(action_seconds=0.5, navigation_seconds=30)
        found: dict[str, object] = {}
        for why, html in pages.items():
            await shown(session, html)
            found[why] = await refused(session, option)
        return found

    assert in_session(scenario) == {why: (NOT_ACTIONABLE, [], False) for why in pages}


def test_only_a_radio_or_checkbox_goes_through_its_label() -> None:
    switch = BY_CARD.control.replace('role="radio"', 'role="switch"')
    text = EXPRESS.control.replace('type="radio"', 'type="text"')

    async def scenario(session: BrowserSession) -> list[object]:
        session.limit_waits(action_seconds=0.5, navigation_seconds=30)
        found: list[object] = []
        for option, control in ((BY_CARD, switch), (EXPRESS, text)):
            await shown(session, option.page(control=control))
            found.append((await refused(session, option))[:2])
        return found

    assert in_session(scenario) == [(NOT_ACTIONABLE, [])] * 2


def test_another_origins_frame_over_the_label_refuses_the_click() -> None:
    over = (
        'OPTION<iframe src="data:text/html,<p>Frame</p>" style="position: absolute; '
        'left: 0; top: 0; width: 400px; height: 100px"></iframe>'
    )

    async def scenario(session: BrowserSession) -> tuple[object, ...]:
        session.limit_waits(action_seconds=0.5, navigation_seconds=30)
        await shown(session, EXPRESS.page(around=over))
        return await refused(session, EXPRESS)

    assert in_session(scenario) == (NOT_ACTIONABLE, [], False)


def accepted(option: Option) -> dict[str, str]:
    """Pages beside the refused ones, where the label takes the click."""
    [style] = re.findall(r"<style>.*?</style>", PAGE, re.DOTALL)
    return {
        "a link away from the point": option.page(
            label=label_text(
                option,
                f'{option.name} <a href="/other" style="position: absolute; '
                'right: 4px">Terms</a>',
            )
        ),
        "a dialog the focus can enter": option.page(
            around='<div role="dialog" tabindex="-1">OPTION</div>'
        ),
        "below the fold": option.page(around=FAR_DOWN),
        "in an open shadow root": option.page(
            around=f'<div id="host"></div><template id="inside">{style}'
            '<div class="option">OPTION</div></template><script>'
            'host.attachShadow({mode: "open"}).append(inside.content);</script>'
        ),
        "a badge over the clipped control alone": option.page(
            around='OPTION<div style="position: absolute; left: -4px; top: -4px; '
            'width: 12px; height: 12px"></div>'
        ),
        "a transparent control under a drawn box": option.page(
            control=styled(option.control, f"{DRAWN}; opacity: 0"),
            around='OPTION<span style="position: absolute; left: 340px; top: 0; '
            'width: 16px; height: 16px; background: black"></span>',
        ),
    }


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_a_label_that_takes_the_pointer_alone_picks_its_control(
    option: Option,
) -> None:
    pages = accepted(option)

    async def scenario(session: BrowserSession) -> dict[str, object]:
        found: dict[str, object] = {}
        for why, html in pages.items():
            await shown(session, html)
            own, checked, events = await picked(session, by_id(option))
            # The fixture page's script never reaches into a shadow root, so
            # nothing there checks a button.
            unwired = why == "in an open shadow root" and option is BY_CARD
            found[why] = (own, checked or unwired, events)
        return found

    assert in_session(scenario) == {
        why: (option.id, True, ["label", option.id]) for why in pages
    }


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_an_inline_label_around_a_block_picks_its_control(option: Option) -> None:
    # As component libraries write a card, with no layout of its own.
    card = f'<div id="card" style="padding: 16px">{option.name}</div>'
    html = option.page(around=f"<label>{option.control}{card}</label>")

    async def scenario(session: BrowserSession) -> tuple[object, ...]:
        await shown(session, html)
        return await picked(session, by_id(option))

    assert in_session(scenario) == (option.id, True, ["card", option.id])


FORGED = """<button id="buy">Buy</button><script>
    const forge = (type, name, value) =>
        Object.defineProperty(type.prototype, name, {configurable: true, ...value});
    for (const type of [HTMLInputElement, HTMLButtonElement]) {
        forge(type, "labels", {get: () => [buy]});
    }
    forge(HTMLLabelElement, "control", {get: () => document.querySelector("#CONTROL")});
    for (const type of [Document, ShadowRoot]) {
        forge(type, "elementFromPoint", {value: () => buy});
        forge(type, "elementsFromPoint", {value: () => [buy]});
    }
    forge(Node, "contains", {value() { return this === buy; }});
</script>"""


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_the_page_cant_choose_which_element_is_clicked(option: Option) -> None:
    async def scenario(session: BrowserSession) -> tuple[bool, list[str]]:
        await shown(session, option.page() + FORGED.replace("CONTROL", option.id))
        control = await control_of(session, option)
        await session.click(control)
        return await control.evaluate(CHECKED), await received(session)

    assert in_session(scenario) == (True, ["label", option.id])


def test_a_label_holding_a_frame_off_the_allowed_origins_is_refused() -> None:
    label = label_text(
        EXPRESS,
        'Express delivery <iframe src="data:text/html,<p>Frame</p>" style="position: '
        'absolute; right: 4px; top: 4px; width: 20px; height: 20px"></iframe>',
    )

    async def scenario(session: BrowserSession) -> tuple[str, object, bool, list[str]]:
        await shown(session, EXPRESS.page(label=label))
        control = await control_of(session, EXPRESS)
        found = await session.resolve(by_id(EXPRESS), "click")
        windows = len(session.windows())
        with pytest.raises(PolicyEventError) as raised:
            await session.click(control)
        assert len(session.windows()) == windows
        return (
            raised.value.event.kind,
            isinstance(found, Resolved),
            await control.evaluate(CHECKED),
            await received(session),
        )

    assert in_session(scenario) == ("frame", True, False, [])


# A frame off the allowed origins, loaded at the page's edge, and a page that
# puts it in the option's label as the proof's listener is added.
MOVES_A_FRAME_IN: Final = """<div style="position: fixed; right: 0; bottom: 0">
<iframe id="other" src="data:text/html,<p>Frame</p>" width="20" height="20"></iframe>
</div><script>
    const add = window.addEventListener;
    window.addEventListener = (type, listener, ...rest) => {
        if (String(listener).includes("answer(true)")) {
            document.querySelector("label[for=OPTION]").moveBefore(other, null);
        }
        return add.call(window, type, listener, ...rest);
    };
</script>"""


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_the_label_is_checked_once_the_page_has_seen_the_proof_start(
    option: Option,
) -> None:
    html = option.page() + MOVES_A_FRAME_IN.replace("OPTION", option.id)

    async def scenario(session: BrowserSession) -> tuple[str, bool, list[str]]:
        await shown(session, html)
        control = await control_of(session, option)
        windows = len(session.windows())
        with pytest.raises(PolicyEventError) as raised:
            await session.click(control)
        assert len(session.windows()) == windows
        moved = await session.page.query_selector(f"css=[for={option.id}] > #other")
        assert moved is not None
        return (
            raised.value.event.kind,
            await control.evaluate(CHECKED),
            await received(session),
        )

    assert in_session(scenario) == ("frame", False, [])


REFUSES: Final = "the app refuses the choice"


def reacting(option: Option) -> dict[str, str]:
    """Pages that do something else as the option is picked, by what they do."""
    event = "onchange" if option is EXPRESS else "onclick"

    def doing(script: str, *, on: str = event) -> str:
        return attributed(option.control, f'{on}="{script}"')

    return {
        "the page navigates": option.page(control=doing("location = '/other'")),
        "a form submits": option.page(
            control=doing("this.form.submit()"),
            around='<form method="post" action="/other">OPTION</form>',
        ),
        "the control goes": option.page(control=doing("this.remove()")),
        "it was chosen already": option.page(
            control=attributed(
                option.control.replace('aria-checked="false"', 'aria-checked="true"'),
                "checked",
            )
        ),
        REFUSES: option.page(
            control=doing(
                "event.preventDefault(); event.stopImmediatePropagation()", on="onclick"
            )
        ),
        "the page sends the click itself": option.page(
            label=attributed(
                option.label,
                f'onclick="event.preventDefault(); '
                f"document.querySelector('#{option.id}').click()\"",
            )
        ),
    }


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_a_click_the_control_received_is_proven_whatever_the_page_does_next(
    option: Option,
) -> None:
    pages = reacting(option)

    async def scenario(session: BrowserSession) -> dict[str, tuple[bool, str]]:
        found = {}
        for why, html in pages.items():
            await shown(session, html)
            control = await control_of(session, option)
            window = await session.click(control)
            if why == REFUSES:
                assert not await control.evaluate(CHECKED)
            if "/other" in html:
                await session.page.wait_for_url("**/other")
            found[why] = (isinstance(window, Window), session.page.url)
        return found

    assert in_session(scenario) == {
        why: (True, f"{ORIGIN}/{'other' if '/other' in html else ''}")
        for why, html in pages.items()
    }


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_a_click_that_didnt_reach_the_control_raises(option: Option) -> None:
    pages = {
        "the label stops its activation": attributed(
            option.label, 'onclick="event.preventDefault()"'
        ),
        "the label is another's by the press": attributed(
            option.label, "onmousedown=\"this.htmlFor = 'elsewhere'\""
        ),
    }

    async def scenario(session: BrowserSession) -> dict[str, tuple[str, bool]]:
        found = {}
        for why, label in pages.items():
            await shown(session, option.page(label=label))
            control = await control_of(session, option)
            with pytest.raises(Error) as raised:
                await session.click(control)
            found[why] = (raised.value.message, await control.evaluate(CHECKED))
        return found

    unproven = "click: the click on the control's label didn't reach the control"
    assert in_session(scenario) == dict.fromkeys(pages, (unproven, False))


def test_a_click_lets_go_of_the_label_and_the_listener(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pages = {
        "proven": EXPRESS.page(),
        "not proven": EXPRESS.page(
            label=attributed(EXPRESS.label, 'onclick="event.preventDefault()"')
        ),
        "refused": EXPRESS.page() + MOVES_A_FRAME_IN.replace("OPTION", EXPRESS.id),
    }
    held: list[JSHandle] = []
    listen = ElementHandle.evaluate_handle

    async def labelled(control: ElementHandle) -> ElementHandle | None:
        label = await label_for_click(control)
        assert label is not None
        held.append(label)
        return label

    async def listening(control: ElementHandle, script: str) -> JSHandle:
        held.append(await listen(control, script))
        return held[-1]

    monkeypatch.setattr(browser_session, "label_for_click", labelled)
    monkeypatch.setattr(ElementHandle, "evaluate_handle", listening)

    async def scenario(session: BrowserSession) -> dict[str, list[bool]]:
        found = {}
        for why, html in pages.items():
            await shown(session, html)
            control = await control_of(session, EXPRESS)
            held.clear()
            with suppress(Error, PolicyEventError):
                await session.click(control)
            found[why] = [await gone(handle) for handle in held]
            assert await control.evaluate("(control) => control.isConnected")
        return found

    assert in_session(scenario) == {why: [True, True] for why in pages}


async def gone(handle: JSHandle) -> bool:
    """Whether `handle` was let go of: Playwright says then that its page has
    closed, whether or not it has."""
    try:
        await handle.evaluate("() => 0")
    except Error as error:
        return "has been closed" in error.message
    return False


def test_a_page_that_stops_answering_leaves_the_session_free() -> None:
    html = EXPRESS.page(control=attributed(EXPRESS.control, 'onchange="for (;;) {}"'))

    async def scenario(session: BrowserSession) -> None:
        await shown(session, html)
        control = await control_of(session, EXPRESS)
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(3):
                await session.click(control)
        # Reads only what Chromium reports, once the session's lock is free.
        async with asyncio.timeout(20), session.observing_page():
            pass

    in_session(scenario)


def test_only_a_click_goes_through_the_label() -> None:
    async def scenario(session: BrowserSession) -> tuple[object, ...]:
        await shown(session, PAGE)
        control = await control_of(session, GIFT)
        return (
            await session.resolve(by_id(GIFT), "action"),
            await session.resolve(by_id(GIFT), "action", every=True),
            await session.unoccluded(control, (1, 1), in_viewport=False),
        )

    assert in_session(scenario) == (NOT_ACTIONABLE, NOT_ACTIONABLE, False)


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_a_control_disabled_since_it_was_found_is_never_clicked(
    option: Option,
) -> None:
    async def scenario(session: BrowserSession) -> tuple[bool, list[str]]:
        session.limit_waits(action_seconds=0.5, navigation_seconds=30)
        await shown(session, PAGE)
        found = await session.resolve(by_id(option), "click")
        assert isinstance(found, Resolved)
        await found.element.evaluate("(control) => { control.disabled = true; }")
        with pytest.raises(Error):
            await session.click(found.element)
        return await found.element.evaluate(CHECKED), await received(session)

    assert in_session(scenario) == (False, [])


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_a_click_made_for_an_action_never_goes_through_the_label(
    option: Option,
) -> None:
    async def scenario(session: BrowserSession) -> tuple[bool, list[str]]:
        session.limit_waits(action_seconds=0.5, navigation_seconds=30)
        await shown(session, PAGE)
        control = await control_of(session, option)
        with pytest.raises(Error):
            await session.click(control, "action")
        return await control.evaluate(CHECKED), await received(session)

    assert in_session(scenario) == (False, [])


# What each key clicks when a control of each kind has the focus: a native
# checkbox or radio, or a button with the role. Each spelling is one Playwright
# takes: a key's name, its code or its character.
HARMLESS: Final = (
    *("Tab", "Shift+Tab", "Escape", "Backspace", "Delete"),
    *("Home", "End", "PageUp", "PageDown"),
    *("Control+a", "Meta+a", "ControlOrMeta+a"),
    *("a", "S", "Shift+a", "5", "Shift+5", "%", "/", "+", "Shift++"),
)
SPACES: Final = ("Space", " ", "Shift+Space", "Shift+ ", "Alt+Space", "Control+ ")
ENTERS: Final = ("Enter", "NumpadEnter", "\r", "\n", "Shift+Enter")
ARROWS: Final = ("ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight")
MORE_ARROWS: Final = ("Shift+ArrowDown", "Numpad2", "Numpad4", "Numpad6", "Numpad8")


def test_every_key_that_clicks_a_focused_control_counts_as_one_that_may() -> None:
    async def scenario(session: BrowserSession) -> dict[str, tuple[str, ...]]:
        await shown(session, PAGE)
        clicked: dict[str, tuple[str, ...]] = {}
        for key in (*HARMLESS, *SPACES, *ENTERS, *ARROWS, *MORE_ARROWS):
            clicked[key] = ()
            for option in (GIFT, EXPRESS, UPDATES):
                control = await control_of(session, option)
                # The radio is picked first, so a space leaves it as it is.
                await control.evaluate(
                    "(control) => { if (control.type === 'radio') "
                    "control.checked = true; control.focus(); received.length = 0; }"
                )
                await session.press(key)
                if await received(session):
                    clicked[key] += (option.id,)
        return clicked

    clicked = in_session(scenario)

    assert clicked == {
        **dict.fromkeys(HARMLESS, ()),
        **dict.fromkeys(SPACES, (GIFT.id, UPDATES.id)),
        **dict.fromkeys(ENTERS, (UPDATES.id,)),
        **dict.fromkeys((*ARROWS, *MORE_ARROWS), (EXPRESS.id,)),
    }
    assert {key for key in clicked if not may_click(key)} == set(HARMLESS)


@pytest.mark.parametrize(
    "key",
    [
        *("Alt+s", "Control+Alt+s", "Shift+Alt+s", "Control+s", "Meta+b"),
        *("Control+Home", "Control+Tab", "Alt+Escape", "Alt+Shift+Tab"),
        *("F1", "KeyA", "Digit5", "Shift", "enter", "tab", "Spacebar", "Return"),
        *("\t", "\u00a0", "\u3000", "", "Tab+a", "a+Enter", "aa"),
    ],
)
def test_a_key_nothing_calls_harmless_counts_as_one_that_may_click(key: str) -> None:
    assert may_click(key)
