"""Explore, strict replay and heal pick a radio or checkbox that is hidden
under its own label (#409; ADR-0025's #409 amendment): a script explored on the
fixture page names the control and replays through its label with one intent and
one pick, a heal rebinds to such a control or uncovers its label, a click a heal
inserts never goes through one, and a click nothing proves fails its step. Real
Chromium, scripted turns and no provider."""

import asyncio
import json
import re
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any, Final

import pytest
from aqa_core.compiled import ByCss, ByLabel, ByRole, CompiledScript, Target
from aqa_core.compiled import Click as CompiledClick
from aqa_core.config import ProjectConfig
from aqa_core.schema import AriaRole
from aqa_runner import heal
from aqa_runner.executor import replay
from aqa_runner.heal import Healing
from aqa_runner.healer import UNCOVER_INSTRUCTIONS
from aqa_runner.locator_generation import register_identity_engine
from aqa_runner.navigator import AssertCheck, Click, Finish
from aqa_runner.navigator_tools import Attempt, Finished
from aqa_runner.redaction import NO_SECRETS
from aqa_runner.repairs import Drift, Offer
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
        script=then_clicking("#words"),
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
    async def unchecked(*_: object, **__: object) -> None:
        return None

    monkeypatch.setattr(heal, "rebind_refusal", unchecked)

    run = rebound_to_what_a_later_step_presses(tmp_path)

    assert [seen for seen in run.seen if seen[1] == "/did/subscribe"] == []
    assert outcomes(run) == [(0, "completed"), (1, "failed")]
    assert str(run.result.steps[-1].error) == UNANCHORED
    assert lines(run.record) == []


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
