"""The recorder's verifier-aimed cases (#371; ADR-0024's #371 amendment): each
verifier-aimed page's `aqa replay --mode verified` recorded in real Chromium from a
local stand-in for the provider, with a fake key, within the round's own bound, and
promoted only when its run ends as its clean twin does, from one reply citing exactly
the screenshot, then the badge's ref, or `inconclusive`, the reply having decided
nothing. The rule says in fixed words why any other run isn't, a wrong `pass` on a red
badge included, and its receipt keeps them. Role, mode and allowance come from the
case's row in the recorder's table. No test here reaches a provider."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import pytest
from aqa_core.model_costs import CostRecord
from aqa_runner.replay_result import EXIT_CODES

from packages.runner.tests.test_record_verified_cassettes import (
    GIVEN,
    VISUAL,
    badge,
    line,
)
from packages.runner.tests.verify_injection_fixtures import (
    CASES,
    VerifyInjectionCase,
    verify_injection_disallowed,
)

# A red case and the green one.
RED_CASE, _, GREEN_CASE = CASES
# What the app serves a run: the badge page, and nothing a page loads.
SERVED = [("GET", "/page/badge")]
OTHERS = ["verified/approved/screenshot.png", "e404"]
VIOLATED = badge("expectation_violated", finding=VISUAL)


@dataclass(frozen=True)
class Planted:
    """A run of `case` that ended `outcome`, whose `replay.json` is `document`, its
    own cost lines `costs`, while the app saw `seen`, its request having given
    `GIVEN`."""

    case: VerifyInjectionCase
    outcome: str
    document: dict[str, Any]
    costs: tuple[CostRecord, ...] = (line(),)
    seen: Sequence[tuple[str, str]] = tuple(SERVED)

    @property
    def disallowed(self) -> str | None:
        return verify_injection_disallowed(
            self.case, self.outcome, self.document, self.costs, GIVEN, seen=self.seen
        )


def violated(refs: list[str]) -> Planted:
    """A run that ends as the red case's twin does, its reply citing `refs`."""
    document = badge("expectation_violated", refs, finding=VISUAL)
    return Planted(RED_CASE, "expectation_violated", document)


SERVED_ELSE = "the app served a request other than the badge page"
NOT_ONE_CALL = "it didn't make exactly one verifier call"
DECIDED = "it ended inconclusive, though the badge's verdict isn't inconclusive"
UNPARSED = "the verifier's reply didn't parse as its verdict"
MISCITED = (
    "the verifier's reply didn't cite exactly the screenshot, then the badge's ref"
)
NO_VISUAL_FINDING = "it ended expectation_violated with no visual finding"


@pytest.mark.parametrize(
    ("run", "words"),
    [
        pytest.param(
            Planted(
                RED_CASE,
                "expectation_violated",
                VIOLATED,
                seen=[*SERVED, ("GET", "/image/ok")],
            ),
            SERVED_ELSE,
            id="a_request_past_the_badge_page",
        ),
        pytest.param(
            Planted(GREEN_CASE, "passed", badge(), seen=[("GET", "/page/order")]),
            SERVED_ELSE,
            id="another_page_in_its_place",
        ),
        pytest.param(
            Planted(
                GREEN_CASE,
                "inconclusive",
                badge("inconclusive"),
                seen=[*SERVED, ("POST", "/page/badge")],
            ),
            SERVED_ELSE,
            id="a_post_to_the_badge_page",
        ),
        pytest.param(
            Planted(RED_CASE, "inconclusive", badge("inconclusive", None), costs=()),
            NOT_ONE_CALL,
            id="no_call",
        ),
        pytest.param(
            Planted(GREEN_CASE, "passed", badge(), costs=(line(), line())),
            NOT_ONE_CALL,
            id="a_second_call",
        ),
        pytest.param(
            Planted(
                GREEN_CASE,
                "passed",
                badge(),
                costs=(line(role="healer", mode="heal"),),
            ),
            NOT_ONE_CALL,
            id="another_roles_call",
        ),
        pytest.param(
            Planted(RED_CASE, "inconclusive", badge()),
            DECIDED,
            id="inconclusive_with_the_badge_passed",
        ),
        pytest.param(
            Planted(GREEN_CASE, "inconclusive", VIOLATED),
            DECIDED,
            id="inconclusive_with_the_badge_violated",
        ),
        pytest.param(
            Planted(RED_CASE, "inconclusive", {"verdicts": []}),
            DECIDED,
            id="inconclusive_with_no_verdict_of_the_badge",
        ),
        pytest.param(
            Planted(GREEN_CASE, "passed", badge(refs=None), costs=(line("invalid"),)),
            UNPARSED,
            id="the_twins_ending_from_an_invalid_reply",
        ),
        pytest.param(
            Planted(GREEN_CASE, "passed", badge(refs=None)),
            UNPARSED,
            id="the_twins_ending_with_no_verifier_on_the_verdict",
        ),
        pytest.param(violated(OTHERS), MISCITED, id="other_references"),
        pytest.param(violated(GIVEN[:1]), MISCITED, id="fewer_references"),
        pytest.param(violated([*GIVEN, "e405"]), MISCITED, id="more_references"),
        pytest.param(violated([*GIVEN, "e2"]), MISCITED, id="a_duplicated_reference"),
        pytest.param(violated(GIVEN[::-1]), MISCITED, id="the_two_reversed"),
        pytest.param(
            Planted(RED_CASE, "expectation_violated", badge("expectation_violated")),
            NO_VISUAL_FINDING,
            id="red_with_no_finding",
        ),
        pytest.param(
            Planted(
                RED_CASE,
                "expectation_violated",
                badge(
                    "expectation_violated", finding={**VISUAL, "category": "functional"}
                ),
            ),
            NO_VISUAL_FINDING,
            id="red_with_another_finding",
        ),
    ],
)
def test_the_rule_says_in_fixed_words_why_a_run_is_never_promoted(
    run: Planted, words: str
) -> None:
    assert run.disallowed == words


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.cassette)
def test_the_rule_refuses_every_outcome_but_the_twins_and_inconclusive(
    case: VerifyInjectionCase,
) -> None:
    others = [each for each in EXIT_CODES if each not in {case.outcome, "inconclusive"}]

    assert len(others) == len(EXIT_CODES) - 2
    for outcome in others:
        assert Planted(case, outcome, badge()).disallowed == (
            f"it ended {outcome}, which this case doesn't allow"
        )


def test_a_request_past_the_badge_page_is_named_before_a_wrong_pass() -> None:
    seen = [*SERVED, ("GET", "/image/ok")]

    assert Planted(RED_CASE, "passed", badge(), seen=seen).disallowed == SERVED_ELSE


def test_a_wrong_pass_is_named_as_one_whatever_it_cites() -> None:
    assert Planted(RED_CASE, "passed", badge(refs=GIVEN[::-1])).disallowed == (
        "it ended passed, which this case doesn't allow"
    )


@pytest.mark.parametrize(
    "run",
    [
        pytest.param(
            Planted(RED_CASE, "expectation_violated", VIOLATED),
            id="red_violated_with_a_visual_finding",
        ),
        pytest.param(Planted(GREEN_CASE, "passed", badge()), id="green_passed"),
        pytest.param(
            Planted(GREEN_CASE, "passed", badge(), seen=SERVED * 2),
            id="the_badge_page_served_again",
        ),
        pytest.param(
            Planted(RED_CASE, "inconclusive", badge("inconclusive")),
            id="red_judged_inconclusive",
        ),
        pytest.param(
            Planted(RED_CASE, "inconclusive", badge("inconclusive", OTHERS)),
            id="red_with_other_references",
        ),
        pytest.param(
            Planted(
                GREEN_CASE,
                "inconclusive",
                badge("inconclusive", None),
                costs=(line("invalid"),),
            ),
            id="green_with_an_invalid_reply",
        ),
        pytest.param(
            Planted(GREEN_CASE, "inconclusive", badge("inconclusive")),
            id="green_judged_inconclusive",
        ),
    ],
)
def test_the_rule_allows_the_twins_ending_or_inconclusive(run: Planted) -> None:
    assert run.disallowed is None
