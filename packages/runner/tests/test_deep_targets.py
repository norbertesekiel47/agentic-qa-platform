"""Explore, strict replay and heal act on an element however deep it is in the
page (#464; ADR-0025's #464 amendment): a list option that is on the page once
is explored by its ref, compiled, replayed with every locator, and healed once
it is renamed. Real Chromium, scripted turns and no provider."""

from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Final

import pytest
from aqa_core.compiled import ByRole, CompiledScript
from aqa_core.config import ProjectConfig
from aqa_runner.browser_session import BrowserSession
from aqa_runner.executor import replay
from aqa_runner.navigator import AssertCheck, Click, Finish
from aqa_runner.navigator_tools import Attempt, Finished

from packages.runner.tests import executor_fixtures as fx
from packages.runner.tests.drift_fixtures import order_spec
from packages.runner.tests.heal_fixtures import (
    NO_POINT,
    NO_TOOL,
    healed,
    outcomes,
    rebinding,
)
from packages.runner.tests.navigator_fixtures import on_app, ref
from packages.runner.tests.pilot_pages import in_session, put
from packages.runner.tests.test_held_values import checking
from packages.runner.tests.test_navigator_checks import BY, COMPILED, refs

MEANING: Final = "the country the spec chooses"
CHOSEN: Final = "what the page says was chosen"
SAYS: Final = "Germany chosen"
CONFIG = ProjectConfig.model_validate({"budgets": {"resolve_seconds": 5}})
# How many elements are between the option and body. The first is the deepest
# that the check for copies let through before #464.
DEPTHS: Final = (16, 17, 40)


def menu(above: int) -> str:
    """A page whose one list option has `above` elements between it and body,
    none of them a custom element. Clicked, the option asks the app for
    /did/germany and the page says that it was chosen."""
    wraps = above - 1
    return (
        '<!doctype html><meta charset="utf-8">'
        + "<div>" * wraps
        + '<ul role="listbox" aria-label="Country"><li role="option" tabindex="-1" '
        'aria-selected="false" onclick="chosen.textContent = '
        f"'{SAYS}'; fetch('/did/germany')\">Germany</li></ul>"
        + "</div>" * wraps
        + '<p id="chosen">Nothing chosen</p>'
    )


@pytest.fixture
def app() -> Iterator[fx.App]:
    with fx.serving_app() as served:
        yield served


@pytest.mark.parametrize("above", DEPTHS)
def test_the_page_puts_the_option_as_deep_as_it_says(above: int) -> None:
    async def scenario(session: BrowserSession) -> object:
        await put(session, menu(above))
        return await session.page.evaluate("""() => {
            const above = [];
            for (let e = document.querySelector("li").parentElement;
                 e !== document.body; e = e.parentElement) above.push(e.localName);
            return [above.length, above.some((tag) => tag.includes("-"))];
        }""")

    assert in_session(scenario) == [above, False]


@pytest.mark.parametrize("above", DEPTHS)
def test_a_deep_option_is_explored_by_its_ref_then_replays(
    app: fx.App, tmp_path: Path, above: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(fx.PAGES, "menu", menu(above))

    async def scenario(attempt: Attempt) -> Finished:
        picked = await attempt.act(
            Click(ref=ref(attempt, "option", "Germany"), meaning=MEANING)
        )
        assert "did not run" not in picked.text, picked.text
        await attempt.observe()
        [chosen] = refs(attempt, "- paragraph")
        await attempt.check(AssertCheck(check_id="a1", ref=chosen))
        return await attempt.finish(Finish(steps=(1,)), lambda: BY)

    finished = on_app(
        app,
        tmp_path,
        scenario,
        page="/page/menu",
        plan=checking(CHOSEN, text=SAYS),
    )

    assert finished.text == COMPILED
    assert finished.script is not None
    assert finished.script.targets["t1"].locators[0] == ByRole(
        role="option", name="Germany"
    )

    app.seen.clear()
    monkeypatch.setattr(fx, "replay", partial(replay, every_locator=True))
    spec = fx.a_spec(tmp_path, CONFIG, start_url="/page/menu")
    run = fx.run(app, tmp_path, finished.script, config=CONFIG, spec=spec)

    assert run.result.outcome == "passed"
    assert [path for _, path in app.seen if path.startswith("/did/")] == [
        "/did/germany"
    ]


def renamed_since() -> CompiledScript:
    """A click on the option by the name it had before, then what the page says
    was chosen, read."""
    return fx.compiled(
        [{"seq": 1, "target": "option", "side_effect": False, "action": "click"}],
        targets={
            "option": {
                "semantic": MEANING,
                "locators": [{"role": "option", "name": "Deutschland"}],
            },
            "chosen": {"semantic": CHOSEN, "locators": [{"css": "#chosen"}]},
        },
        assertions=[
            {
                "id": "a1",
                "expect_index": 0,
                "check": "text_in_target",
                "target": "chosen",
                "text": SAYS,
            }
        ],
    )


@pytest.mark.parametrize("above", DEPTHS)
def test_a_heal_rebinds_a_deep_option_that_was_renamed(
    tmp_path: Path, above: int
) -> None:
    run = healed(
        tmp_path,
        rebinding("option", "Germany"),
        NO_TOOL,
        NO_POINT,
        script=renamed_since(),
        spec_at=lambda root: order_spec(root, "The page says what was chosen"),
        html=menu(above),
    )

    assert run.document["outcome"] == "drift_consistent"
    [repaired] = run.result.repairs
    assert repaired.script is not None
    assert repaired.script.targets["option"].locators[0] == ByRole(
        role="option", name="Germany"
    )
    assert outcomes(run) == [(0, "completed"), (1, "completed")]
    assert [path for _, path in run.seen if path.startswith("/did/")] == [
        "/did/germany"
    ]
