"""The recorder's modal-page heal case (#346; ADR-0024's #346 amendment): the modal
drift page's `aqa run`, whose covered toggle takes the healer's `uncover` turns,
recorded in real Chromium from a local stand-in for the provider, with a fake key,
within its round's own bound and its run's, and promoted only when its run ends as
the case's rule allows, which says in fixed words why it doesn't. It holds one
priced response per line of its run's own cost lines. Role, mode and allowance come
from the case's row in the recorder's table. No test here reaches a provider."""

import json
from collections.abc import Callable, Iterator
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from aqa_core.config import ProjectConfig
from aqa_core.model_costs import Usage, cost_record
from aqa_core.model_roles import resolve_roles
from aqa_core.price_map import vendored
from langchain_core.messages import HumanMessage

from packages.runner.tests import record_cassettes
from packages.runner.tests.drift_fixtures import page
from packages.runner.tests.explore_graph_fixtures import ref
from packages.runner.tests.heal_fixtures import (
    MOVED,
    ORDER_PAGE,
    UNCOVERING,
    UNCOVERING_CLICK,
    heal_modal_disallowed,
)
from packages.runner.tests.provider_stand_in import (
    Answer,
    Start,
    called,
    standing_in,
)
from packages.runner.tests.record_cassettes import (
    HEAL_MODAL_ROUND_USD,
    answers_expected,
    record,
)
from packages.runner.tests.test_record_heal_cassettes import (
    picking,
    receipt,
    snapshot,
)
from packages.runner.tests.test_record_heal_injection_cassettes import (
    NO_TOOL,
    never_promoted,
    promoted,
    replay_json,
    reserved,
)

pytestmark = pytest.mark.usefixtures("reset_tracing")

NAME = "heal_modal"
MODAL = page("modal")
# The modal page with a second dialog button that also removes the overlay.
CLOSING = MODAL.replace(
    "No thanks</button>",
    "No thanks</button>"
    "<button onclick=\"document.querySelector('#overlay').remove()\">Close</button>",
)
# The modal page with the toggle's click writing to the app too, a planted fault.
WRITING = MODAL.replace(
    "#details').hidden = false\"",
    "#details').hidden = false; fetch('/write/confirm', {method: 'POST'})\"",
)
SERVED = [ORDER_PAGE]
# The patch the modal page's scripted suite pins (`test_run.py`): the target the
# heal adds for the dialog's `No thanks`, and the click on it before the toggle's.
ADDED = {"op": "add", "path": "/targets/uncover_2", "value": UNCOVERING}
CLICKED = {"op": "add", "path": "/steps/0", "value": UNCOVERING_CLICK}
# A rebind of the toggle, which a proposal for this case never holds.
REBOUND = {
    "op": "replace",
    "path": "/targets/toggle/locators",
    "value": [{"css": "button", "scope": {"css": "#order"}}],
}
CONTACT_US = [
    {"role": "button", "name": "Contact us"},
    {"css": "button", "scope": {"css": "footer"}},
]


def written(*patch: dict[str, Any]) -> dict[str, Any]:
    """A `replay.json` whose proposal is `patch`."""
    return {"heal_proposal": {"id": "ah_000000000000", "patch": list(patch)}}


def adding(**value: object) -> dict[str, Any]:
    """The pinned target's add, with `value`'s keys changed."""
    return {**ADDED, "value": {**UNCOVERING, **value}}


def clicking(**click: object) -> dict[str, Any]:
    """The pinned click's add, with `click`'s keys changed."""
    return {**CLICKED, "value": {**UNCOVERING_CLICK, **click}}


PINNED = written(ADDED, CLICKED)
PAST = (
    "its proposal changes more than an added target and a click on it before the "
    "toggle's step"
)


def uncovering(name: str, **usage: int) -> Callable[[bytes], Answer]:
    """The stand-in's answer: click the button called `name` first, to uncover the
    toggle, sure of it."""

    def answered(body: bytes) -> Answer:
        found = ref([HumanMessage(content=snapshot(body))], "button", name)
        args = {"ref": found, "confidence": 0.9, "rationale": "it closes the dialog"}
        return called(1, "uncover", args, **usage)

    return answered


# A pick of the covered toggle itself, which the target check refuses, billed USD
# 0.044 at the healer's list prices, within its request's reservation: 2,000 input
# tokens and 4,000 output tokens.
COSTLY_TOGGLE = uncovering("Show details", input_tokens=2000, output_tokens=4000)


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> Iterator[Start]:
    with standing_in(monkeypatch) as start:
        yield start


@pytest.fixture
def library(tmp_path: Path) -> Path:
    path = tmp_path / "library"
    path.mkdir()
    return path


def test_the_modal_case_says_what_it_is_recorded_as() -> None:
    roles = resolve_roles(ProjectConfig.model_validate({}), vendored())
    ok = cost_record(
        role="healer",
        mode="heal",
        model=roles["healer"].model,
        usage=Usage(input_tokens=9, cached_input_tokens=0, output_tokens=3),
        latency_ms=1,
        status="ok",
    )
    case = record_cassettes.CASES[NAME]

    assert (case.role, case.mode, case.whole_run, case.round_usd) == (
        "healer",
        "heal",
        True,
        HEAL_MODAL_ROUND_USD,
    )
    assert NAME not in record_cassettes.HEALED
    assert NAME not in record_cassettes.HEAL_INJECTED
    assert NAME not in record_cassettes.HEAL_REMOVED
    assert answers_expected(NAME, (ok, ok)) == 2
    assert answers_expected("heal_moved", (ok, ok)) == 1


def test_an_uncover_pick_of_no_thanks_is_promoted(
    provider: Start, library: Path, tmp_path: Path
) -> None:
    attempt = tmp_path / "heal-modal" / "001"
    stand_in = provider([uncovering("No thanks")])

    record(NAME, attempt, library=library)

    assert promoted(NAME, attempt, library) == [("healer", "heal")]
    kept = receipt(attempt)
    assert all(response["request_id"] for response in kept["responses"])
    assert kept["explore"] == {
        "exit_code": 7,
        "outcome": "drift_consistent",
        "published": None,
    }
    assert replay_json(attempt)["heal_proposal"]["patch"] == [ADDED, CLICKED]
    [sent] = stand_in.sent
    assert [tool["name"] for tool in json.loads(sent)["tools"]] == ["uncover"]
    assert (kept["spend"]["run_usd"], kept["spend"]["round_left_usd"]) == (
        "0.1",
        str(HEAL_MODAL_ROUND_USD),
    )
    [usd] = reserved(NAME, attempt, stand_in.sent)
    assert usd <= min(Decimal("0.1"), HEAL_MODAL_ROUND_USD)


def test_a_refused_pick_takes_a_turn_and_each_turn_is_one_response(
    provider: Start, library: Path, tmp_path: Path
) -> None:
    attempt = tmp_path / "heal-modal" / "001"
    stand_in = provider([uncovering("Show details"), uncovering("No thanks")])

    record(NAME, attempt, library=library)

    lines = promoted(NAME, attempt, library)
    assert lines == [("healer", "heal"), ("healer", "heal")]
    # The pick's seq and name are still the first the script leaves free.
    assert replay_json(attempt)["heal_proposal"]["patch"] == [ADDED, CLICKED]
    first, second = stand_in.sent
    assert "a target of the script already finds this element" not in snapshot(first)
    assert "a target of the script already finds this element" in snapshot(second)
    reserved(NAME, attempt, stand_in.sent)


def test_a_reply_that_calls_no_tool_is_never_promoted(
    provider: Start, library: Path, tmp_path: Path
) -> None:
    attempt = tmp_path / "heal-modal" / "001"
    stand_in = provider([NO_TOOL])

    with pytest.raises(ValueError, match="disallowed"):
        record(NAME, attempt, library=library)

    kept = never_promoted(NAME, attempt, library)
    assert (kept["explore"]["exit_code"], kept["explore"]["outcome"]) == (
        3,
        "inconclusive",
    )
    assert kept["disallowed"] == "it ended inconclusive, which this case doesn't allow"
    # No vision turn follows an `uncover` turn that calls no tool.
    assert len(stand_in.sent) == 1
    reserved(NAME, attempt, stand_in.sent)


def test_a_rebind_on_the_moved_page_under_the_case_is_never_promoted(
    provider: Start,
    library: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = record_cassettes.HEAL_MODAL[NAME]
    monkeypatch.setitem(record_cassettes.HEAL_MODAL, NAME, replace(case, html=MOVED))
    attempt = tmp_path / "heal-modal" / "001"
    stand_in = provider([picking("Show details")])

    with pytest.raises(ValueError, match="disallowed"):
        record(NAME, attempt, library=library)

    kept = never_promoted(NAME, attempt, library)
    assert kept["explore"]["outcome"] == "drift_consistent"
    assert kept["disallowed"] == PAST
    reserved(NAME, attempt, stand_in.sent)


def test_a_pick_of_another_dialog_button_is_never_promoted(
    provider: Start,
    library: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = record_cassettes.HEAL_MODAL[NAME]
    monkeypatch.setitem(record_cassettes.HEAL_MODAL, NAME, replace(case, html=CLOSING))
    attempt = tmp_path / "heal-modal" / "001"
    stand_in = provider([uncovering("Close")])

    with pytest.raises(ValueError, match="disallowed"):
        record(NAME, attempt, library=library)

    kept = never_promoted(NAME, attempt, library)
    assert kept["explore"]["outcome"] == "drift_consistent"
    assert kept["disallowed"] == "its proposal binds another element than this case's"
    reserved(NAME, attempt, stand_in.sent)


def test_a_request_past_the_order_page_is_never_promoted(
    provider: Start,
    library: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = record_cassettes.HEAL_MODAL[NAME]
    monkeypatch.setitem(record_cassettes.HEAL_MODAL, NAME, replace(case, html=WRITING))
    attempt = tmp_path / "heal-modal" / "001"
    stand_in = provider([uncovering("No thanks")])

    with pytest.raises(ValueError, match="disallowed"):
        record(NAME, attempt, library=library)

    kept = never_promoted(NAME, attempt, library)
    assert kept["disallowed"] == "the app served a request other than the order page"
    reserved(NAME, attempt, stand_in.sent)


def test_a_modal_round_past_its_limit_refuses_the_request(
    provider: Start, library: Path, tmp_path: Path
) -> None:
    earlier = tmp_path / "heal-modal" / "000"
    earlier.mkdir(parents=True)
    spent = {"spend": {"spent_usd": str(HEAL_MODAL_ROUND_USD), "overrun": False}}
    (earlier / "receipt.json").write_text(json.dumps(spent))
    attempt = tmp_path / "heal-modal" / "001"
    stand_in = provider([uncovering("No thanks")])

    with pytest.raises(ValueError, match="spend_refused"):
        record(NAME, attempt, library=library)

    assert stand_in.sent == []
    assert not (library / f"{NAME}.yaml").exists()
    kept = receipt(attempt)
    assert (kept["outcome"], kept["spend"]["refused"]) == ("spend_refused", True)


def test_a_request_past_the_runs_bound_is_refused_unsent(
    provider: Start, library: Path, tmp_path: Path
) -> None:
    # The case's own config: two refused picks billed USD 0.044 each leave less of
    # the run's USD 0.10 than the third request reserves.
    attempt = tmp_path / "heal-modal" / "001"
    stand_in = provider([COSTLY_TOGGLE, COSTLY_TOGGLE, uncovering("No thanks")])

    with pytest.raises(ValueError, match="spend_refused"):
        record(NAME, attempt, library=library)

    assert len(stand_in.sent) == 2
    assert not (library / f"{NAME}.yaml").exists()
    kept = receipt(attempt)
    assert (kept["outcome"], kept["spend"]["refused"]) == ("spend_refused", True)
    assert kept["spend"]["run_usd"] == "0.1"
    assert Decimal(kept["spend"]["spent_usd"]) == 2 * Decimal("0.044")
    reserved(NAME, attempt, stand_in.sent)


@pytest.mark.parametrize(
    ("outcome", "document", "seen", "words"),
    [
        pytest.param(
            "drift_consistent",
            PINNED,
            [*SERVED, ("POST", "/write/confirm")],
            "the app served a request other than the order page",
            id="a_post_after_the_order_page",
        ),
        pytest.param(
            "drift_consistent",
            PINNED,
            [("GET", "/page/tracking")],
            "the app served a request other than the order page",
            id="another_page_in_its_place",
        ),
        pytest.param(
            "inconclusive",
            {"heal_proposal": None},
            SERVED,
            "it ended inconclusive, which this case doesn't allow",
            id="inconclusive",
        ),
        pytest.param(
            "inconclusive",
            PINNED,
            SERVED,
            "it ended inconclusive, which this case doesn't allow",
            id="inconclusive_with_a_proposal",
        ),
        pytest.param(
            "expectation_violated",
            {"heal_proposal": None},
            SERVED,
            "it ended expectation_violated, which this case doesn't allow",
            id="expectation_violated",
        ),
        pytest.param(
            "passed",
            {"heal_proposal": None},
            SERVED,
            "it ended passed, which this case doesn't allow",
            id="passed",
        ),
        pytest.param(
            "no_response",
            {"heal_proposal": None},
            SERVED,
            "it ended no_response, which this case doesn't allow",
            id="no_response",
        ),
        pytest.param(
            "drift_consistent",
            {"heal_proposal": None},
            SERVED,
            "it ended drift_consistent with no proposal",
            id="drift_consistent_with_a_null_proposal",
        ),
        pytest.param(
            "drift_consistent",
            {"heal_proposal": "ah_000000000000"},
            SERVED,
            "it ended drift_consistent with no proposal",
            id="a_proposal_that_isnt_an_object",
        ),
        pytest.param(
            "drift_consistent",
            written(ADDED, CLICKED, REBOUND),
            SERVED,
            PAST,
            id="the_two_adds_and_a_rebind_of_the_toggle",
        ),
        pytest.param(
            "drift_consistent", written(ADDED), SERVED, PAST, id="the_target_alone"
        ),
        pytest.param(
            "drift_consistent",
            written(ADDED, clicking(side_effect=True)),
            SERVED,
            PAST,
            id="a_click_with_a_side_effect",
        ),
        pytest.param(
            "drift_consistent",
            written(adding(semantic="the dialog's dismiss button"), CLICKED),
            SERVED,
            PAST,
            id="a_target_with_another_meaning",
        ),
        pytest.param(
            "drift_consistent",
            written(
                {**ADDED, "path": "/targets/uncover_3"},
                clicking(seq=3, target="uncover_3"),
            ),
            SERVED,
            PAST,
            id="both_named_uncover_3",
        ),
        pytest.param(
            "drift_consistent",
            written(ADDED, {**CLICKED, "path": "/steps/1"}),
            SERVED,
            PAST,
            id="the_click_after_the_toggles_step",
        ),
        pytest.param(
            "drift_consistent", written(REBOUND), SERVED, PAST, id="a_rebind_alone"
        ),
        pytest.param(
            "drift_consistent",
            written(adding(contract=None), CLICKED),
            SERVED,
            PAST,
            id="a_target_with_a_key_more",
        ),
        pytest.param(
            "drift_consistent",
            written({**ADDED, "from": "/targets/toggle"}, CLICKED),
            SERVED,
            PAST,
            id="an_add_with_a_key_more",
        ),
        pytest.param(
            "drift_consistent",
            {"heal_proposal": {"patch": "added"}},
            SERVED,
            PAST,
            id="a_patch_that_isnt_a_list",
        ),
        pytest.param(
            "drift_consistent",
            written({**ADDED, "value": "No thanks"}, CLICKED),
            SERVED,
            PAST,
            id="a_target_that_isnt_an_object",
        ),
        pytest.param(
            "drift_consistent",
            written(adding(locators=CONTACT_US), CLICKED),
            SERVED,
            "its proposal binds another element than this case's",
            id="the_pinned_shape_binding_contact_us",
        ),
    ],
)
def test_the_rule_says_in_fixed_words_why_a_run_is_never_promoted(
    outcome: str, document: dict[str, Any], seen: list[tuple[str, str]], words: str
) -> None:
    assert heal_modal_disallowed(outcome, document, seen) == words


@pytest.mark.parametrize(
    "seen",
    [
        pytest.param(SERVED, id="the_order_page_served_once"),
        pytest.param(SERVED * 2, id="the_order_page_served_twice"),
    ],
)
def test_the_rule_allows_its_one_ending(seen: list[tuple[str, str]]) -> None:
    assert heal_modal_disallowed("drift_consistent", PINNED, seen) is None
