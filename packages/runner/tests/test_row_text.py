"""The runner acts on one of several look-alike controls by the text of its row
(#434; ADR-0025's #434 amendment): the words are the spec's own, a scope that
holds them finds the row or nothing, explore writes them last and for a step
alone, and leaves out none that is there, and a strict replay presses that
row's button or drifts. Real Chromium, scripted turns and no provider."""

import asyncio
import re
from collections.abc import Callable, Iterator, Sequence
from functools import partial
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
from aqa_core.project import SpecError, load_spec
from aqa_runner import locator_generation
from aqa_runner.admission import accepted, admissible, admitted
from aqa_runner.anthropic_client import AnthropicClient
from aqa_runner.browser_session import BrowserSession
from aqa_runner.locator_generation import (
    GeneratedUse,
    LocatorError,
    Seen,
    TargetUses,
    register_identity_engine,
)
from aqa_runner.locators import Resolved, Use, css_query, resolve, resolve_every
from aqa_runner.model_router import ModelRouter
from aqa_runner.navigator import AssertCheck, Click, Fill, Finish, NoteForAbsence
from aqa_runner.navigator_tools import Attempt, Finished
from aqa_runner.redaction import NO_SECRETS
from aqa_runner.strict_replay import Replayed, StrictRun, strict_replay
from langchain_anthropic import ChatAnthropic
from playwright.async_api import ElementHandle, Page, async_playwright

from packages.runner.tests import executor_fixtures as fx
from packages.runner.tests import navigator_fixtures
from packages.runner.tests.field_fixtures import cover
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
# What the page around every list says, and the list, of what `SAYS` does.
SHED: Final = ByCss(css="#shed", holds_text=("Water", "the", "sweet basil"))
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


def on_the_button(attempt: Attempt) -> Click | Fill:
    """A press of the button in the sweet basil's row."""
    return Click(ref=button_of(attempt, BASIL), meaning=WATER)


async def watering(
    attempt: Attempt, how: Callable[[Attempt], Click | Fill] = on_the_button
) -> tuple[str, Finished]:
    """Water the sweet basil as `how` does, bind the check of what the page then
    says, and finish."""
    pressed = await attempt.act(how(attempt))
    await attempt.observe()
    await attempt.check(
        AssertCheck(check_id="a1", ref=refs(attempt, "- paragraph")[-1])
    )
    return str(pressed.text), await attempt.finish(Finish(steps=(1,)), lambda: BY)


SAYS_WATERED: Final = checking(WATERED, text=f"{BASIL} watered")


def explored(
    app: fx.App,
    tmp_path: Path,
    how: Callable[[Attempt], Click | Fill] = on_the_button,
) -> CompiledScript:
    """The script an attempt compiles that waters the sweet basil as `how` does."""
    told, finished = on_app(
        app,
        tmp_path,
        partial(watering, how=how),
        page="/page/plants",
        plan=SAYS_WATERED,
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
    ("says", "written"),
    [
        # The goal says which plants are due, and the row that its own is.
        (
            {"steps": (SAYS,)},
            [
                ("li.plant", ("due", "sweet basil")),
                ("#shed", ("The", "plants", "due", "Water", "sweet basil")),
            ],
        ),
        (
            {"goal": "The sweet basil is cared for.", "steps": ()},
            [("li.plant", ("sweet basil",)), ("#shed", ("The", "sweet basil"))],
        ),
    ],
    ids=["steps", "goal"],
)
def test_a_look_alike_is_explored_by_the_specs_words_then_replays(
    app: fx.App,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    says: dict[str, Any],
    written: Scopes,
) -> None:
    saying(monkeypatch, **says)

    compiled = explored(app, tmp_path)

    [locator] = compiled.targets["t1"].locators
    assert isinstance(locator, ByCss)
    assert (locator.css, scopes(locator)) == ("button.icon", written)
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


# A field for how much water a plant gets, with no name of its own. Its label
# covers its center and leaves seven of the eight points around it free (#458).
AMOUNT: Final = (
    '<input class="amount" placeholder=" " '
    'style="box-sizing: border-box; width: 144px; height: 44px; margin: 0">'
    + cover(12, 12, 90, 20).replace("></div>", ">Amount</div>")
)
# An amount written in a row waters its plant, as a press of its button does.
MEASURES: Final = """<script>
    document.querySelector("#shed").addEventListener("input", ({ target }) => {
        const name = target.closest("tr").cells[0].textContent;
        document.querySelector("#watered").textContent = `${name} watered`;
        fetch(`/did/${name.toLowerCase().replaceAll(" ", "-")}`);
    });
</script>"""


def measured(*plants: str) -> str:
    """The page, a table whose rows are `plants`, each with its amount's field."""
    cell = f'<td><div style="position: relative">{AMOUNT}</div></td>'
    rows = (f"<tr><td>{plant}</td>{cell}</tr>" for plant in plants)
    return page(*rows, around="<table>ROWS</table>") + MEASURES


def test_a_covered_field_is_found_by_its_rows_words(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(fx.PAGES, "plants", measured(THYME, BASIL, THAI))
    saying(monkeypatch)

    def written(attempt: Attempt) -> Fill:
        return Fill(ref=refs(attempt, "- textbox")[1], meaning=WATER, text="2 dl")

    compiled = explored(app, tmp_path, written)

    [locator] = compiled.targets["t1"].locators
    assert isinstance(locator, ByCss)
    assert (locator.css, scopes(locator)[0]) == (
        "input.amount",
        ("tr", ("sweet basil",)),
    )
    assert presses(app.seen) == ["sweet-basil"]

    app.seen.clear()
    reordered = measured(BASIL, THAI, THYME)
    pressed_once(
        app, replayed(app, tmp_path / "on", compiled, reordered, ProjectConfig())
    )

    app.seen.clear()
    gone = measured(THYME, THAI)
    drifted(app, replayed(app, tmp_path / "off", compiled, gone), "no scope")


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
# the css of the scope the generator writes, inside the shed's: outside the
# list the page says "water" and "the" too.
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
    scope = ByCss(css=css, holds_text=("sweet basil",), scope=SHED)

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
    scope = ByCss(css="li.plant", holds_text=("sweet basil",), scope=SHED)

    assert generated(page(row(THYME, button=button), row(BASIL, button=button)), 1) == (
        ByTestId(testid="water", scope=scope),
        ByCss(css="button.icon", scope=scope),
    )


def test_a_locator_that_stops_finding_the_button_in_its_row_is_never_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Each locator is looked for twice: in the part of the row that picks it,
    # then in the whole row. The buttons lose their test IDs between the two.
    looks: list[tuple[Locator, bool]] = []

    async def changing(session_page: Page, target: Target, use: Use) -> Any:
        [locator] = target.locators
        if locator in [each for each, _ in looks]:
            await session_page.evaluate(
                "document.querySelectorAll('button')"
                ".forEach((each) => each.removeAttribute('data-testid'))"
            )
        found = await resolve(session_page, target, use)
        looks.append((locator, isinstance(found, Resolved)))
        return found

    monkeypatch.setattr(locator_generation, "resolve", changing)
    button = f'<button class="icon" data-testid="water">{ICON}</button>'
    scope = ByCss(css="li.plant", holds_text=("sweet basil",), scope=SHED)

    locators = generated(page(row(THYME, button=button), row(BASIL, button=button)), 1)

    by_id = ByTestId(testid="water", scope=scope)
    assert [found for each, found in looks if each == by_id] == [True, False]
    assert locators == (ByCss(css="button.icon", scope=scope),)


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
        # Each of several, wherever in the row it is.
        ("<b>Sweet Basil</b><span>Due today</span>", "due today|sweet basil", 1),
        ("<b>Sweet Basil</b><span>Due today</span>", "sweet basil|due on friday", 0),
        ("<b>Sweet Basil</b><span>Due today</span>", "due on friday|sweet basil", 0),
    ],
)
def test_a_scope_holds_words_in_its_own_text_or_an_elements_inside_it(
    text: str, words: str, found: int
) -> None:
    async def scenario(session: BrowserSession) -> int:
        await put(session, f"<ul><li>{text}</li><li>Another plant</li></ul>")
        scope = ByCss(css="li", holds_text=tuple(words.split("|")))
        return await css_query(session.page, scope).count()

    assert in_session(scenario) == found


type Scopes = list[tuple[str, tuple[str, ...]]]


def scopes(locator: Locator) -> Scopes:
    """`locator`'s scopes, from the innermost out: each one's css, and the runs
    of words it holds."""
    found: Scopes = []
    scope = locator.scope
    while isinstance(scope, ByCss):
        found.append((scope.css, scope.holds_text or ()))
        scope = scope.scope
    return found


def held(locators: tuple[Locator, ...]) -> tuple[str, ...]:
    """The runs of words that the innermost scope of each of `locators` holds,
    which is the row's where no box in the row holds one."""
    [runs] = {scopes(each)[0][1] for each in locators}
    return runs


@pytest.mark.parametrize(
    ("words", "holds"),
    [
        # Every run the row holds, as the spec writes it and in its order.
        (("Water one rare herb: the wild herb.",), ("rare herb", "wild herb")),
        (("The wild herb, a rare herb.",), ("wild herb", "rare herb")),
        (("A Rare  Herb, wild herb.",), ("Rare Herb, wild herb",)),
        # Once each, and none that a longer one holds.
        (("Keep the basil. Then water the Thai basil.",), ("Thai basil",)),
        (("Look for thai.", "It is the Thai  Basil."), ("Thai Basil",)),
        (("The THAI BASIL.", "The Thai basil."), ("THAI BASIL",)),
        # A run is one entry's own words, with what it writes between them.
        (("Water the thai", "basil"), ("thai", "basil")),
        (("Water the wild-herb",), ("wild", "herb")),
        # Short words are held too, once a longer one is there to pick the row.
        (("Water the thai, 2 of 3.",), ("thai", "2")),
    ],
    ids=[
        "each",
        "each, turned",
        "one",
        "a longer one",
        "a longer one, later",
        "twice",
        "entries",
        "a hyphen",
        "short",
    ],
)
def test_every_run_of_the_specs_words_the_row_holds_is_written(
    words: tuple[str, ...], holds: tuple[str, ...]
) -> None:
    html = page(row(BASIL), row(THAI, "2 rare herb, wild herb"), row(THYME))

    assert held(generated(html, 1, words)) == holds


def test_a_farther_ancestor_that_holds_no_more_is_no_scope() -> None:
    # Each group holds one plant, so the group's own class would do too.
    markup = '<li class="group"><div class="plant"><b>NAME</b>BUTTON</div></li>'

    [locator] = generated(rows_of(markup, LISTED), 1)

    assert scopes(locator) == [("div.plant", ("sweet basil",)), WATERS]


def test_a_rows_own_css_comes_before_its_bare_tag() -> None:
    markup = '<tr class="plant"><td>NAME</td><td>BUTTON</td></tr>'

    [locator] = generated(rows_of(markup, "<table>ROWS</table>"), 1)

    assert scopes(locator) == [
        ("tr.plant", ("sweet basil",)),
        ("#shed", ("Water", "the", "sweet basil")),
    ]


def cared(name: str, state: str, button: str = BUTTON) -> str:
    """The row of the plant `name`, whose `state` is in a box with `button`."""
    box = f'<span class="care"><i>{state}</i>{button}</span>'
    return f'<li class="plant"><b>{name}</b>{box}</li>'


NESTED: Final = f'<li class="plant"><b>{BASIL}</b><i><i>Water</i>{BUTTON}</i></li>'


def in_table(name: str, state: str) -> str:
    return f"<tr><td>{name}</td><td>{state} {BUTTON}</td></tr>"


def ordered(name: str, state: str) -> str:
    """The row of an order `name` made, in its `state`."""
    return f'<li class="plant"><b>{name}</b><span>1 order</span><i>{state}</i>{BUTTON}</li>'


def twice(name: str, state: str, own: str) -> str:
    """`ordered`, in a table's row that has the attribute `own`, and a second
    such button."""
    cells = f"<td>{name}</td><td>{state} {BUTTON}</td><td>Details {BUTTON}</td>"
    return f"<tr {own}>{cells}</tr>"


def split(name: str, state: str, own: str = "") -> str:
    """A table's row of `name`, its `state` in a box with the first of two such
    buttons, both in a cell that has the attribute `own`."""
    boxes = f"<span>{state} {BUTTON}</span><span>Details {BUTTON}</span>"
    return f"<tr><td>{name}</td><td {own}>{boxes}</td></tr>"


def acting(name: str, own: str | None = 'class="actions"') -> str:
    """The row of the plant `name`, with two such buttons in a box that has the
    attribute `own`, or none."""
    boxes = f"<span>Water {BUTTON}</span><span>Feed {BUTTON}</span>"
    box = "" if own is None else f"<p {own}>{boxes}</p>"
    return f'<li class="plant"><b>{name}</b>{box}</li>'


def comment(name: str, text: str, button: str = BUTTON, replies: str = "") -> str:
    """A comment by `name`, with its `button` and the `replies` inside it."""
    inside = f'<section class="replies">{replies}</section>' if replies else ""
    said = f"<b>{name}</b><p>{text}</p>{button}{inside}"
    return f'<div class="comment">{said}</div>'


def grouped(kitchen: str, garden: str = row(THAI) + row("Rosemary")) -> str:
    """The page with its rows in two groups, each under a heading."""
    group = '<section class="group"><h2>{} plants</h2><ul>{}</ul></section>'
    return page(
        around=group.format("Kitchen", kitchen) + group.format("Garden", garden)
    )


def tabled(kitchen: str, garden: str) -> str:
    """`grouped`, of a table's rows."""
    return grouped(kitchen, garden).replace("ul>", "table>")


AMONG: Final = "Water the sweet basil among the kitchen plants."
KITCHEN: Final = ("section.group", ("sweet basil", "kitchen plants"))
OUTSIDE: Final = ("#shed", ("Water", "the", "sweet basil", "kitchen plants"))
WATERS: Final = ("#shed", ("Water", "the", "sweet basil"))
TABLE: Final = "<table>ROWS</table>"
PENDING: Final = 'class="is-pending"'
DUE: Final = 'class="due"'
COMMENTS: Final = "<section>ROWS</section>"
NOTES: Final = "<div><h2>Notes</h2>ROWS</div>"
ALICES: Final = "Cancel the order from Alice that is pending."
BOBS: Final = "Cancel the order from Bob that is pending."
# Pages on which some words of the spec are in another row, or outside every
# row, by the time a replay comes (ADR-0025's #434 amendment). For each: what
# the spec says; the first page's rows, of which the first is the one named;
# the later page; the scopes explore writes on the first; and how the replay
# ends on the later one, a miss, or None for the named row's button.
LATER: Final[dict[str, tuple[str, str, str, Scopes, str | None]]] = {
    "a-heading-over-another-row": (
        AMONG,
        grouped(row(BASIL) + row(THYME, button="")),
        grouped(row(THYME)),
        [("li.plant", ("sweet basil",)), KITCHEN, OUTSIDE],
        "no scope",
    ),
    "a-word-beside-the-button": (
        SAYS,
        page(cared(BASIL, "Water today"), cared(THYME, "Rests today")),
        page(cared(BASIL, "Rests today"), cared(THYME, "Water today")),
        [("span.care", ("Water",)), ("li.plant", ("Water", "sweet basil")), WATERS],
        "no scope",
    ),
    "a-small-word-beside-the-button": (
        "Take the sweet basil from the shelf.",
        page(cared(BASIL, "1 left, from Kew"), cared(THYME, "2 left")),
        page(cared(BASIL, "1 left"), cared(THYME, "2 left, from Kew")),
        [
            ("span.care", ("from",)),
            ("li.plant", ("sweet basil", "from")),
            ("#shed", ("the", "sweet basil", "from")),
        ],
        "no scope",
    ),
    "a-word-in-the-buttons-cell": (
        SAYS,
        page(
            in_table(BASIL, "Water today"), in_table(THYME, "Rests today"), around=TABLE
        ),
        page(
            in_table(BASIL, "Rests today"), in_table(THYME, "Water today"), around=TABLE
        ),
        [
            ("td", ("Water",)),
            ("tr", ("Water", "sweet basil")),
            ("#shed", ("Water", "the", "sweet basil")),
        ],
        "no scope",
    ),
    "a-word-beside-every-button-then-not": (
        SAYS,
        page(cared(BASIL, "Water today"), cared(THYME, "Water today")),
        page(cared(BASIL, "Rests today"), cared(THYME, "Water today")),
        [("span.care", ("Water",)), ("li.plant", ("Water", "sweet basil")), WATERS],
        "no scope",
    ),
    "two-runs-in-the-row": (
        "Water the dill, which is due today.",
        page(row("Dill"), row(THYME, "Due on Friday")),
        page(row("Dill", "Due on Friday"), row(THYME)),
        [
            ("li.plant", ("dill", "due today")),
            ("#shed", ("Water", "the", "dill", "due today")),
        ],
        "no scope",
    ),
    "the-row-is-in-another-group": (
        AMONG,
        grouped(row(BASIL)),
        grouped(row(THYME), row(THAI) + row(BASIL)),
        [("li.plant", ("sweet basil",)), KITCHEN, OUTSIDE],
        "no scope",
    ),
    "the-named-rows-button-is-gone": (
        AMONG,
        grouped(row(BASIL) + row(THYME, button="")),
        grouped(row(BASIL, button="") + row(THYME)),
        [("li.plant", ("sweet basil",)), KITCHEN, OUTSIDE],
        "no match",
    ),
    "another-order-is-pending": (
        ALICES,
        page(ordered("Alice", "pending"), ordered("Bob", "shipped")),
        page(ordered("Alice", "shipped"), ordered("Bob", "pending")),
        [
            ("li.plant", ("order", "Alice", "pending")),
            ("#shed", ("the", "order", "Alice", "pending")),
        ],
        "no scope",
    ),
    "a-word-beside-every-button": (
        SAYS,
        page(cared(BASIL, "Water today"), cared(THYME, "Water today")),
        page(cared(THYME, "Water today"), cared(BASIL, "Water today")),
        [("span.care", ("Water",)), ("li.plant", ("Water", "sweet basil")), WATERS],
        None,
    ),
    "a-name-shorter-than-the-word": (
        "Water the dill.",
        page(cared("Dill", "Water today"), cared(THYME, "Rests today")),
        page(cared("Dill", "Rests today"), cared(THYME, "Water today")),
        [
            ("span.care", ("Water",)),
            ("li.plant", ("Water", "dill")),
            ("#shed", ("Water", "the", "dill")),
        ],
        "no scope",
    ),
    "a-word-beside-the-button-and-a-heading": (
        AMONG,
        grouped(cared(BASIL, "Water today") + cared(THYME, "Rests today", "")),
        grouped(cared(BASIL, "Rests today", "") + cared(THYME, "Water today")),
        [
            ("span.care", ("Water",)),
            ("li.plant", ("Water", "sweet basil")),
            ("section.group", ("Water", "sweet basil", "kitchen plants")),
            OUTSIDE,
        ],
        "no scope",
    ),
    "two-buttons-in-a-row-with-an-id": (
        ALICES,
        page(
            twice("Alice", "pending", 'id="order-alice"'),
            twice("Bob", "shipped", 'id="order-bob"'),
            around=TABLE,
        ),
        page(
            twice("Alice", "shipped", 'id="order-alice"'),
            twice("Bob", "pending", 'id="order-bob"'),
            around=TABLE,
        ),
        [
            ("td", ("pending",)),
            ("#order-alice", ("Alice", "pending")),
            ("#shed", ("the", "Alice", "pending")),
        ],
        "no scope",
    ),
    # Only the pending order's row has the class, and so the row that is
    # found by it alone on the later page is another's.
    "two-buttons-in-a-row-with-a-class-of-its-own": (
        ALICES,
        page(
            twice("Alice", "pending", 'class="due"'),
            twice("Bob", "shipped", ""),
            around=TABLE,
        ),
        page(
            twice("Alice", "shipped", ""),
            twice("Bob", "pending", 'class="due"'),
            around=TABLE,
        ),
        [
            ("td", ("pending",)),
            ("tr.due", ("Alice", "pending")),
            ("#shed", ("the", "Alice", "pending")),
        ],
        "no scope",
    ),
    "a-name-of-three-letters": (
        BOBS,
        page(ordered("Bob", "pending"), ordered("Alice", "shipped")),
        page(ordered("Bob", "shipped"), ordered("Alice", "pending")),
        [
            ("li.plant", ("order", "Bob", "pending")),
            ("#shed", ("the", "order", "Bob", "pending")),
        ],
        "no scope",
    ),
    "a-name-of-three-letters-under-a-heading": (
        "Water the ivy among the kitchen plants.",
        grouped(row("Ivy") + row(THYME, button="")),
        grouped(row("Ivy", button="") + row(THYME)),
        [
            ("li.plant", ("ivy",)),
            ("section.group", ("ivy", "kitchen plants")),
            ("#shed", ("Water", "the", "ivy", "kitchen plants")),
        ],
        "no match",
    ),
    "a-row-of-its-name-in-each-group": (
        AMONG,
        grouped(row(BASIL) + row(THYME, button=""), row(THAI) + row(BASIL)),
        grouped(row(BASIL, button="") + row(THYME), row(THAI) + row(BASIL)),
        [("li.plant", ("sweet basil",)), KITCHEN, OUTSIDE],
        "no match",
    ),
    # What that costs: the named row and its button are as they were.
    "a-heading-in-other-words": (
        AMONG,
        grouped(row(BASIL) + row(THYME)),
        grouped(row(BASIL) + row(THYME)).replace("Kitchen plants", "In the kitchen"),
        [("li.plant", ("sweet basil",)), KITCHEN, OUTSIDE],
        "no scope",
    ),
    "another-row-the-spec-names-is-gone": (
        "Water the sweet basil, not the thai basil.",
        page(row(BASIL), row(THAI), row(THYME)),
        page(row(BASIL), row(THYME)),
        [
            ("li.plant", ("sweet basil",)),
            ("ul.plants", ("sweet basil", "thai basil")),
            ("#shed", ("Water", "the", "sweet basil", "thai basil")),
        ],
        "no scope",
    ),
    # Boxes inside the row that their own css finds alone, each another row's
    # by the later page.
    "a-cell-of-its-own-class": (
        ALICES,
        page(split("Alice", "pending", PENDING), split("Bob", "shipped"), around=TABLE),
        page(split("Alice", "shipped"), split("Bob", "pending", PENDING), around=TABLE),
        [
            ("span", ("pending",)),
            ("tr", ("Alice", "pending")),
            ("#shed", ("the", "Alice", "pending")),
        ],
        "no scope",
    ),
    "a-cell-with-a-class-the-due-row-has": (
        SAYS,
        page(split(BASIL, "Water today", DUE), split(THYME, "Rests"), around=TABLE),
        page(split(BASIL, "Rests"), split(THYME, "Water today", DUE), around=TABLE),
        [("span", ("Water",)), ("tr", ("Water", "sweet basil")), WATERS],
        "no scope",
    ),
    "a-cell-whose-id-names-its-row": (
        SAYS,
        page(
            split(BASIL, "Water today", 'id="care-basil"'),
            split(THYME, "Rests today", 'id="care-thyme"'),
            around=TABLE,
        ),
        page(
            split(BASIL, "Rests today", 'id="care-basil"'),
            split(THYME, "Water today", 'id="care-thyme"'),
            around=TABLE,
        ),
        [("span", ("Water",)), ("tr", ("Water", "sweet basil")), WATERS],
        "no scope",
    ),
    "cells-with-numbered-ids-in-another-order": (
        SAYS,
        page(
            split(BASIL, "Water today", 'id="care-1"'),
            split(THYME, "Water today", 'id="care-2"'),
            around=TABLE,
        ),
        page(
            split(THYME, "Water today", 'id="care-1"'),
            split(BASIL, "Water today", 'id="care-2"'),
            around=TABLE,
        ),
        [("span", ("Water",)), ("tr", ("Water", "sweet basil")), WATERS],
        None,
    ),
    "one-row-then-another-alone": (
        SAYS,
        page(acting(BASIL)),
        page(acting(THYME)),
        [("span", ("Water",)), ("li.plant", ("Water", "sweet basil")), WATERS],
        "no scope",
    ),
    "a-menu-in-one-row-at-a-time": (
        SAYS,
        page(acting(BASIL, 'class="menu"'), acting(THYME, None)),
        page(acting(BASIL, None), acting(THYME, 'class="menu"')),
        [("span", ("Water",)), ("li.plant", ("Water", "sweet basil")), WATERS],
        "no scope",
    ),
    "a-box-of-its-own-class": (
        SAYS,
        page(acting(BASIL, 'class="actions overdue"'), acting(THYME)),
        page(acting(BASIL), acting(THYME, 'class="actions overdue"')),
        [("span", ("Water",)), ("li.plant", ("Water", "sweet basil")), WATERS],
        None,
    ),
    "a-due-row-in-another-group": (
        "Cancel the order from Alice among the kitchen plants that is pending.",
        tabled(
            twice("Alice", "pending", DUE) + twice("Bob", "shipped", ""),
            twice("Cid", "shipped", ""),
        ),
        tabled(
            twice("Alice", "shipped", "") + twice("Bob", "shipped", ""),
            twice("Alice", "pending", DUE),
        ),
        [
            ("td", ("pending",)),
            ("tr.due", ("Alice", "pending")),
            ("section.group", ("Alice", "kitchen plants", "pending")),
            ("#shed", ("the", "Alice", "kitchen plants", "pending")),
        ],
        "no scope",
    ),
    # Rows inside the named row, one of which has the only button left there.
    "a-reply-in-the-named-comment": (
        "Delete the comment from Alice that says hello world.",
        page(comment("Alice", "hello world"), comment("Bob", "nice"), around=COMMENTS),
        page(
            comment("Alice", "hello world", "", comment("Carol", "welcome")),
            comment("Bob", "nice"),
            around=COMMENTS,
        ),
        [
            ("div.comment", ("Alice", "hello world")),
            ("#shed", ("the", "Alice", "hello world")),
        ],
        "no match",
    ),
    # The box around the notes is a <div>, and so is each comment.
    "a-reply-that-says-the-same": (
        "Delete Alice, hello world, from the notes.",
        page(comment("Alice", "hello world"), comment("Bob", "nice"), around=NOTES),
        page(
            comment("Alice", "hello world", "", comment("Carol", "Alice: hello world")),
            comment("Bob", "nice"),
            around=NOTES,
        ),
        [
            ("div.comment", ("Alice", "hello world")),
            ("div", ("Alice", "hello world", "notes")),
            ("#shed", ("Alice", "hello world", "the", "notes")),
        ],
        "no scope",
    ),
    "a-list-in-the-named-row": (
        SAYS,
        page(row(BASIL), row(THYME)),
        page(row(BASIL, button=f"<ul>{row('Seedlings')}</ul>"), row(THYME)),
        [("li.plant", ("sweet basil",)), WATERS],
        "no match",
    ),
    "a-box-in-a-row-in-the-named-row": (
        SAYS,
        page(cared(BASIL, "Water today"), cared(THYME, "Water today")),
        page(
            cared(BASIL, "Rests", "").replace(
                "</li>", f"<ul>{cared('Seedlings', 'Water today')}</ul></li>"
            ),
            cared(THYME, "Water today"),
        ),
        [("span.care", ("Water",)), ("li.plant", ("Water", "sweet basil")), WATERS],
        "no match",
    ),
}


@pytest.mark.parametrize("later", LATER)
def test_a_later_page_ends_in_the_named_row_or_in_drift(
    app: fx.App, tmp_path: Path, later: str
) -> None:
    says, first, html, written, miss = LATER[later]
    locators = generated(first, 0, (says,))
    compiled = script(
        locators=[each.model_dump(mode="json", exclude_none=True) for each in locators]
    )

    def replays(name: str, html: str, config: ProjectConfig) -> fx.Run:
        app.seen.clear()
        return replayed(app, tmp_path / name, compiled, html, config, steps=(says,))

    def presses_the_named_row(name: str, html: str) -> None:
        run = replays(name, html, ProjectConfig())
        assert run.result.steps[-1].outcome == "completed"
        [pressed] = presses(app.seen)
        assert pressed.replace("-", " ") in says.lower()

    presses_the_named_row("first", first)
    if miss is None:
        presses_the_named_row("later", html)
    else:
        again = replays("later", html, ONE_SECOND)
        assert presses(app.seen) == []
        drifted(app, again, miss)
    assert [scopes(each) for each in locators] == [written]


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
        # A word past the bound can't be written, so nothing is, though the
        # row holds a run that could be.
        (page(row("a" * 101), row(THYME)), 0, (f"Water {'a' * 101}.",)),
        (
            page(row("a" * 101, "Due on Friday"), row(THYME)),
            0,
            (f"Water {'a' * 101} on Friday.",),
        ),
        # Short words don't pick a row, also where a heading holds longer ones.
        (grouped(row("Ivy") + row("Fern")), 0, ("Water the ivy, a kitchen plant.",)),
        # The box beside the name holds a word, and so does the box in it.
        (page(NESTED, row(THYME)), 0, (SAYS,)),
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
        "past the bound, and another",
        "a short name under a heading",
        "a word no css finds alone",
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
        assert held(generated(html, 0, (words,))) == (holds,)


def test_a_run_past_the_bound_is_held_in_runs_that_overlap() -> None:
    named = [f"plantain{number:02d}" for number in range(12)]  # 131 characters

    holds = held(
        generated(
            page(row(" ".join(named)), row(THYME)),
            0,
            (f"Water the {' '.join(named)} now.",),
        )
    )

    assert holds == tuple(" ".join(named[at : at + 9]) for at in range(4))


@pytest.mark.parametrize("count", [64, 65])
def test_a_row_that_holds_more_runs_than_the_format_takes_is_refused(
    count: int,
) -> None:
    names = [f"plant{number:02d}" for number in range(count)]
    html = page(row("".join(f"<i>{name}</i>" for name in names)), row(THYME))
    words = (f"Pick {' or '.join(names)}.",)

    if count == 65:
        refused(html, 0, words)
    else:
        assert held(generated(html, 0, words)) == tuple(names)


def shadowed(html: str) -> str:
    """`html` with what each <plant-state> holds moved to its shadow root."""
    return f"""{html}<script>
        for (const each of document.querySelectorAll("plant-state")) {{
            const held = [...each.childNodes];
            each.attachShadow({{ mode: "open" }}).append(...held);
        }}
    </script>"""


@pytest.mark.parametrize(
    ("aside", "holds"),
    [
        ("<style>.water { gap: 0 }</style>", ("sweet basil",)),
        ('<script type="application/json">"water"</script>', ("sweet basil",)),
        ("<noscript>Water it</noscript>", ("sweet basil",)),
        ('<input type="submit" value="Water it">', ("Water", "sweet basil")),
        ('<input type="button" value="Water it">', ("Water", "sweet basil")),
        ('<input value="Water it">', ("sweet basil",)),
        ("<plant-state><i>Water it</i></plant-state>", ("Water", "sweet basil")),
        ("<!-- Water it -->", ("sweet basil",)),
    ],
)
def test_a_rows_words_are_read_as_a_scope_finds_them(
    aside: str, holds: tuple[str, ...]
) -> None:
    basil = row(BASIL).replace("<b>", f"{aside}<b>")

    assert held(generated(shadowed(page(basil, row(THYME))), 0)) == holds


def test_a_row_past_a_shadow_root_leaves_no_locator() -> None:
    # The box says "water", as no other does, and can't see the row's name.
    def boxed(state: str) -> str:
        box = f'<span class="care"><i>{state}</i>{BUTTON}</span>'
        return f"<plant-state>{box}</plant-state>"

    rows = page(
        row(BASIL, button=boxed("Water today")), row(THYME, button=boxed("Rests today"))
    )

    refused(shadowed(rows), 0)


def noted(name: str, length: int) -> str:
    """The row of the plant `name`, after a note of `length` characters."""
    return row(name).replace("<b>", f"<i>{'x ' * (length // 2)}</i><b>")


def test_ancestors_text_is_read_whole_or_not_at_all() -> None:
    # A bound of 1,048,576 characters on all of it, each element's own.
    [locator] = generated(page(noted(BASIL, 100_000), row(THYME)), 0)
    assert scopes(locator) == [("li.plant", ("sweet basil",)), WATERS]
    # What the row holds past it is unsaid, and so is what the list around it
    # does: nothing is written, though the row alone would find the button.
    refused(page(noted(BASIL, 600_000), row(THYME)), 0)
    refused(page(row(BASIL), noted(THYME, 600_000)), 0)
    # The bound is on them all together: here neither passes it alone.
    refused(page(noted(BASIL, 300_000), row(THYME)), 0)


def test_no_run_is_left_out_for_a_dropped_scope() -> None:
    # The row holds a run that could be written, and one that couldn't.
    html = page(row(BASIL, "Due on Friday"), row(THAI))
    says = "Water the sweet basil on Friday."

    assert held(generated(html, 0, (says,))) == ("sweet basil", "on Friday")
    for word in ("sweet", "Friday"):
        refused(html, 0, (says,), drop=lambda each, word=word: word in str(each))
    # Outside the row too, though the row's own runs would find it.
    html = page(row(BASIL), row(THAI), around="<ul>ROWS</ul>")
    says = "Water the sweet basil in the morning."
    refused(html, 0, (says,), drop=lambda each: "morning" in str(each))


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
    assert held(generated(PAGE, 0, use="action")) == ("sweet basil",)


# What a page can do to the read that says which words are worth trying, and
# whether the row the spec names is still found: the page's answer decides what
# is tried, and Playwright's own engine, in a world of its own, what is found.
READS: Final = 'Object.defineProperty(Node.prototype, "nodeValue", { get() { %s } });'
LIES: Final = {
    "every-row-is-the-named-one": (READS % 'return "Sweet Basil";', True),
    "half-a-character": (READS % r'return "Sweet Basil \ud83c";', True),
    "no-row-holds-text": (READS % 'return "";', False),
    "it-throws": (READS % 'throw new Error("no");', False),
    "it-isnt-text": ("String.prototype.toWellFormed = () => 7;", False),
    # What Playwright reads as a date, and Python has no such year.
    "it-is-a-date-past-the-year-9999": (
        """String.prototype.toWellFormed = () => {
            Object.prototype.toString = () => "[object Date]";
            Object.prototype.toJSON = () => "+010000-01-01T00:00:00.000Z";
            return "";
        };""",
        False,
    ),
}


@pytest.mark.parametrize("lie", LIES)
def test_a_page_that_lies_about_its_text_never_gets_another_rows_button(
    lie: str,
) -> None:
    told, found = LIES[lie]
    html = f"{PAGE}<script>{told}</script>"

    refused(html, 1)
    if found:
        assert held(generated(html, 0)) == ("sweet basil",)
    else:
        refused(html, 0)


def test_words_the_page_holds_past_the_list_cost_no_tries() -> None:
    # The page says what the spec says in a box around the list, whose classes
    # and words together are more scopes than one element may try.
    says = "Water plant 0137 of the plants in the list, and leave the others dry."
    boxed = f'<div class="a b c d e f g h"><p>{says}</p>{LISTED}</div>'
    many = [row(f"Plant {number:04d}") for number in range(200)]

    assert held(generated(page(*many, around=boxed), 137, (says,))) == ("plant 0137",)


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
    assert held(by_row) == ("sweet basil",)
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


# One word, so that a run holds all of it or none.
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
    ids=["the row's second run", "another"],
)
def test_explore_never_scopes_a_row_by_a_bound_value(
    app: fx.App,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    value: str,
    said: str,
) -> None:
    # The row's first run could be written alone, and would find the row.
    saying(monkeypatch, steps=("What is due on Friday?", f"Water {FAKE_WORD}."))
    html = page(row(FAKE_WORD, "Due on Friday"), row(THYME))
    monkeypatch.setitem(fx.PAGES, "plants", html)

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


def test_a_replay_of_a_row_text_that_spells_a_bound_value_doesnt_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AQA_SECRET_TEST_PASSWORD", FAKE_WORD)
    declared = {"TEST_PASSWORD": {"origins": ["start"], "field": "password"}}
    config = ProjectConfig.model_validate({"secrets": declared})
    path = tmp_path / "replay.spec.md"
    a_spec(path, config, steps=(SAYS, f"Not the {FAKE_WORD}."))
    signs_in = (
        "  account: { email: a@example.test, password: { secret: TEST_PASSWORD } }"
    )
    path.write_text(path.read_text().replace("\nsteps:", f"\n{signs_in}\nsteps:"))
    spec = load_spec(path, config)

    def asked(*words: str) -> object:
        compiled = fx.for_spec(script(*words), spec)
        return admitted(compiled, spec, config, "http://shop.example.test")

    asked("sweet basil", "water")
    with pytest.raises(SpecError) as caught:
        asked("sweet basil", FAKE_WORD)
    assert caught.value.problems == (
        "targets[0]: a bound value's spelling is in it, so the replay doesn't start",
    )


UNSPOKEN: Final = (
    "targets.water.locators[0].scope.holds_text[{}]: isn't in the spec's goal or "
    "one of its steps, and a row is found only by the spec's own words"
)


@pytest.mark.parametrize(
    ("says", "words", "unspoken"),
    [
        ({}, ("sweet basil",), ()),
        ({}, ("water", "basil"), ()),
        ({"steps": ("Water the Sweet  Basil.",)}, ("sweet basil",), ()),
        ({"goal": "The sweet basil is cared for.", "steps": ()}, ("sweet basil",), ()),
        ({"steps": ("Look around.", SAYS)}, ("look", "sweet basil"), ()),
        ({"steps": (NAMES_NONE,)}, ("sweet basil",), (0,)),
        ({}, ("sweet bas",), (0,)),
        ({"steps": ("Water the sweet", "basil")}, ("sweet basil",), (0,)),
        ({"goal": "The sweet", "steps": ("basil",)}, ("sweet basil",), (0,)),
        (
            {"steps": (NAMES_NONE,), "expect": "The sweet basil is watered"},
            ("sweet basil",),
            (0,),
        ),
        ({}, ("sweet basil", "thai basil"), (1,)),
        ({}, ("holy basil", "sweet basil", "thai basil"), (0, 2)),
    ],
    ids=[
        "in a step",
        "two in a step",
        "in another case",
        "in the goal",
        "in two steps",
        "in neither",
        "part of a word",
        "across two steps",
        "across goal and step",
        "in expect alone",
        "the second isn't",
        "one of three is",
    ],
)
def test_a_script_holds_only_the_specs_own_words(
    tmp_path: Path,
    says: dict[str, Any],
    words: tuple[str, ...],
    unspoken: tuple[int, ...],
) -> None:
    config = ProjectConfig()
    spec = a_spec(tmp_path / "replay.spec.md", config, **says)
    compiled = fx.for_spec(script(*words), spec)

    # Replay, a repair and `aqa heal apply` ask the first, and explore's look
    # at whether a script is up to date the second.
    asked: tuple[Callable[[], object], ...] = (
        lambda: admissible(compiled, spec, config),
        lambda: accepted(compiled, spec),
    )
    for ask in asked:
        if not unspoken:
            ask()
            continue
        with pytest.raises(SpecError) as caught:
            ask()
        assert caught.value.problems == tuple(map(UNSPOKEN.format, unspoken))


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
    inner = {"css": "div", "scope": {"css": "li.plant", "holds_text": ["holy basil"]}}
    deeper = {"css": "button.icon", "scope": inner}
    compiled = fx.for_spec(script(locators=[in_row("sweet basil"), deeper]), spec)

    with pytest.raises(SpecError) as caught:
        admissible(compiled, spec, config)

    assert caught.value.problems == (
        UNSPOKEN.format(0).replace("locators[0].scope", "locators[1].scope.scope"),
    )
