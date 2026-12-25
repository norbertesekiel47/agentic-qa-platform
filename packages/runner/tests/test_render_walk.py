"""Nothing on a page keeps a typed value out of the last checks of its render
(#516, ADR-0034's 2026-12-25 amendment for it): not a closed shadow root that
the render's parser makes, nor an element that the page names for what the
checks read, nor text that only an SVG `<use>` draws. Real Chromium, with every
page in one browser session; OCR reads nothing here, so only those checks can
withhold."""

import asyncio
import json
from collections.abc import Iterator
from html import escape
from typing import Any

import pytest
from aqa_runner import ocr, screenshots
from playwright.async_api import CDPSession, Page, Route

from packages.runner.tests.document_fixtures import Sites, serving_sites
from packages.runner.tests.screenshot_pages import MARKED, RED_VALUE
from packages.runner.tests.test_render_documents import (
    GREEN_SQUARE,
    LOOK,
    SIZE,
    UNSCRUBBED,
    Outcome,
    filled,
    outcome,
    serving,
)

CLOSED = "the render holds a closed shadow root, which can't be scrubbed"
SPELLED = "the render spells a bound value"

# The scrub finds a value only where it is whole, so it leaves each of these.
START, END = RED_VALUE[:6], RED_VALUE[6:]
IN_GROUPS = " ".join(RED_VALUE[at : at + 4] for at in range(0, len(RED_VALUE), 4))
SPLIT = f'<p style="{LOOK}"><b>{START}</b><i>{END}</i></p>'
EDITABLE = f'<div contenteditable style="{LOOK}">{IN_GROUPS}</div>'
FIELD = f'<input value="{IN_GROUPS}" style="{LOOK}">'
DRAWING = "<svg width=600 height=60>{}</svg>"
TEXT = '<text id=held y=30 fill="#f00" font-size=24 font-weight=bold>{}</text>'
SPLIT_TEXT = TEXT.format(f"<tspan>{START}</tspan><tspan>{END}</tspan>")
USE = DRAWING.format("<use href=#held />")
FORMULA = "<math><template><mtext>{}</mtext></template></math>"
# Only XML has these: HTML's parser makes plain text of them, or a comment.
SECTIONS = (
    f'<p xmlns="http://www.w3.org/1999/xhtml" style="{LOOK}">'
    f"<b><![CDATA[{START}]]></b><i><![CDATA[{END}]]></i></p>"
)
ICON = '<symbol id=held><rect width=20 height=20 fill="#0f0"/></symbol>'


def quoted(markup: str) -> str:
    """`markup` as a string in a page's script."""
    return json.dumps(markup).replace("</", "<\\/")


def hosting(light: str, shadow: str, mode: str = "open") -> str:
    """`light` in a host whose shadow root a script fills with `shadow`."""
    return (
        f"<div id=host>{light}</div><script>host.attachShadow({{mode: '{mode}'}})"
        f".innerHTML = {quoted(shadow)}</script>"
    )


def inert(markup: str) -> str:
    """A closed root's template that a script appends. It does nothing on the
    live page, and the render's parser makes the root."""
    return (
        "<div id=host></div><script>"
        "const template = document.createElement('template');"
        " template.setAttribute('shadowrootmode', 'closed');"
        f" template.innerHTML = {quoted(markup)}; host.append(template)</script>"
    )


def declared(markup: str) -> str:
    """A closed root that the parser makes, wherever it reads this."""
    return f"<div><template shadowrootmode=closed>{markup}</template></div>"


def framed(markup: str) -> str:
    return f'<iframe {SIZE} srcdoc="{escape(markup)}"></iframe>'


WITHHELD = {
    "a closed root, split": (inert(SPLIT), CLOSED),
    "a closed root, editable": (inert(EDITABLE), CLOSED),
    "a closed root, in a field's attribute": (inert(FIELD), CLOSED),
    "a closed root in a frame": (framed(inert(SPLIT)), CLOSED),
    # No element of the live page, and no template in the archive, which writes
    # an <xmp>'s text as it is. The comment in it hides the page's own frame.
    "a closed root that the page holds as text": (
        (
            "<xmp id=text></xmp><script>text.textContent = "
            f"{quoted('</xmp>' + framed(declared(SPLIT)) + '<!--')}</script>"
            f"{framed('Plain')}"
        ),
        CLOSED,
    ),
    "a frame with a form named shadowRoot": (
        framed(f"<form name=shadowRoot></form>{SPLIT}"),
        SPELLED,
    ),
    "a frame with a form named childNodes": (
        framed(f"<form name=childNodes></form>{SPLIT}"),
        SPELLED,
    ),
    "a form with a shadowRoot": (
        f"<form><button name=shadowRoot></button>{SPLIT}</form>",
        SPELLED,
    ),
    "a slot in a frame": (framed(hosting(SPLIT, "<slot></slot>")), SPELLED),
    "a use of what no slot shows": (
        hosting(DRAWING.format(SPLIT_TEXT), "Shadow") + USE,
        SPELLED,
    ),
    "a use of what a slot holds itself": (
        hosting("Light", f"<slot>{DRAWING.format(SPLIT_TEXT)}</slot>{USE}"),
        SPELLED,
    ),
    # MathML's, which is drawn, unlike HTML's.
    "a template in a formula": (FORMULA.format(SPLIT), SPELLED),
    # What isn't drawn between its parts doesn't part it for the scan either.
    "a split around what no slot shows": (
        (
            f'<p style="{LOOK}"><b>{START}</b><span id=host>Light</span><i>{END}</i>'
            "</p><script>host.attachShadow({mode: 'open'})</script>"
        ),
        SPELLED,
    ),
    "a split into CDATA sections": (
        (
            f"<iframe id=xhtml {SIZE}></iframe><script>"
            f"const parts = [{quoted(SECTIONS)}];"
            " xhtml.src = URL.createObjectURL("
            "new Blob(parts, {type: 'application/xhtml+xml'}))</script>"
        ),
        SPELLED,
    ),
}

# Each page's markup, and how many green squares its picture shows: the marker,
# and those in the thing itself.
KEPT = {
    "a closed root by a script": (hosting("", GREEN_SQUARE, "closed"), 2),
    "a closed root by the parser": (declared(GREEN_SQUARE), 2),
    "an icon from the page's own sprite": (f"{DRAWING.format(ICON)}{USE}", 2),
    "an icon in a shadow root": (
        hosting("", f"{DRAWING.format(ICON)}{USE}<svg><slot></slot></svg>"),
        2,
    ),
    "an icon that no slot shows, and text": (
        hosting(f"<p>Ordinary text</p>{DRAWING.format(ICON)}", GREEN_SQUARE) + USE,
        3,
    ),
    "a form named shadowRoot": (
        f"<form name=shadowRoot>{GREEN_SQUARE}</form>{GREEN_SQUARE}",
        3,
    ),
    "an editable element in a frame's slot": (
        framed(hosting(EDITABLE + GREEN_SQUARE, "<slot></slot>")),
        2,
    ),
    "an editable element in a formula's template": (
        FORMULA.format(EDITABLE + GREEN_SQUARE),
        2,
    ),
    "an editable element that no slot shows": (
        hosting(
            f"<div contenteditable>{DRAWING.format(TEXT.format(IN_GROUPS))}</div>",
            GREEN_SQUARE,
        )
        + USE,
        2,
    ),
    # A <select> chooses again when its chosen option is taken out of it.
    "a grouped select in an editable element": (
        (
            "<div contenteditable><select><optgroup><option>1<option selected>2"
            f"</optgroup><option>3</select></div>{GREEN_SQUARE}"
        ),
        2,
    ),
    # DevTools is asked about every render, but the text check that would find
    # this is a first baseline's alone (ADR-0024's #369 amendment).
    "a hidden value in groups": (
        f'<p style="display: none">{IN_GROUPS}</p>{GREEN_SQUARE}',
        2,
    ),
    # It stays paused at its end, so waiting for it to finish would never end.
    "a paused animation with no timeline": (
        (
            "<style>@keyframes show { to { opacity: 1 } } #still"
            " { animation: show 1s forwards paused; animation-timeline: none }"
            f"</style><p id=still>{GREEN_SQUARE}</p>"
        ),
        2,
    ),
}

# A picture shows an endless animation as if it weren't there, so the object's
# box is wide in it. While the animation runs, in a shadow root beside the box,
# the box is too narrow for the object.
GROWING = (
    "@keyframes grow { from, to { width: 600px } }"
    " p { width: 0; animation: grow 1s infinite }"
)
BESIDE = (
    "<style>#row { display: flex; width: 700px }"
    " #box { flex: 1 1 0; min-width: 0; container-type: inline-size; height: 130px }"
    " @container (max-width: 300px) { object { visibility: hidden } }</style>"
    f"<div id=row>{hosting('', '<link rel=stylesheet href=/growing.css><p></p>')}"
    f"<div id=box><object data=/held/plain type=text/html {SIZE}></object>"
    "</div></div>"
)
# A picture shows a finite animation at its end.
LATE = (
    " #late::before { content: ''; animation: start 0s 1000s forwards }"
    " #late::after { content: ''; animation: end 0s 1000s forwards }"
)
# Too narrow for those, while an endless animation runs.
SHRUNK = (
    " @keyframes shrink { from, to { width: 100px } }"
    " #box { container-type: inline-size; animation: shrink 1s infinite }"
)
NARROW = f"{SHRUNK} @container (min-width: 300px) {{{LATE} }}"
# At their ends, those have longer to go once the endless one is cancelled.
LENGTHENED = (
    f"{SHRUNK}{LATE} @container (min-width: 300px)"
    " { #late::before, #late::after { animation-delay: 9000s } }"
)
# This one is at its end from the start, and a picture shows it cancelled.
SCROLLED = "body { height: 3000px }" + NARROW.replace(
    "shrink 1s infinite", "shrink 0s both; animation-timeline: scroll()"
)
TEXT_SPELLED = "the page's text spells a bound value"


def ending(rules: str) -> str:
    """Text whose two animations, set by `rules`, end on the value's halves."""
    return (
        f"<style>@keyframes start {{ to {{ content: '{START}' }} }}"
        f" @keyframes end {{ to {{ content: '{END}' }} }}{rules}</style>"
        f'<div id=box><p id=late style="{LOOK}"></p></div>'
    )


SETTLED = {
    "an object beside an endless animation": (BESIDE, UNSCRUBBED),
    # What one animation held back starts once that one is settled.
    "an object that then takes time to show": (
        BESIDE.replace("<object", '<object style="transition: visibility 0s 1000s"'),
        UNSCRUBBED,
    ),
    "a value at an animation's end, in a frame": (framed(ending(LATE)), TEXT_SPELLED),
    "a value at the end of one that another held back": (ending(NARROW), TEXT_SPELLED),
    "a value at the end of one that another lengthens": (
        ending(LENGTHENED),
        TEXT_SPELLED,
    ),
    "a value at the end of one that another lengthens, in a frame": (
        framed(ending(LENGTHENED)),
        TEXT_SPELLED,
    ),
    "a value that a scroller's animation held back": (ending(SCROLLED), TEXT_SPELLED),
}

# An endless animation hides this object once the SVG's clock starts it.
STARTED = (
    "<style>@keyframes hide { from, to { visibility: hidden } }"
    " body:has(.on) object { animation: hide 1s infinite }</style>"
    "<svg width=1 height=1>"
    "<set attributeName=class to=on begin=1000s fill=freeze /></svg>"
    f"<object data=/held/plain type=text/html {SIZE}></object>"
)

# What the walk reads of an element, each the name of a control in two forms:
# an editable one, and one that holds an editable element and a square. Put in
# after the fill, which a control named `hasAttribute` would refuse. It reads
# `parentElement` too, but no page was found where a stand-in for it tells.
READ = (
    "nodeType",
    "localName",
    "hasAttribute",
    "isContentEditable",
    "shadowRoot",
    "childNodes",
    "assignedNodes",
    "replaceChildren",
)
FORMS = "<div style='display: flex; flex-wrap: wrap'>{}</div>".format(
    "".join(
        f"<form contenteditable style='{LOOK}'><button name={name}></button>"
        f"{IN_GROUPS}</form>"
        f"<form><button name={name}></button>{EDITABLE}{GREEN_SQUARE}</form>"
        for name in READ
    )
)
APPEND = "(markup) => document.body.insertAdjacentHTML('beforeend', markup)"


def out_of_range(patch: pytest.MonkeyPatch) -> None:
    """Has DevTools name, for the render's shadow roots, a kind that its reply
    doesn't hold."""
    send = CDPSession.send

    async def replying(
        devtools: CDPSession, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        found = await send(devtools, method, params)
        # The live page's snapshot asks for a style.
        if method == "DOMSnapshot.captureSnapshot" and params == {"computedStyles": []}:
            for document in found["documents"]:
                roots = document["nodes"]["shadowRootType"]
                roots["value"] = [len(found["strings"])] * len(roots["index"])
        return found

    patch.setattr(CDPSession, "send", replying)


def set_after_restore(patch: pytest.MonkeyPatch) -> None:
    """Has the render's SVG reach its `<set>` just after `RESTORE`, which has
    settled the animations by then."""
    evaluate = Page.evaluate

    async def evaluated(page: Page, expression: str, arg: object = None) -> object:
        reply: object = await evaluate(page, expression, arg)
        if expression == screenshots.RESTORE:
            await evaluate(page, "document.querySelector('svg').setCurrentTime(2000)")
        return reply

    patch.setattr(Page, "evaluate", evaluated)


async def growing(route: Route) -> None:
    await route.fulfill(body=GROWING, content_type="text/css")


async def captured(sites: Sites) -> dict[str, Outcome]:
    """What became of the picture of each page here."""
    found: dict[str, Outcome] = {}
    async with serving(sites) as (session, scratch):
        for name, (markup, _) in {**WITHHELD, **KEPT}.items():
            await filled(session, sites, markup)
            found[name] = await outcome(session, scratch)
        await session.page.context.route("**/growing.css", growing)
        for name, (markup, _) in SETTLED.items():
            await filled(session, sites, markup)
            found[name] = await outcome(session, scratch, check_text=True)
        await filled(session, sites, STARTED)
        with pytest.MonkeyPatch.context() as patch:
            set_after_restore(patch)
            found["an object hidden just before the look"] = await outcome(
                session, scratch
            )
        await filled(session, sites, "")
        await session.page.evaluate(APPEND, FORMS)
        found["forms with controls"] = await outcome(session, scratch)
        await filled(session, sites, declared(GREEN_SQUARE))
        with pytest.MonkeyPatch.context() as patch:
            out_of_range(patch)
            found["a reply that can't be read"] = await outcome(session, scratch)
    return found


@pytest.fixture(scope="module")
def outcomes() -> Iterator[dict[str, Outcome]]:
    with pytest.MonkeyPatch.context() as patch, serving_sites(patch) as sites:
        patch.setattr(ocr, "spells_a_value", lambda _png, _redactor: False)
        yield asyncio.run(captured(sites))


@pytest.mark.parametrize("name", WITHHELD)
def test_a_value_the_walk_could_miss_withholds_the_picture(
    outcomes: dict[str, Outcome], name: str
) -> None:
    _, reason = WITHHELD[name]
    assert outcomes[name] == (reason, 0, 0)


@pytest.mark.parametrize("name", KEPT)
def test_a_page_with_no_value_to_show_keeps_its_picture(
    outcomes: dict[str, Outcome], name: str
) -> None:
    _, squares = KEPT[name]
    assert outcomes[name] == ("taken", 0, squares * MARKED)


def test_a_forms_control_stands_in_for_nothing_that_the_walk_reads(
    outcomes: dict[str, Outcome],
) -> None:
    assert outcomes["forms with controls"] == ("taken", 0, (1 + len(READ)) * MARKED)


# The rule and the text check both have to see what the picture will.
@pytest.mark.parametrize("name", SETTLED)
def test_every_animation_is_settled_before_the_checks_look(
    outcomes: dict[str, Outcome], name: str
) -> None:
    _, reason = SETTLED[name]
    assert outcomes[name] == (reason, 0, 0)


# Otherwise the picture, which cancels that one, has a blank for the object.
def test_an_animation_that_starts_before_the_look_is_settled_too(
    outcomes: dict[str, Outcome],
) -> None:
    assert outcomes["an object hidden just before the look"] == (UNSCRUBBED, 0, 0)


def test_a_reply_that_cant_be_read_withholds_the_picture(
    outcomes: dict[str, Outcome],
) -> None:
    assert outcomes["a reply that can't be read"] == (
        "DevTools replied in a shape the capture doesn't read",
        0,
        0,
    )
