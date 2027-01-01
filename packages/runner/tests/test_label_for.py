"""A label found by the `for` it names (#463; ADR-0025's #463 amendment): the way
to a choice whose own control isn't drawn, as a store's sort list is. The label is
explored, compiled, replayed and healed as an element of its own, its `for` is
written only as one stable identifier or, in quotes, as a path
(`test_label_for_paths.py`), before its classes, and nothing about the
control is asked: what the click did is the network's and the checks' to say. The
snapshot gives a row that draws only its label the label's words and the only ref,
so a click on a box that is refused, and shows one label and nothing else, means
that label when the snapshot gave the box that label's own words. Real Chromium on
pages of our own, with scripted turns and no provider."""

import asyncio
import re
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import count
from pathlib import Path
from typing import Any, Final, cast

import pytest
from aqa_core.compiled import ByCss, ByTestId, CompiledScript, Locator, Target
from aqa_core.coverage_plan import CoveragePlan
from aqa_core.schema import Contract
from aqa_runner import heal, locator_generation
from aqa_runner.browser_session import BrowserSession
from aqa_runner.locator_generation import (
    BindingRefusedError,
    Seen,
    TargetUses,
    generate_for_assertion,
    label_meant,
)
from aqa_runner.navigator import (
    AssertCheck,
    Click,
    Fill,
    Finish,
    NoteForAbsence,
    Select,
)
from aqa_runner.navigator_tools import Attempt, Finished
from playwright.async_api import Error

from packages.runner.tests import executor_fixtures as fx
from packages.runner.tests.explore_graph_fixtures import Move, calling
from packages.runner.tests.heal_fixtures import (
    FOUND_NONE,
    NO_POINT,
    NO_TOOL,
    Healed,
    basis,
    healed,
    outcomes,
    rebinding,
    uncovering,
)
from packages.runner.tests.navigator_fixtures import on_app
from packages.runner.tests.pilot_pages import in_session, put
from packages.runner.tests.test_dotted_names import Told, locators_for
from packages.runner.tests.test_dropped_locators import VALUE, generated, spelled
from packages.runner.tests.test_every_locator_replay import replayed
from packages.runner.tests.test_heal_bind import contract_config
from packages.runner.tests.test_held_values import checking
from packages.runner.tests.test_label_click_runs import (
    CLOSE,
    UNANCHORED,
    changing_once_healed,
    lines,
    newsletter,
    no_action_on,
    options_spec_at,
    picks,
    then_clicking,
)
from packages.runner.tests.test_navigator_checks import BY, COMPILED, refs
from packages.runner.tests.test_navigator_side_effects import (
    DISAGREED,
    ON_A_PAGE,
    WROTE,
    acted,
    finished,
)
from packages.runner.tests.test_rebind_presses import (
    OLD,
    PICKS_THE_LABEL,
    Case,
    click,
    css,
    picking_the_pointed,
    refused_by_the_gate,
    refused_by_the_healer,
    run_of,
    script,
    sent,
)
from packages.runner.tests.test_row_text import saying

_FILE = Path(__file__).resolve().parents[3] / "tests/fixtures/pages/labels/sorting.html"
PAGE: Final = _FILE.read_text()
MEANING: Final = "the option the spec chooses"
CHOSEN: Final = "what the page says was chosen"
NO_LOCATOR: Final = (
    f"{MEANING}: no locator of the grammar finds the label element alone for an action"
)
BARE: Final = ByCss(css="label")


@dataclass(frozen=True)
class Choice:
    """An option of the page: its control's id, its label's words, and whether its
    row draws nothing else, so that the snapshot gives the row those words and the
    only ref (`boxed`)."""

    id: str
    name: str
    boxed: bool = False

    @property
    def label(self) -> ByCss:
        return ByCss(css=f"label[for={self.id}]")


# A button with the role, alone in its row with its label, and a native radio, in
# a row that draws a note too. Neither control is drawn.
LOWEST: Final = Choice("price_asc", "Lowest price first", boxed=True)
IN_STOCK: Final = Choice("in-stock", "In stock")
CHOICES: Final = (LOWEST, IN_STOCK)


def changed(html: str, *changes: tuple[str, str]) -> str:
    """`html` with each first text of `changes`, which it holds, as the second."""
    for old, new in changes:
        assert old in html, old
        html = html.replace(old, new)
    return html


# The page whose choice is a write.
POSTS: Final = changed(
    PAGE, ("(`/did/${control.id}`)", "(`/did/${control.id}`, { method: 'POST' })")
)


def renamed(choice: Choice, html: str = PAGE) -> tuple[Choice, str]:
    """`choice` and its page once its id has another name, in the control and in
    its label's `for`."""
    other = replace(choice, id=f"new-{choice.id}")
    return other, changed(html, (f'"{choice.id}"', f'"{other.id}"'))


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[fx.App]:
    monkeypatch.setitem(fx.PAGES, "sorting", PAGE)
    with fx.serving_app() as served:
        yield served


def pressing(attempt: Attempt, choice: Choice) -> Click:
    """A click on what the snapshot gives `choice`'s words: its label, whose cursor
    is a pointer, or its row, whose cursor isn't."""
    cursor = "" if choice.boxed else r" \[cursor=pointer\]"
    line = rf"- generic \[ref=(e\d+)\]{cursor}: {re.escape(choice.name)}"
    found = re.search(line, attempt.observation or "")
    assert found is not None, attempt.observation
    return Click(ref=found[1], meaning=MEANING)


def explored(app: fx.App, tmp_path: Path, choice: Choice) -> CompiledScript:
    """The script an attempt compiles that makes `choice` by its label, on a page
    whose snapshot shows no control, then reads what the page says was chosen."""

    async def choosing(attempt: Attempt) -> tuple[str, Finished]:
        assert "radio" not in (attempt.observation or "")
        done = await attempt.act(pressing(attempt, choice))
        await attempt.observe()
        [line] = refs(attempt, "- paragraph")
        await attempt.check(AssertCheck(check_id="a1", ref=line))
        return str(done.text), await attempt.finish(Finish(steps=(1,)), lambda: BY)

    told, ended = on_app(
        app,
        tmp_path,
        choosing,
        page="/page/sorting",
        plan=checking(CHOSEN, text=f"{choice.name} chosen"),
    )
    assert "did not run" not in told, told
    assert ended.text == COMPILED
    assert ended.script is not None
    return ended.script


def chosen_once(app: fx.App, run: fx.Run, choice: Choice) -> None:
    """Check that `run` passed, and made `choice` with one request, one intent and
    one completion."""
    step = run.result.steps[-1]
    assert (step.seq, step.outcome, step.misses) == (1, "completed", ())
    assert run.result.outcome == "passed"
    assert picks(app.seen) == [f"/did/{choice.id}"]
    states = [line["state"] for line in lines(run.record.path)]
    assert states == ["intent", "completed"]


@pytest.mark.parametrize("choice", CHOICES, ids=lambda choice: choice.id)
def test_a_choice_that_isnt_drawn_is_explored_by_its_label_then_replays(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: Choice
) -> None:
    # The page holds words of the spec's, and none in one row alone.
    saying(
        monkeypatch,
        goal="The products are shown the way the shopper wants.",
        steps=("Choose how the products are sorted.",),
        start_url="/page/sorting",
    )

    compiled = explored(app, tmp_path, choice)

    assert compiled.targets["t1"].locators == (choice.label,)
    assert picks(app.seen) == [f"/did/{choice.id}"]

    app.seen.clear()
    run = replayed(app, tmp_path / "again", compiled, PAGE, every=True)

    chosen_once(app, run, choice)


def test_a_label_that_is_all_its_row_draws_is_clicked_by_the_rows_ref(
    app: fx.App, tmp_path: Path
) -> None:
    # Playwright's snapshot gives the label's words to the row's box, with its ref.
    # The box's center is off the label, where a click chooses nothing.
    async def choosing(
        attempt: Attempt,
    ) -> tuple[str, float, str | None, list[dict[str, Any]]]:
        page = attempt.session.page
        taken: float = await page.eval_on_selector(
            LOWEST.label.css,
            "(label) => label.getBoundingClientRect().width / "
            "label.parentElement.getBoundingClientRect().width",
        )
        done = await attempt.act(pressing(attempt, LOWEST))
        chosen = await page.text_content("#chosen")
        return str(done.text), taken, chosen, lines(attempt.record.path)

    told, taken, chosen, kept = on_app(app, tmp_path, choosing, page="/page/sorting")

    assert "did not run" not in told, told
    assert taken < 0.5
    assert chosen == f"{LOWEST.name} chosen"
    assert picks(app.seen) == [f"/did/{LOWEST.id}"]
    # The record holds the meaning, as for any click, and nothing of the row.
    assert kept[0] == {
        "seq": 1,
        "state": "intent",
        "action": {"action": "click"},
        "side_effect": True,
        "target_used": MEANING,
    }


def chooses(*locators: Locator, effect: bool = False) -> CompiledScript:
    """The script whose one step clicks what `locators` find."""
    own = [each.model_dump(mode="json", exclude_none=True) for each in locators]
    return script(click("own", effect=effect), own=own)


def heal_of(
    tmp_path: Path,
    choice: Choice,
    html: str,
    *,
    effect: bool,
    committed: Sequence[Locator] | None = None,
) -> Healed:
    """`choice`'s step, by its label's `for` or what `committed` says, healed on
    `html` by a model that picks what the snapshot gives the choice's words, and
    picks nothing more if that is refused."""
    named = choice.name
    return healed(
        tmp_path,
        rebinding("generic", named) if choice.boxed else picking_the_pointed(named),
        NO_TOOL,
        NO_POINT,
        script=chooses(*(committed or [choice.label]), effect=effect),
        spec_at=options_spec_at,
        html=html,
    )


@pytest.mark.parametrize("choice", CHOICES, ids=lambda choice: choice.id)
def test_a_heal_writes_the_labels_new_for(tmp_path: Path, choice: Choice) -> None:
    now, html = renamed(choice)

    run = heal_of(tmp_path, choice, html, effect=False)

    assert run.document["outcome"] == "drift_consistent"
    assert outcomes(run) == [(0, "completed"), (1, "completed")]
    [repair] = run.result.repairs
    assert repair.script is not None
    assert repair.script.targets["own"].locators == (now.label,)
    assert picks(run.seen) == [f"/did/{now.id}"]
    # The row's ref found a label, which has no ref of its own to say more of.
    said = "element" if choice.boxed else "generic"
    cited = run.verdict("step", 1)["heal"]
    assert isinstance(cited, dict)
    assert (basis(run).said, cited["bound"]) == (said, said)
    [intent, _] = lines(run.record)
    assert intent == {
        "seq": 1,
        "state": "intent",
        "action": {"action": "click", "target": "own"},
        "side_effect": False,
        "target_used": "own",
    }


async def told(session: BrowserSession, element: str = "label") -> Told:
    """What a click on the first element that the css `element` finds gets, and
    every candidate and scope offered for it, in order."""
    offered: list[Locator] = []

    def seen(locator: Locator) -> bool:
        offered.append(locator)
        return False

    return await locators_for(session, MEANING, element, drop=seen), offered


def told_on(*pages: str, element: str = "label") -> list[Told]:
    """What `told` says of `element` on each of `pages`."""

    async def scenario(session: BrowserSession) -> list[Told]:
        found = []
        for html in pages:
            await put(session, html)
            found.append(await told(session, element))
        return found

    return in_session(scenario)


def kept_on(*pages: str, element: str = "label") -> list[tuple[Locator, ...] | str]:
    return [kept for kept, _ in told_on(*pages, element=element)]


def told_apart_by_for(*values: str) -> dict[str, Told]:
    """What the first of two bare labels gets when its `for`, holding each of
    `values` in turn, is all that tells it from the other."""

    async def scenario(session: BrowserSession) -> dict[str, Told]:
        found = {}
        await put(session, "<label>Lowest</label><label>Highest</label>")
        for value in values:
            await session.page.eval_on_selector(
                "label", "(label, value) => label.setAttribute('for', value)", value
            )
            assert await session.page.get_attribute("label >> nth=0", "for") == value
            found[value] = await told(session)
        return found

    return in_session(scenario)


WRITTEN: Final = ("price_asc", "in-stock", "size-1", "a" * 1024)
NEVER_WRITTEN: Final = (
    "",
    # What ends the string, chains a selector, or isn't one plain identifier.
    'a"b',
    "a'b",
    "a\\b",
    "a:b",
    "a b",
    "a.b",
    "a]",
    "a>>b",
    "price_asc\n",
    "price_asc\u00a0",
    "1st",
    "_a",
    "\u00e9",
    # What a tool made, and what says a state.
    "headlessui-radio-_r_f_",
    "radix-:r1:",
    "css-price",
    "opt-x7Kd2",
    "option1",
    "open",
)


def test_a_labels_stable_for_is_written() -> None:
    by_for = {value: Choice(value, "").label for value in WRITTEN}

    assert told_apart_by_for(*WRITTEN) == {
        value: ((label,), [label, BARE]) for value, label in by_for.items()
    }


def test_a_for_that_isnt_one_stable_identifier_is_never_written() -> None:
    assert told_apart_by_for(*NEVER_WRITTEN) == dict.fromkeys(
        NEVER_WRITTEN, (NO_LOCATOR, [BARE])
    )


def of_two(attributes: str, tag: str = "label") -> str:
    """Two of `tag`, the first with `attributes`, and the other with a class and a
    `for` of its own."""
    other = f'<{tag} class="other" for="other">Another</{tag}>'
    return f"<{tag} {attributes}>Lowest</{tag}>{other}"


BY_CLASS: Final = ByCss(css="label.low")


def test_a_for_that_cant_be_read_costs_the_label_nothing() -> None:
    async def scenario(session: BrowserSession) -> list[Told]:
        found = []
        await put(session, of_two('class="low"'))
        # A lone surrogate reaches no string of Python's that can be written.
        for value in ("'a'.repeat(5000)", r"'price_asc\ud800'"):
            await session.page.eval_on_selector(
                "label", f"(label) => label.setAttribute('for', {value})"
            )
            found.append(await told(session))
        return found

    assert in_session(scenario) == [((BY_CLASS,), [BY_CLASS, BARE])] * 2


def test_no_other_elements_for_is_read() -> None:
    by_class = ByCss(css="output.low")

    assert told_on(
        of_two('class="low" for="price_asc"', "output"), element="output"
    ) == [((by_class,), [by_class, ByCss(css="output")])]


def test_a_labels_for_comes_before_its_class_and_its_tag() -> None:
    [(kept, offered)] = told_on(of_two('class="low" for="price_asc"'))

    assert offered == [LOWEST.label, BY_CLASS, BARE]
    assert kept == (LOWEST.label,)


@pytest.mark.parametrize("bad", ["", 'for="option1"', 'for="a.b"'])
def test_a_label_with_no_for_to_write_keeps_its_class(bad: str) -> None:
    assert kept_on(of_two(f'class="low" {bad}')) == [(BY_CLASS,)]


# What names a label before any structure of it does, and its locator.
NAMED: Final = [
    pytest.param('data-testid="low"', ByTestId(testid="low"), id="test-id"),
    pytest.param('id="low"', ByCss(css="#low"), id="id"),
]


@pytest.mark.parametrize(("attribute", "locator"), NAMED)
def test_a_labels_for_follows_what_already_names_the_label(
    attribute: str, locator: Locator
) -> None:
    named = f'{attribute} for="price_asc"'

    kept = kept_on(of_two(named), of_two(f'class="low" {named}'))

    assert kept == [(locator, LOWEST.label)] * 2


@pytest.mark.parametrize(("attribute", "locator"), NAMED)
def test_what_already_names_a_label_stays_first(
    attribute: str, locator: Locator
) -> None:
    [kept] = kept_on(of_two(f'{attribute} class="low" for="price_asc"'))

    assert kept[0] == locator


def test_a_pages_only_label_is_found_by_its_for() -> None:
    assert kept_on('<label for="price_asc">Lowest</label>') == [(LOWEST.label,)]


# Two labels of one control, in one box, and the same list in two.
TWICE: Final = "".join(
    f'<label class="choice" for="{own}">{words}</label>'
    for own, words in (
        (LOWEST.id, "Lowest"),
        (LOWEST.id, "Cheapest"),
        ("price_desc", "Highest"),
    )
)
BOXED: Final = (
    "<section>"
    + "".join(
        f'<div id="{box}"><label class="choice" for="price_asc">Lowest</label>'
        '<label class="choice" for="price_desc">Highest</label></div>'
        for box in ("menu", "drawer")
    )
    + "</section>"
)


def test_two_labels_with_one_for_and_nothing_else_are_refused() -> None:
    assert kept_on(f"<div>{TWICE}</div>") == [NO_LOCATOR]


def test_a_label_in_a_list_shown_twice_is_scoped_by_its_box() -> None:
    label = LOWEST.label.model_copy(update={"scope": ByCss(css="#drawer")})

    assert kept_on(BOXED, element="#drawer label") == [(label,)]


# The two lists of the page, one after the other.
LISTS: Final = PAGE[PAGE.index("<section>") : PAGE.index('<p id="chosen">')]


def drifted(app: fx.App, run: fx.Run, miss: str) -> None:
    """Check that `run`'s click drifted with `miss`, with no intent, and that the
    app got no request for a choice."""
    step = run.result.steps[-1]
    assert (step.seq, step.outcome, step.misses) == (1, "drifted", (miss,))
    assert lines(run.record.path) == []
    assert picks(app.seen) == []


def test_a_committed_for_that_two_labels_name_later_is_ambiguous(
    app: fx.App, tmp_path: Path
) -> None:
    twice = changed(PAGE, (LISTS, LISTS * 2))

    run = replayed(app, tmp_path, chooses(LOWEST.label), twice, every=True)

    drifted(app, run, "ambiguous")


def on_the_page(
    app: fx.App, tmp_path: Path, html: str, *, agreed: Sequence[int]
) -> CompiledScript:
    """The script an attempt compiles that clicks the label of the lowest price on
    `html`, its flags inferred from what the egress proxy heard, when `finish`
    lists the steps `agreed` as changing nothing. The click ran."""

    async def clicking(attempt: Attempt) -> Attempt:
        await acted(attempt, pressing(attempt, LOWEST))
        return await finished(attempt, [1], list(agreed))

    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(fx.PAGES, "sorting", html)
        attempt = on_app(app, tmp_path, clicking, page="/page/sorting", plan=ON_A_PAGE)
    result = attempt.inferred()
    assert result is not None
    assert result.script.targets["t1"].locators == (LOWEST.label,)
    return result.script


def flags(compiled: CompiledScript) -> list[tuple[bool, str | None]]:
    return [(step.side_effect, step.side_effect_basis) for step in compiled.steps]


# The page's button for the lowest price, which isn't drawn.
[BUTTON] = re.findall(f'<button[^>]*id="{LOWEST.id}"></button>', PAGE)


def submitting(form: str) -> str:
    """The page, without its script, whose button for the lowest price submits a
    form of its own with the attributes `form`."""
    sends = f'<form {form}><button class="undrawn" id="{LOWEST.id}"></button></form>'
    return changed(PAGE[: PAGE.index("<script>")], (BUTTON, sends))


def test_a_label_whose_for_names_nothing_is_clicked_and_sends_nothing(
    app: fx.App, tmp_path: Path
) -> None:
    alone = changed(PAGE, (BUTTON, ""))

    compiled = on_the_page(app, tmp_path, alone, agreed=[1])

    assert flags(compiled) == [(False, None)]
    assert app.seen == [("GET", "/page/sorting")]


def test_a_label_of_a_button_that_posts_its_form_posts_it_once(
    app: fx.App, tmp_path: Path
) -> None:
    posting = submitting('method="post" action="/write/sort"')

    compiled = on_the_page(app, tmp_path, posting, agreed=[1])

    assert flags(compiled) == [(True, WROTE)]
    assert app.seen == [("GET", "/page/sorting"), ("POST", "/write/sort")]


@pytest.mark.parametrize(
    ("agreed", "flag"),
    [([1], (False, None)), ([], (True, DISAGREED))],
    ids=["listed", "not-listed"],
)
def test_a_label_of_a_button_that_moves_the_page_moves_it(
    app: fx.App, tmp_path: Path, agreed: list[int], flag: tuple[bool, str | None]
) -> None:
    moving = submitting('action="/page/form"')

    compiled = on_the_page(app, tmp_path, moving, agreed=agreed)

    assert flags(compiled) == [flag]
    assert app.seen == [("GET", "/page/sorting"), ("GET", "/page/form?")]


# Pages on which the label of the lowest price can't be clicked.
NOT_ACTIONABLE: Final = {
    "hidden": changed(
        PAGE, (f'for="{LOWEST.id}"', f'for="{LOWEST.id}" style="visibility: hidden"')
    ),
    "covered": f'{PAGE}<div style="position: fixed; inset: 0"></div>',
    "disabled": changed(PAGE, (BUTTON, BUTTON.replace("<button", "<button disabled"))),
}


def test_a_label_that_cant_be_clicked_gets_no_locator() -> None:
    kept = kept_on(*NOT_ACTIONABLE.values(), element=LOWEST.label.css)

    assert kept == [NO_LOCATOR] * 3


@pytest.mark.parametrize("why", NOT_ACTIONABLE)
def test_a_committed_label_that_cant_be_clicked_is_drift(
    app: fx.App, tmp_path: Path, why: str
) -> None:
    html = NOT_ACTIONABLE[why]

    run = replayed(app, tmp_path, chooses(LOWEST.label), html, every=True)

    drifted(app, run, "not actionable")


def test_a_label_outside_its_subjects_region_is_refused() -> None:
    contract = Contract(region="div#menu", part="label.choice", leaf=True)

    async def scenario(session: BrowserSession) -> str:
        await put(session, BOXED)
        label = await session.page.query_selector("#drawer label")
        assert label is not None
        uses = TargetUses(MEANING, checks_text=False, contract=contract)
        with pytest.raises(BindingRefusedError) as refused:
            await uses.add(session.page, Seen(label), "click")
        return refused.value.reason

    assert in_session(scenario) == "outside_region"


def test_an_element_in_one_of_two_labels_is_scoped_by_the_labels_for() -> None:
    labels = "".join(
        f'<label class="choice" for="{own}"><b>Pick</b></label>'
        for own in (LOWEST.id, "price_desc")
    )

    assert kept_on(labels, element="b") == [(ByCss(css="b", scope=LOWEST.label),)]


def test_a_check_of_a_labels_text_finds_it_by_its_for_and_then_fails(
    app: fx.App, tmp_path: Path
) -> None:
    async def scenario(session: BrowserSession) -> tuple[Locator, ...]:
        await put(session, PAGE)
        label = await session.page.query_selector(LOWEST.label.css)
        assert label is not None
        return await generate_for_assertion(session.page, Seen(label), checks_text=True)

    found = in_session(scenario)

    assert found == (LOWEST.label,)
    target = Target(semantic="the option's words", locators=found)
    reading = fx.compiled(
        [],
        targets={"option": target.model_dump(mode="json", exclude_none=True)},
        assertions=[
            {
                "id": "a1",
                "expect_index": 0,
                "check": "text_in_target",
                "target": "option",
                "text": LOWEST.name,
            }
        ],
    )
    reworded = changed(PAGE, (f">{LOWEST.name}<", ">Cheapest first<"))
    ran = [
        replayed(app, tmp_path / name, reading, html, every=True).result.assertions
        for name, html in (("as-it-was", PAGE), ("reworded", reworded))
    ]
    assert [each.outcome for [each] in ran] == ["pass", "failed"]


@pytest.mark.parametrize(
    ("html", "agreed", "flag"),
    [
        (POSTS, [1], (True, WROTE)),
        (PAGE, [1], (False, None)),
        (PAGE, [], (True, DISAGREED)),
    ],
    ids=["posts-though-listed", "listed", "not-listed"],
)
def test_the_network_decides_whether_a_label_click_is_a_side_effect(
    app: fx.App,
    tmp_path: Path,
    html: str,
    agreed: list[int],
    flag: tuple[bool, str | None],
) -> None:
    assert flags(on_the_page(app, tmp_path, html, agreed=agreed)) == [flag]


def writes(seen: list[tuple[str, str]]) -> list[str]:
    return [path for method, path in seen if method == "POST"]


def test_a_label_that_posts_is_pressed_once_and_never_once_it_drifted(
    app: fx.App, tmp_path: Path
) -> None:
    committed = chooses(LOWEST.label, effect=True)

    run = replayed(app, tmp_path / "as-it-was", committed, POSTS, every=True)

    chosen_once(app, run, LOWEST)
    assert writes(app.seen) == [f"/did/{LOWEST.id}"]

    app.seen.clear()
    _, html = renamed(LOWEST, POSTS)

    drifted(
        app,
        replayed(app, tmp_path / "renamed", committed, html, every=True),
        "no match",
    )


def test_a_drifted_label_that_posts_is_never_healed(tmp_path: Path) -> None:
    _, html = renamed(LOWEST, POSTS)

    run = heal_of(tmp_path, LOWEST, html, effect=True)

    assert writes(run.seen) == []
    refused = f"<results>\nrebind did not run: {UNANCHORED}\n</results>"
    assert refused in run.requests()[1]
    assert outcomes(run) == [(0, "completed"), (1, "drifted")]
    assert run.document["outcome"] == "inconclusive"


# Two choices whose checkboxes aren't drawn, each with a label that only its `for`
# tells from the other's.
UNDRAWN: Final = "".join(
    f'<input type="checkbox" style="display: none" id="{own}" data-sends="{own}">'
    f'<label class="choice" for="{own}">{words}</label>'
    for own, words in (("news", "Subscribe"), ("gift", "Gift wrap"))
)
ON_NEWS: Final = css("label[for=news]")


def onto_the_label(other: dict[str, Any]) -> Case:
    """The drifted click picked onto the newsletter's label, before a side-effect
    click on what `other` finds."""
    clicks = (click("own"), click("other", effect=True))
    return Case(UNDRAWN, script(*clicks, own=OLD, other=[other]), (PICKS_THE_LABEL,))


# What another step is committed on: the control that isn't drawn, or its label.
ON_ANOTHERS: Final = {
    "the-control": onto_the_label(css("#news")),
    "the-label": onto_the_label(ON_NEWS),
}


@pytest.mark.parametrize("name", ON_ANOTHERS)
def test_a_click_is_never_healed_onto_the_label_of_what_another_step_presses(
    tmp_path: Path, name: str
) -> None:
    refused_by_the_healer(tmp_path, ON_ANOTHERS[name])


@pytest.mark.parametrize("name", ON_ANOTHERS)
def test_the_gate_alone_refuses_the_label_of_what_another_step_presses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    refused_by_the_gate(tmp_path, monkeypatch, ON_ANOTHERS[name])


def test_a_click_is_healed_onto_a_label_that_no_other_step_presses(
    tmp_path: Path,
) -> None:
    run = run_of(tmp_path, onto_the_label(css("label[for=gift]")))

    assert run.document["outcome"] == "drift_consistent"
    assert outcomes(run) == [(seq, "completed") for seq in range(3)]
    assert sent(run) == ["news", "gift"]
    [repair] = run.result.repairs
    assert repair.script is not None
    assert repair.script.targets["own"].locators == (ByCss(css="label[for=news]"),)


@pytest.mark.parametrize("choice", CHOICES, ids=lambda choice: choice.id)
def test_a_control_that_isnt_drawn_is_still_no_target(
    app: fx.App, tmp_path: Path, choice: Choice
) -> None:
    on_control = chooses(ByCss(css=f"#{choice.id}"))

    run = replayed(app, tmp_path, on_control, PAGE, every=True)

    drifted(app, run, "not actionable")


@pytest.mark.parametrize(
    ("html", "element", "kept"),
    [
        (of_two(f'class="low" for="{VALUE}"'), "label", BY_CLASS),
        (
            (
                f'<label class="low" for="{VALUE}"><b>Pick</b></label>'
                '<label class="other"><b>Pick</b></label>'
            ),
            "b",
            ByCss(css="b", scope=BY_CLASS),
        ),
    ],
    ids=["the-label", "a-label-around"],
)
def test_a_for_that_spells_a_bound_value_never_reaches_playwright(
    handed: list[str], html: str, element: str, kept: Locator
) -> None:
    async def scenario(session: BrowserSession) -> tuple[Locator, ...] | str:
        await put(session, html)
        handed.clear()
        return await locators_for(session, MEANING, element, drop=spelled)

    assert generated(scenario) == (kept,)
    assert handed
    assert [text for text in handed if VALUE in text] == []


NEWEST: Final = Choice("newest", "Newest first")
CHEAPEST: Final = Choice("cheapest", "Cheapest first")


def two_options(chosen: Choice) -> str:
    """A page of two options, whose controls aren't drawn, started with `chosen`.
    A label's class says only whether its option is the chosen one, and the page
    moves it with the choice. The app hears each click on a control."""
    rows = "".join(
        f'<div><button type="button" role="radio" id="{each.id}"></button>'
        f'<label data-testid="radio-label" for="{each.id}">{each.name}</label><i>12</i></div>'
        for each in (NEWEST, CHEAPEST)
    )
    return (
        "<style>div { display: flex } button { display: none } "
        f'label {{ cursor: pointer }}</style>{rows}<p id="chosen"></p><script>'
        "const buttons = document.querySelectorAll('button');"
        "const choose = (chosen) => { for (const each of buttons) {"
        "each.setAttribute('aria-checked', String(each === chosen));"
        "each.labels[0].className = each === chosen ? 'chosen-row' : 'plain-row'; }"
        "document.querySelector('#chosen').textContent = "
        "`${chosen.labels[0].textContent} chosen`; };"
        "for (const each of buttons) each.addEventListener('click', () => {"
        "choose(each); fetch(`/did/${each.id}`); });"
        f"choose(document.querySelector('#{chosen.id}'));</script>"
    )


def test_an_option_is_found_as_itself_and_not_as_the_one_not_chosen(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(fx.PAGES, "sorting", two_options(NEWEST))

    compiled = explored(app, tmp_path, CHEAPEST)

    assert compiled.targets["t1"].locators == (CHEAPEST.label,)

    app.seen.clear()
    already = two_options(CHEAPEST)
    run = replayed(app, tmp_path / "already", compiled, already, every=True)

    chosen_once(app, run, CHEAPEST)


# What tells the app of each click on an option's control.
HEARD: Final = (
    "<script>for (const each of document.querySelectorAll('button')) "
    "each.addEventListener('click', () => fetch(`/did/${each.id}`));</script>"
)
ROW: Final = '<div class="row">{both}</div>'


def listed(row: str = ROW, style: str = "", more: str = "") -> str:
    """A list of two options whose labels only a `for` tells apart, each in `row`,
    where `{both}` is its control, which isn't drawn, and its label, or `{control}`,
    `{id}` and `{name}` are what they are made of. `more` ends the page."""
    rows = ""
    for each in (NEWEST, CHEAPEST):
        control = (
            f'<button type="button" role="radio" id="{each.id}" style="display: none">'
            "</button>"
        )
        both = f'{control}<label for="{each.id}">{each.name}</label>'
        rows += row.format(control=control, both=both, id=each.id, name=each.name)
    return (
        f"<style>{style}</style><main><h1>Products</h1><section>{rows}</section>"
        f"</main>{HEARD}{more}"
    )


def on_lists[T](
    app: fx.App,
    tmp_path: Path,
    pages: Mapping[str, str],
    using: Callable[[Attempt, str], Awaitable[T]],
    **run: Any,
) -> dict[str, T]:
    """What `using` gives on each of `pages`, opened in turn in one attempt, with the
    ref of the innermost element that has one and holds the page's first row."""

    async def scenario(attempt: Attempt) -> dict[str, T]:
        found = {}
        for name, html in pages.items():
            with pytest.MonkeyPatch.context() as patch:
                patch.setitem(fx.PAGES, "list", html)
                await attempt.session.navigate(f"{app.origin}/page/list")
            await attempt.observe()
            boxes = [
                ref
                for ref in re.findall(r"\[ref=(e\d+)\]", attempt.observation or "")
                if await (await attempt.session.locate(ref)).evaluate(
                    "(e) => e.contains(document.querySelector('.row'))"
                )
            ]
            found[name] = await using(attempt, boxes[-1])
        return found

    return on_app(app, tmp_path, scenario, page="/page/sorting", **run)


# Rows that show one label and nothing else.
SHOWS_ONLY_ITS_LABEL: Final = {
    "a-flex-row": listed(style=".row { display: flex }"),
    "a-block-row": listed(),
    "a-list-item": listed('<li class="row">{both}</li>'),
    "boxes-in-boxes": listed(f"<div><div>{ROW}</div></div>"),
    "a-span-in-the-label": listed(
        '<div class="row">{control}<label for="{id}"><span>{name}</span></label></div>'
    ),
    "text-of-the-labels-style": listed(
        style="label::before { content: 'No. ' } label::after { content: '!' }"
    ),
    "a-box-of-the-labels-style": listed(
        style="label::before { content: 'No.'; display: inline-block }"
    ),
    "capitals-of-the-labels-style": listed(style="label { text-transform: uppercase }"),
    "white-space-the-labels-style-keeps": listed(
        '<div class="row">{control}<label for="{id}">{name}  of\n all</label></div>',
        "label { white-space: pre }",
    ),
    "words-the-snapshot-quotes": listed(
        '<div class="row">{control}<label for="{id}">Show: "{name}" >> a</label></div>'
    ),
    "an-empty-text-of-the-rows-style": listed(
        style=".row::after { content: ''; display: table }"
    ),
    "an-undrawn-text-of-the-rows-style": listed(
        style=".row::before { content: 'now '; display: none }"
    ),
    "a-hidden-text": listed(
        '<div class="row">{both}<i>sold out</i></div>',
        "i { visibility: hidden } i::before { content: 'now ' }",
    ),
    "an-undrawn-label": listed(
        '<div class="row">{both}<label class="other" for="other">or</label></div>',
        ".other { display: none }",
    ),
    "an-image-with-no-name": listed(
        '<div class="row">{both}<img alt="" width="9" height="9"></div>'
    ),
    "a-box-of-color": listed(
        '<div class="row">{both}<b></b></div>',
        "b { display: inline-block; width: 9px; height: 9px; background: red }",
    ),
    "a-page-that-lies": listed(
        more="<script>Element.prototype.querySelectorAll = () => [];"
        "Object.defineProperty(HTMLElement.prototype, 'innerText', "
        "{ get: () => 'something else' });</script>"
    ),
}


def test_a_click_on_a_box_that_shows_only_its_label_means_the_label(
    app: fx.App, tmp_path: Path
) -> None:
    async def clicking(attempt: Attempt, box: str) -> tuple[Locator, ...] | str:
        # A meaning of its own for each page, so each target is generated there.
        meaning = f"{MEANING}, {len(attempt.steps)}"
        done = await attempt.act(Click(ref=box, meaning=meaning))
        if done.step is None:
            return str(done.text)
        target = attempt.steps[done.step.seq].target
        assert target is not None
        return target.locators

    found = on_lists(app, tmp_path, SHOWS_ONLY_ITS_LABEL, clicking)

    assert found == dict.fromkeys(SHOWS_ONLY_ITS_LABEL, (NEWEST.label,))
    assert picks(app.seen) == [f"/did/{NEWEST.id}"] * len(SHOWS_ONLY_ITS_LABEL)


def test_a_ref_the_snapshot_doesnt_hold_means_no_label() -> None:
    # Nothing says what the model read there, so the page isn't even asked.
    nothing = cast(Any, None)
    snapshot = f"- list [ref=e1]:\n  - listitem [ref=e2]: {LOWEST.name}"

    meant = label_meant(nothing, snapshot, "e3", Seen(nothing))

    assert asyncio.run(meant) is None


def no_locator(tag: str, *, tool: str = "click", use: str = "action") -> str:
    """What `tool` says of a `tag` element that no locator finds for `use`."""
    return (
        f"{tool} did not run: {MEANING}: no locator of the grammar finds the {tag} "
        f"element alone for an {use}"
    )


async def clicked(attempt: Attempt, box: str) -> str:
    return str((await attempt.act(Click(ref=box, meaning=MEANING))).text)


# Rows that show, or may show, more than one label, or none.
SHOWS_MORE: Final = {
    "two-labels": listed(
        '<div class="row">{both}<label for="other">or another</label></div>'
    ),
    "a-label-with-no-text": listed(
        '<div class="row">{both}<label class="dot" for="other"></label></div>',
        ".dot { display: inline-block; width: 9px; height: 9px }",
    ),
    "a-label-in-the-label": listed(
        '<div class="row">{control}<label for="{id}">{name}, <label for="other">or</label>'
        "</label></div>"
    ),
    "text-before-the-label": listed('<div class="row">Sort: {both}</div>'),
    "text-after-the-label": listed('<div class="row">{both} now</div>'),
    "text-of-the-rows-style": listed(style=".row::before { content: 'No. ' }"),
    "text-of-another-boxs-style": listed(
        '<div class="row">{both}<i></i></div>',
        "i { display: contents } i::after { content: ' now' }",
    ),
    "an-image-with-a-name": listed(
        '<div class="row">{both}<img alt="Visa" width="9" height="9"></div>'
    ),
    "images-with-names-and-a-label-with-no-text": listed(
        '<div class="row">{control}<label class="dot" for="{id}"></label>'
        '<img alt="Visa" width="9" height="9"><img alt="Amex" width="9" height="9">'
        "</div>",
        ".dot { display: inline-block; width: 9px; height: 9px }",
    ),
    "a-row-with-a-name": listed('<div class="row" aria-label="A row">{both}</div>'),
    "a-slot": listed('<div class="row">{both}<slot></slot></div>'),
    "a-shadow-root": listed(
        '<div class="row">{both}<span><template shadowrootmode="open"></template></span>'
        "</div>"
    ),
    "a-label-in-the-rows-own-shadow-root": listed(
        '<div class="row"><template shadowrootmode="open">{both}</template></div>'
    ),
    "1001-elements": listed(f'<div class="row">{{both}}{"<i></i>" * 999}</div>'),
    "a-label-that-isnt-html": listed(
        '<div class="row">{name}<math aria-hidden="true"><label></label></math></div>',
        "math label { display: block; width: 9px; height: 9px }",
    ),
    "no-label": listed('<div class="row">{name}</div>'),
    "a-list-item": listed(
        '<li class="row">{both}<label for="other">or another</label></li>'
    ),
}


def row_with(mark: str) -> str:
    """A row that holds `mark` before its control and its label."""
    return f'<div class="row">{mark}{{both}}</div>'


def then_saying(tag: str) -> str:
    """A script that puts words in the page's first `tag` element, where markup
    can't."""
    return f"<script>document.querySelector('{tag}').append('Subscribe ')</script>"


def deleting(mark: str, style: str = "") -> str:
    """A page whose first row shows a label, whose words an earlier paragraph has
    claimed, so the snapshot gives the row those of `mark` alone."""
    return (
        f'<style>{style}</style><main><h1>Choices</h1><p aria-owns="gone">Danger zone: '
        f'</p><div class="row">{mark}<button id="delete" style="display: none"></button>'
        '<label id="gone" for="delete">Delete my account</label></div>'
        f'<div class="row"><label for="other">Another</label></div></main>{HEARD}'
    )


SMALL: Final = 'width="9" height="9"'
# Rows that show one label, whose words in the snapshot aren't those it shows, and
# the words in the snapshot.
READS_OTHER_WORDS: Final = {
    "of-an-undrawn-labels-style": (
        listed(
            '<div class="row">{both}<label class="other" for="other">or</label></div>',
            ".other { display: none } .other::before { content: 'now ' }",
        ),
        "Newest first now",
    ),
    "of-the-controls-style": (
        listed(style="button::before { content: 'Subscribe ' }"),
        "Subscribe Newest first",
    ),
    "of-a-style-that-collapses": (
        listed(style=".row::before { content: 'Subscribe '; visibility: collapse }"),
        "Subscribe Newest first",
    ),
    "of-the-labels-style-that-collapses": (
        listed(style="label::before { content: 'Subscribe '; visibility: collapse }"),
        "Subscribe Newest first",
    ),
    "in-a-canvas": (
        listed(row_with(f"<canvas {SMALL}>Subscribe </canvas>")),
        "Subscribe Newest first",
    ),
    "in-a-video": (
        listed(row_with(f"<video {SMALL}>Subscribe </video>")),
        "Subscribe Newest first",
    ),
    "in-a-line-break": (
        listed(row_with("<br>"), more=then_saying("br")),
        "Subscribe Newest first",
    ),
    "in-an-image": (
        listed(row_with(f'<img alt="" {SMALL}>'), more=then_saying("img")),
        "Subscribe Newest first",
    ),
    "of-a-label-elsewhere": (
        listed(
            '<div class="row" aria-owns="far-{id}">{both}</div>',
            more='<label id="far-newest" for="other">Delete everything</label>',
        ),
        "Newest firstDelete everything",
    ),
    "less-the-space-of-a-line-break": (
        listed(
            '<div class="row">{control}<label for="{id}">{name}<br>of all</label></div>'
        ),
        "Newest firstof all",
    ),
    "less-what-another-element-claims": (
        listed(
            '<p aria-owns="not-{id}"></p><div class="row">{control}<label for="{id}">'
            '<span id="not-{id}">Anything but the </span>{name}</label></div>'
        ),
        "Newest first",
    ),
    "none-of-the-labels-and-a-styles": (
        deleting("<i></i>", "i { display: none } i::before { content: 'Subscribe' }"),
        "Subscribe",
    ),
    "none-of-the-labels-and-a-canvas": (
        deleting(f"<canvas {SMALL}>Subscribe</canvas>"),
        "Subscribe",
    ),
}


def test_a_box_whose_words_arent_its_labels_is_refused_as_a_box(
    app: fx.App, tmp_path: Path
) -> None:
    async def reading_then_clicking(attempt: Attempt, box: str) -> tuple[str, str]:
        line = rf"- generic \[ref={box}\]: (.*)"
        read = re.search(line, attempt.observation or "")
        assert read is not None, attempt.observation
        return read[1], await clicked(attempt, box)

    pages = {name: html for name, (html, _) in READS_OTHER_WORDS.items()}
    told = on_lists(app, tmp_path, pages, reading_then_clicking)

    assert told == {
        name: (words, no_locator("div"))
        for name, (_, words) in READS_OTHER_WORDS.items()
    }
    assert picks(app.seen) == []


@pytest.mark.parametrize("name", READS_OTHER_WORDS)
def test_a_click_is_never_healed_onto_a_label_by_other_words_than_its_own(
    tmp_path: Path, name: str
) -> None:
    html, words = READS_OTHER_WORDS[name]

    run = healed(
        tmp_path,
        rebinding("generic", words),
        NO_TOOL,
        NO_POINT,
        script=chooses(ByCss(css="#subscribe")),
        spec_at=options_spec_at,
        html=html,
    )

    assert (run.document["outcome"], picks(run.seen)) == ("inconclusive", [])
    refused = f"rebind did not run: {NO_LABEL_GIVEN} alone for an action"
    assert f"<results>\n{refused}\n</results>" in run.requests()[1]


def test_a_box_that_may_show_more_than_its_label_is_refused_as_a_box(
    app: fx.App, tmp_path: Path
) -> None:
    refused = on_lists(app, tmp_path, SHOWS_MORE, clicked)

    assert refused == {
        name: no_locator("li" if name == "a-list-item" else "div")
        for name in SHOWS_MORE
    }
    assert picks(app.seen) == []


# What a row that showed only its label shows by the time of the click.
CHANGED_SINCE: Final = {
    "a-second-label": "label.insertAdjacentHTML('afterend', '<label>or</label>')",
    "another-text": "label.after(' now')",
    "a-text-of-the-rows-style": (
        "document.styleSheets[0].insertRule('.row::before { content: \"now \" }')"
    ),
    "other-words": "label.textContent = 'Delete my account'",
    "its-control": "label.control.style.display = 'inline-block'",
}


def test_a_box_that_changed_after_the_model_looked_is_refused_as_a_box(
    app: fx.App, tmp_path: Path
) -> None:
    changes = iter(CHANGED_SINCE.values())

    async def changing(attempt: Attempt, box: str) -> str:
        await attempt.session.page.eval_on_selector(
            ".row label", f"(label) => {{ {next(changes)}; }}"
        )
        return await clicked(attempt, box)

    pages = dict.fromkeys(CHANGED_SINCE, listed(style=".row { display: flex }"))
    refused = on_lists(app, tmp_path, pages, changing)

    assert refused == dict.fromkeys(CHANGED_SINCE, no_locator("div"))
    assert picks(app.seen) == []


def test_a_page_that_breaks_the_reading_of_a_box_leaves_its_refusal(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As when the page navigates while the box is read.
    async def broken(*_: object) -> None:
        raise Error("the page went away")

    monkeypatch.setattr(locator_generation, "only_label", broken)
    pages = {"a-flex-row": SHOWS_ONLY_ITS_LABEL["a-flex-row"]}

    refused = on_lists(app, tmp_path, pages, clicked)

    assert refused == {"a-flex-row": no_locator("div")}
    assert picks(app.seen) == []


def numbered(attribute: str, html: str = PAGE) -> str:
    """`html` whose rows each have `attribute`, naming the row."""
    numbers = count(1)
    return re.sub(
        '<div class="row"',
        lambda row: f'{row[0]} {attribute}="row-{next(numbers)}"',
        html,
    )


# What names each row by itself, and how it is then found.
OWN_ROWS: Final[dict[str, Callable[[int], Locator]]] = {
    "data-testid": lambda number: ByTestId(testid=f"row-{number}"),
    "id": lambda number: ByCss(css=f"#row-{number}"),
}


def test_a_row_with_a_locator_of_its_own_is_clicked_itself(
    app: fx.App, tmp_path: Path
) -> None:
    async def clicking(attempt: Attempt, box: str) -> tuple[Locator, ...]:
        done = await attempt.act(
            Click(ref=box, meaning=f"{MEANING}, {len(attempt.steps)}")
        )
        assert done.step is not None, done.text
        target = attempt.steps[done.step.seq].target
        assert target is not None
        return target.locators

    pages = {attribute: numbered(attribute) for attribute in OWN_ROWS}
    found = on_lists(app, tmp_path, pages, clicking)

    assert found == {attribute: (own(1),) for attribute, own in OWN_ROWS.items()}
    # What that leaves (#497): the row's center is off its label.
    assert picks(app.seen) == []


@pytest.mark.parametrize("attribute", OWN_ROWS)
def test_a_heal_binds_a_row_with_a_locator_of_its_own(
    tmp_path: Path, attribute: str
) -> None:
    _, html = renamed(LOWEST, numbered(attribute))

    run = heal_of(tmp_path, LOWEST, html, effect=False)

    [repair] = run.result.repairs
    assert repair.script is not None
    assert repair.script.targets["own"].locators == (OWN_ROWS[attribute](2),)
    assert picks(run.seen) == []


LEAVING: Final = "the option that goes away"
# A check that reads an option's words, and one that an option is gone.
READS_AND_MISSES: Final = CoveragePlan.model_validate(
    {
        "expectations": [
            {
                "expect_index": 0,
                "subject": "an option",
                "claim": "is offered, and another isn't",
                "checks": [
                    {
                        "check": "text_in_target",
                        "target_meaning": MEANING,
                        "text": LOWEST.name,
                    },
                    {"check": "not_visible", "target_meaning": LEAVING},
                ],
            }
        ],
        "requires": [],
    }
)


def test_every_call_but_a_click_keeps_the_box(app: fx.App, tmp_path: Path) -> None:
    async def calling_each(attempt: Attempt) -> list[str]:
        ref = pressing(attempt, LOWEST).ref
        filled = await attempt.act(Fill(ref=ref, meaning=MEANING, text="a"))
        selected = await attempt.act(Select(ref=ref, meaning=MEANING, option="a"))
        checked = await attempt.check(AssertCheck(check_id="a1", ref=ref))
        noted = await attempt.note(NoteForAbsence(check_id="a2", ref=ref))
        return [str(filled.text), str(selected.text), str(checked), str(noted)]

    told = on_app(
        app, tmp_path, calling_each, page="/page/sorting", plan=READS_AND_MISSES
    )

    assert told == [
        no_locator("div", tool="fill"),
        no_locator("div", tool="select"),
        no_locator("div", tool="assert_check", use="assertion"),
        (
            f"note_for_absence did not run: {LEAVING}: no locator of the grammar "
            "finds the div element under a scope for a negative check"
        ),
    ]
    assert picks(app.seen) == []


def reading(*steps: dict[str, Any]) -> CompiledScript:
    """The script of `steps` whose check reads the text of the target `own`, an
    option whose label has another `for` now."""
    return fx.compiled(
        [{"seq": seq, **step} for seq, step in enumerate(steps, 1)],
        targets={"own": {"semantic": "what own is", "locators": OLD}},
        assertions=[
            {
                "id": "a1",
                "expect_index": 0,
                "check": "text_in_target",
                "target": "own",
                "text": LOWEST.name,
            }
        ],
    )


NO_LABEL_GIVEN: Final = "what own is: no locator of the grammar finds the div element"
PICKS_THE_ROW: Final = rebinding("generic", LOWEST.name)
# The page over a button that it covers.
COVERING: Final = changed(
    PAGE,
    (
        "<main>",
        (
            '<button id="under">Go</button>'
            '<main style="position: fixed; inset: 0; background: white">'
        ),
    ),
)


@pytest.mark.parametrize(
    ("script", "html", "move", "said"),
    [
        pytest.param(
            reading(),
            PAGE,
            PICKS_THE_ROW,
            f"rebind did not run: {NO_LABEL_GIVEN} alone for an assertion",
            id="a-check",
        ),
        pytest.param(
            reading(click("own")),
            PAGE,
            PICKS_THE_ROW,
            f"rebind did not run: {NO_LABEL_GIVEN} alone for an assertion",
            id="a-click-whose-target-a-check-reads",
        ),
        pytest.param(
            chooses(ByCss(css="#under")),
            COVERING,
            uncovering("generic", LOWEST.name),
            "uncover did not run: the element a heal clicks to uncover "
            f"{NO_LABEL_GIVEN} alone for an action",
            id="an-inserted-click",
        ),
    ],
)
def test_a_heal_of_anything_but_a_committed_click_keeps_the_box(
    tmp_path: Path, script: CompiledScript, html: str, move: Move, said: str
) -> None:
    run = healed(
        tmp_path,
        move,
        NO_TOOL,
        NO_POINT,
        script=script,
        spec_at=options_spec_at,
        html=html,
    )

    assert f"<results>\n{said}\n</results>" in run.requests()[1]
    assert run.document["outcome"] == "inconclusive"
    assert picks(run.seen) == []


def test_a_heal_of_a_click_a_heal_inserted_keeps_the_box(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The label that the first heal clicks is gone by the time replay looks.
    changing_once_healed(
        monkeypatch,
        "for (const e of document.querySelectorAll('#shut, [for=shut]')) e.remove()",
    )
    row = (
        '<div style="margin-top: 80px"><button id="weekly" style="display: none">'
        '</button><label for="weekly">Every week</label></div>'
    )

    run = healed(
        tmp_path,
        uncovering("generic", "Close"),
        rebinding("generic", "Every week"),
        NO_TOOL,
        NO_POINT,
        script=then_clicking("#chosen"),
        spec_at=options_spec_at,
        html=newsletter(CLOSE + row, "weekly.addEventListener('click', subscribed);"),
    )

    told = no_action_on("div", "rebind")
    assert f"<results>\n{told}\n</results>" in run.requests()[2]
    assert outcomes(run) == [(0, "completed"), (3, "drifted")]
    assert picks(run.seen) == []


def test_a_point_on_the_row_beside_its_label_keeps_the_box(tmp_path: Path) -> None:
    at_the_top = changed(
        PAGE,
        (
            f'<div class="row">{BUTTON}',
            (
                '<div class="row" style="position: fixed; top: 0; width: 100%; '
                f'height: 40px">{BUTTON}'
            ),
        ),
    )

    run = healed(
        tmp_path,
        NO_TOOL,
        calling("vision_click", {"x": 900, "y": 20}),
        script=chooses(ByCss(css="#old")),
        spec_at=options_spec_at,
        html=at_the_top,
    )

    assert basis(run).said == (
        f"vision fallback: rebind did not run: {NO_LABEL_GIVEN} alone for an action"
    )
    assert run.document["outcome"] == "inconclusive"
    assert picks(run.seen) == []


def test_a_side_effect_click_is_healed_onto_a_label_a_committed_locator_finds(
    tmp_path: Path,
) -> None:
    committed = (ByTestId(testid="gone"), LOWEST.label)

    run = heal_of(tmp_path, LOWEST, POSTS, effect=True, committed=committed)

    assert run.document["outcome"] == "drift_consistent"
    [repair] = run.result.repairs
    assert repair.script is not None
    assert repair.script.targets["own"].locators == (LOWEST.label,)
    assert writes(run.seen) == [f"/did/{LOWEST.id}"]


# The newsletter's label alone in its row, and another step on its control.
IN_ITS_ROW: Final = replace(
    onto_the_label(css("#news")),
    html=re.sub(r"(<input.*?</label>)", r"<div>\1</div>", UNDRAWN),
)


def test_a_row_is_never_healed_onto_the_label_of_what_another_step_presses(
    tmp_path: Path,
) -> None:
    refused_by_the_healer(tmp_path, IN_ITS_ROW)


def test_the_gate_alone_refuses_a_rows_label_of_what_another_step_presses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused_by_the_gate(tmp_path, monkeypatch, IN_ITS_ROW)


def test_a_rows_label_is_judged_by_its_subjects_region_and_its_copies(
    app: fx.App, tmp_path: Path
) -> None:
    pages = {
        "outside-the-region": '<div id="menu"><label>Pick</label></div>' + listed(),
        "in-one-of-two-copies": listed(f'<x-list class="{{id}}">{ROW}</x-list>'),
    }
    meanings = iter((MEANING, "an option of one of two lists"))

    async def clicking(attempt: Attempt, box: str) -> str:
        done = await attempt.act(Click(ref=box, meaning=next(meanings)))
        return str(done.text)

    told = on_lists(
        app,
        tmp_path,
        pages,
        clicking,
        contracts={MEANING: Contract(region="div#menu", part="label")},
    )

    assert told["outside-the-region"] == (
        "click did not run: this check's subject binds only inside div#menu, and this "
        "element is outside it"
    )
    assert told["in-one-of-two-copies"].startswith(
        "click did not run: this element is repeated on the page, and no subject "
        "contract in the project config covers this use, so no copy can be bound"
    )
    assert picks(app.seen) == []


def test_a_box_outside_the_region_says_nothing_of_the_label_inside_it(
    tmp_path: Path,
) -> None:
    subject = {
        "semantic": "the subject",
        "contract": {"region": "div#menu", "part": "label", "leaf": False},
    }
    # The click's target has the meaning, and so the contract, of the one it checks.
    committed = fx.compiled(
        [{"seq": 1, **click("own")}],
        targets={
            "own": {**subject, "locators": OLD},
            "shown": {**subject, "locators": [css("label")]},
        },
        assertions=[
            {
                "id": "a1",
                "expect_index": 0,
                "check": "text_in_target",
                "target": "shown",
                "text": NEWEST.name,
            }
        ],
    )

    run = healed(
        tmp_path,
        rebinding("generic", NEWEST.name),
        NO_TOOL,
        NO_POINT,
        script=committed,
        spec_at=options_spec_at,
        html=(
            f'<main><h1>Products</h1><div><div id="menu"><label>{NEWEST.name}</label>'
            '</div></div></main><div style="position: fixed; inset: 0"></div>'
        ),
        config=contract_config("div#menu", "label"),
    )

    refused = "no locator of the grammar finds the label element alone for an action"
    assert f"rebind did not run: the subject: {refused}" in run.requests()[1]
    # The subject contract refused the row, and not the label.
    assert basis(run).said == FOUND_NONE


def test_a_box_the_page_never_answers_for_is_refused_as_a_box(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def unanswered(*_: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(heal, "label_meant", unanswered)
    _, html = renamed(LOWEST)

    run = heal_of(tmp_path, LOWEST, html, effect=False)

    refused = f"rebind did not run: {NO_LABEL_GIVEN} alone for an action"
    assert f"<results>\n{refused}\n</results>" in run.requests()[1]
    assert run.document["outcome"] == "inconclusive"
