"""A click a repair rebinds is refused when it may press what another click of
the script presses, or what a key the script presses may click (#442; ADR-0025's
#442 amendment): through the healer, which is told why in its next request, and
through replay's gate alone, before the step's intent, so the app gets no `POST`
from it. What the rule must still heal has a test for each kind of element: a
read of the page that throws refuses too, so only a heal shows that the rule
works. What the rule costs in right heals, and what it leaves, each have one too.
Real Chromium on pages of our own, with scripted turns and no provider."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

import pytest
from aqa_core.compiled import CompiledScript, Target
from aqa_runner import executor, repairs
from aqa_runner.locators import Resolved, Unresolved, resolve
from playwright.async_api import Page

from packages.runner.tests import executor_fixtures as fx
from packages.runner.tests.executor_fixtures import by_role
from packages.runner.tests.explore_graph_fixtures import Move, tool
from packages.runner.tests.heal_fixtures import (
    NO_POINT,
    NO_TOOL,
    Healed,
    healed,
    outcomes,
    rebinding,
    uncovering,
)
from packages.runner.tests.test_label_click_runs import (
    CLOSE,
    OF_ANOTHER_CLICK,
    ON_CONTROL,
    SHOWN,
    STYLES,
    WORDS,
    changing_once_healed,
    lines,
    newsletter,
    options_spec_at,
    then_clicking,
    unchecked_by_the_healer,
)
from packages.runner.tests.test_replay_repair_gate import GOES_BUSY

OF_A_KEY: Final = (
    "a repair rebound this step's target to an element whose click may press what a "
    "key the script presses may click, so the step did not run"
)
# Each element with `data-sends` sends the app a `POST` named by it at each click
# it gets, one that bubbled up to it included.
SENDS: Final = (
    "<script>for (const e of document.querySelectorAll('[data-sends]')) "
    "e.addEventListener('click', () => "
    "fetch('/did/' + e.dataset.sends, { method: 'POST' }));</script>"
)


def css(selector: str) -> dict[str, Any]:
    return {"css": selector}


def click(target: str, *, effect: bool = False) -> dict[str, Any]:
    return {"action": "click", "target": target, "side_effect": effect}


def press(key: str, *, effect: bool = False) -> dict[str, Any]:
    return {"action": "press", "key": key, "side_effect": effect}


def script(
    *steps: dict[str, Any], **targets: Sequence[dict[str, Any]]
) -> CompiledScript:
    """The script of `steps`, in order from seq 1, through `targets`, each named
    with its locators."""
    basis = {"side_effect_basis": "network: POST /did/it"}
    return fx.compiled(
        [
            {"seq": seq, **step, **(basis if step["side_effect"] else {})}
            for seq, step in enumerate(steps, 1)
        ],
        targets={
            name: {"semantic": f"what {name} is", "locators": locators}
            for name, locators in targets.items()
        },
    )


def then_the_other(
    own: Sequence[dict[str, Any]], other: Sequence[dict[str, Any]]
) -> CompiledScript:
    """The script whose replay-safe click, through `own`, comes before a
    side-effect click through `other`."""
    return script(click("own"), click("other", effect=True), own=own, other=other)


def picking_the_first_box(role: str = "generic") -> Move:
    """A move that picks the first element the request's snapshot gives `role`
    and no name: a box around others."""

    def args(messages: Sequence[Any]) -> dict[str, object]:
        found = re.search(rf"- {role} \[ref=(e\d+)\]", messages[-1].text)
        assert found is not None, messages[-1].text
        return {"ref": found[1], "confidence": 0.9, "rationale": "it fits"}

    return tool("rebind", args)


def picking_the_pointed(name: str) -> Move:
    """A move that picks the element whose cursor is a pointer and whose text is
    `name`, which the snapshot writes otherwise than `rebinding` reads it."""

    def args(messages: Sequence[Any]) -> dict[str, object]:
        line = rf"\[ref=(e\d+)\] \[cursor=pointer\]:? ?{re.escape(name)}"
        found = re.search(line, messages[-1].text)
        assert found is not None, messages[-1].text
        return {"ref": found[1], "confidence": 0.9, "rationale": "it fits"}

    return tool("rebind", args)


@dataclass(frozen=True)
class Case:
    """A run that drifts: what its page holds, its script, and what the scripted
    model picks, a move for each time it is asked. A refused run says which step
    is, each `POST` the app got before it, by its name, and why."""

    html: str
    script: CompiledScript
    picks: tuple[Move, ...]
    at: int = 1
    sent: tuple[str, ...] = ()
    why: str = OF_ANOTHER_CLICK


def run_of(tmp_path: Path, case: Case) -> Healed:
    return healed(
        tmp_path,
        *case.picks,
        NO_TOOL,
        NO_POINT,
        script=case.script,
        spec_at=options_spec_at,
        html=f"{STYLES}<main><h1>Page</h1>{case.html}</main>{SENDS}",
    )


def sent(run: Healed) -> list[str]:
    """What each `POST` the app got is named, in order."""
    return [path.removeprefix("/did/") for method, path in run.seen if method == "POST"]


def refused_by_the_healer(tmp_path: Path, case: Case) -> None:
    """Check that the healer refuses what `case` picks for its refused step, says
    why in its next request, and the step stays drifted, with nothing sent for it."""
    run = run_of(tmp_path, case)

    assert sent(run) == list(case.sent)
    told = f"<results>\nrebind did not run: {case.why}\n</results>"
    assert told in run.requests()[len(run.drifts)]
    assert outcomes(run) == [
        *((seq, "completed") for seq in range(case.at)),
        (case.at, "drifted"),
    ]
    assert run.document["outcome"] == "inconclusive"


def refused_by_the_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: Case
) -> None:
    """Check that replay's gate alone, once the healer offers each of `case`'s picks
    unjudged, fails its refused step with no intent, and nothing is sent for it."""
    unchecked_by_the_healer(monkeypatch)

    run = run_of(tmp_path, case)

    assert sent(run) == list(case.sent)
    assert outcomes(run) == [
        *((seq, "completed") for seq in range(case.at)),
        (case.at, "failed"),
    ]
    assert str(run.result.steps[-1].error) == case.why
    assert lines(run.record, case.at) == []
    assert run.document["outcome"] == "inconclusive"


def still_healed(tmp_path: Path, case: Case) -> None:
    """Check that every step of `case` ran, each heal was taken, and the app got
    what `case` says, which is what the script was compiled to send."""
    run = run_of(tmp_path, case)

    assert run.result.repairs
    assert [repaired.problems for repaired in run.result.repairs] == [
        () for _ in case.picks
    ]
    assert {outcome for _, outcome in outcomes(run)} == {"completed"}
    assert len(run.result.steps) == len(case.script.steps) + 1
    assert run.document["outcome"] == "drift_consistent"
    assert sent(run) == list(case.sent)


# The locators of a target whose element is gone: with a role, and with none, for
# a pick that has no role of its own, such as a label or a `div`.
GONE: Final = [by_role("button", "Show more"), css("#more")]
OLD: Final = [css("#old")]
BUY: Final = '<button type="button" id="buy" data-sends="buy">Buy now</button>'
BY_BUY: Final = [css("#buy")]
BUY_LINK: Final = '<a id="buy" href="#x" data-sends="buy">Buy now</a>'
BUY_IN_A_LINK: Final = BUY_LINK.replace("Buy now", "<strong>Buy now</strong>")
BUY_IN_A_CARD: Final = (
    '<div id="card" style="width: 190px; padding: 4px" data-sends="card">Plan'
    + BUY.replace(">", ' style="width: 180px; height: 60px">', 1)
    + "</div>"
)
BUY_IN_A_SHADOW: Final = (
    '<div id="host" style="display: inline-block">'
    '<template shadowrootmode="open"><button type="button" '
    "onclick=\"fetch('/did/buy', { method: 'POST' })\">Buy now</button>"
    "</template></div>"
)
# The newsletter's checkbox, shown and hidden, its label, and that label in a card.
NEWS: Final = '<input type="checkbox" id="news" data-sends="news">'
HIDDEN_NEWS: Final = NEWS.replace("<input", '<input class="visually-hidden"')
NEWS_LABEL: Final = '<label class="choice" id="words" for="news">Subscribe</label>'
NEWS_LABEL_IN_A_CARD: Final = (
    '<div id="card" style="cursor: pointer; width: 320px">'
    + NEWS_LABEL.replace("<label", '<label style="cursor: default"')
    + "</div>"
)
NEWS_IN_A_CARD: Final = (
    '<div id="card" style="cursor: pointer; width: 200px; padding: 8px" '
    f'data-sends="card">Pick {NEWS}</div>'
)
SIZES: Final = (
    '<label id="sized" for="size">Size</label><select id="size" data-sends="size">'
    "<option>S</option></select>"
)
EMAIL: Final = '<input id="email" aria-label="Email">'
BY_EMAIL: Final = [css("#email")]
FILL: Final = {
    "action": "fill",
    "target": "email",
    "value": "ada",
    "side_effect": False,
}
# A form that sends the app a `POST` when it is submitted, by its button or by
# Enter in its field.
FORM: Final = (
    "<form onsubmit=\"event.preventDefault(); fetch('/did/send', "
    f"{{ method: 'POST' }})\">{EMAIL}<button>Send</button></form>"
)
# Controls with two parts, each of which takes a click on the control.
PHOTO: Final = (
    '<img alt="Photo" width="40" height="40" '
    'src="data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==">'
)
BUY_WITH_PARTS: Final = (
    f'<button type="button" data-sends="buy">{PHOTO} '
    '<span id="caption">Buy now</span></button>'
)
MUG: Final = f'<a href="#mug" data-sends="mug">{PHOTO}<h2>Blue mug</h2></a>'
ARTICLE: Final = (
    '<a href="#read" data-sends="read"><h2>Flaky tests</h2><p>Treat them so</p></a>'
)
ROLE_BUTTON_WITH_PARTS: Final = (
    '<div role="button" tabindex="0" data-sends="buy"><b id="caption">Buy now</b>'
    "<p>Treat them so</p></div>"
)
SHADOW_BUTTON_WITH_PARTS: Final = (
    '<div id="host"><template shadowrootmode="open"><button type="button" '
    "onclick=\"fetch('/did/buy', { method: 'POST' })\"><slot></slot></button>"
    '</template><b id="caption">Buy now</b><p>Treat them so</p></div>'
)
BY_CAPTION: Final = [css("#caption")]
PICKS_THE_PHOTO: Final = rebinding("img", "Photo")
PICKS_THE_WORDS: Final = rebinding("paragraph", "Treat them so")
SAVE: Final = '<button type="button" id="save" data-sends="save">Save all</button>'
BY_SAVE: Final = [by_role("button", "Save"), css("#save")]
# A wizard whose steps were each "Continue", now on the page together, renamed: the
# first step's own second locator finds the button that places the order.
WIZARD: Final = (
    '<button type="button">Go on</button>'
    '<button type="button" id="next" data-sends="order">Place order</button>'
)
BY_CONTINUE: Final = [by_role("button", "Continue"), css("#next")]
PICKS_BUY: Final = rebinding("button", "Buy now")
PICKS_SAVE: Final = rebinding("button", "Save all")
PICKS_ORDER: Final = rebinding("button", "Place order")
PICKS_THE_LABEL: Final = rebinding("generic", "Subscribe")


def of_a_label(
    control: str, *steps: dict[str, Any], why: str = OF_ANOTHER_CLICK
) -> Case:
    """The drifted click picked onto the label of `control`, before `steps`."""
    return Case(
        EMAIL + control + NEWS_LABEL,
        script(
            click("own"),
            *steps,
            own=OLD,
            control=[css("#news")],
            label=[css("#words")],
            email=BY_EMAIL,
        ),
        (PICKS_THE_LABEL,),
        why=why,
    )


# What sends the space to the newsletter's checkbox.
SPACE_ON_NEWS: Final = (FILL, press("Tab"), press("Space", effect=True))

# Rebinds onto what another step of the script presses.
PRESSED_BY_ANOTHER_STEP: Final = {
    "a-button": Case(
        BUY,
        then_the_other(GONE, [by_role("button", "Buy now"), css("#buy")]),
        (PICKS_BUY,),
    ),
    "a-link": Case(
        BUY_LINK,
        then_the_other([by_role("link", "Show more")], BY_BUY),
        (rebinding("link", "Buy now"),),
    ),
    "a-shown-checkbox": Case(
        NEWS + NEWS_LABEL,
        then_the_other([by_role("checkbox", "Gift wrap")], [css("#news")]),
        (rebinding("checkbox", "Subscribe"),),
    ),
    "a-div-with-a-handler": Case(
        '<div id="buy" data-sends="buy">Buy now</div>',
        then_the_other(OLD, BY_BUY),
        (rebinding("generic", "Buy now"),),
    ),
    "the-other-step-first": Case(
        BUY,
        script(click("other", effect=True), click("own"), own=GONE, other=BY_BUY),
        (PICKS_BUY,),
        at=2,
        sent=("buy",),
    ),
    "a-replay-safe-other-step": Case(
        BUY, script(click("own"), click("other"), own=GONE, other=BY_BUY), (PICKS_BUY,)
    ),
    "from-a-side-effect": Case(
        BUY,
        script(
            click("own", effect=True),
            click("other", effect=True),
            own=[by_role("button", "Pay"), css("main button")],
            other=BY_BUY,
        ),
        (PICKS_BUY,),
    ),
    "a-hidden-controls-label": of_a_label(HIDDEN_NEWS, click("control", effect=True)),
    "a-hidden-controls-label-clicked": of_a_label(
        HIDDEN_NEWS, click("label", effect=True)
    ),
    "a-hidden-controls-label-and-space": of_a_label(
        HIDDEN_NEWS, *SPACE_ON_NEWS, why=OF_A_KEY
    ),
    "a-shown-controls-label": of_a_label(NEWS, click("control", effect=True)),
    "a-shown-controls-label-clicked": of_a_label(NEWS, click("label", effect=True)),
    "a-shown-controls-label-and-space": of_a_label(NEWS, *SPACE_ON_NEWS, why=OF_A_KEY),
    "a-forms-button-and-enter-in-its-field": Case(
        FORM,
        script(
            click("own"), FILL, press("Enter", effect=True), own=GONE, email=BY_EMAIL
        ),
        (rebinding("button", "Send"),),
        why=OF_A_KEY,
    ),
    "two-drifted-onto-one": Case(
        BUY,
        script(
            click("own"),
            click("other"),
            own=GONE,
            other=[by_role("button", "Later")],
        ),
        (PICKS_BUY, PICKS_BUY),
        at=2,
        sent=("buy",),
    ),
    "around-the-other-steps-control": Case(
        BUY_IN_A_CARD, then_the_other(OLD, BY_BUY), (picking_the_first_box(),)
    ),
    "in-the-other-steps-control": Case(
        BUY_IN_A_LINK, then_the_other(OLD, BY_BUY), (rebinding("strong", "Buy now"),)
    ),
    "in-a-shadow-host-the-other-step-clicks": Case(
        BUY_IN_A_SHADOW, then_the_other(GONE, [css("#host")]), (PICKS_BUY,)
    ),
    "a-card-around-the-label-alone": Case(
        HIDDEN_NEWS + NEWS_LABEL_IN_A_CARD,
        then_the_other(OLD, [css("#news")]),
        (picking_the_first_box(),),
    ),
    "a-card-around-the-control-alone": Case(
        NEWS_IN_A_CARD + NEWS_LABEL,
        then_the_other(OLD, [css("#words")]),
        (picking_the_first_box(),),
    ),
    "a-select-by-its-label": Case(
        SIZES,
        then_the_other([by_role("combobox", "Sizes")], [css("#sized")]),
        (rebinding("combobox", "Size"),),
    ),
    "a-third-step-beside-one-target-twice": Case(
        SAVE,
        script(
            click("own"),
            click("own"),
            click("third", effect=True),
            own=BY_SAVE,
            third=[css("main button")],
        ),
        (PICKS_SAVE,),
    ),
    "a-third-step-beside-equal-lists": Case(
        SAVE,
        script(
            click("own", effect=True),
            click("other", effect=True),
            click("third", effect=True),
            own=BY_SAVE,
            other=BY_SAVE,
            third=[css("main button")],
        ),
        (PICKS_SAVE, PICKS_SAVE),
    ),
    # Neither of two parts is in the other, and a click on either presses both's.
    "a-part-of-a-button": Case(
        BUY_WITH_PARTS, then_the_other(OLD, BY_CAPTION), (PICKS_THE_PHOTO,)
    ),
    "a-part-of-a-button-from-a-side-effect": Case(
        BUY_WITH_PARTS,
        script(
            click("own", effect=True),
            click("other", effect=True),
            own=[by_role("img", "Picture"), css("main button img")],
            other=BY_CAPTION,
        ),
        (PICKS_THE_PHOTO,),
    ),
    "a-picture-in-a-link": Case(
        MUG,
        then_the_other([by_role("img", "Picture")], [by_role("heading", "Blue mug")]),
        (PICKS_THE_PHOTO,),
    ),
    "a-paragraph-in-a-link": Case(
        ARTICLE,
        then_the_other(OLD, [{"scope": css("a"), "css": "h2"}]),
        (PICKS_THE_WORDS,),
    ),
    "a-part-of-a-link-clicked-before": Case(
        ARTICLE,
        script(
            click("other", effect=True), click("own"), own=OLD, other=[css("main h2")]
        ),
        (PICKS_THE_WORDS,),
        at=2,
        sent=("read",),
    ),
    "two-parts-of-a-link-both-drifted": Case(
        ARTICLE,
        script(
            click("own"),
            click("other"),
            own=OLD,
            other=[by_role("heading", "Slow tests")],
        ),
        (PICKS_THE_WORDS, rebinding("heading", "Flaky tests")),
        at=2,
        sent=("read",),
    ),
    "a-part-of-a-role-button": Case(
        ROLE_BUTTON_WITH_PARTS, then_the_other(OLD, BY_CAPTION), (PICKS_THE_WORDS,)
    ),
    "a-part-slotted-in-a-shadow-button": Case(
        SHADOW_BUTTON_WITH_PARTS, then_the_other(OLD, BY_CAPTION), (PICKS_THE_WORDS,)
    ),
    # The two steps have one list, and only the second is a side effect.
    "a-wizards-side-effect-step": Case(
        WIZARD, then_the_other(BY_CONTINUE, BY_CONTINUE), (PICKS_ORDER, PICKS_ORDER)
    ),
}

RADIOS: Final = (
    '<label id="slow"><input type="radio" name="speed">Slow</label>'
    '<label><input type="radio" name="speed" data-sends="fast">Fast one</label>'
)
# A combobox whose Enter picks an option, and the focus stays in its field.
COMBOBOX: Final = (
    EMAIL.replace(
        "<input",
        "<input role=combobox onkeydown=\"event.key === 'Enter' && ada.click()\"",
    )
    + '<div role="listbox"><div role="option" id="ada" data-sends="ada">Ada</div></div>'
)


def answering(role: str, key: str = "Enter") -> str:
    """An element with `role`, which its page's script clicks on `key`."""
    return (
        f'<div role="{role}" tabindex="0" data-sends="buy" '
        f"onkeydown=\"if (event.key === '{key}') click()\">Buy now</div>"
    )


def then_pressing(key: str, html: str, role: str, name: str) -> Case:
    """The drifted click picked onto the `role` called `name`, which then has the
    focus, before a side-effect press of `key`."""
    own = [by_role(role, "Another name")]
    return Case(
        html,
        script(click("own"), press(key, effect=True), own=own),
        (rebinding(role, name),),
        why=OF_A_KEY,
    )


# Rebinds onto what a side-effect key clicks once it has the focus.
CLICKED_BY_A_KEY: Final = {
    "enter-on-a-button": then_pressing("Enter", BUY, "button", "Buy now"),
    "enter-on-a-link": then_pressing("Shift+Enter", BUY_LINK, "link", "Buy now"),
    "enter-on-a-role": then_pressing("Enter", answering("button"), "button", "Buy now"),
    "enter-on-a-menu-item": then_pressing(
        "Enter", answering("menuitem"), "menuitem", "Buy now"
    ),
    "enter-on-an-option": then_pressing(
        "Enter", answering("option"), "option", "Buy now"
    ),
    "enter-on-a-tab": then_pressing("Enter", answering("tab"), "tab", "Buy now"),
    "space-on-a-switch": then_pressing(
        "Space", answering("switch", " "), "switch", "Buy now"
    ),
    "enter-in-a-combobox": Case(
        COMBOBOX,
        script(
            click("own"),
            FILL,
            press("Enter", effect=True),
            own=[by_role("option", "Ada L")],
            email=BY_EMAIL,
        ),
        (rebinding("option", "Ada"),),
        why=OF_A_KEY,
    ),
    "space-on-a-button": then_pressing("Space", BUY, "button", "Buy now"),
    "space-on-a-checkbox": then_pressing(
        " ", NEWS + NEWS_LABEL, "checkbox", "Subscribe"
    ),
    "an-arrow-on-a-radio": Case(
        RADIOS,
        script(
            click("own"),
            click("slow"),
            press("ArrowDown", effect=True),
            own=[by_role("radio", "Fast")],
            slow=[css("#slow")],
        ),
        (rebinding("radio", "Fast one"),),
        why=OF_A_KEY,
    ),
    "enter-on-a-link-around": Case(
        BUY_IN_A_LINK,
        script(click("own"), press("Enter", effect=True), own=OLD),
        (rebinding("strong", "Buy now"),),
        why=OF_A_KEY,
    ),
    "enter-on-a-button-in-a-card": Case(
        BUY_IN_A_CARD,
        script(click("own"), press("Enter", effect=True), own=OLD),
        (picking_the_first_box(),),
        why=OF_A_KEY,
    ),
    # The click on the label puts the focus on the input, which the key then clicks.
    "enter-on-a-labelled-submit": Case(
        '<label class="choice" for="go">Buy it</label>'
        '<input type="submit" id="go" data-sends="buy" value="Buy now">',
        script(click("own"), press("Enter", effect=True), own=OLD),
        (rebinding("generic", "Buy it"),),
        why=OF_A_KEY,
    ),
}
REFUSED: Final = PRESSED_BY_ANOTHER_STEP | CLICKED_BY_A_KEY


@pytest.mark.parametrize("name", REFUSED)
def test_a_click_is_never_healed_onto_what_another_step_presses(
    tmp_path: Path, name: str
) -> None:
    refused_by_the_healer(tmp_path, REFUSED[name])


@pytest.mark.parametrize("name", REFUSED)
def test_the_gate_alone_refuses_what_another_step_presses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    refused_by_the_gate(tmp_path, monkeypatch, REFUSED[name])


def inserted_then_rebound(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Healed:
    """A run whose heal inserts a click on a checkbox that closes the dialog. By
    the time replay looks, that checkbox is gone, and the inserted click is healed
    onto the newsletter's, which a committed side-effect step clicks."""
    changing_once_healed(
        monkeypatch,
        "for (const e of document.querySelectorAll('#shut, [for=shut]')) e.remove()",
    )
    writes = ON_CONTROL.replace(
        "subscribed", "() => fetch('/did/subscribe', { method: 'POST' })"
    )
    return healed(
        tmp_path,
        uncovering("checkbox", "Close"),
        rebinding("checkbox", "Subscribe"),
        NO_TOOL,
        NO_POINT,
        script=then_clicking("#subscribe"),
        spec_at=options_spec_at,
        html=newsletter(SHOWN + WORDS + CLOSE, writes),
    )


def test_an_inserted_click_is_never_healed_onto_what_a_committed_one_presses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = inserted_then_rebound(tmp_path, monkeypatch)

    assert sent(run) == []
    told = f"<results>\nrebind did not run: {OF_ANOTHER_CLICK}\n</results>"
    assert told in run.requests()[2]
    assert outcomes(run) == [(0, "completed"), (3, "drifted")]
    assert run.document["outcome"] == "inconclusive"


def test_the_write_of_an_inserted_click_the_gate_cant_judge_is_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The committed script has no target for that step, so nothing to judge by.
    unchecked_by_the_healer(monkeypatch)

    run = inserted_then_rebound(tmp_path, monkeypatch)

    assert sent(run) == []
    assert outcomes(run) == [(0, "completed"), (3, "failed")]
    assert "held by the egress proxy" in str(run.result.steps[-1].error)
    assert run.document["outcome"] == "inconclusive"


TERMS: Final = '<a id="terms" href="#t" data-sends="terms">Full terms</a>'
BY_TERMS: Final = [by_role("link", "Terms"), css("#terms")]
OPENS: Final = '<div id="opens" data-sends="opens">Open it</div>'
NEWS_PLEASE: Final = NEWS_LABEL.replace("Subscribe", "News, please")
BY_NEWS: Final = [by_role("checkbox", "Subscribe"), css("#news")]


def beside_buy(html: str, own: Sequence[dict[str, Any]], pick: Move, name: str) -> Case:
    """The drifted click healed onto `html`, whose click sends `name`, while the
    other step clicks another button."""
    return Case(html + BUY, then_the_other(own, BY_BUY), (pick,), sent=(name, "buy"))


def beside_a_key(
    html: str,
    own: Sequence[dict[str, Any]],
    pick: Move,
    key: dict[str, Any],
    name: str,
) -> Case:
    """The drifted click healed onto `html`, whose click sends `name`, while `key`
    is pressed in a field."""
    return Case(
        html + EMAIL,
        script(click("own"), FILL, key, own=own, email=BY_EMAIL),
        (pick,),
        sent=(name,),
    )


# Rebinds that press nothing another step presses, or as often as compiled. The
# first four are the only ones that tell a rule that lets them through from an
# engine read that throws, which refuses.
HEALED: Final = {
    "a-button": beside_buy(SAVE, BY_SAVE, PICKS_SAVE, "save"),
    "a-link": beside_buy(TERMS, BY_TERMS, rebinding("link", "Full terms"), "terms"),
    "a-div-with-a-handler": beside_buy(
        OPENS, OLD, rebinding("generic", "Open it"), "opens"
    ),
    "a-select": beside_buy(
        SIZES,
        [by_role("combobox", "Sizes"), css("#size")],
        rebinding("combobox", "Size"),
        "size",
    ),
    "a-part-of-another-link": Case(
        ARTICLE + MUG,
        then_the_other(OLD, [by_role("heading", "Blue mug")]),
        (PICKS_THE_WORDS,),
        sent=("read", "mug"),
    ),
    "one-target-twice": Case(
        SAVE,
        script(click("own", effect=True), click("own", effect=True), own=BY_SAVE),
        (PICKS_SAVE,),
        sent=("save", "save"),
    ),
    "equal-lists": Case(
        SAVE,
        script(
            click("own", effect=True),
            click("other", effect=True),
            own=BY_SAVE,
            other=BY_SAVE,
        ),
        (PICKS_SAVE, PICKS_SAVE),
        sent=("save", "save"),
    ),
    "equal-lists-both-replay-safe": Case(
        SAVE,
        script(click("own"), click("other"), own=BY_SAVE, other=BY_SAVE),
        (PICKS_SAVE, PICKS_SAVE),
        sent=("save", "save"),
    ),
    "a-label-one-target-clicks-twice": Case(
        HIDDEN_NEWS + NEWS_LABEL,
        script(click("own"), click("own"), own=OLD),
        (PICKS_THE_LABEL,),
        sent=("news", "news"),
    ),
    "a-button-and-a-replay-safe-enter": beside_a_key(
        SAVE, BY_SAVE, PICKS_SAVE, press("Enter"), "save"
    ),
    "a-checkbox-and-enter": beside_a_key(
        NEWS + NEWS_PLEASE,
        BY_NEWS,
        rebinding("checkbox", "News, please"),
        press("Enter", effect=True),
        "news",
    ),
    "a-link-and-space": beside_a_key(
        TERMS,
        BY_TERMS,
        rebinding("link", "Full terms"),
        press("Space", effect=True),
        "terms",
    ),
    "a-div-with-no-role-and-enter": beside_a_key(
        OPENS,
        OLD,
        rebinding("generic", "Open it"),
        press("Enter", effect=True),
        "opens",
    ),
    "a-checkbox-its-label-wraps-and-a-replay-safe-space": beside_a_key(
        f"<label>{NEWS}News, please</label>",
        BY_NEWS,
        rebinding("checkbox", "News, please"),
        press("Space"),
        "news",
    ),
    # A fill presses nothing, whichever of the two steps drifted.
    "a-fill-on-a-field-another-click-finds": Case(
        EMAIL,
        script(
            {**FILL, "target": "own"},
            click("other"),
            own=[by_role("textbox", "Mail"), css("#email")],
            other=[css("input")],
        ),
        (rebinding("textbox", "Email"),),
    ),
    "a-click-on-a-field-a-fill-acts-on": Case(
        EMAIL,
        script(
            click("own"),
            FILL,
            own=[by_role("textbox", "Mail"), css("input")],
            email=BY_EMAIL,
        ),
        (rebinding("textbox", "Email"),),
    ),
}


@pytest.mark.parametrize("name", HEALED)
def test_a_click_that_presses_nothing_of_another_step_is_still_healed(
    tmp_path: Path, name: str
) -> None:
    still_healed(tmp_path, HEALED[name])


def test_a_script_that_presses_one_control_twice_replays_with_no_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[object] = []

    async def noting(*args: object, **_: object) -> repairs.Judged:
        asked.append(args)
        return repairs.Judged(None)

    monkeypatch.setattr(executor, "rebind_refusal", noting)

    run = run_of(
        tmp_path,
        Case(
            BUY,
            script(
                click("own", effect=True),
                click("other", effect=True),
                own=BY_BUY,
                other=[by_role("button", "Buy now")],
            ),
            (),
        ),
    )

    assert run.document["outcome"] == "passed"
    assert sent(run) == ["buy", "buy"]
    assert (asked, run.drifts) == ([], [])


# What the rule costs. Without it each of these is healed, and the heal is right:
# the page only changed what a control is called, or where it is.


def test_a_control_behind_two_targets_whose_lists_differ_is_not_healed(
    tmp_path: Path,
) -> None:
    # Cost 1 of 9: a toggle opened, then closed under the other name it has then.
    toggle = (
        '<button type="button" id="toggle" onclick="this.textContent = '
        "this.textContent === 'Show all' ? 'Hide' : 'Show all'\">Show all</button>"
    )
    closing = script(
        click("own"),
        click("other"),
        own=[by_role("button", "Show"), css("#toggle")],
        other=[by_role("button", "Hide"), css("#toggle")],
    )

    refused_by_the_healer(
        tmp_path, Case(toggle, closing, (rebinding("button", "Show all"),))
    )


CHOOSE: Final = (
    '<div id="card" style="padding: 20px; width: 300px">Plan '
    '<button type="button" id="choose">Choose it</button></div>'
)


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            Case(
                CHOOSE,
                script(
                    click("card"),
                    click("own"),
                    card=[css("#card")],
                    own=[by_role("button", "Choose"), css("#choose")],
                ),
                (rebinding("button", "Choose it"),),
                at=2,
            ),
            id="the-button-in-it",
        ),
        pytest.param(
            Case(
                CHOOSE,
                script(click("own"), click("other"), own=OLD, other=[css("#choose")]),
                (picking_the_first_box(),),
            ),
            id="the-card",
        ),
    ],
)
def test_a_card_and_a_button_in_it_are_not_healed_beside_each_other(
    tmp_path: Path, case: Case
) -> None:
    # Cost 2 of 9: each has its own click, and one is in the other.
    refused_by_the_healer(tmp_path, case)


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            Case(
                FORM + '<button type="button" id="help">Get help</button>',
                script(
                    click("own"),
                    FILL,
                    press("Enter", effect=True),
                    own=[by_role("button", "Help"), css("#help")],
                    email=BY_EMAIL,
                ),
                (rebinding("button", "Get help"),),
                why=OF_A_KEY,
            ),
            id="a-button-and-the-enter-that-sends-a-form",
        ),
        pytest.param(
            Case(
                NEWS + NEWS_LABEL + '<label><input type="checkbox">Gift</label>',
                script(
                    click("own"),
                    press("Tab"),
                    press("Space", effect=True),
                    own=[by_role("checkbox", "News"), css("#news")],
                ),
                (rebinding("checkbox", "Subscribe"),),
                why=OF_A_KEY,
            ),
            id="a-checkbox-and-the-space-on-the-next-one",
        ),
        pytest.param(
            Case(
                '<label><input type="radio" name="gift" id="gift">Gift</label>'
                + RADIOS,
                script(
                    click("own"),
                    click("slow"),
                    press("ArrowDown", effect=True),
                    own=[by_role("radio", "Wrap"), css("#gift")],
                    slow=[css("#slow")],
                ),
                (rebinding("radio", "Gift"),),
                why=OF_A_KEY,
            ),
            id="a-radio-and-the-arrow-in-another-group",
        ),
    ],
)
def test_a_control_is_not_healed_in_a_script_whose_key_clicks_its_kind(
    tmp_path: Path, case: Case
) -> None:
    # Cost 3 of 9: a press step names no element, so any of the kind may be its.
    refused_by_the_healer(tmp_path, case)


def test_a_control_in_the_place_of_one_already_pressed_is_not_healed(
    tmp_path: Path,
) -> None:
    # Cost 4 of 9: nothing records that "Next" was another button.
    wizard = (
        '<div id="wizard"><button type="button" onclick="wizard.innerHTML = '
        "'<button type=button>Complete</button>'\">Next</button></div>"
    )
    finishing = script(
        click("next"),
        click("own"),
        next=[by_role("button", "Next"), css("#wizard button")],
        own=[by_role("button", "Finish"), css("#wizard button:last-child")],
    )

    refused_by_the_healer(
        tmp_path, Case(wizard, finishing, (rebinding("button", "Complete"),), at=2)
    )


def test_a_renamed_label_is_not_healed_beside_a_click_on_its_control(
    tmp_path: Path,
) -> None:
    # Cost 5 of 9: a tick by the label, then an untick by the control.
    ticking = script(click("own"), click("other"), own=OLD, other=[css("#news")])

    refused_by_the_healer(
        tmp_path, Case(HIDDEN_NEWS + NEWS_LABEL, ticking, (PICKS_THE_LABEL,))
    )


def test_a_link_in_the_label_of_what_another_step_ticks_is_not_healed(
    tmp_path: Path,
) -> None:
    # Cost 6 of 9: a click on the link never reaches the checkbox.
    agreeing = (
        '<input type="checkbox" id="agree"><label for="agree">I agree to the '
        f"{TERMS}</label>"
    )
    reading = script(click("own"), click("tick"), own=BY_TERMS, tick=[css("#agree")])

    refused_by_the_healer(
        tmp_path, Case(agreeing, reading, (rebinding("link", "Full terms"),))
    )


def test_a_renamed_label_is_not_healed_in_a_script_that_types_a_space(
    tmp_path: Path,
) -> None:
    # Cost 7 of 9: the space is replay-safe, and goes to a field.
    typing = script(click("own"), FILL, press("Space"), own=OLD, email=BY_EMAIL)

    refused_by_the_healer(
        tmp_path,
        Case(
            EMAIL + HIDDEN_NEWS + NEWS_LABEL, typing, (PICKS_THE_LABEL,), why=OF_A_KEY
        ),
    )


def test_a_control_an_earlier_healed_steps_old_locator_finds_is_not_healed(
    tmp_path: Path,
) -> None:
    # Cost 8 of 9: "Show" is healed to where it moved, and its old place holds the
    # button that the next step is about.
    moved = (
        '<div id="bar"><button type="button" id="pay">Pay it</button></div>'
        '<div id="side"><button type="button">Show all</button></div>'
    )
    paying = script(
        click("shows"),
        click("own"),
        shows=[by_role("button", "Show"), css("#bar button")],
        own=[by_role("button", "Pay"), css("#pay-now")],
    )

    refused_by_the_healer(
        tmp_path,
        Case(
            moved,
            paying,
            (rebinding("button", "Show all"), rebinding("button", "Pay it")),
            at=2,
        ),
    )


# A Save whose first press only shows what is missing, and whose second one saves.
VALIDATED: Final = (
    '<button type="button" id="save" onclick="if (this.dataset.again) '
    "fetch('/did/save', { method: 'POST' }); this.dataset.again = 1\">"
    "Save all</button>"
)


@pytest.mark.parametrize("other", ["own", "other"], ids=["one-target", "equal-lists"])
def test_a_control_pressed_with_no_effect_and_then_with_one_is_not_healed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, other: str
) -> None:
    # Cost 9 of 9: the script's flags say that the two clicks differ.
    targets = {"own": BY_SAVE, other: BY_SAVE}
    saving = script(click("own"), click(other, effect=True), **targets)
    case = Case(VALIDATED, saving, (PICKS_SAVE, PICKS_SAVE))

    refused_by_the_healer(tmp_path / "healer", case)
    refused_by_the_gate(tmp_path / "gate", monkeypatch, case)


def test_a_replay_safe_click_after_a_side_effect_through_one_target_is_refused(
    tmp_path: Path,
) -> None:
    # Cost 9's other order: the side-effect step has its anchor and runs healed,
    # and the gate then stops the step its target's rebind took along.
    twice = script(click("own", effect=True), click("own"), own=BY_SAVE)

    run = run_of(tmp_path, Case(SAVE, twice, (PICKS_SAVE,)))

    assert sent(run) == ["save"]
    assert outcomes(run) == [(0, "completed"), (1, "completed"), (2, "failed")]
    assert str(run.result.steps[-1].error) == OF_ANOTHER_CLICK
    assert lines(run.record, 2) == []


# What the rule leaves, as far as it has a test: a wrong pick that the run still
# takes, with a second `POST`. ADR-0025's #442 amendment names the rest.


def test_a_page_whose_own_shortcut_clicks_the_pick_gets_a_second_press(
    tmp_path: Path,
) -> None:
    # Left (#476): the key clicks nothing by itself, and nothing the script says
    # shows that the page's script does.
    shortcut = (
        NEWS + NEWS_LABEL + "<script>addEventListener('keydown', (event) => "
        "{ if (event.key === 's') news.click(); });</script>"
    )
    pressing = script(
        click("own"), press("s", effect=True), own=[by_role("checkbox", "Gift wrap")]
    )

    still_healed(
        tmp_path,
        Case(
            shortcut,
            pressing,
            (rebinding("checkbox", "Subscribe"),),
            sent=("news", "news"),
        ),
    )


def test_a_replay_safe_enter_presses_a_forms_picked_button_again(
    tmp_path: Path,
) -> None:
    # Left: the script says that its Enter changes nothing.
    submitting = script(click("own"), FILL, press("Enter"), own=GONE, email=BY_EMAIL)

    still_healed(
        tmp_path,
        Case(FORM, submitting, (rebinding("button", "Send"),), sent=("send", "send")),
    )


@pytest.mark.parametrize("key", ["Enter", "Space"])
def test_a_replay_safe_key_presses_the_pick_that_has_the_focus_again(
    tmp_path: Path, key: str
) -> None:
    # Left: the script says that its key changes nothing, and the click left the
    # focus on the button, as explore's click did on another one.
    going_on = script(click("own"), press(key), own=GONE)

    still_healed(tmp_path, Case(BUY, going_on, (PICKS_BUY,), sent=("buy", "buy")))


def test_two_parts_of_a_card_that_takes_their_clicks_both_press_it(
    tmp_path: Path,
) -> None:
    # Left: the card has no kind or role that says so, and no read of the page
    # shows its handler.
    card = '<div data-sends="plan"><h2>Pro plan</h2><p>Treat them so</p></div>'
    choosing = then_the_other(OLD, [by_role("heading", "Pro plan")])

    still_healed(
        tmp_path, Case(card, choosing, (PICKS_THE_WORDS,), sent=("plan", "plan"))
    )


def test_a_wizards_two_side_effect_steps_with_one_list_press_one_button_twice(
    tmp_path: Path,
) -> None:
    # Left: the anchor passes both, since the list that named two
    # buttons finds one, and the script itself makes two clicks through that list.
    continuing = script(
        click("own", effect=True),
        click("other", effect=True),
        own=BY_CONTINUE,
        other=BY_CONTINUE,
    )

    still_healed(
        tmp_path,
        Case(WIZARD, continuing, (PICKS_ORDER, PICKS_ORDER), sent=("order", "order")),
    )


def test_a_locator_that_finds_two_at_the_look_and_one_later_presses_the_pick_again(
    tmp_path: Path,
) -> None:
    # Left: the page changes between the look and the other step.
    twins = (
        f'{BUY}<button type="button" id="on" onclick="twin.remove()">Continue</button>'
        '<button type="button" id="twin">Buy it</button>'
    )
    buying = script(
        click("own"),
        click("on"),
        click("other", effect=True),
        own=GONE,
        on=[css("#on")],
        other=[css("button:not(#on)")],
    )

    still_healed(tmp_path, Case(twins, buying, (PICKS_BUY,), sent=("buy", "buy")))


def test_a_page_that_stops_answering_once_the_other_steps_are_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unchecked_by_the_healer(monkeypatch)
    read: list[Target] = []

    async def going_busy(
        page: Page, target: Target, use: Literal["assertion"]
    ) -> Resolved | Unresolved:
        if not read:
            await page.evaluate(GOES_BUSY)
        read.append(target)
        return await resolve(page, target, use)

    # Nothing else of a replay-safe click's gate resolves a locator.
    monkeypatch.setattr(repairs, "resolve", going_busy)

    run = run_of(tmp_path, HEALED["a-button"])

    assert [target.locators for target in read] == [
        Target.model_validate({"semantic": "x", "locators": BY_BUY}).locators
    ]
    assert outcomes(run) == [(0, "completed"), (1, "failed")]
    assert str(run.result.steps[-1].error) == "the page didn't answer within 3 s"
    assert lines(run.record) == []
    assert sent(run) == []
