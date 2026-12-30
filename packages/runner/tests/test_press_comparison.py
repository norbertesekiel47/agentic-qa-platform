"""What #442's rule on a rebound click reads, without a run (ADR-0025's #442
amendment): whether clicks on two elements may press one thing, for elements of
every kind; which kinds of element each key clicks, against the clicks that the
browser sends when the key is pressed; and what the script's other steps count
for. Real Chromium through the browser session, on pages of our own."""

from typing import Final

import pytest
from aqa_core.compiled import Click, CompiledScript, Target
from aqa_runner import binding, keys, repairs
from aqa_runner.browser_session import BrowserSession
from aqa_runner.repairs import Acting, StepAt, other_steps
from playwright.async_api import ElementHandle

from packages.runner.tests.pilot_pages import in_session, put
from packages.runner.tests.test_label_clicks import (
    ARROWS,
    ENTERS,
    HARMLESS,
    MORE_ARROWS,
    SPACES,
    gone,
)
from packages.runner.tests.test_rebind_presses import (
    click,
    css,
    press,
    script,
)

# An element of each kind that a click may be on, and its label where it has one.
# The form's named controls stand over the properties of its own that a read
# might use.
PAGE: Final = """
<a id="link" href="#x"><strong id="in-link">Terms</strong></a>
<div id="card">Plan <button type="button" id="button">Choose</button></div>
<label id="sized" for="size">Size</label><select id="size"><option>S</select>
<details id="details"><summary id="summary"><b id="more">More</b>
    <i id="arrow">open</i></summary></details>
<button type="button" id="buy"><img id="cart" alt="cart"> <b id="price">$5</b></button>
<a id="product" href="#mug"><img id="photo" alt="mug"><strong id="name">Mug</strong></a>
<map name="plan"><area id="room" href="#room"></map>
<div role="menuitem" id="item"><i id="icon">x</i> <b id="command">Archive</b></div>
<div role="button" id="tile"><p id="words-of-tile">Plan</p>
    <button type="button" id="first">1</button>
    <button type="button" id="second">2</button></div>
<div id="fancy"><template shadowrootmode="open"><button type="button" id="in-fancy">
    <slot></slot></button></template><i id="before">x</i><b id="after">Buy</b></div>
<form id="form"><input id="field" name="parentNode"><input type="hidden" name="matches">
    </form>
<input type="checkbox" id="news">
<div id="box"><label id="words" for="news">Get <em id="word">news</em></label></div>
<label id="wrap"><input type="checkbox" id="wrapped">Gift</label>
<div id="host"><template shadowrootmode="open"><label id="shadow-label">
    <input type="checkbox" id="in-shadow"><slot></slot></label></template>
    <span id="slotted">Wrap it</span></div>
"""
IDS: Final = (
    *("link", "in-link", "card", "button", "sized", "size", "details", "summary"),
    *("form", "field", "news", "box", "words", "word", "wrap", "wrapped"),
    *("host", "shadow-label", "in-shadow", "slotted", "more", "arrow", "buy", "cart"),
    *("price", "product", "photo", "name", "room", "item", "icon", "command"),
    *("tile", "words-of-tile", "first", "second"),
    *("fancy", "in-fancy", "before", "after"),
)
# Each two of these are one inside the other, a label and its control, or parts of
# one control.
TOGETHER: Final = (
    {"link", "in-link"},
    {"card", "button"},
    {"sized", "size"},
    {"details", "summary", "more", "arrow"},
    {"buy", "cart", "price"},
    {"product", "photo", "name"},
    {"room"},
    {"item", "icon", "command"},
    {"tile", "words-of-tile", "first"},
    {"tile", "words-of-tile", "second"},
    {"fancy", "in-fancy", "before", "after"},
    {"form", "field"},
    {"news", "box", "words", "word"},
    {"wrap", "wrapped"},
    {"host", "shadow-label", "in-shadow", "slotted"},
)


async def found(session: BrowserSession, own: str) -> ElementHandle:
    element = await session.page.query_selector(f"css=#{own}")
    assert element is not None, own
    return element


def test_two_clicks_may_press_one_thing_whatever_kind_each_element_is() -> None:
    async def scenario(session: BrowserSession) -> set[tuple[str, str]]:
        await put(session, PAGE)
        elements = {own: await found(session, own) for own in IDS}
        return {
            (own, other)
            for own, element in elements.items()
            for other, another in elements.items()
            if await binding.may_press(element, another)
        }

    assert in_session(scenario) == {
        (own, other) for group in TOGETHER for own in group for other in group
    }


def test_the_controls_of_labels_around_or_in_an_element_are_not_the_element() -> None:
    async def scenario(session: BrowserSession) -> dict[str, list[str | None]]:
        await put(session, PAGE)
        controls = {}
        for own in IDS:
            handles = await binding.label_controls(await found(session, own))
            controls[own] = [await each.get_attribute("id") for each in handles]
        return controls

    assert in_session(scenario) == {
        **{own: [] for own in IDS},
        "sized": ["size"],
        **{own: ["news"] for own in ("box", "words", "word")},
        "wrap": ["wrapped"],
        **{own: ["in-shadow"] for own in ("host", "shadow-label", "slotted")},
    }


ENTER: Final[keys.ClickingKey] = "enter"
SPACE: Final[keys.ClickingKey] = "space"
ARROW: Final[keys.ClickingKey] = "arrow"
KEYS: Final[dict[str, keys.ClickingKey]] = {
    **dict.fromkeys(ENTERS, ENTER),
    **dict.fromkeys((*SPACES, "Meta+Space"), SPACE),
    **dict.fromkeys((*ARROWS, *MORE_ARROWS), ARROW),
}
# With a modifier that keeps it from clicking some of the kinds it counts for.
HELD: Final[dict[str, keys.ClickingKey]] = {
    "Control+Enter": ENTER,
    "Alt+Enter": ENTER,
    "Control+ArrowDown": ARROW,
}
QUIET: Final = 'onsubmit="event.preventDefault()"'
# What a page's script does for a role that no browser gives a key.
ANSWERS: Final = 'tabindex="0" onkeydown="if (KEYS.includes(event.key)) click()"'


def answering(role: str, *pressed: str) -> str:
    keys = "[" + ", ".join(f"'{key}'" for key in pressed) + "]"
    return f'<div id="it" role="{role}" {ANSWERS.replace("KEYS", keys)}>it</div>'


# Each kind of element, with the focus on the one called `it`, and the kinds of
# key that click something on its page then.
KINDS: Final[dict[str, set[keys.ClickingKey]]] = {
    '<button type="button" id="it">it</button>': {ENTER, SPACE},
    **{
        f'<form {QUIET}><input type="{kind}" id="it"></form>': {ENTER, SPACE}
        for kind in ("button", "submit", "reset", "image", "file", "color")
    },
    '<details><summary id="it">it</summary>more</details>': {ENTER, SPACE},
    '<a href="#x" id="it">it</a>': {ENTER},
    '<svg><a href="#x" id="it"><text y="20">it</text></a></svg>': {ENTER},
    (
        '<map name="map"><area id="it" href="#x" shape="rect" coords="0,0,9,9"></map>'
        '<img usemap="#map" width="9" height="9" alt="map" src="data:image/gif;base64,'
        'R0lGODlhAQABAAAAACw=">'
    ): {ENTER},
    '<input type="checkbox" id="it">': {SPACE},
    '<input type="radio" name="r"><input type="radio" name="r" id="it">': {
        SPACE,
        ARROW,
    },
    answering("button", "Enter", " "): {ENTER, SPACE},
    **{
        answering(role, "Enter", " "): {ENTER, SPACE}
        for role in (
            *("menuitem", "menuitemcheckbox", "menuitemradio", "option"),
            *("tab", "treeitem", "switch"),
        )
    },
    answering("link", "Enter"): {ENTER},
    answering("checkbox", " "): {SPACE},
    answering("Radio", " ", "ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight"): {
        SPACE,
        ARROW,
    },
    '<input id="it">': set(),
    '<input type="date" id="it">': set(),
    '<textarea id="it"></textarea>': set(),
    '<select id="it"><option>a<option>b</select>': set(),
    '<a id="it" tabindex="0">it</a>': set(),
    '<div id="it" tabindex="0">it</div>': set(),
}
# Notes each click event, then puts the focus back on `it`, not yet picked.
CLICKED: Final = """() => {
    window.clicks = 0;
    addEventListener("click", () => { clicks += 1; }, true);
}"""
AGAIN: Final = "(it) => { it.checked = false; it.focus(); clicks = 0; }"


def test_each_key_counts_for_the_kinds_of_element_it_clicks() -> None:
    async def scenario(
        session: BrowserSession,
    ) -> dict[str, tuple[dict[str, bool], set[keys.ClickingKey]]]:
        read = {}
        for html in KINDS:
            clicked: dict[str, bool] = {}
            for key in KEYS:
                # The Escape after a key can leave a color's picker open, which would
                # take the next key, so the color input gets a fresh page for each key.
                if not clicked or 'type="color"' in html:
                    await put(session, f"<!doctype html><main>{html}</main>")
                    await session.page.evaluate(CLICKED)
                    it = await found(session, "it")
                await it.evaluate(AGAIN)
                await session.press(key)
                clicked[key] = await session.page.evaluate("clicks") > 0
                await session.press("Escape")
            kinds = (ENTER, SPACE, ARROW)
            counts = {kind for kind in kinds if await binding.clicked_by(it, kind)}
            read[html] = (clicked, counts)
        return read

    assert in_session(scenario) == {
        html: ({key: kind in clicking for key, kind in KEYS.items()}, clicking)
        for html, clicking in KINDS.items()
    }
    assert {key: keys.clicking_key(key) for key in (*KEYS, *HELD, *HARMLESS)} == {
        **KEYS,
        **HELD,
        **dict.fromkeys(HARMLESS),
    }


def test_a_key_counts_for_what_is_around_an_element_in_it_or_named_by_its_label() -> (
    None
):
    html = (
        '<a id="around" href="#x"><strong id="in-a-link">it</strong></a>'
        '<div id="card"><p id="beside">it</p><button>go</button></div>'
        '<label id="label" for="go">it</label><input type="submit" id="go">'
        '<div id="host"><template shadowrootmode="open"><a href="#x"><slot></slot></a>'
        '</template><span id="slotted">it</span></div>'
    )

    async def scenario(session: BrowserSession) -> set[str]:
        await put(session, html)
        ids = ("around", "in-a-link", "card", "beside", "label", "host", "slotted")
        return {
            own
            for own in ids
            if await binding.clicked_by(await found(session, own), "enter")
        }

    assert in_session(scenario) == {
        *("around", "in-a-link", "card", "label", "host", "slotted"),
    }


@pytest.mark.parametrize(
    ("key", "refused"), [("Space", True), ("Tab", False)], ids=["refused", "admitted"]
)
def test_the_gate_lets_go_of_each_labels_control(
    monkeypatch: pytest.MonkeyPatch, key: str, refused: bool
) -> None:
    html = (
        '<div id="card"><label for="one">One</label><label for="two">Two</label></div>'
        '<input type="checkbox" id="one"><input type="checkbox" id="two">'
    )
    compiled = script(click("own"), press(key), own=[css("#old")])
    held: list[ElementHandle] = []

    async def noting(element: ElementHandle) -> list[ElementHandle]:
        held.extend(await binding.label_controls(element))
        return held

    monkeypatch.setattr(repairs, "label_controls", noting)

    async def scenario(session: BrowserSession) -> tuple[bool, list[bool]]:
        await put(session, html)
        [step, *_] = compiled.steps
        assert isinstance(step, Click)
        judged = await repairs.rebind_refusal(
            session,
            Acting(
                step, "click", other_steps(compiled, StepAt(step), compiled.targets)
            ),
            await found(session, "card"),
            compiled.targets["own"],
            secret=None,
            budget=10,
        )
        return judged.refused is not None, [await gone(handle) for handle in held]

    assert in_session(scenario) == (refused, [True, True])


SAVE: Final = [{"role": "button", "name": "Save"}, css("#save")]
OTHER: Final = [css("#other")]
SAFE: Final = click("own")
EFFECT: Final = click("own", effect=True)
OTHER_SAFE: Final = click("other")
OTHER_EFFECT: Final = click("other", effect=True)


def under(region: str, compiled: CompiledScript, name: str) -> CompiledScript:
    """`compiled`, whose target `name` has a contract for `region`."""
    contract = {"region": region, "part": "button", "leaf": False}
    target = compiled.targets[name].model_dump(mode="json", exclude_none=True)
    governed = Target.model_validate({**target, "contract": contract})
    return compiled.model_copy(update={"targets": {**compiled.targets, name: governed}})


ALIKE: Final = script(SAFE, OTHER_SAFE, own=SAVE, other=SAVE)


@pytest.mark.parametrize(
    ("compiled", "clicked", "apart", "along"),
    [
        pytest.param(
            script(SAFE, OTHER_SAFE, own=SAVE, other=OTHER),
            ["other"],
            ["other"],
            False,
            id="another-target",
        ),
        pytest.param(script(SAFE, SAFE, own=SAVE), ["own"], [], False, id="its-target"),
        pytest.param(
            script(EFFECT, EFFECT, own=SAVE),
            ["own"],
            [],
            False,
            id="its-target-twice-an-effect",
        ),
        pytest.param(
            script(EFFECT, SAFE, own=SAVE),
            ["own"],
            [],
            False,
            id="its-target-then-replay-safe",
        ),
        pytest.param(
            script(SAFE, SAFE, EFFECT, own=SAVE),
            ["own"],
            [],
            True,
            id="its-target-then-an-effect",
        ),
        pytest.param(ALIKE, ["other"], [], False, id="an-equal-list"),
        pytest.param(
            script(EFFECT, OTHER_EFFECT, own=SAVE, other=SAVE),
            ["other"],
            [],
            False,
            id="an-equal-list-both-effects",
        ),
        pytest.param(
            script(EFFECT, OTHER_SAFE, own=SAVE, other=SAVE),
            ["other"],
            [],
            False,
            id="an-equal-list-then-replay-safe",
        ),
        pytest.param(
            script(SAFE, OTHER_SAFE, OTHER_EFFECT, own=SAVE, other=SAVE),
            ["other"],
            ["other"],
            False,
            id="an-equal-list-then-an-effect",
        ),
        pytest.param(
            script(SAFE, OTHER_SAFE, own=SAVE, other=SAVE[::-1]),
            ["other"],
            ["other"],
            False,
            id="an-equal-list-in-another-order",
        ),
        pytest.param(
            script(SAFE, OTHER_SAFE, own=SAVE, other=SAVE[1:]),
            ["other"],
            ["other"],
            False,
            id="a-shorter-list",
        ),
        pytest.param(
            under("main#a", ALIKE, "own"),
            ["other"],
            ["other"],
            False,
            id="an-equal-list-with-no-contract",
        ),
        pytest.param(
            under("main#a", under("main#b", ALIKE, "other"), "own"),
            ["other"],
            ["other"],
            False,
            id="an-equal-list-under-another-contract",
        ),
        pytest.param(
            under("main#a", under("main#a", ALIKE, "other"), "own"),
            ["other"],
            [],
            False,
            id="an-equal-list-under-an-equal-contract",
        ),
        pytest.param(
            script(
                SAFE,
                {**OTHER_SAFE, "action": "fill", "value": "x"},
                own=SAVE,
                other=OTHER,
            ),
            [],
            [],
            False,
            id="a-fill",
        ),
    ],
)
def test_which_other_clicks_count(
    compiled: CompiledScript, clicked: list[str], apart: list[str], along: bool
) -> None:
    # What its first step is judged by, with no repair before it.
    [step, *_] = compiled.steps
    assert isinstance(step, Click)

    others = other_steps(compiled, StepAt(step), compiled.targets)

    targets = compiled.targets
    assert others.clicked == tuple(targets[name] for name in clicked)
    assert others.apart == tuple(targets[name] for name in apart)
    assert others.along is along


def test_a_target_a_repair_rebound_counts_as_committed_and_as_it_is_now() -> None:
    compiled = script(
        SAFE, OTHER_SAFE, click("third"), own=SAVE, other=OTHER, third=OTHER
    )
    [step, *_] = compiled.steps
    assert isinstance(step, Click)
    committed = compiled.targets["other"]
    moved = committed.model_copy(update={"locators": compiled.targets["own"].locators})
    # A target a repair added is no other step's, whatever its click presses.
    in_use = {**compiled.targets, "other": moved, "uncover_4": moved}

    others = other_steps(compiled, StepAt(step), in_use)

    assert others.clicked == (committed, moved, compiled.targets["third"])
    assert others.apart == others.clicked


def test_a_step_a_repair_inserted_shares_no_committed_steps_control() -> None:
    compiled = script(SAFE, own=SAVE)
    inserted = Click(seq=2, action="click", target="uncover_2", side_effect=False)
    own = compiled.targets["own"]

    others = other_steps(
        compiled, StepAt(inserted), {**compiled.targets, "uncover_2": own}
    )

    assert (others.clicked, others.apart, others.along) == ((own,), (own,), False)


def test_each_key_counts_and_apart_those_pressed_as_a_side_effect() -> None:
    compiled = script(
        SAFE, press("Tab"), press("Space"), press("Enter", effect=True), own=SAVE
    )
    [step, *_] = compiled.steps
    assert isinstance(step, Click)

    others = other_steps(compiled, StepAt(step), compiled.targets)

    assert others.pressed == ("Tab", "Space", "Enter")
    assert others.effects == ("Enter",)
