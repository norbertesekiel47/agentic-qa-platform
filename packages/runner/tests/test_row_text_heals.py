"""Heals and a target found by the text of its row (#434; ADR-0025's #434
amendment): one comes through a heal of another target as it was, one that
drifts ends the heal before any model call, and a look-alike is no pick to
uncover another target with. Real Chromium, a scripted model and no provider."""

from pathlib import Path
from typing import Any, Final

import pytest
from aqa_core.config import ProjectConfig
from aqa_core.heal_patch import heal_patch_problems

from packages.runner.tests.explore_graph_fixtures import Move, tool
from packages.runner.tests.heal_fixtures import (
    BUDGETS,
    NO_POINT,
    NO_TOOL,
    Healed,
    healed,
    outcomes,
    rebinding,
    uncovering,
)
from packages.runner.tests.row_fixtures import (
    BASIL,
    BUTTON,
    NOT_ALONE,
    PAGE,
    THAI,
    THYME,
    a_spec,
    in_row,
    page,
    presses,
    row,
    script,
)
from packages.runner.tests.test_label_click_runs import (
    OF_ANOTHER_CLICK,
    lines,
    unchecked_by_the_healer,
)

TIP: Final[dict[str, Any]] = {
    "semantic": "the button that shows how to water",
    "locators": [{"role": "button", "name": "Show the tip"}],
}
SHOW_TIP: Final = {"seq": 2, "action": "click", "target": "tip", "side_effect": False}
# Why a heal whose drifted target is found by its row's text stops.
BY_ITS_ROW: Final = (
    "the target is found by its row's text, which a heal neither writes nor "
    "replaces, so no model was asked"
)
# A dialog over the whole page, whose button closes it.
DIALOG: Final = (
    '<div id="overlay" style="position: fixed; inset: 0"><div role="dialog" '
    'aria-label="Newsletter"><button onclick="document.querySelector(\'#overlay\')'
    '.remove()">No thanks</button></div></div>'
)


def spec_at(root: Path) -> Path:
    """The spec that names the sweet basil, under the spec root `root`."""
    path = root / "order.spec.md"
    a_spec(path, ProjectConfig(), start_url="/page/order")
    return path


def waters(*, tip: bool = False, locators: tuple[dict[str, Any], ...] = ()) -> Any:
    """The script that waters the sweet basil, once it showed the `tip`."""
    return script(
        locators=locators,
        steps=(SHOW_TIP,) if tip else (),
        targets={"tip": TIP} if tip else {},
    )


def heal(
    tmp_path: Path, *moves: Move, html: str, script: Any, config: str = BUDGETS
) -> Healed:
    return healed(
        tmp_path, *moves, script=script, spec_at=spec_at, html=html, config=config
    )


def picking(tool_name: str, name: str) -> Move:
    """A move that picks the button in the row of the plant `name`."""

    def picked(messages: Any) -> dict[str, object]:
        after = messages[-1].text.partition(name)[2]
        found = after.partition("- button")[2].partition("[ref=")[2]
        return {
            "ref": found.partition("]")[0],
            "confidence": 0.9,
            "rationale": "it fits",
        }

    return tool(tool_name, picked)


def test_a_row_target_comes_through_a_heal_of_another_target(tmp_path: Path) -> None:
    run = heal(
        tmp_path,
        rebinding("button", "Morning tip"),
        html=PAGE.replace("Show the tip", "Morning tip"),
        script=waters(tip=True),
    )

    assert run.document["outcome"] == "drift_consistent"
    assert outcomes(run) == [(0, "completed"), (2, "completed"), (1, "completed")]
    assert presses(run.seen) == ["sweet-basil"]
    [repaired] = run.result.repairs
    assert repaired.problems == ()
    assert repaired.script is not None
    assert repaired.script.targets["water"] == run.committed.targets["water"]
    assert heal_patch_problems(run.committed, repaired.script) == []
    [change] = run.document["heal_proposal"]["patch"]
    assert (change["op"], change["path"]) == ("replace", "/targets/tip/locators")
    # The row's words reach no request of the heal of another target's.
    assert "holds_text" not in "".join(run.requests())


ANOTHER_LEFT: Final = page(row(THYME))


@pytest.mark.parametrize(
    ("html", "misses", "move"),
    [
        (ANOTHER_LEFT, ("no scope",), picking("rebind", THYME)),
        (PAGE + DIALOG, ("not actionable",), uncovering("button", "No thanks")),
    ],
    ids=["its row is gone", "covered"],
)
def test_a_drifted_row_target_ends_the_heal_and_asks_no_model(
    tmp_path: Path, html: str, misses: tuple[str, ...], move: Move
) -> None:
    run = heal(tmp_path, move, html=html, script=waters())

    assert run.asked() == []
    assert presses(run.seen) == []
    assert [drift.misses for drift in run.drifts] == [misses]
    assert outcomes(run) == [(0, "completed"), (1, "drifted")]
    assert run.document["outcome"] == "inconclusive"
    assert run.document["heal_proposal"] is None
    [repaired] = run.result.repairs
    assert repaired.script is None
    assert repaired.basis is not None
    assert repaired.basis.said == BY_ITS_ROW
    assert BY_ITS_ROW in run.verdict("step", 1)["reason"]


def test_a_change_of_the_rows_other_words_ends_inconclusive(tmp_path: Path) -> None:
    # The cost of holding every run (ADR-0025's #434 amendment): the row is
    # still there, its due day isn't what the spec says, and no heal repairs it.
    def due_at(root: Path) -> Path:
        path = root / "order.spec.md"
        says = ("Water the sweet basil, which is due today.",)
        a_spec(path, ProjectConfig(), start_url="/page/order", steps=says)
        return path

    run = healed(
        tmp_path,
        NO_TOOL,
        script=script("sweet basil", "due today"),
        spec_at=due_at,
        html=page(row(BASIL, "Due on Friday"), row(THYME)),
        config=BUDGETS,
    )

    assert run.asked() == []
    assert presses(run.seen) == []
    assert [drift.misses for drift in run.drifts] == [("no scope",)]
    assert run.document["outcome"] == "inconclusive"
    assert BY_ITS_ROW in run.verdict("step", 1)["reason"]


def test_a_heal_by_vision_alone_of_a_row_target_sends_no_screenshot(
    tmp_path: Path,
) -> None:
    run = heal(
        tmp_path,
        NO_TOOL,
        html=ANOTHER_LEFT,
        script=waters(),
        config=f"{BUDGETS}heal: {{ perception: vision_only }}\n",
    )

    assert run.asked() == []
    assert run.result.repairs[0].basis is not None
    assert run.result.repairs[0].basis.said == BY_ITS_ROW


def test_a_row_text_in_any_locator_at_any_level_ends_the_heal(tmp_path: Path) -> None:
    inside = {"css": "svg", "scope": in_row("sweet basil")}

    run = heal(
        tmp_path,
        NO_TOOL,
        html=ANOTHER_LEFT,
        script=waters(locators=({"css": "#basil"}, inside)),
    )

    assert run.asked() == []
    assert run.result.repairs[0].basis is not None
    assert run.result.repairs[0].basis.said == BY_ITS_ROW


def test_a_look_alike_uncovers_no_other_target(tmp_path: Path) -> None:
    # The tip's button is covered by a box of its own, and the rows aren't.
    covered = PAGE.replace(
        "Show the tip</button>",
        'Show the tip</button><i style="position: absolute; inset: 0 0 auto 0; '
        'height: 160px; background: white"></i>',
    )

    run = heal(
        tmp_path,
        picking("uncover", THAI),
        NO_TOOL,
        html=covered,
        script=waters(tip=True),
    )

    assert [drift.misses for drift in run.drifts] == [("not actionable",)]
    told = f"the element a heal clicks to uncover {TIP['semantic']}: {NOT_ALONE}"
    assert f"<results>\nuncover did not run: {told}\n</results>" in run.requests()[1]
    assert "holds_text" not in "".join(run.requests())
    assert presses(run.seen) == []
    assert run.document["outcome"] == "inconclusive"


# The page once the tip's button reads otherwise, each row's button with an id, so
# that a heal could write a locator for any of them.
RENAMED_TIP: Final = page(
    *(
        row(name, button=BUTTON.replace("<button", f'<button id="{own}"'))
        for name, own in ((THYME, "thyme"), (BASIL, "basil"), (THAI, "thai"))
    )
).replace("Show the tip", "Morning tip")


def tip_healed_onto(tmp_path: Path, name: str) -> Healed:
    """A run whose replay-safe click on the tip drifts, and is picked onto the
    button in the row of the plant `name`. The next step, a side effect, presses
    the sweet basil's, which it finds by the row's text."""
    return heal(
        tmp_path,
        picking("rebind", name),
        NO_TOOL,
        NO_POINT,
        html=RENAMED_TIP,
        script=waters(tip=True),
    )


def test_a_click_is_never_healed_onto_the_button_a_row_target_finds(
    tmp_path: Path,
) -> None:
    run = tip_healed_onto(tmp_path, BASIL)

    assert presses(run.seen) == []
    told = f"<results>\nrebind did not run: {OF_ANOTHER_CLICK}\n</results>"
    assert told in run.requests()[1]
    assert outcomes(run) == [(0, "completed"), (2, "drifted")]
    assert run.document["outcome"] == "inconclusive"


def test_the_gate_alone_refuses_the_button_a_row_target_finds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unchecked_by_the_healer(monkeypatch)

    run = tip_healed_onto(tmp_path, BASIL)

    assert presses(run.seen) == []
    assert outcomes(run) == [(0, "completed"), (2, "failed")]
    assert str(run.result.steps[-1].error) == OF_ANOTHER_CLICK
    assert lines(run.record, 2) == []


def test_a_click_is_healed_onto_the_same_button_in_a_row_no_step_presses(
    tmp_path: Path,
) -> None:
    run = tip_healed_onto(tmp_path, THAI)

    assert run.document["outcome"] == "drift_consistent"
    assert outcomes(run) == [(0, "completed"), (2, "completed"), (1, "completed")]
    assert presses(run.seen) == ["thai-basil", "sweet-basil"]
