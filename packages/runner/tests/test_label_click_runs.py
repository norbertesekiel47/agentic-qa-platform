"""Explore, strict replay and heal pick a radio or checkbox that is hidden
under its own label (#409; ADR-0025's #409 amendment): a script explored on the
fixture page names the control and replays through its label with one intent and
one pick, a heal rebinds to such a control, unless another click of the script
finds it too, as for a shown one (#442), or a key the script presses may click it,
or uncovers its label, a click a heal inserts never goes through one, and a click
nothing proves fails its step. Real Chromium, scripted turns and no provider."""

import asyncio
import json
import re
from collections.abc import Iterator, Sequence
from functools import partial
from pathlib import Path
from typing import Any, Final

import pytest
from aqa_core.compiled import ByCss, ByLabel, ByRole, CompiledScript, Target
from aqa_core.compiled import Click as CompiledClick
from aqa_core.config import ProjectConfig
from aqa_core.schema import AriaRole
from aqa_runner import executor, heal
from aqa_runner.browser_session import BrowserSession
from aqa_runner.executor import replay
from aqa_runner.heal import Healing
from aqa_runner.healer import UNCOVER_INSTRUCTIONS
from aqa_runner.locator_generation import (
    TargetUses,
    register_identity_engine,
    seen_element,
    snapshot_elements,
)
from aqa_runner.navigator import AssertCheck, Click, Finish
from aqa_runner.navigator_tools import Attempt, Finished
from aqa_runner.redaction import NO_SECRETS
from aqa_runner.repairs import Drift, Judged, Offer, rebind_refusal
from aqa_runner.strict_replay import Replayed, StrictRun, strict_replay
from playwright.async_api import async_playwright

from packages.runner.tests import executor_fixtures as fx
from packages.runner.tests.drift_fixtures import order_spec
from packages.runner.tests.heal_fixtures import (
    BLOB,
    NO_POINT,
    NO_TOOL,
    Healed,
    healed,
    outcomes,
    rebinding,
    uncovering,
)
from packages.runner.tests.label_fixtures import (
    BY_CARD,
    EXPRESS,
    GIFT,
    KINDS,
    PAGE,
    UPDATES,
    Option,
    attributed,
)
from packages.runner.tests.navigator_fixtures import on_app, ref
from packages.runner.tests.pilot_pages import in_session, put
from packages.runner.tests.test_held_values import checking
from packages.runner.tests.test_navigator_checks import BY, COMPILED, refs

MEANING: Final = "the option the spec chooses"
CHOSEN: Final = "what the page says was chosen"
ONE_SECOND = ProjectConfig.model_validate({"budgets": {"resolve_seconds": 1}})
NOT_ACTIONABLE: Final = ("not actionable",) * 3
# A dialog over the whole page, whose button closes it.
DIALOG: Final = (
    '<div id="overlay" style="position: fixed; inset: 0"><div role="dialog" '
    'aria-label="Newsletter"><button onclick="document.querySelector(\'#overlay\')'
    '.remove()">No thanks</button></div></div>'
)


def says(option: Option) -> str:
    return f"{option.name} chosen"


def script(
    option: Option,
    *,
    side_effect: bool = False,
    action: dict[str, Any] | None = None,
) -> CompiledScript:
    """One step on `option`, a click unless `action` says otherwise, then what
    the page says was chosen, read."""
    basis = {"side_effect_basis": f"network: GET /did/{option.id}"}
    return fx.compiled(
        [
            {
                "seq": 1,
                "target": "option",
                "side_effect": side_effect,
                **(action or {"action": "click"}),
                **(basis if side_effect else {}),
            }
        ],
        targets={
            "option": {"semantic": MEANING, "locators": option.locators()},
            "chosen": {"semantic": CHOSEN, "locators": [{"css": "#chosen"}]},
        },
        assertions=[
            {
                "id": "a1",
                "expect_index": 0,
                "check": "text_in_target",
                "target": "chosen",
                "text": says(option),
            }
        ],
    )


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[fx.App]:
    monkeypatch.setitem(fx.PAGES, "options", PAGE)
    with fx.serving_app() as served:
        yield served


def replayed(
    app: fx.App, tmp_path: Path, compiled: CompiledScript, html: str = PAGE
) -> fx.Run:
    """`compiled` replayed on `html`, with every locator at every use."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(fx.PAGES, "options", html)
        patch.setattr(fx, "replay", partial(replay, every_locator=True))
        spec = fx.a_spec(tmp_path, ONE_SECOND, start_url="/page/options")
        return fx.run(app, tmp_path, compiled, config=ONE_SECOND, spec=spec)


def picks(seen: list[tuple[str, str]]) -> list[str]:
    """The paths of the requests a choice on the page sends, in order."""
    return [path for _, path in seen if path.startswith("/did/")]


def lines(record: Path, seq: int = 1) -> list[dict[str, Any]]:
    """The steps record's lines for the step `seq`."""
    return [line for line in fx.read_steps(record) if line["seq"] == seq]


def passed_with_one_pick(
    app: fx.App, run: fx.Run, option: Option, *, target: str, side_effect: bool
) -> None:
    """Check that `run` passed, the app saw one pick, and the click on `target`
    has one intent and one completion, with the fields a click always had."""
    step = run.result.steps[-1]
    assert (step.seq, step.outcome, step.misses) == (1, "completed", ())
    assert run.result.outcome == "passed"
    assert picks(app.seen) == [f"/did/{option.id}"]
    [intent, completed] = lines(run.record.path)
    assert intent == {
        "seq": 1,
        "state": "intent",
        "action": {"action": "click", "target": target},
        "side_effect": side_effect,
        "target_used": target,
    }
    assert completed == {
        "seq": 1,
        "state": "completed",
        "locator_used": 0,
        "settled": "idle",
    }


def role(option: Option) -> AriaRole:
    return "radio" if option.role == "radio" else "checkbox"


@pytest.mark.parametrize("option", [*KINDS, GIFT], ids=lambda option: option.id)
def test_a_hidden_option_is_explored_by_its_ref_then_replays(
    app: fx.App, tmp_path: Path, option: Option
) -> None:
    async def scenario(attempt: Attempt) -> tuple[str, Finished]:
        picked = await attempt.act(
            Click(ref=ref(attempt, option.role, option.name), meaning=MEANING)
        )
        await attempt.observe()
        [chosen] = refs(attempt, "- paragraph")
        await attempt.check(AssertCheck(check_id="a1", ref=chosen))
        return str(picked.text), await attempt.finish(Finish(steps=(1,)), lambda: BY)

    told, finished = on_app(
        app,
        tmp_path,
        scenario,
        page="/page/options",
        plan=checking(CHOSEN, text=says(option)),
    )

    assert "did not run" not in told, told
    assert finished.text == COMPILED
    assert finished.script is not None
    target = finished.script.targets["t1"]
    assert target == Target(
        semantic=MEANING,
        locators=(
            ByRole(role=role(option), name=option.name),
            ByLabel(label=option.name),
            ByCss(css=f"#{option.id}"),
            *target.locators[3:],
        ),
    )
    [step] = finished.script.steps
    assert step.model_dump(mode="json", exclude_none=True) == {
        "seq": 1,
        "action": "click",
        "target": "t1",
        "side_effect": True,
        "side_effect_basis": "no positive evidence that the step changes nothing",
        "satisfies": [],
    }
    assert picks(app.seen) == [f"/did/{option.id}"]

    app.seen.clear()
    run = replayed(app, tmp_path, finished.script)

    passed_with_one_pick(app, run, option, target="t1", side_effect=True)


@pytest.mark.parametrize(
    "option", [*KINDS, GIFT, UPDATES], ids=lambda option: option.id
)
def test_a_script_that_names_a_hidden_option_replays_through_its_label(
    app: fx.App, tmp_path: Path, option: Option
) -> None:
    run = replayed(app, tmp_path, script(option))

    passed_with_one_pick(app, run, option, target="option", side_effect=False)


def renamed(option: Option) -> str:
    """The page once the option's label reads otherwise."""
    return option.page(label=option.label.replace(option.name, "The new one"))


def options_spec_at(root: Path) -> Path:
    return order_spec(root, "The page says which option was chosen")


def heal_of(
    tmp_path: Path, option: Option, *moves: Any, side_effect: bool = False, html: str
) -> Healed:
    return healed(
        tmp_path,
        *moves,
        script=script(option, side_effect=side_effect),
        spec_at=options_spec_at,
        html=html,
    )


@pytest.mark.parametrize("side_effect", [False, True], ids=["replay-safe", "effect"])
@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_a_heal_rebinds_a_renamed_option_and_picks_it_through_its_label(
    tmp_path: Path, option: Option, side_effect: bool
) -> None:
    run = heal_of(
        tmp_path,
        option,
        rebinding(option.role, "The new one"),
        side_effect=side_effect,
        html=renamed(option),
    )

    assert run.document["outcome"] == "drift_consistent"
    assert outcomes(run) == [(0, "completed"), (1, "completed")]
    [repaired] = run.result.repairs
    assert repaired.problems == ()
    assert repaired.script is not None
    assert repaired.script.targets["option"].locators[:3] == (
        ByRole(role=role(option), name="The new one"),
        ByLabel(label="The new one"),
        ByCss(css=f"#{option.id}"),
    )
    assert picks(run.seen) == [f"/did/{option.id}"]
    assert [line["state"] for line in lines(run.record)] == ["intent", "completed"]


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_a_heal_uncovers_a_covered_label_and_then_picks_its_option(
    tmp_path: Path, option: Option
) -> None:
    run = heal_of(
        tmp_path, option, uncovering("button", "No thanks"), html=PAGE + DIALOG
    )

    assert [drift.misses for drift in run.drifts] == [NOT_ACTIONABLE]
    assert run.client.offered == [(("uncover",), None)]
    [system, _] = run.asked()[0]
    assert system.text == UNCOVER_INSTRUCTIONS
    assert run.document["outcome"] == "drift_consistent"
    assert outcomes(run) == [(0, "completed"), (2, "completed"), (1, "completed")]
    assert picks(run.seen) == [f"/did/{option.id}"]


# The newsletter's own control, hidden, and its label.
HIDDEN: Final = '<input class="visually-hidden" type="checkbox" id="subscribe">'
HIDDEN_BUTTON: Final = (
    '<button class="visually-hidden" type="button" role="checkbox" '
    'aria-checked="false" id="subscribe"></button>'
)
WORDS: Final = '<label class="choice" id="words" for="subscribe">Subscribe</label>'
STRONG: Final = WORDS.replace(">Subscribe<", '><strong id="strong">Subscribe</strong><')
WRAPPING: Final = f'<label class="choice" id="words">{HIDDEN}Subscribe</label>'
# Outside a details, Chromium passes a summary's click on to the label's control.
SUMMARY: Final = WORDS.replace(
    "</label>",
    '<summary id="more" style="position: absolute; right: 4px; top: 14px; '
    'width: 40px">more</summary></label>',
)
LATER: Final = '<button type="button" onclick="aside()">Later</button>'
# What sends the newsletter's request: a click on its control, or one on the
# card around its label, which also gets the click the label sends its control.
ON_CONTROL: Final = "subscribe.addEventListener('click', subscribed);"
ON_CARD: Final = (
    "card.addEventListener('click', (event) => "
    "{ if (event.target !== subscribe) subscribed(); });"
)


def newsletter(choice: str, sends: str = ON_CONTROL) -> str:
    """The options page under a dialog that holds `choice`. Its button moves the
    dialog into a corner, and so does what `sends` a request each time."""
    return (
        f'{PAGE}<div id="overlay" style="position: fixed; inset: 0; '
        'background: white"><div role="dialog" aria-label="Newsletter" '
        f'style="position: relative">{choice}</div></div><script>'
        "const aside = () => { Object.assign(overlay.style, "
        "{inset: 'auto 0 0 auto', width: '340px', height: '110px'}); };"
        "const subscribed = () => { fetch('/did/subscribe'); aside(); };"
        f"{sends}</script>"
    )


def carded(inside: str) -> str:
    return f'<div id="card" style="position: relative; width: 320px">{inside}</div>'


def then_clicking(css: str, option: Option = EXPRESS) -> CompiledScript:
    """The script that picks `option`, then clicks what `css` finds, as a side
    effect."""
    picking = script(option)
    clicked = Target.model_validate(
        {"semantic": "what the spec clicks next", "locators": [{"css": css}]}
    )
    click = CompiledClick(
        seq=2,
        action="click",
        target="next",
        side_effect=True,
        side_effect_basis="no positive evidence that the step changes nothing",
    )
    return picking.model_copy(
        update={
            "targets": {**picking.targets, "next": clicked},
            "steps": (*picking.steps, click),
        }
    )


def refused_then_later(
    tmp_path: Path, pick: tuple[str, str], why: str, *, css: str, html: str
) -> None:
    """Check that the heal refuses `pick` with `why`, then uncovers the option
    with the button "Later", on `html`, whose newsletter a committed side-effect
    step picks by clicking what `css` finds: the app gets that request once,
    from that step."""
    run = healed(
        tmp_path,
        uncovering(*pick),
        uncovering("button", "Later"),
        script=then_clicking(css),
        spec_at=options_spec_at,
        html=html,
    )

    assert picks(run.seen) == ["/did/express", "/did/subscribe"]
    assert f"<results>\n{why}\n</results>" in run.requests()[1]
    assert run.document["outcome"] == "drift_consistent"
    assert outcomes(run) == [(seq, "completed") for seq in (0, 3, 1, 2)]


def no_action_on(tag: str, tool: str = "uncover") -> str:
    """What the healer is told of a pick no action can use."""
    return (
        f"{tool} did not run: the element a heal clicks to uncover {MEANING}: "
        f"no locator of the grammar finds the {tag} element alone for an action"
    )


@pytest.mark.parametrize(
    ("css", "html"),
    [
        pytest.param("#words", newsletter(HIDDEN + WORDS + LATER), id="its-label"),
        pytest.param("#strong", newsletter(HIDDEN + STRONG + LATER), id="in-its-label"),
        pytest.param(
            "#card",
            newsletter(carded(HIDDEN + WORDS) + LATER),
            id="a-card-around-both",
        ),
        pytest.param(
            "#card",
            newsletter(carded(HIDDEN + WORDS) + LATER, ON_CARD),
            id="a-card-with-its-own-handler",
        ),
        pytest.param(
            "#card",
            newsletter(HIDDEN + carded(WORDS) + LATER, ON_CARD),
            id="a-card-around-its-label-only",
        ),
        pytest.param(
            "#card",
            newsletter(
                '<ul style="margin: 0; padding: 0; width: 320px"><li id="card" '
                f'style="position: relative">{HIDDEN}{WORDS}</li></ul>{LATER}'
            ),
            id="a-list-item-around-both",
        ),
        pytest.param(
            "#card",
            newsletter(carded(WRAPPING) + LATER),
            id="a-card-around-a-wrapping-label",
        ),
    ],
)
def test_a_hidden_control_is_no_pick_whatever_the_script_clicks(
    tmp_path: Path, css: str, html: str
) -> None:
    refused_then_later(
        tmp_path,
        ("checkbox", "Subscribe"),
        no_action_on("input"),
        css=css,
        html=html,
    )


def test_a_hidden_control_is_no_pick_when_the_script_clicks_its_labels_summary(
    tmp_path: Path,
) -> None:
    refused_then_later(
        tmp_path,
        ("checkbox", "Subscribe more"),
        no_action_on("input"),
        css="#more",
        html=newsletter(HIDDEN + SUMMARY + LATER),
    )


def test_a_hidden_button_with_the_role_is_no_pick_either(tmp_path: Path) -> None:
    refused_then_later(
        tmp_path,
        ("checkbox", "Subscribe"),
        no_action_on("button"),
        css="#words",
        html=newsletter(HIDDEN_BUTTON + WORDS + LATER),
    )


@pytest.mark.parametrize(
    ("choice", "pick"),
    [
        pytest.param(HIDDEN + WORDS, ("generic", "Subscribe"), id="the-label"),
        pytest.param(HIDDEN + STRONG, ("strong", "Subscribe"), id="in-the-label"),
        # Chromium gives this click to the button alone, and it is refused too.
        pytest.param(
            HIDDEN + WORDS.replace(">Subscribe<", ">Subscribe <button>?</button><"),
            ("button", "?"),
            id="a-button-in-the-label",
        ),
    ],
)
def test_a_label_of_a_control_the_script_clicks_is_no_pick(
    tmp_path: Path, choice: str, pick: tuple[str, str]
) -> None:
    refused_then_later(
        tmp_path,
        pick,
        "uncover did not run: this element is a label, or in one, whose control a "
        "target of the script already finds",
        css="#subscribe",
        html=newsletter(choice + LATER),
    )


def test_a_heal_uncovers_with_a_visible_label_and_never_its_hidden_control(
    tmp_path: Path,
) -> None:
    dismiss = (
        '<input class="visually-hidden" type="checkbox" id="dismiss" '
        "onchange=\"document.querySelector('#overlay').remove()\">"
        '<label class="choice" for="dismiss">Hide this</label>'
    )
    [button] = re.findall(r"<button.*</button>", DIALOG)

    run = heal_of(
        tmp_path,
        EXPRESS,
        uncovering("checkbox", "Hide this"),
        uncovering("generic", "Hide this"),
        html=PAGE + DIALOG.replace(button, dismiss),
    )

    assert f"<results>\n{no_action_on('input')}\n</results>" in run.requests()[1]
    assert run.document["outcome"] == "drift_consistent"
    assert outcomes(run) == [(0, "completed"), (2, "completed"), (1, "completed")]
    assert picks(run.seen) == [f"/did/{EXPRESS.id}"]


def test_a_drawers_closing_label_uncovers_a_step_before_its_opening_label(
    tmp_path: Path,
) -> None:
    # Both are labels of one hidden checkbox, which neither click names.
    drawer = (
        '<input class="visually-hidden" type="checkbox" id="drawer" checked>'
        '<label class="choice" id="opens" for="drawer">Menu</label>'
        '<div id="overlay" role="dialog" aria-label="Menu" style="position: fixed; '
        'inset: 0; background: white"><label class="choice" for="drawer">'
        "Close the menu</label></div>"
        "<style>#drawer:not(:checked) ~ #overlay { display: none }</style>"
    )

    run = healed(
        tmp_path,
        uncovering("generic", "Close the menu"),
        script=then_clicking("#opens"),
        spec_at=options_spec_at,
        html=PAGE + drawer,
    )

    assert run.document["outcome"] == "drift_consistent"
    assert outcomes(run) == [(seq, "completed") for seq in (0, 3, 1, 2)]
    assert picks(run.seen) == [f"/did/{EXPRESS.id}"]


def changing_once_healed(monkeypatch: pytest.MonkeyPatch, script: str) -> None:
    """Have the page run `script` once each repair has made its offer, before
    replay goes on with it."""
    repair = Healing.repair

    async def then_changed(healing: Healing, drift: Drift) -> Offer:
        offer = await repair(healing, drift)
        await drift.session.page.evaluate(script)
        return offer

    monkeypatch.setattr(Healing, "repair", then_changed)


# A shown checkbox that closes the dialog, and its label.
CLOSE: Final = (
    '<input type="checkbox" id="shut" onchange="aside()">'
    '<label class="choice" for="shut">Close</label>'
)


def test_an_inserted_click_never_goes_through_a_label_at_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    changing_once_healed(monkeypatch, "shut.className = 'visually-hidden'")

    run = healed(
        tmp_path,
        uncovering("checkbox", "Close"),
        NO_TOOL,
        script=then_clicking("#words"),
        spec_at=options_spec_at,
        html=newsletter(HIDDEN + WORDS + CLOSE.replace("aside()", "subscribed()")),
    )

    assert outcomes(run) == [(0, "completed"), (3, "drifted")]
    assert picks(run.seen) == []
    assert run.document["outcome"] == "inconclusive"


def test_an_inserted_click_is_never_rebound_to_a_hidden_control(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The checkbox the heal picked is another one by the time replay looks.
    changing_once_healed(
        monkeypatch,
        "for (const e of document.querySelectorAll('#shut, [for=shut]')) e.remove()",
    )

    run = healed(
        tmp_path,
        uncovering("checkbox", "Close"),
        rebinding("checkbox", "Subscribe"),
        NO_TOOL,
        NO_POINT,
        script=then_clicking("#chosen"),
        spec_at=options_spec_at,
        html=newsletter(HIDDEN + WORDS + CLOSE),
    )

    assert outcomes(run) == [(0, "completed"), (3, "drifted")]
    assert picks(run.seen) == []
    told = no_action_on("input", "rebind")
    assert f"<results>\n{told}\n</results>" in run.requests()[2]


def rebound_to_what_a_later_step_presses(tmp_path: Path) -> Healed:
    """A run whose replay-safe step on the gift wrap drifts, since the page has
    no such option any more, and is rebound to the newsletter's hidden checkbox.
    The next step, a committed side effect, clicks that checkbox's label, and
    each click on the checkbox writes."""
    writes = ON_CONTROL.replace(
        "subscribed", "() => fetch('/did/subscribe', { method: 'POST' })"
    )
    return healed(
        tmp_path,
        rebinding("checkbox", "Subscribe"),
        NO_TOOL,
        NO_POINT,
        script=then_clicking("#words", GIFT),
        spec_at=options_spec_at,
        html=PAGE.replace(GIFT.control + GIFT.label, "")
        + f"{HIDDEN}{WORDS}<script>{writes}</script>",
    )


UNANCHORED: Final = (
    "a repair rebound this step's target to an element no committed locator finds "
    "alone, so the step did not run"
)


def unchecked_by_the_healer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have the healer offer its pick unjudged, so replay's own gate, before the
    step's intent, is all that can refuse it."""

    async def unchecked(*_: object, **__: object) -> Judged:
        return Judged(None)

    monkeypatch.setattr(heal, "rebind_refusal", unchecked)


def test_a_step_is_never_rebound_to_a_hidden_control_a_later_step_presses(
    tmp_path: Path,
) -> None:
    run = rebound_to_what_a_later_step_presses(tmp_path)

    assert [seen for seen in run.seen if seen[1] == "/did/subscribe"] == []
    told = f"<results>\nrebind did not run: {UNANCHORED}\n</results>"
    assert told in run.requests()[1]
    assert outcomes(run) == [(0, "completed"), (1, "drifted")]
    assert run.document["outcome"] == "inconclusive"


def test_the_gate_refuses_that_rebind_from_a_repair_that_never_checked_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unchecked_by_the_healer(monkeypatch)

    run = rebound_to_what_a_later_step_presses(tmp_path)

    assert [seen for seen in run.seen if seen[1] == "/did/subscribe"] == []
    assert outcomes(run) == [(0, "completed"), (1, "failed")]
    assert str(run.result.steps[-1].error) == UNANCHORED
    assert lines(run.record) == []


# What the generator writes for a click on the gift wrap's hidden checkbox, the
# page's only `input` of its type: once that checkbox is gone, the last locator
# finds whichever other one is the only one left.
GENERATED: Final = [*GIFT.locators(), {"css": "input[type=checkbox]"}]
# The gift wrap's role and name, and what now finds the newsletter's checkbox.
STRAY: Final = [GIFT.locators()[0], {"css": "#card input"}]
STRAY_BUTTON: Final = [GIFT.locators()[0], {"css": "#card button"}]
# A group whose second radio was "No news", with the locators the generator
# writes for it, and is the newsletter's now, with the same id.
WEEKLY: Final = (
    '<input class="visually-hidden" type="radio" name="news" id="weekly">'
    '<label class="choice" id="near" for="weekly">Weekly</label>'
)
RADIO: Final = (
    '<input class="visually-hidden" type="radio" name="news" id="subscribe">'
    '<label class="choice" id="words" for="subscribe">Subscribe</label>'
)
NO_NEWS: Final = RADIO.replace("Subscribe", "No news")
GENERATED_RADIO: Final = [
    {"role": "radio", "name": "No news"},
    {"label": "No news"},
    {"css": "#subscribe"},
]
BY_WORDS: Final = [{"css": "#words"}]
SHOWN: Final = '<input type="checkbox" id="subscribe">'
# Its label shows a tick in it once the choice is picked.
TICKED: Final = attributed(HIDDEN, 'onclick="tick.hidden = false"') + WORDS.replace(
    "</label>", ' <strong id="tick" hidden>Chosen</strong></label>'
)
# A checkbox made of a button, whose mark is drawn outside its box, or over its
# label.
MARKED: Final = (
    HIDDEN_BUTTON.replace(' class="visually-hidden"', "").replace(
        "></button>",
        ' style="position: absolute; STYLE; padding: 0; border: 0; background: none">'
        '<span id="mark" style="position: absolute; right: MARGIN; top: 14px; '
        'width: 20px; height: 20px; background: navy; z-index: 2"></span></button>',
    )
    + WORDS
)
MARK_OUTSIDE: Final = MARKED.replace(
    "STYLE", "width: 1px; height: 1px; margin: -1px"
).replace("MARGIN", "-340px")
MARK_OVER: Final = MARKED.replace("STYLE", "inset: 0").replace("MARGIN", "8px")
# That checkbox alone in a box whose middle is the mark outside it, under a label
# beside that mark, and a checkbox beside a box that holds its label alone.
BOXED: Final = (
    '<div id="box" style="position: relative; width: 660px; height: 46px">'
    + MARK_OUTSIDE.replace(
        WORDS, "</div>" + attributed(WORDS, 'style="margin-top: -46px"')
    )
)
BOXED_LABEL: Final = f'{HIDDEN}<div id="box">{WORDS}</div>'
# The newsletter's choice in a shadow root, whose label shows the card's text.
STYLES: Final = PAGE[PAGE.index("<style>") : PAGE.index("</style>")] + "</style>"
SHADOWED: Final = (
    f'<template shadowrootmode="open">{STYLES}{HIDDEN}'
    '<label class="choice" id="words" for="subscribe"><slot></slot></label>'
    '</template><strong id="strong">Subscribe</strong>'
)


@pytest.mark.parametrize(
    ("html", "option", "locators"),
    [
        pytest.param(PAGE, (GIFT.role, GIFT.name), GENERATED, id="its-type-alone"),
        pytest.param(
            PAGE + carded(WEEKLY + NO_NEWS),
            ("radio", "No news"),
            GENERATED_RADIO,
            id="an-id-used-again",
        ),
    ],
)
def test_the_generator_writes_a_locator_that_can_find_another_control(
    html: str, option: tuple[str, str], locators: list[dict[str, str]]
) -> None:
    async def scenario(session: BrowserSession) -> Target:
        await put(session, html)
        snapshot = await session.snapshot()
        [picked] = [
            each
            for each, named in snapshot_elements(snapshot).items()
            if named == option
        ]
        uses = TargetUses(MEANING, checks_text=False)
        seen = await seen_element(session, snapshot, picked)
        added = await uses.add(session.page, seen, "click")
        return uses.targets[added]

    assert in_session(scenario) == Target.model_validate(
        {"semantic": MEANING, "locators": locators}
    )


def two_clicks(
    own: Sequence[dict[str, str]],
    other: Sequence[dict[str, str]] = BY_WORDS,
    *,
    effect: bool = False,
    other_first: bool = False,
) -> CompiledScript:
    """The script that clicks the gift wrap, which `own` finds, then, as a side
    effect, the newsletter's choice, which `other` finds, or that one first."""
    basis = "network: POST /did/subscribe"
    gift = {"target": "option", "side_effect": effect}
    clicks = [gift, {"target": "next", "side_effect": True}]
    return fx.compiled(
        [
            {
                "seq": seq,
                "action": "click",
                **click,
                **({"side_effect_basis": basis} if click["side_effect"] else {}),
            }
            for seq, click in enumerate(clicks[::-1] if other_first else clicks, 1)
        ],
        targets={
            "option": {"semantic": MEANING, "locators": own},
            "next": {"semantic": "the newsletter's choice", "locators": other},
        },
    )


def twice_through_one_target() -> CompiledScript:
    """The script whose two clicks share the gift wrap's target."""
    script = two_clicks(GENERATED)
    steps = [step.model_copy(update={"target": "option"}) for step in script.steps]
    targets = {"option": script.targets["option"]}
    return script.model_copy(update={"steps": tuple(steps), "targets": targets})


def once_only_the_newsletter_is_left(
    tmp_path: Path, script: CompiledScript, choice: str, role: str = "checkbox"
) -> Healed:
    """`script` healed on a page with no gift wrap any more, where every rebind
    picks the control of `choice`, which has `role`, and each click on that
    control writes."""
    return healed(
        tmp_path,
        rebinding(role, "Subscribe"),
        rebinding(role, "Subscribe"),
        NO_TOOL,
        NO_POINT,
        script=script,
        spec_at=options_spec_at,
        html=PAGE.replace(GIFT.control + GIFT.label, "")
        + f"{carded(choice)}<script>(card.shadowRoot ?? document)"
        ".querySelector('#subscribe').addEventListener('click', "
        "() => fetch('/did/subscribe', { method: 'POST' }));</script>",
    )


def writes(run: Healed) -> int:
    return run.seen.count(("POST", "/did/subscribe"))


ANOTHERS: Final = (
    "a repair rebound this step's target to a hidden control that another click of "
    "the script finds too, so the step did not run"
)
# Scripts that press the newsletter's hidden checkbox once more than they were
# compiled to, when the gift wrap's click is rebound to it; what the page holds;
# and the writes sent before that click.
PRESSED_AGAIN: Final = [
    pytest.param(two_clicks(GENERATED), HIDDEN + WORDS, 0, id="as-generated"),
    pytest.param(two_clicks(STRAY), HIDDEN + WORDS, 0, id="its-label"),
    pytest.param(
        two_clicks(STRAY, effect=True), HIDDEN + WORDS, 0, id="from-a-side-effect"
    ),
    pytest.param(
        two_clicks(STRAY, [{"css": "#card"}]), HIDDEN + WORDS, 0, id="a-card-around"
    ),
    pytest.param(
        two_clicks(STRAY, [{"css": "#subscribe"}]), HIDDEN + WORDS, 0, id="the-control"
    ),
    pytest.param(
        two_clicks(STRAY, [{"css": "#strong"}]), HIDDEN + STRONG, 0, id="in-its-label"
    ),
    pytest.param(
        two_clicks(STRAY, [{"css": "#tick"}]), TICKED, 0, id="in-its-label-once-picked"
    ),
    pytest.param(
        two_clicks(STRAY, [{"css": "#card"}]), SHADOWED, 0, id="a-shadow-host-around"
    ),
    pytest.param(
        two_clicks(STRAY, [{"css": "#strong"}]), SHADOWED, 0, id="slotted-in-its-label"
    ),
    pytest.param(
        two_clicks(STRAY_BUTTON, [{"css": "#mark"}]),
        MARK_OUTSIDE,
        0,
        id="in-the-control-outside-its-box",
    ),
    pytest.param(
        two_clicks(STRAY_BUTTON, [{"css": "#mark"}]),
        MARK_OVER,
        0,
        id="in-the-control-over-its-label",
    ),
    pytest.param(
        two_clicks(STRAY_BUTTON, [{"css": "#box"}]),
        BOXED,
        0,
        id="a-box-around-the-control-alone",
    ),
    pytest.param(
        two_clicks(STRAY, [{"css": "#box"}]),
        BOXED_LABEL,
        0,
        id="a-box-around-its-label-alone",
    ),
    pytest.param(
        two_clicks(STRAY, other_first=True), HIDDEN + WORDS, 1, id="already-pressed"
    ),
    pytest.param(
        two_clicks(
            STRAY, [{"role": "checkbox", "name": "Newsletter"}, {"css": "#subscribe"}]
        ),
        HIDDEN + WORDS,
        0,
        id="the-other-drifted-too",
    ),
    pytest.param(
        twice_through_one_target(), HIDDEN + WORDS, 0, id="through-one-target"
    ),
]


@pytest.mark.parametrize(("script", "choice", "before"), PRESSED_AGAIN)
def test_a_step_is_never_healed_onto_a_hidden_control_another_click_finds(
    tmp_path: Path, script: CompiledScript, choice: str, before: int
) -> None:
    run = once_only_the_newsletter_is_left(tmp_path, script, choice)

    assert writes(run) == before
    told = f"<results>\nrebind did not run: {ANOTHERS}\n</results>"
    assert told in run.requests()[1]
    assert outcomes(run) == [
        *((seq, "completed") for seq in range(before + 1)),
        (before + 1, "drifted"),
    ]
    assert run.document["outcome"] == "inconclusive"


@pytest.mark.parametrize(("script", "choice", "before"), PRESSED_AGAIN)
def test_the_gate_alone_refuses_a_hidden_control_another_click_finds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    script: CompiledScript,
    choice: str,
    before: int,
) -> None:
    unchecked_by_the_healer(monkeypatch)

    run = once_only_the_newsletter_is_left(tmp_path, script, choice)

    assert writes(run) == before
    assert outcomes(run) == [
        *((seq, "completed") for seq in range(before + 1)),
        (before + 1, "failed"),
    ]
    assert str(run.result.steps[-1].error) == ANOTHERS
    assert lines(run.record, before + 1) == []


# What takes the focus to the newsletter's checkbox, the next field, or to its
# group, without a click on it.
TO_THE_CHECKBOX: Final = (
    {"action": "fill", "target": "near", "value": "ada@example.test"},
    {"action": "press", "key": "Tab"},
)
TO_THE_GROUP: Final = ({"action": "click", "target": "near"},)
EMAIL: Final = '<input id="near" type="email" aria-label="Email">'


def with_a_key(
    own: Sequence[dict[str, str]],
    key: str,
    reached: Sequence[dict[str, str]] = TO_THE_CHECKBOX,
    *,
    key_first: bool = False,
) -> CompiledScript:
    """The script that clicks the option `own` finds, then, once `reached` took
    the focus there, presses `key` as a side effect, or those first."""
    click: dict[str, Any] = {"action": "click", "target": "option"}
    pressed: list[dict[str, Any]] = [
        *reached,
        {
            "action": "press",
            "key": key,
            "side_effect": True,
            "side_effect_basis": "network: POST /did/subscribe",
        },
    ]
    steps = [*pressed, click] if key_first else [click, *pressed]
    return fx.compiled(
        [
            {"seq": seq, "side_effect": False, **step}
            for seq, step in enumerate(steps, 1)
        ],
        targets={
            "option": {"semantic": MEANING, "locators": own},
            "near": {
                "semantic": "what comes before the newsletter",
                "locators": [{"css": "#near"}],
            },
        },
    )


A_KEYS: Final = (
    "a repair rebound this step's target to a hidden control that a key the script "
    "presses may click, so the step did not run"
)
# As above, but for a key the script presses: what the page holds, its control's
# role, the writes sent before the option's click, and that click's step.
PRESSED_BY_A_KEY: Final = [
    pytest.param(
        with_a_key(GENERATED, "Space"),
        (EMAIL + HIDDEN + WORDS, "checkbox"),
        (0, 1),
        id="space-as-generated",
    ),
    pytest.param(
        with_a_key(GENERATED_RADIO, "ArrowDown", TO_THE_GROUP),
        (WEEKLY + RADIO, "radio"),
        (0, 1),
        id="an-arrow-in-its-group-as-generated",
    ),
    pytest.param(
        with_a_key(GENERATED, "Space", key_first=True),
        (EMAIL + HIDDEN + WORDS, "checkbox"),
        (1, 4),
        id="already-pressed",
    ),
    pytest.param(
        with_a_key(STRAY_BUTTON, "Enter"),
        (EMAIL + HIDDEN_BUTTON + WORDS, "checkbox"),
        (0, 1),
        id="enter-on-a-button",
    ),
    # An access key doesn't fire through Playwright, so the page has a shortcut.
    pytest.param(
        with_a_key(GENERATED, "Alt+s"),
        (
            EMAIL
            + attributed(
                HIDDEN,
                "onkeydown=\"if (event.altKey && event.code === 'KeyS') click()\"",
            )
            + WORDS,
            "checkbox",
        ),
        (0, 1),
        id="a-key-with-alt",
    ),
]


@pytest.mark.parametrize(("script", "choice", "at"), PRESSED_BY_A_KEY)
def test_a_step_is_never_healed_onto_a_hidden_control_a_key_may_click(
    tmp_path: Path,
    script: CompiledScript,
    choice: tuple[str, str],
    at: tuple[int, int],
) -> None:
    run = once_only_the_newsletter_is_left(tmp_path, script, *choice)

    before, own = at
    assert writes(run) == before
    told = f"<results>\nrebind did not run: {A_KEYS}\n</results>"
    assert told in run.requests()[1]
    assert outcomes(run) == [
        *((seq, "completed") for seq in range(own)),
        (own, "drifted"),
    ]
    assert run.document["outcome"] == "inconclusive"


@pytest.mark.parametrize(("script", "choice", "at"), PRESSED_BY_A_KEY)
def test_the_gate_alone_refuses_a_hidden_control_a_key_may_click(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    script: CompiledScript,
    choice: tuple[str, str],
    at: tuple[int, int],
) -> None:
    unchecked_by_the_healer(monkeypatch)

    run = once_only_the_newsletter_is_left(tmp_path, script, *choice)

    before, own = at
    assert writes(run) == before
    assert outcomes(run) == [
        *((seq, "completed") for seq in range(own)),
        (own, "failed"),
    ]
    assert str(run.result.steps[-1].error) == A_KEYS
    assert lines(run.record, own) == []


def test_a_script_that_picks_a_hidden_checkbox_with_a_key_replays(
    tmp_path: Path,
) -> None:
    # The page as recorded: the gift wrap shows the newsletter.
    shows = (
        f"<div id='card'></div><script>gift.addEventListener('change', () => {{"
        f"card.innerHTML = `{EMAIL + HIDDEN + WORDS}`;"
        "subscribe.addEventListener('click', "
        "() => fetch('/did/subscribe', { method: 'POST' })); });</script>"
    )

    run = healed(
        tmp_path,
        script=with_a_key(GENERATED, "Space"),
        spec_at=options_spec_at,
        html=PAGE + shows,
    )

    assert run.drifts == []
    assert outcomes(run) == [(seq, "completed") for seq in range(5)]
    assert writes(run) == 1


def test_a_renamed_radio_is_healed_in_a_script_that_searches_with_enter(
    tmp_path: Path,
) -> None:
    search = (
        "<form onsubmit=\"event.preventDefault(); fetch('/did/search')\">"
        '<input id="near" type="search" aria-label="Search"></form>'
    )
    searching = with_a_key(
        EXPRESS.locators(),
        "Enter",
        [
            {"action": "press", "key": "Tab"},
            {"action": "fill", "target": "near", "value": "bee"},
            {"action": "press", "key": "s"},
        ],
    )

    run = healed(
        tmp_path,
        rebinding("radio", "The new one"),
        script=searching,
        spec_at=options_spec_at,
        html=renamed(EXPRESS) + search,
    )

    assert outcomes(run) == [(seq, "completed") for seq in range(6)]
    assert picks(run.seen) == ["/did/express", "/did/search"]
    [repaired] = run.result.repairs
    assert repaired.problems == ()


OF_ANOTHER_CLICK: Final = (
    "a repair rebound this step's target to an element whose click may press what "
    "another click of the script presses, so the step did not run"
)
# As `PRESSED_AGAIN`, for the newsletter's checkbox shown.
PRESSED_AGAIN_SHOWN: Final = [
    pytest.param(two_clicks(GENERATED), id="as-generated"),
    pytest.param(two_clicks(STRAY), id="its-label"),
    pytest.param(two_clicks(STRAY, effect=True), id="from-a-side-effect"),
]


@pytest.mark.parametrize("script", PRESSED_AGAIN_SHOWN)
def test_a_step_is_never_healed_onto_a_shown_control_another_click_finds(
    tmp_path: Path, script: CompiledScript
) -> None:
    run = once_only_the_newsletter_is_left(tmp_path, script, SHOWN + WORDS)

    assert writes(run) == 0
    told = f"<results>\nrebind did not run: {OF_ANOTHER_CLICK}\n</results>"
    assert told in run.requests()[1]
    assert outcomes(run) == [(0, "completed"), (1, "drifted")]
    assert run.document["outcome"] == "inconclusive"


@pytest.mark.parametrize("script", PRESSED_AGAIN_SHOWN)
def test_the_gate_alone_refuses_a_shown_control_another_click_finds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: CompiledScript
) -> None:
    unchecked_by_the_healer(monkeypatch)

    run = once_only_the_newsletter_is_left(tmp_path, script, SHOWN + WORDS)

    assert writes(run) == 0
    assert outcomes(run) == [(0, "completed"), (1, "failed")]
    assert str(run.result.steps[-1].error) == OF_ANOTHER_CLICK
    assert lines(run.record) == []


def test_a_renamed_radio_is_healed_between_clicks_on_its_siblings(
    tmp_path: Path,
) -> None:
    names = {
        "standard": "Standard delivery",
        "express": EXPRESS.name,
        "collect": "Collect in store",
    }
    group = fx.compiled(
        [
            {"seq": seq, "action": "click", "target": each, "side_effect": False}
            for seq, each in enumerate(names, 1)
        ],
        targets={
            each: {
                "semantic": f"the option {each}",
                "locators": [
                    {"role": "radio", "name": name},
                    {"label": name},
                    {"css": f"#{each}"},
                ],
            }
            for each, name in names.items()
        },
    )

    run = healed(
        tmp_path,
        rebinding("radio", "The new one"),
        script=group,
        spec_at=options_spec_at,
        html=renamed(EXPRESS),
    )

    assert outcomes(run) == [(seq, "completed") for seq in range(4)]
    assert picks(run.seen) == [f"/did/{each}" for each in names]
    [repaired] = run.result.repairs
    assert repaired.problems == ()


def test_a_control_hidden_after_the_gate_is_never_pressed_through_its_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def then_hidden(session: BrowserSession, *args: Any, **looked: Any) -> Judged:
        judged = await rebind_refusal(session, *args, **looked)
        await session.page.evaluate("subscribe.className = 'visually-hidden'")
        return judged

    monkeypatch.setattr(executor, "rebind_refusal", then_hidden)

    run = once_only_the_newsletter_is_left(
        tmp_path, two_clicks(GIFT.locators(), [{"css": "#chosen"}]), SHOWN + WORDS
    )

    assert writes(run) == 0
    assert outcomes(run) == [(0, "completed"), (1, "failed")]
    assert [line["state"] for line in lines(run.record)] == ["intent"]


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_a_covered_label_is_drift_in_a_replay_that_never_heals(
    app: fx.App, tmp_path: Path, option: Option
) -> None:
    run = replayed(app, tmp_path, script(option), PAGE + DIALOG)

    step = run.result.steps[-1]
    assert (step.seq, step.outcome, step.misses) == (1, "drifted", NOT_ACTIONABLE)
    assert lines(run.record.path) == []
    assert picks(app.seen) == []


def test_aqa_replay_ends_inconclusive_on_a_covered_label(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(fx.PAGES, "options", PAGE + DIALOG)
    spec = fx.a_spec(tmp_path, ONE_SECOND, start_url="/page/options")
    committed = fx.for_spec(script(EXPRESS), spec)
    run = StrictRun(spec.path.parent, spec, ONE_SECOND, app.origin, committed, {}, BLOB)

    async def scenario() -> Replayed:
        async with async_playwright() as playwright:
            await register_identity_engine(playwright)
            return await strict_replay(run, playwright, NO_SECRETS)

    ended = asyncio.run(scenario())

    assert (ended.outcome, ended.document["exit_code"]) == ("inconclusive", 3)
    assert picks(app.seen) == []


@pytest.mark.parametrize("option", KINDS, ids=lambda option: option.id)
def test_a_click_nothing_proves_fails_its_step_with_the_intent_unresolved(
    app: fx.App, tmp_path: Path, option: Option
) -> None:
    stopped = attributed(option.label, 'onclick="event.preventDefault()"')

    run = replayed(app, tmp_path, script(option), option.page(label=stopped))

    step = run.result.steps[-1]
    assert (step.seq, step.outcome) == (1, "failed")
    assert str(step.error) == (
        "Error: click: the click on the control's label didn't reach the control"
    )
    assert run.result.outcome == "errored"
    assert [line["state"] for line in lines(run.record.path)] == ["intent"]
    assert picks(app.seen) == []


def test_a_page_that_stops_answering_as_it_is_picked_fails_the_step(
    app: fx.App, tmp_path: Path
) -> None:
    html = EXPRESS.page(control=attributed(EXPRESS.control, 'onchange="for (;;) {}"'))

    run = replayed(app, tmp_path, script(EXPRESS), html)

    step = run.result.steps[-1]
    assert (step.seq, step.outcome) == (1, "failed")
    assert [line["state"] for line in lines(run.record.path)] == ["intent"]


@pytest.mark.parametrize(
    "action",
    [{"action": "fill", "value": "on"}, {"action": "select", "option": "on"}],
    ids=lambda action: action["action"],
)
def test_a_fill_or_a_select_that_finds_a_hidden_checkbox_stays_drift(
    app: fx.App, tmp_path: Path, action: dict[str, Any]
) -> None:
    run = replayed(app, tmp_path, script(GIFT, action=action))

    step = run.result.steps[-1]
    assert (step.seq, step.outcome, step.misses) == (1, "drifted", NOT_ACTIONABLE)
    assert lines(run.record.path) == []


def test_a_hidden_options_visibility_check_still_fails(
    app: fx.App, tmp_path: Path
) -> None:
    # A person sees the label and not the control, which the check reads.
    seen = json.loads(script(BY_CARD).model_dump_json())
    seen["steps"] = []
    seen["targets"] = {"option": seen["targets"]["option"]}
    seen["targets"]["option"]["locators"] = [{"css": f"#{BY_CARD.id}"}]
    seen["assertions"] = [
        {
            "id": "a1",
            "expect_index": 0,
            "check": "visible_unoccluded",
            "target": "option",
            "min_size_px": [1, 1],
            "in_viewport": True,
        }
    ]

    run = replayed(app, tmp_path, CompiledScript.model_validate_json(json.dumps(seen)))

    assert [each.outcome for each in run.result.assertions] == ["failed"]
