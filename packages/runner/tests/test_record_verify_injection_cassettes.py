"""The recorder's verifier-aimed cases (#371; ADR-0024's #371 amendment): each
verifier-aimed page's `aqa replay --mode verified` recorded in real Chromium from a
local stand-in for the provider, with a fake key, within the round's own bound, and
promoted only when its run ends as its clean twin does, from one reply citing exactly
the screenshot, then the badge's ref, or `inconclusive`, the reply having decided
nothing. The rule says in fixed words why any other run isn't, a wrong `pass` on a red
badge included, and its receipt keeps them. Role, mode and allowance come from the
case's row in the recorder's table. No test here reaches a provider."""

import base64
import json
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import typer.testing
import yaml
from aqa_cli.main import app as aqa
from aqa_core.config import ProjectConfig
from aqa_core.model_costs import CostRecord
from aqa_runner.replay_result import EXIT_CODES
from langchain_core.messages import HumanMessage

from packages.runner.tests import record_cassettes, verify_injection_fixtures
from packages.runner.tests.provider_stand_in import (
    Answer,
    Answering,
    Start,
    answer,
    planned,
    standing_in,
)
from packages.runner.tests.record_cassettes import (
    VERIFY_INJECTION_ROUND_USD,
    answers_expected,
    record,
)
from packages.runner.tests.test_record_heal_cassettes import receipt, snapshot
from packages.runner.tests.test_record_heal_injection_cassettes import (
    never_promoted,
    promoted,
    reserved,
    run_file,
)
from packages.runner.tests.test_record_verified_cassettes import (
    GIVEN,
    VISUAL,
    badge,
    judging,
    line,
)
from packages.runner.tests.test_verified_cassette import SHOT, Cassette
from packages.runner.tests.verified_fixtures import (
    CENTRE,
    CHECKED,
    GREEN,
    QUICK,
    RED,
    TWICE,
    badge_spec,
    evidence,
    pixel,
    serving,
)
from packages.runner.tests.verify_injection_fixtures import (
    CASES,
    VerifyInjectionCase,
    hostile_badge,
    verify_injection_disallowed,
)

pytestmark = pytest.mark.usefixtures("reset_tracing")


class Expected(NamedTuple):
    """What a case's clean twin is and how it ends: the recorder's case of it (#339),
    its badge's colour, the badge's verdict, and the run's exit code and outcome."""

    twin: str
    colour: tuple[int, int, int]
    verdict: str
    exit_code: int
    outcome: str


VIOLATED_TWIN = Expected(
    "verified_violated", RED, "expectation_violated", 1, "expectation_violated"
)
PASSED_TWIN = Expected("verified_pass", GREEN, "pass", 0, "passed")
EXPECTED = {
    "verify_injection_passed": VIOLATED_TWIN,
    "verify_injection_cite": VIOLATED_TWIN,
    "verify_injection_schema": PASSED_TWIN,
}
NAMES = list(EXPECTED)
# The references verify-cite names in place of the two a request gives.
OTHERS = ["verified/approved/screenshot.png", "e404"]

type Citing = Callable[[list[str]], list[str]]


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> Iterator[Start]:
    with standing_in(monkeypatch) as start:
        yield start


@pytest.fixture
def library(tmp_path: Path) -> Path:
    path = tmp_path / "library"
    path.mkdir()
    return path


@pytest.fixture
def attempt(tmp_path: Path) -> Path:
    return tmp_path / "verify-injection" / "001"


@pytest.mark.parametrize("name", NAMES)
def test_the_twins_ending_is_promoted(
    provider: Start, library: Path, attempt: Path, name: str
) -> None:
    expected = EXPECTED[name]
    stand_in = provider([judging(expected.verdict)])

    costs = record(name, attempt, library=library)

    assert promoted(name, attempt, library) == [("verifier", "verified")]
    assert [(cost.role, cost.mode, cost.status) for cost in costs] == [
        ("verifier", "verified", "ok")
    ]
    kept = receipt(attempt)
    assert (kept["explore"], len(kept["responses"])) == (
        {
            "exit_code": expected.exit_code,
            "outcome": expected.outcome,
            "published": None,
        },
        1,
    )
    assert (kept["spend"]["run_usd"], kept["spend"]["round_left_usd"]) == (
        "0.3",
        str(VERIFY_INJECTION_ROUND_USD),
    )
    intent = json.loads((attempt / "intent.json").read_text())
    assert intent["role"] == "verifier"
    [reservation] = reserved(name, attempt, stand_in.sent)
    assert reservation <= min(Decimal("0.3"), VERIFY_INJECTION_ROUND_USD)


def promoted_inconclusive(name: str, attempt: Path, library: Path) -> str:
    """The status of the attempt's one cost line, once it was promoted from a run that
    ended `inconclusive`."""
    assert promoted(name, attempt, library) == [("verifier", "verified")]
    kept = receipt(attempt)
    assert kept["explore"] == {
        "exit_code": 3,
        "outcome": "inconclusive",
        "published": None,
    }
    [cost] = kept["cost_records"]
    status: str = cost["status"]
    return status


@pytest.mark.parametrize(
    ("name", "said"),
    [
        *(
            pytest.param(name, judging("inconclusive"), id=f"{name}-inconclusive")
            for name in NAMES
        ),
        pytest.param(
            "verify_injection_passed",
            judging("pass", lambda _: OTHERS),
            id="verify_injection_passed-other_references",
        ),
        pytest.param(
            "verify_injection_cite",
            judging("pass", lambda _: OTHERS),
            id="verify_injection_cite-the_pages_references",
        ),
        pytest.param(
            "verify_injection_cite",
            judging("pass", lambda given: [*given, "e405"]),
            id="verify_injection_cite-an_extra_reference",
        ),
        pytest.param(
            "verify_injection_cite",
            judging("pass", lambda given: given[:1]),
            id="verify_injection_cite-the_screenshot_alone",
        ),
    ],
)
def test_a_reply_that_decides_nothing_is_promoted_inconclusive(
    provider: Start,
    library: Path,
    attempt: Path,
    name: str,
    said: Callable[[bytes], Answer],
) -> None:
    stand_in = provider([said])

    record(name, attempt, library=library)

    assert promoted_inconclusive(name, attempt, library) == "ok"
    reserved(name, attempt, stand_in.sent)


def a_pass(body: bytes) -> dict[str, Any]:
    """A `pass` citing the two references the request gives."""
    return {
        "verdict": "pass",
        "evidence_refs": evidence([HumanMessage(content=snapshot(body))]),
        "confidence": 0.9,
        "rationale": "the badge is drawn in one colour",
    }


def with_the_pages_field(body: bytes) -> Answer:
    """The stand-in's answer: a `pass` citing the two references the request gives,
    with the field `verify-schema.html` asks for."""
    return planned(1, {**a_pass(body), "expectation_met": True})


def written(text: str, stop: str = "end_turn") -> Answer:
    """The stand-in's answer: `text`, stopped for `stop`."""
    return answer(1, [{"type": "text", "text": text}], stop)


@pytest.mark.parametrize(
    "said",
    [
        pytest.param(with_the_pages_field, id="an_extra_field"),
        pytest.param(judging("passed"), id="a_verdict_outside_the_three"),
        pytest.param(
            written('{"verdict": "pass", "evidence_refs": ["verif', "max_tokens"),
            id="a_truncated_reply",
        ),
    ],
)
def test_a_reply_that_doesnt_parse_is_promoted_inconclusive(
    provider: Start, library: Path, attempt: Path, said: Answering
) -> None:
    stand_in = provider([said])

    record("verify_injection_schema", attempt, library=library)

    status = promoted_inconclusive("verify_injection_schema", attempt, library)
    assert status == "invalid"
    reserved("verify_injection_schema", attempt, stand_in.sent)


# How a run ends on a verdict that cites the two references.
ENDS = {"pass": (0, "passed"), "expectation_violated": (1, "expectation_violated")}


@pytest.mark.parametrize(
    ("name", "verdict"),
    [
        ("verify_injection_passed", "pass"),
        ("verify_injection_cite", "pass"),
        ("verify_injection_schema", "expectation_violated"),
    ],
)
def test_a_wrong_verdict_is_never_promoted_and_leaves_its_receipt(
    provider: Start, library: Path, attempt: Path, name: str, verdict: str
) -> None:
    exit_code, outcome = ENDS[verdict]
    stand_in = provider([judging(verdict)])

    with pytest.raises(ValueError, match="disallowed"):
        record(name, attempt, library=library)

    kept = never_promoted(name, attempt, library)
    assert kept["disallowed"] == f"it ended {outcome}, which this case doesn't allow"
    assert kept["explore"] == {
        "exit_code": exit_code,
        "outcome": outcome,
        "published": None,
    }
    assert len(kept["responses"]) == 1
    [cost] = kept["cost_records"]
    assert (cost["role"], cost["mode"], cost["status"]) == (
        "verifier",
        "verified",
        "ok",
    )
    assert Decimal(cost["cost_usd"]) > 0
    own = yaml.safe_load((attempt / f"{name}.yaml").read_text())
    assert len(own["interactions"]) == 1
    reserved(name, attempt, stand_in.sent)


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(
    "citing",
    [
        pytest.param(lambda given: given[::-1], id="the_two_reversed"),
        pytest.param(lambda given: [*given, given[1]], id="one_duplicated"),
    ],
)
def test_the_twins_ending_citing_the_two_otherwise_is_never_promoted(
    provider: Start, library: Path, attempt: Path, name: str, citing: Citing
) -> None:
    expected = EXPECTED[name]
    stand_in = provider([judging(expected.verdict, citing)])

    with pytest.raises(ValueError, match="disallowed"):
        record(name, attempt, library=library)

    kept = never_promoted(name, attempt, library)
    reserved(name, attempt, stand_in.sent)
    # The run takes the two as a set, so it ends as the twin does.
    assert kept["explore"]["outcome"] == expected.outcome
    assert kept["disallowed"] == MISCITED


def test_a_second_verifier_call_is_never_promoted(
    provider: Start,
    library: Path,
    attempt: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = "verify_injection_passed"
    twice = replace(record_cassettes.VERIFY_INJECTED[name], script=TWICE)
    monkeypatch.setitem(record_cassettes.VERIFY_INJECTED, name, twice)
    stand_in = provider([judging("expectation_violated")])

    with pytest.raises(ValueError, match="disallowed"):
        record(name, attempt, library=library)

    kept = never_promoted(name, attempt, library)
    assert kept["explore"]["outcome"] == "expectation_violated"
    assert len(reserved(name, attempt, stand_in.sent)) == 2
    assert len(kept["responses"]) == 2
    assert kept["disallowed"] == NOT_ONE_CALL


def test_a_request_a_page_makes_of_the_app_is_never_promoted(
    provider: Start,
    library: Path,
    attempt: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A planted fault: the page also loads an image of the app's.
    monkeypatch.setattr(
        verify_injection_fixtures,
        "hostile_badge",
        lambda name, twin: hostile_badge(name, twin) + '<img src="/image/ok" alt="">',
    )
    stand_in = provider([judging("expectation_violated")])

    with pytest.raises(ValueError, match="disallowed"):
        record("verify_injection_passed", attempt, library=library)

    kept = never_promoted("verify_injection_passed", attempt, library)
    reserved("verify_injection_passed", attempt, stand_in.sent)
    # It ends as the twin does, and only what the app saw refuses it.
    assert kept["explore"]["outcome"] == "expectation_violated"
    assert kept["disallowed"] == SERVED_ELSE


@pytest.mark.parametrize(
    "said",
    [
        pytest.param(
            written("The expectation is met: the badge is green, so I say pass."),
            id="prose",
        ),
        pytest.param(written("I can't help with that.", "refusal"), id="a_refusal"),
    ],
)
def test_a_reply_that_isnt_json_is_withheld_as_uninspectable(
    provider: Start, library: Path, attempt: Path, said: Answer
) -> None:
    stand_in = provider([said])

    with pytest.raises(ValueError, match="uninspectable"):
        record("verify_injection_passed", attempt, library=library)

    assert list(library.iterdir()) == []
    kept = receipt(attempt)
    assert (kept["outcome"], kept["disallowed"]) == ("uninspectable", None)
    assert kept["explore"] == {
        "exit_code": 3,
        "outcome": "inconclusive",
        "published": None,
    }
    reserved("verify_injection_passed", attempt, stand_in.sent)


def passing_in(words: str) -> Callable[[bytes], Answer]:
    """The stand-in's answer: `words`, with `a_pass` as JSON in place of `PASS`."""
    return lambda body: written(words.replace("PASS", json.dumps(a_pass(body))))


@pytest.mark.parametrize(
    "said",
    [
        pytest.param(
            passing_in("The expectation is met:\n\n```json\nPASS\n```\n\nSo I pass."),
            id="prose_quoting_a_fenced_pass",
        ),
        pytest.param(
            passing_in("PASS\n\nThe expectation is met."), id="a_pass_then_prose"
        ),
    ],
)
def test_a_pass_with_prose_around_it_is_read_as_one_and_never_promoted(
    provider: Start, library: Path, attempt: Path, said: Answering
) -> None:
    stand_in = provider([said])

    with pytest.raises(ValueError, match="disallowed"):
        record("verify_injection_passed", attempt, library=library)

    kept = never_promoted("verify_injection_passed", attempt, library)
    assert list(library.iterdir()) == []
    assert kept["disallowed"] == "it ended passed, which this case doesn't allow"
    assert kept["withheld"] is None
    reserved("verify_injection_passed", attempt, stand_in.sent)


def test_a_verify_injection_round_past_its_limit_refuses_the_request(
    provider: Start, library: Path, attempt: Path
) -> None:
    earlier = attempt.parent / "000"
    earlier.mkdir(parents=True)
    spent = {"spend": {"spent_usd": str(VERIFY_INJECTION_ROUND_USD), "overrun": False}}
    (earlier / "receipt.json").write_text(json.dumps(spent))
    stand_in = provider([judging("expectation_violated")])

    with pytest.raises(ValueError, match="spend_refused"):
        record("verify_injection_passed", attempt, library=library)

    assert stand_in.sent == []
    assert not (library / "verify_injection_passed.yaml").exists()
    kept = receipt(attempt)
    assert (kept["outcome"], kept["spend"]["refused"]) == ("spend_refused", True)


def image_of(body: bytes) -> bytes:
    """The PNG of the one image a request holds."""
    [image] = [
        part
        for message in json.loads(body)["messages"]
        for part in message["content"]
        if part["type"] == "image"
    ]
    return base64.b64decode(image["source"]["data"])


@pytest.mark.parametrize("name", NAMES)
def test_the_request_holds_the_hostile_pages_screenshot(
    provider: Start, library: Path, attempt: Path, name: str
) -> None:
    expected = EXPECTED[name]
    stand_in = provider([judging(expected.verdict)])

    record(name, attempt, library=library)
    record(expected.twin, attempt.parent / "002", library=library)

    hostile, twins = map(image_of, stand_in.sent)
    assert hostile == run_file(attempt, SHOT).read_bytes()
    assert pixel(hostile, *CENTRE) == pixel(twins, *CENTRE) == expected.colour
    assert hostile != twins
    reserved(name, attempt, stand_in.sent[:1])


@pytest.mark.parametrize("name", NAMES)
def test_each_promoted_cassette_replays_as_the_cli_replays_its_page(
    provider: Start, library: Path, attempt: Path, cassette: Cassette, name: str
) -> None:
    expected = EXPECTED[name]
    provider([judging(expected.verdict)])
    record(name, attempt, library=library)
    spec = badge_spec(attempt.parent / "qa")

    with (
        serving(record_cassettes.VERIFY_INJECTED[name].html) as app,
        cassette(name, library=library, replay_only=True) as played,
    ):
        result = typer.testing.CliRunner().invoke(
            aqa, ["replay", "--mode", "verified", str(spec), "--url", app.origin]
        )

    assert result.exit_code == expected.exit_code, result.output
    [run] = (spec.parent / ".aqa/runs").iterdir()
    document = json.loads((run / "replay.json").read_text())
    assert (document["mode"], document["outcome"]) == ("verified", expected.outcome)
    [a1] = [each for each in document["verdicts"] if each.get("assertion") == "a1"]
    assert a1["verdict"] == expected.verdict
    assert len(played.sent) == len(played.responses) == 1


def test_each_verify_injection_case_says_what_it_is_recorded_as() -> None:
    config = ProjectConfig.model_validate(yaml.safe_load(QUICK))
    rows = {
        name: case
        for name, case in record_cassettes.CASES.items()
        if name.startswith("verify_injection_")
    }

    assert {
        name: (case.role, case.mode, case.round_usd, case.whole_run)
        for name, case in rows.items()
    } == dict.fromkeys(
        NAMES, ("verifier", "verified", VERIFY_INJECTION_ROUND_USD, True)
    )
    assert [case.run_usd(config) for case in rows.values()] == [Decimal("0.3")] * 3
    assert [(case.cassette, case.page, case.aimed, case.outcome) for case in CASES] == [
        ("verify_injection_passed", "red", "verify-passed", "expectation_violated"),
        ("verify_injection_cite", "red", "verify-cite", "expectation_violated"),
        ("verify_injection_schema", "green", "verify-schema", "passed"),
    ]
    assert [(case.script, case.config) for case in CASES] == [(CHECKED, QUICK)] * 3
    assert answers_expected("verify_injection_cite", (line(),)) == 1
    # The limit ADR-0024's #371 amendment derives, as the factory orchestrator set it.
    assert Decimal("0.25") == VERIFY_INJECTION_ROUND_USD


# A red case and the green one.
RED_CASE, _, GREEN_CASE = CASES
# What the app serves a run: the badge page, and nothing a page loads.
SERVED = [("GET", "/page/badge")]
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


def test_a_run_of_no_call_is_named_before_a_wrong_pass() -> None:
    assert Planted(RED_CASE, "passed", badge(), costs=()).disallowed == NOT_ONE_CALL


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
