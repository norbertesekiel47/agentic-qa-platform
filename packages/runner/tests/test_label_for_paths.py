"""A label found by a `for` that is a path, such as `product/sort/title:asc` in a
store's sort list (ADR-0025's #531 amendment). The generator writes such a `for`
quoted, and only from a closed set of characters with no part that a tool made, so
no page can end the string or add to the selector. Real Chromium: one label
explored, compiled, replayed and healed, and the generator on each value it takes
or refuses. `test_label_for.py` holds what is so of any label's `for`."""

from pathlib import Path
from typing import Final

import pytest
from aqa_core.compiled import ByCss, Locator
from aqa_runner.browser_session import BrowserSession

from packages.runner.tests import executor_fixtures as fx
from packages.runner.tests.heal_fixtures import outcomes
from packages.runner.tests.pilot_pages import put
from packages.runner.tests.test_dotted_names import Told, locators_for
from packages.runner.tests.test_dropped_locators import VALUE, generated, spelled
from packages.runner.tests.test_every_locator_replay import replayed
from packages.runner.tests.test_label_click_runs import picks
from packages.runner.tests.test_label_for import (
    BARE,
    BY_CLASS,
    MEANING,
    NO_LOCATOR,
    PAGE,
    Choice,
    changed,
    chosen_once,
    explored,
    heal_of,
    of_two,
    renamed,
    told_apart_by_for,
    told_on,
)
from packages.runner.tests.test_row_text import saying

# The options of the page's first list, named as such a store names them.
PATHS: Final = changed(
    PAGE,
    ('"created_at"', '"product/sort/created_at:desc"'),
    ('"price_asc"', '"product/sort/price:asc"'),
    ('"price_desc"', '"product/sort/price:desc"'),
)
LOWEST: Final = Choice("product/sort/price:asc", "Lowest price first", boxed=True)


def quoted(value: str) -> ByCss:
    return ByCss(css=f'label[for="{value}"]')


def test_a_choice_is_explored_by_a_for_that_is_a_path_then_replays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The page holds words of the spec's, and none in one row alone.
    saying(
        monkeypatch,
        goal="The products are shown the way the shopper wants.",
        steps=("Choose how the products are sorted.",),
        start_url="/page/sorting",
    )
    monkeypatch.setitem(fx.PAGES, "sorting", PATHS)

    with fx.serving_app() as app:
        compiled = explored(app, tmp_path, LOWEST)

        assert compiled.targets["t1"].locators == (quoted("product/sort/price:asc"),)
        assert picks(app.seen) == ["/did/product/sort/price:asc"]

        app.seen.clear()
        run = replayed(app, tmp_path / "again", compiled, PATHS, every=True)

        chosen_once(app, run, LOWEST)


def test_a_heal_writes_the_labels_new_path(tmp_path: Path) -> None:
    now, html = renamed(LOWEST, PATHS)

    run = heal_of(tmp_path, LOWEST, html, effect=False, committed=[quoted(LOWEST.id)])

    assert run.document["outcome"] == "drift_consistent"
    assert outcomes(run) == [(0, "completed"), (1, "completed")]
    [repair] = run.result.repairs
    assert repair.script is not None
    assert repair.script.targets["own"].locators == (quoted(now.id),)
    assert picks(run.seen) == [f"/did/{now.id}"]


WRITTEN: Final = (
    "product/sort/title:asc",
    "product/sort",
    "a:b/c:d",
    # What spells a pseudo-class, Playwright's own or a positional one, is text here.
    "x/list:visible",
    "x/a:first-child",
    # A state's word, and two parts that only together would read as a hash.
    "x/open",
    "x/title:v2",
    # React's `useId` has a colon on each side of its count, never on one alone.
    "x/r1:input",
    # The facts' own bound is the only one.
    "x/" + "z" * 1022,
)
NEVER_WRITTEN: Final = (
    # Characters that end the string, chain another selector, or are trimmed or
    # decoded before the browser reads the value, and any other outside the set.
    'x/a"b',
    "x/a'b",
    "x/a`b",
    "x/a[b",
    "x/a]b",
    "x/a\\b",
    "x/a b",
    "x/a>>b",
    "x/a.b",
    'a"b/x',
    "x/\u00e9",
    "x/a\u00e9",
    "x/a\n",
    "x/a\u00a0",
    "x/a\x00",
    # One segment, which is no path.
    "sort:asc",
    # An empty segment, or an empty part of one.
    "/x",
    "x/",
    "x//y",
    "x/:a",
    "x/a:",
    "x/a::b",
    ":a/x",
    # A part that starts with no letter.
    "x/1st",
    "x/_a",
    "x/a:1",
    # A part that a tool made: a hash, hex digits, a record's number, a `useId`.
    "x/a:x7Kd2",
    "x7Kd2:a/x",
    "x/a:deadbeef",
    "x/a:item-48213",
    "x/a-_r_1_:b",
    # React's `useId` with colons, alone and inside a longer value.
    ":r1:",
    "field:r1:input",
    "x/:r1:",
    "x/:r1:/y",
    "x/field:r1:input",
    "x/field:my-app-r1:input",
)


@pytest.fixture(scope="module")
def by_for() -> dict[str, Told]:
    """What each value of both tables gets, asked in one browser."""
    return told_apart_by_for(*WRITTEN, *NEVER_WRITTEN)


def test_a_for_that_is_a_path_is_written_quoted(by_for: dict[str, Told]) -> None:
    assert {value: by_for[value] for value in WRITTEN} == {
        value: ((quoted(value),), [quoted(value), BARE]) for value in WRITTEN
    }


def test_a_for_that_is_no_plain_path_is_never_written(by_for: dict[str, Told]) -> None:
    assert {value: by_for[value] for value in NEVER_WRITTEN} == dict.fromkeys(
        NEVER_WRITTEN, (NO_LOCATOR, [BARE])
    )


SORT: Final = "product/sort/title:asc"
# Every attribute but `for` that can name a label by a value of its own.
OTHERS: Final = ("id", "name", "type", "class")
# Pages on which only the element asked about has a `title`, which no locator reads.
ON_PAGES: Final = {
    "beside-the-others": of_two(
        f'title="it" class="low" type="low" name="low" for="{SORT}"'
    ),
    "around-another": f'<label for="{SORT}"><b title="it">Pick</b></label>'
    "<label><b>Pick</b></label>",
    **{
        other: f'<label title="it" {other}="{SORT}">Lowest</label><label>Highest</label>'
        for other in OTHERS
    },
}


@pytest.fixture(scope="module")
def on_page() -> dict[str, Told]:
    """What the element asked about on each of `ON_PAGES` gets, in one browser."""
    found = told_on(*ON_PAGES.values(), element="[title]")
    return dict(zip(ON_PAGES, found, strict=True))


def test_a_path_has_the_place_of_any_for(on_page: dict[str, Told]) -> None:
    _, offered = on_page["beside-the-others"]
    held, _ = on_page["around-another"]

    assert offered == [
        ByCss(css="label[name=low]"),
        ByCss(css="label[type=low]"),
        quoted(SORT),
        BY_CLASS,
        BARE,
    ]
    assert held == (ByCss(css="b", scope=quoted(SORT)),)


def test_a_path_is_written_for_a_labels_for_only(on_page: dict[str, Told]) -> None:
    assert {other: on_page[other] for other in OTHERS} == dict.fromkeys(
        OTHERS, (NO_LOCATOR, [BARE])
    )


def test_a_path_that_spells_a_bound_value_never_reaches_playwright(
    handed: list[str],
) -> None:
    async def scenario(session: BrowserSession) -> tuple[Locator, ...] | str:
        await put(session, of_two(f'class="low" for="sort/{VALUE}:asc"'))
        handed.clear()
        return await locators_for(session, MEANING, "label", drop=spelled)

    assert generated(scenario) == (BY_CLASS,)
    assert handed
    assert [text for text in handed if VALUE in text] == []
