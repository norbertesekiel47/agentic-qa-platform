"""A control that the snapshot prints without its name (#532; ADR-0025's #532
amendment). Playwright leaves a name out when the elements inside the control
already show its words, as in a store's payment choice. The runner reads it from
the lines under the control's ref, and uses it only when the page's role locator
finds the control by it."""

from collections.abc import Iterator
from pathlib import Path
from typing import Final, NamedTuple

import pytest
from aqa_core.compiled import ByCss, ByRole, Locator
from aqa_runner import locator_generation
from aqa_runner.binding import ENGINE, is_among
from aqa_runner.browser_session import BrowserSession
from aqa_runner.locator_generation import (
    GeneratedUse,
    LocatorError,
    Seen,
    TargetUses,
    name_under,
    seen_element,
    snapshot_elements,
)
from aqa_runner.locators import name_pattern
from aqa_runner.navigator import AssertCheck, Click, Finish
from aqa_runner.navigator_tools import ActionResult, Attempt, Finished
from aqa_runner.redaction import Redactor
from aqa_runner.snapshot_refs import LEFT_OUT
from playwright.async_api import ElementHandle, Error
from playwright.async_api import Locator as PlaywrightLocator

from packages.runner.tests import executor_fixtures as fx
from packages.runner.tests.explore_graph_fixtures import Move, tool
from packages.runner.tests.heal_fixtures import (
    MOVED,
    NO_POINT,
    NO_TOOL,
    Healed,
    basis,
    healed,
    outcomes,
    rebinding,
)
from packages.runner.tests.navigator_fixtures import bound, on_app
from packages.runner.tests.pilot_pages import in_session, put
from packages.runner.tests.secret_fixtures import (
    BOUND_AT_START,
    FAKE_VALUE,
    OTHER_FAKE_VALUE,
)
from packages.runner.tests.test_every_locator_replay import replayed
from packages.runner.tests.test_heal_bind import GOES_BUSY, SECRET_CONFIG, locators_of
from packages.runner.tests.test_held_values import checking
from packages.runner.tests.test_label_click_runs import options_spec_at, picks
from packages.runner.tests.test_label_for import Choice, chooses, chosen_once
from packages.runner.tests.test_locator_generation import ref_of
from packages.runner.tests.test_navigator_checks import BY, COMPILED, refs
from packages.runner.tests.test_navigator_refusals import NAMES_LABEL
from packages.runner.tests.test_replay_repairs import secret_spec_at


def under(*lines: str, control: str = "- radio [ref=e21] [cursor=pointer]:") -> str:
    """A snapshot whose `control` has `lines` under it, and has another beside it."""
    return "\n".join(
        [
            "- radiogroup [ref=e20]:",
            f"  {control}",
            *(f"    {line}" for line in lines),
            "  - radio [ref=e30] [cursor=pointer]:",
            "    - paragraph [ref=e31]: Manual Payment",
        ]
    )


@pytest.mark.parametrize(
    ("lines", "name"),
    [
        pytest.param(
            [
                "- generic [ref=e22]:",
                "  - radio [checked] [ref=e23]",
                "  - paragraph [ref=e24]: Credit card",
            ],
            "Credit card",
            id="an-elements-text",
        ),
        pytest.param(
            ["- text: Delete", '- strong [ref=e22]: "3"', "- text: files"],
            "Delete 3 files",
            id="every-line-in-order",
        ),
        pytest.param(
            ['- img "Shoe" [ref=e22]:', "  - text: a boot", "- paragraph: Boots"],
            "Shoe Boots",
            id="a-name-and-nothing-under-it",
        ),
        pytest.param(
            ["- /url: /shoes", '- /placeholder: "a: b"', "- paragraph: Boots"],
            "Boots",
            id="no-property",
        ),
        pytest.param(
            [
                "- paragraph [ref=e22]: Pay",
                "- generic [aria-hidden] [ref=e23]:",
                "  - paragraph [ref=e24]: now",
                '- img "later" [aria-hidden] [ref=e25]',
                "- paragraph [ref=e26]: here",
            ],
            "Pay here",
            id="nothing-hidden",
        ),
        pytest.param(
            ["- 'heading \"It''s: \\\"new\\\" [aria-hidden]\" [level=3] [ref=e22]'"],
            'It\'s: "new" [aria-hidden]',
            id="a-quoted-key",
        ),
        pytest.param(
            [r'- paragraph [ref=e22]: "Pay: \"now\" #1"'],
            'Pay: "now" #1',
            id="a-quoted-text",
        ),
        pytest.param(
            ["- text: \ue001 Pay", "- paragraph [ref=e22]", "- text: \u00a0now\u00ad"],
            "Pay now",
            id="normalized",
        ),
        pytest.param(["- text: " + "a" * 100], "a" * 100, id="100-characters"),
    ],
)
def test_the_lines_under_a_control_spell_its_name(lines: list[str], name: str) -> None:
    snapshot = under(*lines)

    assert name_under(snapshot, "e21") == name
    assert name_under(snapshot, "e30") == "Manual Payment"


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param([], id="none"),
        pytest.param(["- radio [checked] [ref=e22]"], id="no-words"),
        pytest.param(["- paragraph [ref=e22]: \ue001"], id="only-a-glyph"),
        pytest.param(["- text: " + "a" * 101], id="101-characters"),
        pytest.param(
            ["- paragraph: Credit", "- img /card/ [ref=e22]"], id="a-name-like-a-regex"
        ),
        pytest.param(
            ["- paragraph: Credit", r'- text: "\x01 card"'], id="a-control-character"
        ),
        pytest.param(["- text: Credit \ud800 card"], id="a-lone-surrogate"),
        pytest.param(['- img "\\ud800" [ref=e22]'], id="a-lone-surrogate-in-a-name"),
        pytest.param(
            ["- paragraph: Credit", f"- iframe {LEFT_OUT}"], id="a-frame-left-out"
        ),
    ],
)
def test_lines_that_dont_spell_a_name_give_none(lines: list[str]) -> None:
    assert name_under(under(*lines), "e21") is None


@pytest.mark.parametrize(
    "control",
    [
        pytest.param('- button "Close it" [ref=e21]:', id="its-line-has-a-name"),
        pytest.param("- button /close it/ [ref=e21]:", id="a-name-like-a-regex"),
        pytest.param("- listitem [ref=e21]:", id="no-control"),
        pytest.param("- button [ref=e40]:", id="another-ref"),
    ],
)
def test_nothing_is_read_under_any_other_line(control: str) -> None:
    assert name_under(under("- paragraph: x", control=control), "e21") is None


def test_a_name_that_the_scan_cut_an_escape_of_is_none() -> None:
    # Playwright writes a backspace as `\b`, whose `b` the value takes.
    scan = Redactor([bound("http://127.0.0.1", "bfake-value-49")])
    snapshot = scan.redact(under(r'- img "\bfake-value-49" [ref=e22]'))

    assert r'img "\[SECRET:TEST_PASSWORD]"' in snapshot
    assert snapshot_elements(snapshot)["e22"] == ("img", None)
    assert name_under(snapshot, "e21") is None


_FILE = Path(__file__).resolve().parents[3] / "tests/fixtures/pages/labels/paying.html"
PAGE: Final = _FILE.read_text()
MEANING: Final = "the payment option the spec chooses"
CARD: Final = Choice("card", "Credit card")
BY_NAME: Final = ByRole(role="radio", name="Credit card")
BUTTON: Final = ByCss(css="button")
SPAN: Final = ByCss(css="span")
REFUSED: Final = (
    f"{MEANING}: no locator of the grammar finds the span element alone for an action"
)

# A store's choice, as the issue has it, and the radio with no name inside it.
INNER: Final = (
    '<button type="button" role="radio" aria-checked="true"><div></div></button>'
)


def choice(words: str = "Credit card", inner: str = "") -> str:
    return (
        '<span role="radio" aria-checked="false" tabindex="0" style="cursor:pointer">'
        f"<div>{inner}<p>{words}</p></div></span>"
    )


def choices(*each: str) -> str:
    return f'<div role="radiogroup">{"".join(each)}</div>'


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[fx.App]:
    monkeypatch.setitem(fx.PAGES, "paying", PAGE)
    with fx.serving_app() as served:
        yield served


def test_a_choice_is_explored_by_the_name_under_it_then_replays(
    app: fx.App, tmp_path: Path
) -> None:
    async def choosing(attempt: Attempt) -> tuple[list[ActionResult], Finished]:
        card = ref_of(attempt.observation or "", "radio")
        # A meaning that holds the name is refused (ADR-0025's #234 amendment).
        labelled = await attempt.act(Click(ref=card, meaning="the Credit card option"))
        assert fx.read_steps(attempt.record.path) == []
        assert app.paths() == ["/page/paying"]
        done = await attempt.act(Click(ref=card, meaning=MEANING))
        await attempt.observe()
        chosen = refs(attempt, "- paragraph")[-1]
        await attempt.check(AssertCheck(check_id="a1", ref=chosen))
        ended = await attempt.finish(Finish(steps=(1,)), lambda: BY)
        return [labelled, done], ended

    told, ended = on_app(
        app,
        tmp_path,
        choosing,
        page="/page/paying",
        plan=checking("what the page says was chosen", text="Credit card chosen"),
    )

    assert [result.text for result in told] == [
        f"click {NAMES_LABEL}",
        "step 1 ran, and the page settled",
    ]
    assert (ended.text, picks(app.seen)) == (COMPILED, ["/did/card"])
    assert ended.script is not None
    assert ended.script.targets["t1"].locators == (BY_NAME,)

    app.seen.clear()
    run = replayed(app, tmp_path / "again", ended.script, PAGE, every=True)

    chosen_once(app, run, CARD)


async def looked_at(
    session: BrowserSession, html: str, role: str, nth: int = 0
) -> Seen:
    """The `nth` element that the snapshot of the page `html` gives `role`."""
    await put(session, html)
    snapshot = await session.snapshot()
    return await seen_element(session, snapshot, ref_of(snapshot, role, nth=nth))


async def located(
    session: BrowserSession, seen: Seen, use: GeneratedUse, *, checks_text: bool = False
) -> tuple[Locator, ...] | str:
    """The locators that `use` of the element `seen` gets, or its refusal."""
    uses = TargetUses(MEANING, checks_text=checks_text)
    try:
        await uses.add(session.page, seen, use)
    except LocatorError as refused:
        return str(refused)
    [target] = uses.targets
    return target.locators


def names(handed: list[str]) -> set[str]:
    """The name patterns that Playwright was handed (`locators.name_pattern`)."""
    return {text for text in handed if text.startswith("^")}


def questions(handed: list[str]) -> int:
    """How often the page was asked whether an element is among others (`is_among`)."""
    return sum(text.startswith(f"{ENGINE}=is:") for text in handed)


class Case(NamedTuple):
    """A page, the control of it that is clicked, what the click gets, the names it
    was looked for by, and whether the page was asked about the one under it."""

    html: str
    role: str
    kept: tuple[Locator, ...] | str
    names: tuple[str, ...]
    asked: bool = True
    nth: int = 0


BESIDE: Final = choice("Manual Payment")
ACTIONS: Final = {
    "alone": Case(choices(choice()), "radio", (BY_NAME, SPAN), ("Credit card",)),
    "alone, with a radio inside": Case(
        choices(choice(inner=INNER)), "radio", (BY_NAME, SPAN), ("Credit card",)
    ),
    "beside another": Case(
        choices(choice(), BESIDE), "radio", (BY_NAME,), ("Credit card",)
    ),
    "beside another, with a radio inside": Case(
        choices(choice(inner=INNER), choice("Manual Payment", INNER)),
        "radio",
        (BY_NAME,),
        ("Credit card",),
    ),
    "words and a price": Case(
        "<button><p>Express</p><span>10.00</span></button>",
        "button",
        (ByRole(role="button", name="Express 10.00"), BUTTON),
        ("Express 10.00",),
    ),
    "a link by its heading": Case(
        '<a href="/boots"><h2>Boots</h2><p>Warm</p></a>',
        "link",
        (ByRole(role="link", name="Boots Warm"), ByCss(css='a[href="/boots"]')),
        ("Boots Warm",),
    ),
    "a hidden part": Case(
        '<button><p>Pay</p><p aria-hidden="true">now</p></button>',
        "button",
        (ByRole(role="button", name="Pay"), BUTTON),
        ("Pay",),
    ),
    "one name in two boxes": Case(
        f'<div id="now">{choice()}</div><div id="later">{choice()}</div>',
        "radio",
        tuple(
            each.model_copy(update={"scope": ByCss(css="#now")})
            for each in (BY_NAME, SPAN)
        ),
        ("Credit card",),
    ),
    "one name in one box": Case(
        choices(choice(), choice()), "radio", REFUSED, ("Credit card",)
    ),
    "100 characters": Case(
        f"<button><p>{'a' * 100}</p></button>",
        "button",
        (ByRole(role="button", name="a" * 100), BUTTON),
        ("a" * 100,),
    ),
    "101 characters": Case(
        f"<button><p>{'a' * 101}</p></button>", "button", (BUTTON,), (), asked=False
    ),
    "the radio inside": Case(
        choices(choice(inner=INNER)),
        "radio",
        (ByCss(css="button[type=button]"),),
        (),
        asked=False,
        nth=1,
    ),
    "a glyph for a name": Case(
        "<button><p>&#xe001;</p></button>", "button", (BUTTON,), (), asked=False
    ),
    "a name on its line": Case(
        '<button aria-label="Close it"><p>x</p></button>',
        "button",
        (ByRole(role="button", name="Close it"), BUTTON),
        ("Close it",),
        asked=False,
    ),
}


def test_an_action_gets_the_name_under_a_control_that_the_page_confirms(
    handed: list[str],
) -> None:
    async def scenario(session: BrowserSession) -> dict[str, object]:
        found: dict[str, object] = {}
        for page, case in ACTIONS.items():
            seen = await looked_at(session, case.html, case.role, case.nth)
            handed.clear()
            kept = await located(session, seen, "click")
            found[page] = (kept, names(handed), questions(handed))
        return found

    assert in_session(scenario) == {
        page: (case.kept, set(map(name_pattern, case.names)), int(case.asked))
        for page, case in ACTIONS.items()
    }


ONLY_ROLE: Final = (ByRole(role="button"), BUTTON)


def test_an_assertion_gets_the_name_under_a_control_when_no_check_reads_its_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def breaking(_found: PlaywrightLocator, _element: ElementHandle) -> bool:
        raise Error("Execution context was destroyed")

    async def scenario(session: BrowserSession) -> dict[str, object]:
        beside = await looked_at(session, choices(choice(), BESIDE), "radio")
        found: dict[str, object] = {
            "a choice beside another": await located(session, beside, "assertion")
        }
        alone = await looked_at(session, choices(choice()), "radio")
        found["a choice whose text is read"] = await located(
            session, alone, "assertion", checks_text=True
        )
        joined = "<button><strong>Save</strong><em>all</em></button>"
        found["a name the lines spell otherwise"] = await located(
            session, await looked_at(session, joined, "button"), "assertion"
        )
        pay = await looked_at(session, "<button><p>Pay</p></button>", "button")
        with monkeypatch.context() as patch:
            patch.setattr(locator_generation, "is_among", breaking)
            found["a page that breaks the question"] = await located(
                session, pay, "assertion"
            )
        await session.page.eval_on_selector("p", "(p) => { p.textContent = 'Sent'; }")
        found["a name that changed"] = await located(session, pay, "assertion")
        boxed = f'<div id="now">{choices(choice(), BESIDE)}</div>'
        going = await looked_at(session, boxed, "radio")
        uses = TargetUses(MEANING, checks_text=False)
        await uses.see_for_negative_check(session.page, going)
        await session.page.eval_on_selector("[role=radio]", "(each) => each.remove()")
        await uses.add_negative_check(session.page)
        found["a choice that is gone"] = uses.targets[0].locators
        return found

    assert in_session(scenario) == {
        "a choice beside another": (BY_NAME,),
        "a choice whose text is read": (ByRole(role="radio"), SPAN),
        "a name the lines spell otherwise": ONLY_ROLE,
        "a page that breaks the question": ONLY_ROLE,
        "a name that changed": ONLY_ROLE,
        "a choice that is gone": (
            BY_NAME.model_copy(update={"scope": ByCss(css="#now")}),
        ),
    }


# Two bound values cut in two, so that the scan finds neither in what a page says:
# at the first's own space, inside a word of it, and in the second, which has none.
AT_ITS_SPACE: Final = tuple(FAKE_VALUE.split(" ", 1))
IN_A_WORD: Final = (FAKE_VALUE[:2], FAKE_VALUE[2:])
WITH_NO_SPACE: Final = (OTHER_FAKE_VALUE[:11], OTHER_FAKE_VALUE[11:])
TOKEN_AT_START: Final = BOUND_AT_START.replace("TEST_PASSWORD", "API_TOKEN")


def on_lines(parts: tuple[str, ...]) -> str:
    html = "".join(f"<p>{part}</p>" for part in parts)
    # As references, which read the same whatever charset a page has.
    return html.encode("ascii", "xmlcharrefreplace").decode()


def test_a_name_that_spells_a_bound_value_is_never_asked_about(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, handed: list[str]
) -> None:
    # What each button holds, by its class. Only the last has its name on its line.
    inside = {
        "spaced": on_lines(AT_ITS_SPACE),
        "word": on_lines(IN_A_WORD),
        "whole": on_lines(WITH_NO_SPACE),
        "printed": "fake-api-token- for-49",
    }
    buttons = [f'<button class="{key}">{held}</button>' for key, held in inside.items()]
    monkeypatch.setitem(fx.PAGES, "pieces", "".join(buttons))

    async def pressing(attempt: Attempt) -> dict[str, object]:
        handed.clear()
        got: dict[str, object] = {}
        for nth, key in enumerate(inside):
            observation = await attempt.observe()
            button = ref_of(observation, "button", nth=nth)
            _, name = snapshot_elements(observation)[button]
            meaning = f"the button to press at turn {nth}"
            await attempt.act(Click(ref=button, meaning=meaning))
            [target] = attempt.uses(meaning).targets
            got[key] = (name or name_under(observation, button), target.locators)
        return got

    got = on_app(
        app,
        tmp_path,
        pressing,
        page="/page/pieces",
        secrets=[
            bound(app.origin, FAKE_VALUE),
            bound(app.origin, OTHER_FAKE_VALUE, "API_TOKEN"),
        ],
    )

    assert got == {
        "spaced": (FAKE_VALUE, (ByCss(css="button.spaced"),)),
        "word": (" ".join(IN_A_WORD), (ByCss(css="button.word"),)),
        "whole": (" ".join(WITH_NO_SPACE), (ByCss(css="button.whole"),)),
        "printed": (inside["printed"], (ByCss(css="button.printed"),)),
    }
    assert handed
    assert names(handed) == set()


def picking(role: str, nth: int = 0) -> Move:
    """A model's `rebind` to the `nth` element that the snapshot gives `role`."""
    return tool(
        "rebind",
        lambda messages: {
            "ref": ref_of(messages[-1].text, role, nth=nth),
            "confidence": 0.9,
            "rationale": "it fits",
        },
    )


def two_secrets_at(root: Path) -> Path:
    """The order spec, whose account's email is a test secret too, API_TOKEN."""
    path = secret_spec_at(root)
    email = ("email: reader@example.test", "email: { secret: API_TOKEN }")
    path.write_text(path.read_text().replace(*email))
    return path


def test_a_heal_never_writes_a_name_that_spells_a_bound_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AQA_SECRET_API_TOKEN", OTHER_FAKE_VALUE)
    monkeypatch.setenv("AQA_SECRET_TEST_PASSWORD", FAKE_VALUE)
    # Two buttons that only their names tell apart, each a bound value in pieces.
    pieces = f"{on_lines(WITH_NO_SPACE)}</button><button>{on_lines(IN_A_WORD)}"

    run = healed(
        tmp_path,
        picking("button"),
        picking("button", nth=1),
        rebinding("button", "Contact us"),
        spec_at=two_secrets_at,
        html=MOVED.replace("Show details", pieces),
        config=SECRET_CONFIG.replace("secrets: {", f"secrets: {{ {TOKEN_AT_START},"),
    )

    refused = "rebind did not run: no locator could be generated for this element"
    assert [refused in request for request in run.requests()] == [False, True, True]
    assert locators_of(run, "toggle") == [{"role": "button", "name": "Contact us"}]


def heal_of_the_choice(tmp_path: Path) -> Healed:
    """A click by the name the choice had, healed by a model that picks it."""
    return healed(
        tmp_path,
        picking("radio"),
        NO_TOOL,
        NO_POINT,
        script=chooses(ByRole(role="radio", name="Card")),
        spec_at=options_spec_at,
        html=PAGE,
    )


def test_a_heal_writes_the_name_under_a_choice(tmp_path: Path) -> None:
    run = heal_of_the_choice(tmp_path)

    assert run.document["outcome"] == "drift_consistent"
    [repair] = run.result.repairs
    assert repair.script is not None
    assert repair.script.targets["own"].locators == (BY_NAME,)
    assert picks(run.seen) == ["/did/card"]
    # The basis says what the choice's own line said.
    assert basis(run).said == "radio"


def test_a_page_that_goes_busy_at_the_question_ends_the_heal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def going_busy(found: PlaywrightLocator, element: ElementHandle) -> bool:
        await found.page.evaluate(GOES_BUSY)
        return await is_among(found, element)

    monkeypatch.setattr(locator_generation, "is_among", going_busy)

    run = heal_of_the_choice(tmp_path)

    assert basis(run).said == (
        "the page couldn't be looked at: the page didn't answer within 3 s"
    )
    assert outcomes(run) == [(0, "completed"), (1, "drifted")]
