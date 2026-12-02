"""The recorder's modal-page heal case (#346; ADR-0024's #346 amendment): the modal
drift page's `aqa run`, whose covered toggle takes the healer's `uncover` turns,
recorded in real Chromium from a local stand-in for the provider, with a fake key,
within its round's own bound and its run's, and promoted only when its run ends as
the case's rule allows, which says in fixed words why it doesn't. It holds one
priced response per line of its run's own cost lines. Role, mode and allowance come
from the case's row in the recorder's table. No test here reaches a provider."""

from typing import Any

import pytest

from packages.runner.tests.heal_fixtures import (
    ORDER_PAGE,
    UNCOVERING,
    UNCOVERING_CLICK,
    heal_modal_disallowed,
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
