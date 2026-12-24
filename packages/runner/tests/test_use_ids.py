"""An ID React's `useId` made is never a stable token (ADR-0025's #456
amendment, whose table gives the form each React release writes): it counts the
components mounted so far, so it moves with no change in the app. Real
Chromium: the generator, explore's click, and a script compiled before."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from aqa_core.compiled import ByCss, ByRole, Locator
from aqa_core.config import ProjectConfig
from aqa_core.project import parse_compiled
from aqa_runner.browser_session import BrowserSession
from aqa_runner.navigator import Click
from aqa_runner.navigator_tools import ActionResult, Attempt

from packages.runner.tests.drift_fixtures import serving
from packages.runner.tests.executor_fixtures import PAGES, App, compiled, serving_app
from packages.runner.tests.navigator_fixtures import bound, on_app, ref
from packages.runner.tests.pilot_pages import in_session, put
from packages.runner.tests.secret_fixtures import FAKE_VALUE
from packages.runner.tests.test_dotted_names import locators_for
from packages.runner.tests.test_every_locator_replay import replayed

EDIT = "the edit button"
NO_LOCATOR = (
    f"{EDIT}: no locator of the grammar finds the button element alone for an action"
)

# Two buttons nothing tells apart, and where a token on the first one's side
# could: each place's element, and the attribute that holds the token there.
ALIKE = "<div><button>Edit</button></div>" * 2
PLACES = {
    "its id": ("button", "id"),
    "its class": ("button", "class"),
    "an ancestor's id": ("div", "id"),
    "an ancestor's class": ("div", "class"),
}


def in_each_place(*tokens: str) -> dict[tuple[str, str], tuple[Locator, ...] | str]:
    """What the first button gets with each of `tokens` in each place, all
    that tells it from the second."""

    async def scenario(
        session: BrowserSession,
    ) -> dict[tuple[str, str], tuple[Locator, ...] | str]:
        await put(session, ALIKE)
        found = {}
        for place, (css, attribute) in PLACES.items():
            element = await session.page.query_selector(css)
            assert element is not None
            for token in tokens:
                await element.evaluate(
                    "(element, [name, value]) => element.setAttribute(name, value)",
                    [attribute, token],
                )
                assert await element.get_attribute(attribute) == token
                found[place, token] = await locators_for(
                    session, EDIT, "button", "button", "Edit"
                )
            await element.evaluate(
                "(element, name) => element.removeAttribute(name)", attribute
            )
        return found

    return in_session(scenario)


def nowhere(*tokens: str) -> dict[tuple[str, str], str]:
    return {(place, token): NO_LOCATOR for place in PLACES for token in tokens}


# React 19.2 and later write `_r_1_`, or `_R_1lcqH1_` for an element the server
# rendered, and a library puts words of its own around it. `my-app-` is an
# `identifierPrefix`, which React writes inside its own underscores.
def test_an_id_react_made_inside_a_longer_one_finds_nothing() -> None:
    tokens = (
        "headlessui-radio-_r_f_",
        "headlessui-radio-_r_1a_",
        "radix-_r_1_-trigger-tab1",
        "radix-_R_0_",
        "radix-_R_1lcq_",
        "radix-_R_2H1_",
        "radix-_my-app-r_1_",
    )

    assert in_each_place(*tokens) == nowhere(*tokens)


# React 18 and 19.0 write colons and 19.1 guillemets, which no plain identifier
# has, alone or in a longer one; one that is an ID of 19.2's and nothing more
# starts with no letter; and the last one's counter reads as a hash.
def test_an_id_react_made_that_is_no_plain_identifier_finds_nothing() -> None:
    tokens = (
        ":r1:",
        ":R1lcqH1:",
        "\u00abr1\u00bb",
        "\u00abR1lcqH1\u00bb",
        "_r_1_",
        "_R_1lcqH1_",
        "x-:r1:",
        "x-\u00abr1\u00bb",
        "radix-_R_1lcqH1_",
    )

    assert in_each_place(*tokens) == nowhere(*tokens)


# A person's own token can read the same, and costs its candidate only.
def test_a_persons_token_in_reacts_form_is_refused_too() -> None:
    assert in_each_place("cell_r_2_c_3") == nowhere("cell_r_2_c_3")


# No underscore closes it, none opens it, or no counter follows. The last is a
# limit: an `identifierPrefix` that ends in a letter hides the form.
def test_a_token_near_reacts_form_stays_stable() -> None:
    tokens = ("row_r_text_x", "r_1_x", "order_number_2", "radix-_appr_1_")
    name = ByRole(role="button", name="Edit")
    button = ByCss(css="button")

    assert in_each_place(*tokens) == {
        **{("its id", token): (ByCss(css=f"#{token}"),) for token in tokens},
        **{("its class", token): (ByCss(css=f"button.{token}"),) for token in tokens},
        **{
            (place, token): tuple(
                each.model_copy(update={"scope": ByCss(css=f"{mark}{token}")})
                for each in (name, button)
            )
            for place, mark in (
                ("an ancestor's id", "#"),
                ("an ancestor's class", "div."),
            )
            for token in tokens
        },
    }


@pytest.mark.parametrize(
    ("html", "tag"),
    [
        ('<input name="radix-_r_1_"><input>', "input"),
        ('<a href="/tabs/radix-_r_1_">Edit</a><a href="/a/b">Edit</a>', "a"),
    ],
    ids=["a name", "a link's path"],
)
def test_a_name_or_a_path_with_an_id_react_made_finds_nothing(
    html: str, tag: str
) -> None:
    async def scenario(session: BrowserSession) -> tuple[Locator, ...] | str:
        await put(session, html)
        return await locators_for(session, "it", tag)

    assert in_session(scenario) == (
        f"it: no locator of the grammar finds the {tag} element alone for an action"
    )


def test_an_element_with_an_id_react_made_keeps_its_other_locators() -> None:
    async def scenario(session: BrowserSession) -> tuple[Locator, ...] | str:
        await put(session, '<button id="radix-_r_1_">Save</button>')
        return await locators_for(session, "it", "button", "button", "Save")

    assert in_session(scenario) == (
        ByRole(role="button", name="Save"),
        ByCss(css="button"),
    )


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[App]:
    monkeypatch.setitem(
        PAGES,
        "options",
        '<button id="headlessui-radio-_r_f_" onclick="fetch(\'/did/edit\')">Edit'
        "</button><button>Edit</button>",
    )
    with serving_app() as served:
        yield served


@pytest.mark.parametrize("secret_bound", [False, True], ids=["unbound", "bound"])
def test_explore_refuses_by_name_a_click_only_an_id_react_made_would_find(
    app: App, tmp_path: Path, secret_bound: bool
) -> None:
    async def scenario(attempt: Attempt) -> ActionResult:
        first = ref(attempt, "button", "Edit")
        return await attempt.act(Click(ref=first, meaning=EDIT))

    result = on_app(
        app,
        tmp_path,
        scenario,
        page="/page/options",
        # A secret the page never sees.
        secrets=[bound(app.origin, FAKE_VALUE)] if secret_bound else [],
    )

    assert result.text == (
        "click did not run: no locator could be generated for this element "
        "(withheld: the run has a test secret)"
        if secret_bound
        else f"click did not run: {NO_LOCATOR}"
    )
    assert result.step is None
    assert app.paths() == ["/page/options"]


# The rule is the generator's: nothing that reads a script asks it.
def test_a_script_compiled_with_such_an_id_still_loads_and_replays(
    tmp_path: Path,
) -> None:
    html = (
        '<button id="headlessui-radio-_r_f_" onclick="document.querySelector('
        "'#said').textContent = 'Card'\">Card</button><p id=\"said\">None</p>"
    )
    script = compiled(
        [{"seq": 1, "action": "click", "target": "card", "side_effect": False}],
        targets={
            "card": {
                "semantic": "the credit card option",
                "locators": [{"css": "#headlessui-radio-_r_f_"}],
            },
            "said": {"semantic": "the choice", "locators": [{"css": "#said"}]},
        },
        assertions=[
            {
                "id": "a1",
                "expect_index": 0,
                "check": "text_in_target",
                "target": "said",
                "text": "Card",
            }
        ],
    )
    text = script.model_dump_json(exclude_none=True)

    loaded = parse_compiled(text, ProjectConfig(), source=tmp_path / "old.json")
    with serving(html) as served:
        run = replayed(served, tmp_path, loaded, html, every=True)

    assert loaded == script
    assert run.result.outcome == "passed"
