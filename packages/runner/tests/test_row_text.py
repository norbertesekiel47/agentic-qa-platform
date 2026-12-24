"""The runner acts on one of several look-alike controls by the text of its row
(#434; ADR-0025's #434 amendment): the words are the spec's own, a scope that
holds them finds the row or nothing, explore writes one last and for a step
alone, and a strict replay presses that row's button or drifts. Real Chromium,
scripted turns and no provider."""

import asyncio
import re
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any, Final

import anthropic
import pytest
from aqa_core.compiled import (
    ByCss,
    ByTestId,
    CompiledScript,
    HeldValue,
    Locator,
    Target,
)
from aqa_core.config import ProjectConfig
from aqa_core.coverage_plan import CoveragePlan
from aqa_core.project import SpecError
from aqa_runner.admission import accepted, admissible
from aqa_runner.anthropic_client import AnthropicClient
from aqa_runner.browser_session import BrowserSession
from aqa_runner.locator_generation import (
    GeneratedUse,
    LocatorError,
    Seen,
    TargetUses,
    register_identity_engine,
)
from aqa_runner.locators import Resolved, css_query, resolve_every
from aqa_runner.model_router import ModelRouter
from aqa_runner.navigator import AssertCheck, Click, Finish, NoteForAbsence
from aqa_runner.navigator_tools import Attempt, Finished
from aqa_runner.redaction import NO_SECRETS
from aqa_runner.strict_replay import Replayed, StrictRun, strict_replay
from langchain_anthropic import ChatAnthropic
from playwright.async_api import ElementHandle, async_playwright

from packages.runner.tests import executor_fixtures as fx
from packages.runner.tests import navigator_fixtures
from packages.runner.tests.heal_fixtures import BLOB
from packages.runner.tests.navigator_fixtures import bound, on_app
from packages.runner.tests.pilot_pages import in_session, put
from packages.runner.tests.row_fixtures import (
    BASIL,
    BUTTON,
    ICON,
    NOT_ALONE,
    ONE_SECOND,
    PAGE,
    THAI,
    THYME,
    WATER,
    WATERED,
    a_spec,
    in_row,
    page,
    presses,
    replayed,
    row,
    script,
)
from packages.runner.tests.test_held_values import checking
from packages.runner.tests.test_locator_generation import is_same
from packages.runner.tests.test_navigator_checks import BY, COMPILED, refs

SAYS: Final = "Water the sweet basil."
NAMES_NONE: Final = "Water the first plant that is due."


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[fx.App]:
    monkeypatch.setitem(fx.PAGES, "plants", PAGE)
    with fx.serving_app() as served:
        yield served


def saying(monkeypatch: pytest.MonkeyPatch, **says: Any) -> None:
    """Have the attempts explore for a spec that `says` what `a_spec` takes."""

    def written(root: Path, config: ProjectConfig, **_: object) -> object:
        return a_spec(root / "qa" / "replay.spec.md", config, **says)

    monkeypatch.setattr(navigator_fixtures, "a_spec", written)


def button_of(attempt: Attempt, name: str) -> str:
    """The ref of the button in the row of the plant `name`, which has no name
    of its own, in the attempt's last observation."""
    found = re.search(
        rf"{name}.*?- button(?: \[[^\]]*\])*? \[ref=(e\d+)\]",
        attempt.observation or "",
        re.DOTALL,
    )
    assert found is not None, attempt.observation
    return found[1]


async def watering(attempt: Attempt, name: str = BASIL) -> tuple[str, Finished]:
    """Press the button in the row of the plant `name`, bind the check of what
    the page then says, and finish."""
    pressed = await attempt.act(Click(ref=button_of(attempt, name), meaning=WATER))
    await attempt.observe()
    await attempt.check(
        AssertCheck(check_id="a1", ref=refs(attempt, "- paragraph")[-1])
    )
    return str(pressed.text), await attempt.finish(Finish(steps=(1,)), lambda: BY)


SAYS_WATERED: Final = checking(WATERED, text=f"{BASIL} watered")


def explored(app: fx.App, tmp_path: Path) -> CompiledScript:
    """The script an attempt compiles that waters the sweet basil."""
    told, finished = on_app(
        app, tmp_path, watering, page="/page/plants", plan=SAYS_WATERED
    )
    assert "did not run" not in told, told
    assert finished.text == COMPILED
    assert finished.script is not None
    return finished.script


def lines(run: fx.Run, seq: int = 1) -> list[dict[str, Any]]:
    return [line for line in fx.read_steps(run.record.path) if line["seq"] == seq]


def pressed_once(app: fx.App, run: fx.Run) -> None:
    """Check that `run` passed, and the app heard the sweet basil watered, and
    nothing else, once."""
    step = run.result.steps[-1]
    assert (step.seq, step.outcome, step.misses) == (1, "completed", ())
    assert run.result.outcome == "passed"
    assert presses(app.seen) == ["sweet-basil"]


@pytest.mark.parametrize(
    "says",
    [
        {"steps": (SAYS,)},
        {"goal": "The sweet basil is cared for.", "steps": ()},
    ],
    ids=["steps", "goal"],
)
def test_a_look_alike_is_explored_by_the_specs_words_then_replays(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, says: dict[str, Any]
) -> None:
    saying(monkeypatch, **says)

    compiled = explored(app, tmp_path)

    assert compiled.targets["t1"] == Target(
        semantic=WATER,
        locators=(
            ByCss(
                css="button.icon",
                scope=ByCss(css="li.plant", holds_text="sweet basil"),
            ),
        ),
    )
    assert presses(app.seen) == ["sweet-basil"]

    app.seen.clear()
    pressed_once(app, replayed(app, tmp_path / "again", compiled, **says))


REORDERED: Final = page(row(THAI), row(THYME), row(BASIL))


@pytest.mark.parametrize("html", [PAGE, REORDERED], ids=["as it was", "reordered"])
def test_a_replay_presses_the_named_rows_button(
    app: fx.App, tmp_path: Path, html: str
) -> None:
    pressed_once(app, replayed(app, tmp_path, script(), html))


def test_a_strict_replay_by_row_text_builds_no_model_client(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[str] = []

    def noting(name: str) -> Callable[..., None]:
        return lambda *_, **__: built.append(name)

    clients: list[type] = [
        ModelRouter,
        AnthropicClient,
        ChatAnthropic,
        anthropic.Anthropic,
        anthropic.AsyncAnthropic,
    ]
    for client in clients:
        monkeypatch.setattr(client, "__init__", noting(client.__name__))
        client()  # the control: building one is seen
    assert len(built) == len(clients)
    built.clear()
    spec = a_spec(tmp_path / "qa" / "replay.spec.md", ONE_SECOND)
    committed = fx.for_spec(script(), spec)
    run = StrictRun(tmp_path / "qa", spec, ONE_SECOND, app.origin, committed, {}, BLOB)

    async def scenario() -> Replayed:
        async with async_playwright() as playwright:
            await register_identity_engine(playwright)
            return await strict_replay(run, playwright, NO_SECRETS)

    ended = asyncio.run(scenario())

    assert (ended.outcome, ended.document["exit_code"]) == ("passed", 0)
    assert presses(app.seen) == ["sweet-basil"]
    assert built == []


def drifted(app: fx.App, run: fx.Run, *misses: str) -> None:
    """Check that `run`'s click drifted with `misses`, wrote no line for its
    step, and pressed nothing."""
    step = run.result.steps[-1]
    assert (step.seq, step.outcome, step.misses) == (1, "drifted", misses)
    assert lines(run) == []
    assert presses(app.seen) == []


@pytest.mark.parametrize(
    "html",
    [
        page(row(BASIL), row(BASIL, "Due on Friday"), row(THYME)),
        page(row("Holy Basil"), row(THYME), row(THAI)),
        page(row("Sweet Basilica"), row(THYME)),
        page(row(THYME)),
        page(),
    ],
    ids=[
        "two rows hold them",
        "renamed",
        "part of a word",
        "only another row left",
        "no row",
    ],
)
def test_a_row_the_words_dont_pick_out_is_drift(
    app: fx.App, tmp_path: Path, html: str
) -> None:
    drifted(app, replayed(app, tmp_path, script(), html), "no scope")


@pytest.mark.parametrize(
    ("button", "miss"),
    [(BUTTON * 2, "ambiguous"), ("<button>Move</button>", "no match")],
    ids=["two", "none"],
)
def test_a_named_row_needs_its_one_button(
    app: fx.App, tmp_path: Path, button: str, miss: str
) -> None:
    html = page(row(BASIL, button=button), row(THYME))

    drifted(app, replayed(app, tmp_path, script(), html), miss)


# Each row's markup (NAME, DUE and BUTTON its parts), what holds the rows, and
# the css of the scope the generator writes.
LISTED: Final = '<ul class="plants">ROWS</ul>'
KINDS: Final = {
    "a-class-and-space": (
        '<li class="plant">\n <b>NAME</b>\n <span>DUE</span>\n BUTTON\n</li>\n',
        LISTED,
        "li.plant",
    ),
    "a-class": (
        '<li class="plant"><b>NAME</b><span>DUE</span>BUTTON</li>',
        LISTED,
        "li.plant",
    ),
    "its-own-text": (
        '<div class="plant">NAME <span>DUE</span>BUTTON</div>',
        "<section>ROWS</section>",
        "div.plant",
    ),
    "a-table-row": (
        "<tr><td>NAME</td><td>DUE</td><td>BUTTON</td></tr>",
        "<table>ROWS</table>",
        "tr",
    ),
    "a-bare-item": (
        "<li><b>NAME</b> <span>DUE</span> BUTTON</li>",
        "<ul>ROWS</ul>",
        "li",
    ),
    "one-test-id": (
        '<li class="plant" data-testid="plant"><b>NAME</b><span>DUE</span>BUTTON</li>',
        LISTED,
        "li.plant",
    ),
}


def rows_of(markup: str, around: str, button: str = BUTTON) -> str:
    return page(
        *(
            markup.replace("NAME", name)
            .replace("DUE", "Due today")
            .replace("BUTTON", button)
            for name in (THYME, BASIL, THAI)
        ),
        around=around,
    )


async def buttons(session: BrowserSession) -> list[ElementHandle]:
    """The buttons in the rows, in the page's order."""
    return await session.page.query_selector_all("button:has(svg)")


async def bound_to(
    session: BrowserSession,
    nth: int,
    words: Sequence[str] = (SAYS,),
    *,
    use: GeneratedUse = "click",
    **uses: Any,
) -> tuple[Locator, ...]:
    """The locators the `nth` row's button gets for `use`, given the spec's
    `words`."""
    given = {"checks_text": False, "words": words, **uses}
    made = TargetUses(WATER, **given)
    used = Seen((await buttons(session))[nth], "button")
    index = await made.add(session.page, used, use)
    return made.targets[index].locators


def generated(html: str, nth: int, words: Sequence[str] = (SAYS,), **uses: Any) -> Any:
    async def scenario(session: BrowserSession) -> tuple[Locator, ...]:
        await put(session, html)
        return await bound_to(session, nth, words, **uses)

    return in_session(scenario)


def refused(html: str, nth: int, words: Sequence[str] = (SAYS,), **uses: Any) -> None:
    """Check that the `nth` row's button gets no locator, in today's words."""
    with pytest.raises(LocatorError) as caught:
        generated(html, nth, words, **uses)
    assert str(caught.value) == f"{WATER}: {NOT_ALONE}"


@pytest.mark.parametrize("kind", KINDS)
def test_the_named_rows_button_is_found_whatever_the_row_is_made_of(kind: str) -> None:
    markup, around, css = KINDS[kind]
    scope = ByCss(css=css, holds_text="sweet basil")

    async def scenario(session: BrowserSession) -> tuple[tuple[Locator, ...], bool]:
        await put(session, rows_of(markup, around))
        locators = await bound_to(session, 1)
        found = await resolve_every(
            session.page, Target(semantic=WATER, locators=locators), "click"
        )
        assert isinstance(found, Resolved)
        named = (await buttons(session))[1]
        return locators, await is_same(session.page, found.element, named)

    assert in_session(scenario) == ((ByCss(css="button.icon", scope=scope),), True)


def test_each_kind_of_locator_of_the_button_is_scoped_by_its_row() -> None:
    button = f'<button class="icon" data-testid="water">{ICON}</button>'
    scope = ByCss(css="li.plant", holds_text="sweet basil")

    assert generated(page(row(THYME, button=button), row(BASIL, button=button)), 1) == (
        ByTestId(testid="water", scope=scope),
        ByCss(css="button.icon", scope=scope),
    )


# A row's text and words a scope may hold, and how many of the page's one row
# and its elements that hold them it finds: a row counts once.
@pytest.mark.parametrize(
    ("text", "words", "found"),
    [
        ("<b>Sweet Basil</b><span>Due today</span>", "sweet basil", 1),
        ("<b>Sweet Basil</b><span>Due today</span>", "due today", 1),
        ("<b>Sweet Basil</b><span>Due today</span>", "basil due", 0),
        ("<b>Sweet Basil</b> <span>Due today</span>", "basil due", 1),
        ("Sweet <b>Bas</b>il", "sweet basil", 1),
        ("<i>Sweet Basil</i>ica", "sweet basil", 1),
        ("Sweet Basilica", "sweet basil", 0),
        ("<b hidden>Sweet Basil</b>", "sweet basil", 1),
        ("<b>Sweet\n &nbsp; Basil</b>", "sweet basil", 1),
        ("<i><b>Sweet Basil</b></i>", "SWEET BASIL", 1),
        ('<b title="Sweet Basil">Thyme</b>', "sweet basil", 0),
    ],
)
def test_a_scope_holds_words_in_its_own_text_or_an_elements_inside_it(
    text: str, words: str, found: int
) -> None:
    async def scenario(session: BrowserSession) -> int:
        await put(session, f"<ul><li>{text}</li><li>Another plant</li></ul>")
        scope = ByCss(css="li", holds_text=words)
        return await css_query(session.page, scope).count()

    assert in_session(scenario) == found


def held(locators: tuple[Locator, ...]) -> list[str | None]:
    """The words each of `locators`' scopes holds."""
    scopes = [each.scope for each in locators]
    return [each.holds_text if isinstance(each, ByCss) else None for each in scopes]


@pytest.mark.parametrize(
    ("words", "holds"),
    [
        # Of two runs that fit, the longer: both rows' plants are a basil.
        (("Keep the basil. Then water the Thai basil.",), "Thai basil"),
        (("Look for thai.", "It is the Thai  Basil, due today."), "Thai Basil"),
        # Runs as long as one another come in the order the spec writes them.
        (("Water one rare herb: the wild herb.",), "rare herb"),
        (("The wild herb, a rare herb.",), "wild herb"),
        # A run is one entry's own words, with what it writes between them.
        (("Water the thai", "basil"), "thai"),
        (("Water the wild-herb",), "wild"),
    ],
    ids=["longest", "longest, later", "first", "first, turned", "entries", "a hyphen"],
)
def test_the_longest_run_of_the_specs_words_the_row_holds_is_written(
    words: tuple[str, ...], holds: str
) -> None:
    html = page(row(BASIL), row(THAI, "rare herb, wild herb"), row(THYME))

    assert held(generated(html, 1, words)) == [holds]


def test_the_nearest_row_comes_before_a_farther_one() -> None:
    # Each group holds one plant, so the group's own class would do too.
    markup = '<li class="group"><div class="plant"><b>NAME</b>BUTTON</div></li>'

    [locator] = generated(rows_of(markup, LISTED), 1)

    assert locator.scope == ByCss(css="div.plant", holds_text="sweet basil")


def test_a_wider_ancestor_that_holds_a_longer_run_is_the_scope() -> None:
    # A limit (ADR-0025's #434 amendment): the button is alone in its group
    # now, so the group's heading finds it, and would find another row's button
    # there once the named row has none.
    group = '<section class="group"><h2>NAME plants</h2><ul>ROWS</ul></section>'
    kitchen = group.replace("NAME", "Kitchen")
    garden = group.replace("NAME", "Garden").replace("ROWS", row(THAI) + row("Rose"))
    says = "Water the sweet basil among the kitchen plants."

    [locator] = generated(
        page(row(BASIL), row(THYME, button=""), around=kitchen + garden), 0, (says,)
    )

    assert locator.scope == ByCss(css="section.group", holds_text="kitchen plants")


def test_a_rows_own_css_comes_before_its_bare_tag() -> None:
    markup = '<tr class="plant"><td>NAME</td><td>BUTTON</td></tr>'

    [locator] = generated(rows_of(markup, "<table>ROWS</table>"), 1)

    assert locator.scope == ByCss(css="tr.plant", holds_text="sweet basil")


@pytest.mark.parametrize(
    ("html", "nth", "words"),
    [
        (page(row(BASIL), row(BASIL), row(THYME)), 0, (SAYS,)),
        (page(row(BASIL), row(THAI)), 1, ("Water the basil.",)),
        (PAGE, 1, (SAYS,)),
        (PAGE, 0, (NAMES_NONE,)),
        (PAGE, 0, ()),
        # What the row shares with the spec is short words alone.
        (
            page(row("Ivy", "the 1 of May"), row("Fern", "the 2 of May")),
            0,
            ("Water the 1 plant that needs it.",),
        ),
        (page(row("Ivy"), row("Fern")), 0, ("Water the ivy.",)),
        # Words without spaces between them are one word, which no row holds.
        (page(row("&#12496;&#12472;&#12523;"), row(THYME)), 0, ("バジルに水をやる",)),
        # The run past the bound is one word.
        (page(row("a" * 101), row(THYME)), 0, (f"Water {'a' * 101}.",)),
    ],
    ids=[
        "two rows hold them",
        "two rows hold the only run",
        "the spec names another row",
        "the spec names none",
        "no words given",
        "short words",
        "a short name",
        "no spaces",
        "past the bound",
    ],
)
def test_a_row_the_spec_doesnt_tell_apart_stays_refused(
    html: str, nth: int, words: tuple[str, ...]
) -> None:
    refused(html, nth, words)


@pytest.mark.parametrize(
    ("name", "words", "holds"),
    [
        ("Dill", "Water the dill.", "dill"),
        ("Ivy no 4", "Water ivy no 4 of 1200.", None),
        ("Ivy 1200", "Water ivy 1200.", "ivy 1200"),
        ("a" * 100, f"Water {'a' * 100}.", "a" * 100),
    ],
    ids=["four letters", "none of four", "one word of four", "at the bound"],
)
def test_one_word_of_a_run_has_four_characters(
    name: str, words: str, holds: str | None
) -> None:
    html = page(row(name), row("Fern"))

    if holds is None:
        refused(html, 0, (words,))
    else:
        assert held(generated(html, 0, (words,))) == [holds]


def test_a_run_past_the_bound_gives_way_to_a_shorter_one() -> None:
    long = " ".join(["plantain"] * 12)  # 107 characters

    [holds] = held(
        generated(page(row(long), row(THYME)), 0, (f"Water the {long} now.",))
    )

    assert holds == " ".join(["plantain"] * 11)


def test_a_rows_text_is_read_up_to_its_bound() -> None:
    def noted(length: int) -> str:
        return page(row(BASIL).replace("<b>", f"<i>{'x ' * length}</i><b>"), row(THYME))

    assert held(generated(noted(1000), 0)) == ["sweet basil"]
    refused(noted(5000), 0)  # its name is past the 8,192 characters read


def test_a_dropped_scope_is_never_tried() -> None:
    # The next run, which only that row holds, is.
    html = page(row(BASIL, "Due on Friday"), row(THAI))

    def spelled(locator: Locator) -> bool:
        return "sweet" in str(locator)

    assert held(
        generated(html, 0, ("Water the sweet basil on Friday.",), drop=spelled)
    ) == ["on Friday"]
    refused(html, 0, (SAYS,), drop=spelled)


TYPED: Final = (HeldValue(step=3, value="Due on Friday"),)


def test_a_value_the_run_typed_comes_before_the_specs_words() -> None:
    html = page(row(BASIL, "Due on Friday"), row(THYME))
    html = html.replace("</b><span>", "</b> <span>")

    assert generated(html, 0, typed=lambda: TYPED) == (
        ByCss(
            css="button.icon",
            scope=ByCss(css="li.plant", holds_value=TYPED[0]),
        ),
    )


def test_a_row_with_a_stable_id_is_found_by_it() -> None:
    html = page(
        row(BASIL).replace("<li ", '<li id="sweet-basil" '),
        row(THYME).replace("<li ", '<li id="lemon-thyme" '),
    )

    assert generated(html, 0) == (
        ByCss(css="button.icon", scope=ByCss(css="#sweet-basil")),
    )


@pytest.mark.parametrize(
    ("use", "uses"),
    [("assertion", {}), ("click", {"checks_text": True})],
    ids=["an assertion", "a meaning whose text is checked"],
)
def test_only_a_steps_target_whose_text_nothing_checks_is_found_by_its_row(
    use: str, uses: dict[str, Any]
) -> None:
    with pytest.raises(LocatorError, match="finds the button element alone for an"):
        generated(PAGE, 0, use=use, **uses)
    assert held(generated(PAGE, 0, use="action")) == ["sweet basil"]


# What a page can do to the read that says which words are worth trying, and
# whether the row the spec names is still found: the page's answer decides what
# is tried, and Playwright's own engine, in a world of its own, what is found.
READS: Final = 'Object.defineProperty(Node.prototype, "textContent", { get() { %s } });'
LIES: Final = {
    "every-row-is-the-named-one": (READS % 'return "Sweet Basil";', True),
    "half-a-character": (READS % r'return "Sweet Basil \ud83c";', True),
    "no-row-holds-text": (READS % 'return "";', False),
    "it-throws": (READS % 'throw new Error("no");', False),
    "it-isnt-text": ("String.prototype.toWellFormed = () => 7;", False),
}


@pytest.mark.parametrize("lie", LIES)
def test_a_page_that_lies_about_its_text_never_gets_another_rows_button(
    lie: str,
) -> None:
    told, found = LIES[lie]
    html = f"{PAGE}<script>{told}</script>"

    refused(html, 1)
    if found:
        assert held(generated(html, 0)) == ["sweet basil"]
    else:
        refused(html, 0)


def test_words_the_page_holds_past_the_list_cost_no_tries() -> None:
    # The page says what the spec says in a box around the list, whose classes
    # and words together are more scopes than one element may try.
    says = "Water plant 0137 of the plants in the list, and leave the others dry."
    boxed = f'<div class="a b c d e f g h"><p>{says}</p>{LISTED}</div>'
    many = [row(f"Plant {number:04d}") for number in range(200)]

    assert held(generated(page(*many, around=boxed), 137, (says,))) == ["plant 0137"]


async def set_id(session: BrowserSession, nth: int) -> None:
    await (await buttons(session))[nth].evaluate("(each) => { each.id = 'water'; }")


def test_a_target_found_by_its_row_serves_no_assertion_of_its_meaning() -> None:
    async def scenario(session: BrowserSession) -> list[tuple[Locator, ...]]:
        await put(session, PAGE)
        uses = TargetUses(WATER, checks_text=False, words=(SAYS,))
        used = Seen((await buttons(session))[0], "button")
        assert await uses.add(session.page, used, "click") == 0
        assert await uses.add(session.page, used, "click") == 0
        # What an assertion needs: the button is no look-alike now.
        await set_id(session, 0)
        assert await uses.add(session.page, used, "assertion") == 1
        return [each.locators for each in uses.targets]

    [by_row, by_id] = in_session(scenario)
    assert held(by_row) == ["sweet basil"]
    assert by_id == (ByCss(css="#water"),)


def test_a_target_found_by_its_row_serves_no_negative_check_of_its_meaning() -> None:
    async def scenario(session: BrowserSession) -> list[tuple[Locator, ...]]:
        await put(session, PAGE)
        uses = TargetUses(WATER, checks_text=False, words=(SAYS,))
        used = Seen((await buttons(session))[0], "button")
        assert await uses.add(session.page, used, "click") == 0
        await set_id(session, 0)
        await uses.see_for_negative_check(session.page, used)
        # The row stands, and its button is gone.
        await used.element.evaluate("(each) => each.remove()")
        assert await uses.add_negative_check(session.page) == 1
        return [each.locators for each in uses.targets]

    [_, noted] = in_session(scenario)
    assert noted == (ByCss(css="#water", scope=ByCss(css="ul.plants")),)


def seen_as(check: str, meaning: str) -> CoveragePlan:
    """A plan whose one check, `check`, reads `meaning`'s element."""
    return CoveragePlan.model_validate(
        {
            "expectations": [
                {
                    "expect_index": 0,
                    "subject": meaning,
                    "claim": "is as the check says",
                    "checks": [{"check": check, "target_meaning": meaning}],
                }
            ],
            "requires": [],
        }
    )


def test_explore_finds_no_checks_target_by_its_row(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saying(monkeypatch)

    async def scenario(attempt: Attempt) -> str:
        used = button_of(attempt, BASIL)
        return await attempt.check(AssertCheck(check_id="a1", ref=used))

    told = on_app(
        app,
        tmp_path,
        scenario,
        page="/page/plants",
        plan=seen_as("visible_unoccluded", WATER),
    )

    assert told == (
        f"assert_check did not run: {WATER}: no locator of the grammar finds the "
        "button element alone for an assertion"
    )


def test_explore_notes_no_absence_by_its_row(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saying(monkeypatch)

    async def scenario(attempt: Attempt) -> str:
        used = button_of(attempt, BASIL)
        return await attempt.note(NoteForAbsence(check_id="a1", ref=used))

    told = on_app(
        app,
        tmp_path,
        scenario,
        page="/page/plants",
        plan=seen_as("not_visible", WATER),
    )

    assert told == (
        f"note_for_absence did not run: {WATER}: no locator of the grammar finds "
        "the button element under a scope for a negative check"
    )


async def pressing(attempt: Attempt) -> str:
    """What a press of the sweet basil's button is told."""
    result = await attempt.act(Click(ref=button_of(attempt, BASIL), meaning=WATER))
    assert result.step is None
    return str(result.text)


REFUSED: Final = f"click did not run: {WATER}: {NOT_ALONE}"


def test_explore_finds_no_target_by_its_row_whose_text_a_check_reads(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saying(monkeypatch)
    plan = checking(WATER, text="Water")

    assert on_app(app, tmp_path, pressing, page="/page/plants", plan=plan) == REFUSED
    assert presses(app.seen) == []


@pytest.mark.parametrize(
    ("says", "html"),
    [
        ({"steps": (NAMES_NONE,), "expect": "The sweet basil is watered"}, PAGE),
        ({"steps": (SAYS,)}, page(row(BASIL), row(BASIL), row(THYME))),
    ],
    ids=["named in expect alone", "two rows hold them"],
)
def test_explore_refuses_a_look_alike_the_spec_doesnt_tell_apart(
    app: fx.App,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    says: dict[str, Any],
    html: str,
) -> None:
    saying(monkeypatch, **says)
    monkeypatch.setitem(fx.PAGES, "plants", html)

    told = on_app(app, tmp_path, pressing, page="/page/plants", plan=SAYS_WATERED)

    assert told == REFUSED
    assert presses(app.seen) == []


# One word, so that no shorter run of it is left to try.
FAKE_WORD: Final = "fakepassword"
WITHHELD: Final = (
    "click did not run: no locator could be generated for this element "
    "(withheld: the run has a test secret)"
)


@pytest.mark.parametrize(
    ("value", "said"),
    [
        (FAKE_WORD, WITHHELD),
        ("anotherfakepassword", "step 1 ran, and the page settled"),
    ],
    ids=["the row's", "another"],
)
def test_explore_never_scopes_a_row_by_a_bound_value(
    app: fx.App,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    value: str,
    said: str,
) -> None:
    saying(monkeypatch, steps=(f"Water {FAKE_WORD}.",))
    monkeypatch.setitem(fx.PAGES, "plants", page(row(FAKE_WORD), row(THYME)))

    async def scenario(attempt: Attempt) -> str:
        used = refs(attempt, "- button")[0]
        result = await attempt.act(Click(ref=used, meaning=WATER))
        return str(result.text)

    told = on_app(
        app,
        tmp_path,
        scenario,
        page="/page/plants",
        plan=SAYS_WATERED,
        secrets=(bound(app.origin, value),),
    )

    assert told == said
    assert presses(app.seen) == ([] if said == WITHHELD else [FAKE_WORD])


UNSPOKEN: Final = (
    "targets.water.locators[0].scope.holds_text: isn't in the spec's goal or one "
    "of its steps, and a row is found only by the spec's own words"
)


@pytest.mark.parametrize(
    ("says", "words", "admitted"),
    [
        ({}, "sweet basil", True),
        ({"steps": ("Water the Sweet  Basil.",)}, "sweet basil", True),
        ({"goal": "The sweet basil is cared for.", "steps": ()}, "sweet basil", True),
        ({"steps": ("Look around.", SAYS)}, "sweet basil", True),
        ({"steps": (NAMES_NONE,)}, "sweet basil", False),
        ({}, "sweet bas", False),
        ({"steps": ("Water the sweet", "basil")}, "sweet basil", False),
        ({"goal": "The sweet", "steps": ("basil",)}, "sweet basil", False),
        (
            {"steps": (NAMES_NONE,), "expect": "The sweet basil is watered"},
            "sweet basil",
            False,
        ),
    ],
    ids=[
        "in a step",
        "in another case",
        "in the goal",
        "in a later step",
        "in neither",
        "part of a word",
        "across two steps",
        "across goal and step",
        "in expect alone",
    ],
)
def test_a_script_holds_only_the_specs_own_words(
    tmp_path: Path, says: dict[str, Any], words: str, admitted: bool
) -> None:
    config = ProjectConfig()
    spec = a_spec(tmp_path / "replay.spec.md", config, **says)
    compiled = fx.for_spec(script(words), spec)

    # Replay, a repair and `aqa heal apply` ask the first, and explore's look
    # at whether a script is up to date the second.
    asked: tuple[Callable[[], object], ...] = (
        lambda: admissible(compiled, spec, config),
        lambda: accepted(compiled, spec),
    )
    for ask in asked:
        if admitted:
            ask()
            continue
        with pytest.raises(SpecError) as caught:
            ask()
        assert caught.value.problems == (UNSPOKEN,)


def test_a_stale_scripts_words_are_moot(tmp_path: Path) -> None:
    config = ProjectConfig()
    spec = a_spec(tmp_path / "replay.spec.md", config, steps=(NAMES_NONE,))

    with pytest.raises(SpecError) as caught:
        admissible(script(), spec, config)

    assert caught.value.problems == (
        "compiled from another version of the spec: explore it again",
    )


def test_a_deeper_scopes_words_are_the_specs_too(tmp_path: Path) -> None:
    config = ProjectConfig()
    spec = a_spec(tmp_path / "replay.spec.md", config)
    inner = {"css": "div", "scope": {"css": "li.plant", "holds_text": "holy basil"}}
    deeper = {"css": "button.icon", "scope": inner}
    compiled = fx.for_spec(script(locators=[in_row("sweet basil"), deeper]), spec)

    with pytest.raises(SpecError) as caught:
        admissible(compiled, spec, config)

    assert caught.value.problems == (
        UNSPOKEN.replace("locators[0].scope", "locators[1].scope.scope"),
    )
