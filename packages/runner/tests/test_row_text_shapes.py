"""What a row may look like for explore to find a control by its text (#434;
ADR-0025's #434 amendment): a list whose names are set beside its controls is
refused, a row inside the named one is another row, depth alone refuses none,
running out of tries leaves nothing half scoped, and the pages on which a
replay can still press another row's button. Real Chromium and no provider."""

from typing import Any, Final

import pytest
from aqa_core.compiled import Locator, Target
from aqa_core.schema import Contract
from aqa_runner import locator_generation
from aqa_runner.browser_session import BrowserSession
from aqa_runner.locator_generation import LocatorError
from aqa_runner.locators import Resolved, resolve_every

from packages.runner.tests.pilot_pages import in_session, put
from packages.runner.tests.row_fixtures import (
    BASIL,
    BUTTON,
    ICON,
    THYME,
    WATER,
    page,
    row,
)
from packages.runner.tests.test_row_text import (
    ALICES,
    AMONG,
    COMMENTS,
    LATER,
    SAYS,
    TABLE,
    WATERS,
    bound_to,
    comment,
    generated,
    grouped,
    held,
    noted,
    refused,
    scopes,
)


def of(who: str) -> str:
    """A button that says whose it is only where no locator reads it."""
    return f'<button class="icon" data-who="{who}">{ICON}</button>'


def flat(name: str, control: str, *orders: tuple[str, str]) -> str:
    """The page's list, of `orders`, each a name and a state: the markup `name`,
    then `control`, neither inside the other."""
    listed = "".join(
        (name + control).replace("NAME", who).replace("STATE", state)
        for who, state in orders or (("Alice", "pending"), ("Bob", "shipped"))
    )
    return listed.replace("BUTTON", BUTTON)


CELL: Final = '<div class="cell">{}</div>'
# Lists of ours in which an order's name is beside the box its button is in,
# and not around it, so nothing on the page says which button is whose.
FLAT: Final = {
    "a-term-and-its-description": page(
        around=f"<dl>{flat('<dt>NAME</dt>', '<dd>STATE BUTTON</dd>')}</dl>"
    ),
    "two-table-rows-to-an-order": page(
        flat("<tr><td>NAME</td></tr>", "<tr><td>STATE BUTTON</td></tr>"), around=TABLE
    ),
    "a-grid-of-cells": page(
        around=flat(CELL.format("NAME"), CELL.format("STATE BUTTON"))
    ),
    "headings-and-paragraphs": page(
        around=flat(
            "<h3>NAME</h3>",
            "<p>STATE BUTTON</p>",
            ("Alice", "pending"),
            ("Bob", "shipped"),
            ("Cid", "shipped"),
        )
    ),
    "a-name-after-its-button": page(
        around=flat("<p>STATE BUTTON</p>", "<h3>NAME</h3>")
    ),
    "names-with-no-element-of-their-own": page(
        around=f"<section>{flat('NAME ', '<span>STATE BUTTON</span> ')}</section>"
    ),
    "a-button-in-another-state": page(
        around=f"<dl>{flat('<dt>NAME</dt>', '<dd>STATE BUTTON</dd>')}</dl>".replace(
            'shipped <button class="icon"', 'shipped <button class="icon disabled"'
        )
    ),
    "two-buttons-to-an-order": page(
        around=flat(
            CELL.format("NAME"),
            CELL.format("<i>STATE BUTTON</i><i>Details BUTTON</i>"),
        )
    ),
}


@pytest.mark.parametrize("shape", FLAT)
def test_a_list_whose_names_are_beside_its_controls_is_refused(shape: str) -> None:
    refused(FLAT[shape], 0, (ALICES,))


def test_a_heading_beside_its_list_is_a_name_beside_its_controls() -> None:
    group = "<h2>{} plants</h2><ul>{}</ul>"
    html = page(
        around=group.format("Kitchen", row(BASIL) + row(THYME))
        + group.format("Garden", row("Rosemary"))
    )

    refused(html, 0, (AMONG,))


HEAD: Final = "<tr><th>Order from</th><th>State</th></tr>"
# Pages like those of `FLAT` whose names are where a scope can hold them, with
# text beside the rows that is no row's: what the page says around its lists,
# one heading, one row of heads, and cells of a row that have no button.
SPARED: Final = {
    "text-around-two-lists": page(
        around=f"<ul>{row(BASIL)}{row(THYME)}</ul><ul>{row('Dill')}</ul>"
    ),
    "cells-around-two-buttons": page(
        *(
            f"<tr><td>{name}</td><td>Kew</td><td>Water {BUTTON}</td>"
            f"<td>Feed {BUTTON}</td><td>Sweet</td></tr>"
            for name in (BASIL, THYME)
        ),
        around=TABLE,
    ),
    "cells-between-two-buttons": page(
        *(
            f"<tr><td>Water {BUTTON}</td><td>{name}</td><td>Kew</td>"
            f"<td>Feed {BUTTON}</td></tr>"
            for name in (BASIL, THYME)
        ),
        around=TABLE,
    ),
    "one-heading-in-the-list": page(
        f"<li><h2>Sweet and lemon plants</h2></li>{row(BASIL)}{row(THYME)}"
    ),
    "a-row-of-heads": page(
        "<tr><th>Sweet plants</th><th>Care</th></tr>"
        + "".join(
            f"<tr><td>{name}</td><td>Kew</td><td>{BUTTON}</td></tr>"
            for name in (BASIL, THYME)
        ),
        around=TABLE,
    ),
    "two-notes-before-the-rows": page(
        around=f"<h2>The plants</h2><h2>Care</h2><ul>{row(BASIL)}{row(THYME)}</ul>"
    ),
}


# What the row that holds the name is, in each.
ROWS: Final = {
    shape: "tr" if TABLE.partition("ROWS")[0] in html else "li.plant"
    for shape, html in SPARED.items()
}


@pytest.mark.parametrize("shape", SPARED)
def test_text_around_a_list_that_is_no_rows_name_refuses_nothing(shape: str) -> None:
    [locator] = generated(SPARED[shape], 0)

    assert "sweet basil" in dict(scopes(locator))[ROWS[shape]]


async def whose(session: BrowserSession, locators: tuple[Locator, ...]) -> object:
    """Whose button the `locators` find now, or why none, as a strict replay's
    click looks for it."""
    found = await resolve_every(
        session.page, Target(semantic=WATER, locators=locators), "click"
    )
    if not isinstance(found, Resolved):
        return found.misses
    return await found.element.get_attribute("data-who")


def found_later(says: str, first: str, *later: str, nth: int = 0) -> list[object]:
    """Whose button the locators explore writes for the `nth` one on `first`
    find there, and on each `later` page (`whose`)."""

    async def scenario(session: BrowserSession) -> list[object]:
        await put(session, first)
        locators = await bound_to(session, nth, (says,))
        found = [await whose(session, locators)]
        for html in later:
            await put(session, html)
            found.append(await whose(session, locators))
        return found

    return in_session(scenario)


HELLO: Final = "Delete the comment from Alice that says hello world."


def test_a_row_and_one_inside_it_each_with_the_button_is_drift_or_refused() -> None:
    # Nothing on a page says which of the two the words name.
    carols = comment("Carol", "welcome", of("carol"))
    thanks = comment("Alice", "thanks", of("alice"))
    alone = page(comment("Alice", "hello world", of("alice")), around=COMMENTS)
    replied, only_the_reply = (
        page(comment("Alice", "hello world", button, carols), around=COMMENTS)
        for button in (of("alice"), "")
    )
    in_bobs = page(comment("Bob", "hello world", of("bob"), thanks), around=COMMENTS)

    first = alone.replace("<section>", f"<section>{comment('Bob', 'nice', of('bob'))}")
    assert found_later(
        HELLO, first, alone, replied, only_the_reply, in_bobs, nth=1
    ) == [
        "alice",
        "alice",
        ("ambiguous",),
        ("no match",),
        ("ambiguous",),
    ]
    refused(replied, 0, (HELLO,))


def test_a_row_no_css_tells_from_a_box_inside_it_is_refused() -> None:
    markup = "<div><b>{}</b><div>{}</div></div>"
    rows = "".join(markup.format(name, BUTTON) for name in (BASIL, THYME))
    html = page(rows, around=COMMENTS)

    refused(html, 0)
    # A class of the row's own is enough, and so is a box of another tag.
    named = html.replace("<div><b>", '<div class="plant"><b>')
    assert scopes(generated(named, 0)[0])[0] == ("div.plant", ("sweet basil",))
    other = html.replace("</b><div>", "</b><p>")
    assert scopes(generated(other, 0)[0])[0] == ("div", ("sweet basil",))
    # So is the row in a box that is as bare: each is the nearest to its own.
    boxed = other.replace("<section>", "<div><h2>Kitchen plants</h2>")
    boxed = boxed.replace("</section>", "</div>")
    assert scopes(generated(boxed, 0, (AMONG,))[0])[:2] == [
        ("div", ("sweet basil",)),
        ("div", ("sweet basil", "kitchen plants")),
    ]


def test_a_row_is_held_to_what_the_page_says_right_in_its_body() -> None:
    def shown(room: str, *plants: str) -> str:
        rows = "".join(row(plant, button=of(plant)) for plant in plants)
        return f"<!doctype html><h2>{room} plants</h2><ul>{rows}</ul>"

    kitchen = shown("Kitchen", BASIL, THYME)

    assert found_later(
        AMONG, kitchen, shown("Kitchen", THYME, BASIL), shown("Garden", BASIL)
    ) == [BASIL, BASIL, ("no scope",)]


def test_a_scope_is_found_by_what_no_box_inside_it_shares() -> None:
    # Both boxes have the class `wide`, and the group's words are in the outer.
    around = (
        '<div class="wide group"><h2>Kitchen plants</h2>'
        '<div class="wide"><ul class="plants">ROWS</ul></div></div>'
    )

    [locator] = generated(page(row(BASIL), row(THYME), around=around), 0, (AMONG,))

    assert scopes(locator)[1] == ("div.group", ("sweet basil", "kitchen plants"))


def test_a_row_is_found_by_the_first_css_that_finds_it_alone() -> None:
    # The box around the rows has their first class, and holds the same words.
    markup = '<div class="card plant"><b>{}</b>{}</div>'
    rows = "".join(markup.format(name, BUTTON) for name in (BASIL, THYME))

    [locator] = generated(page(rows, around='<div class="card">ROWS</div>'), 0)

    assert scopes(locator)[0] == ("div.plant", ("sweet basil",))


# The binding gate looks for copies among an element's 16 nearest ancestors and
# refuses a deeper one that has no contract, so a control this deep has one: an
# id that no locator uses, since a tool made it, says which button it is.
OWN: Final = BUTTON.replace("<button ", '<button id="b7f3a9k2" ')
OWN_BUTTON: Final = "button#b7f3a9k2"
SUBJECT: Final = Contract(region="body", part=OWN_BUTTON)


def nested(depth: int, inside: str, box: str = "<div>{}</div>") -> str:
    for level in reversed(range(depth)):
        inside = box.replace("LEVEL", f"{level:02d}").format(inside)
    return inside


@pytest.mark.parametrize("depth", [25, 200])
def test_a_control_is_not_refused_for_its_depth_alone(depth: int) -> None:
    # The boxes around the list hold its text and no more, and so cost no text.
    rows = row(BASIL, button=OWN) + noted(THYME, 10_000)
    bare = rows.replace('<li class="plant">', "<li>")
    html = page(around=nested(depth, f"<ul>{bare}</ul>"))

    [locator] = generated(html, 0, contract=SUBJECT)

    assert scopes(locator) == [("li", ("sweet basil",)), WATERS]


@pytest.mark.parametrize("count", [16, 17])
def test_a_row_is_looked_for_in_sixteen_scopes(count: int) -> None:
    # The row, then boxes that each hold one more of the spec's words.
    boxes = nested(count - 1, "ROWS", '<div class="box-LEVEL"><i>herbLEVEL</i>{}</div>')
    html = page(row(BASIL, button=OWN), row(THYME), around=boxes)
    says = (f"Pick {BASIL}: {', '.join(f'herb{n:02d}' for n in range(count))}.",)

    if count == 17:
        refused(html, 0, says, contract=SUBJECT)
        return
    [locator] = generated(html, 0, says, contract=SUBJECT)
    assert len(scopes(locator)) == 16


def test_out_of_tries_a_row_leaves_every_scope_or_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ivy is too short a word to pick a row, so it is the group that picks it:
    # the button is found in the group first, and then in the row.
    says, first, _, written, _ = LATER["a-name-of-three-letters-under-a-heading"]

    async def scenario(session: BrowserSession) -> list[Any]:
        ended: list[Any] = []
        await put(session, first)
        for tries in range(1, 40):
            monkeypatch.setattr(locator_generation, "_TRIES", tries)
            try:
                [locator] = await bound_to(session, 0, (says,))
                ended.append(scopes(locator))
            except LocatorError as error:
                ended.append(str(error))
        return ended

    ended = in_session(scenario)
    spent = [each for each in ended if isinstance(each, str)]
    assert spent == [
        f"{WATER}: no locator found the element within {tries} tries"
        for tries in range(1, len(spent) + 1)
    ]
    assert 1 < len(spent) < 39
    assert ended[len(spent) :] == [written] * (39 - len(spent))


def test_a_subject_whose_words_go_on_outside_its_region_is_refused() -> None:
    region = '<section class="group"><ul>ROWS</ul></section>'
    inside = page(row(BASIL, button=OWN), row(THYME), around=region)
    contract = Contract(region="section.group", part=OWN_BUTTON)
    says = ("Care for sweet basil.",)

    assert held(generated(inside, 0, says, contract=contract)) == ("sweet basil",)
    outside = inside.replace("Plants to water", "Plants to care for")
    refused(outside, 0, says, contract=contract)


def cells(*texts: str, who: str = "") -> str:
    """A table's row of `texts`, with the button of `who` if it has one."""
    button = f"<td>{of(who)}</td>" if who else ""
    return "<tr>" + "".join(f"<td>{text}</td>" for text in texts) + button + "</tr>"


def spanning(alices: str, bobs: str) -> str:
    """The page, each name beside its two orders' rows."""
    two = (
        '<tr><td rowspan="2">{0}</td><td>shipped {1}</td></tr><tr><td>{2} {3}</td></tr>'
    )
    return page(
        two.format("Alice", of("alice-1"), alices, of("alice-2")),
        two.format("Bob", of("bob-1"), bobs, of("bob-2")),
        around=TABLE,
    )


def lined(alices: str, bobs: str) -> str:
    """The page, a grid of cells with a line of names over a line of buttons."""
    line = [("Alice", ""), ("Bob", ""), (alices, of("alice")), (bobs, of("bob"))]
    cells = "".join(CELL.format(f"{text} {button}") for text, button in line)
    return page(around=f"<section>{cells}</section>")


def under_heads(alices: str, bobs: str) -> str:
    """The page, each name over a column."""
    buttons = f"<td>{alices} {of('alice')}</td><td>{bobs} {of('bob')}</td>"
    heads = "<tr><th>Alice</th><th>Bob</th></tr>"
    return page(f"{heads}<tr>{buttons}</tr>", around=TABLE)


def described(alices: str, bobs: str) -> str:
    """The page, a name beside its state, and one button, a pending order's."""

    def order(who: str, state: str) -> str:
        button = of(who.lower()) if state == "pending" else ""
        return f"<dt>{who}</dt><dd>{state} {button}</dd>"

    first = order("Alice", alices) + order("Bob", bobs)
    return page(around=f"<dl>{first}</dl><ul>{row('Cid', button=of('cid'))}</ul>")


def pictured(marked: str, *froms: str) -> str:
    """The page, each row's name said only by `marked`, its count by `froms`."""
    names = (BASIL, THYME)
    return page(
        *(
            row(name, count, of(name)).replace(
                f"<b>{name}</b>", marked.replace("NAME", name)
            )
            for name, count in zip(names, froms, strict=True)
        )
    )


JOHNS: Final = "Remove John Smith from the team."
SHELF: Final = "Take the sweet basil from the shelf."
IMAGE, TYPED = '<img alt="NAME">', '<input value="NAME">'
# What is left (ADR-0025's #434 amendment, What stays open): for each, what the
# spec says, the page explore sees and which button on it is used, a later page,
# and whose button is found on each. The second is never the named row's.
LEFT: Final[dict[str, tuple[str, str, int, str, str, str]]] = {
    # The named row is gone, and another comes to hold each run somewhere.
    "a-name-in-two-cells": (
        JOHNS,
        page(
            cells("John", "Smith", "Leeds", who="john-smith"),
            cells("Anna", "Jones", "York", who="anna"),
            around=TABLE,
        ),
        0,
        page(
            cells("Smith", "Elton", "St John", who="elton-smith"),
            cells("Anna", "Jones", "York", who="anna"),
            around=TABLE,
        ),
        "john-smith",
        "elton-smith",
    ),
    "a-number-in-a-price": (
        "Cancel order 12.",
        page(
            cells("Order", "12", "$7.00", who="order-12"),
            cells("Order", "9", "$3.00", who="order-9"),
            around=TABLE,
        ),
        0,
        page(
            cells("Order", "15", "$12.50", who="order-15"),
            cells("Order", "9", "$3.00", who="order-9"),
            around=TABLE,
        ),
        "order-12",
        "order-15",
    ),
    "a-longer-name": (
        JOHNS,
        page(row("John Smith", button=of("john-smith")), row(THYME)),
        0,
        page(row("John Smith Jr", button=of("john-smith-jr")), row(THYME)),
        "john-smith",
        "john-smith-jr",
    ),
    "a-name-in-another-rows-note": (
        JOHNS,
        page(row("John Smith", button=of("john-smith")), row("Anna Jones", "designer")),
        0,
        page(row("Anna Jones", "replaces John Smith", of("anna"))),
        "john-smith",
        "anna",
    ),
    "a-headings-words-in-a-row": (
        AMONG,
        grouped(row(BASIL, button=of("kitchen")) + row(THYME)),
        0,
        grouped(row(THYME), row(BASIL, button=of("garden")) + row("Kitchen plants")),
        "kitchen",
        "garden",
    ),
    # The row's name is where no text says it, so an ordinary word picks it.
    "a-name-in-an-image": (
        SHELF,
        pictured(IMAGE, "1 left, from Kew", "2 left"),
        0,
        pictured(IMAGE, "1 left", "2 left, from Kew"),
        BASIL,
        THYME,
    ),
    "a-name-in-a-field": (
        SHELF,
        pictured(TYPED, "1 left, from Kew", "2 left"),
        0,
        pictured(TYPED, "1 left", "2 left, from Kew"),
        BASIL,
        THYME,
    ),
    # The name is beside the control's row, and no other name is by its side.
    "a-name-that-spans-rows": (
        ALICES,
        spanning("pending", "returned"),
        1,
        spanning("returned", "pending"),
        "alice-2",
        "bob-2",
    ),
    "a-name-over-its-column": (
        ALICES,
        under_heads("pending", "shipped"),
        0,
        under_heads("shipped", "pending"),
        "alice",
        "bob",
    ),
    "every-name-then-every-button": (
        ALICES,
        lined("pending", "shipped"),
        0,
        lined("shipped", "pending"),
        "alice",
        "bob",
    ),
    "a-list-with-one-control": (
        ALICES,
        described("pending", "shipped"),
        0,
        described("shipped", "pending"),
        "alice",
        "bob",
    ),
    # A row in a row: the named one, with no button now, in another, whose words
    # are then its own and the named one's; and one of another tag or class in
    # the named one.
    "the-named-row-in-another-row": (
        HELLO,
        page(
            comment("Alice", "hello world", of("alice")),
            comment("Bob", "nice"),
            around=COMMENTS,
        ),
        0,
        page(
            comment(
                "Bob",
                "hello world",
                of("bob"),
                comment("Alice", "thanks", ""),
            ),
            around=COMMENTS,
        ),
        "alice",
        "bob",
    ),
    "another-kind-of-row-in-the-named-row": (
        SAYS,
        page(row(BASIL, button=of("basil")), row(THYME)),
        0,
        page(
            row(BASIL, button=f'<ul><li class="pot">{of("seedlings")}</li></ul>'),
            row(THYME),
        ),
        "basil",
        "seedlings",
    ),
}


@pytest.mark.parametrize("page_", LEFT)
def test_a_later_page_that_still_ends_in_another_row(page_: str) -> None:
    says, first, nth, later, named, other = LEFT[page_]

    assert found_later(says, first, later, nth=nth) == [named, other]
