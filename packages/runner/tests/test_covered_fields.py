"""A field whose center is covered takes a `fill`, a `select` or a `fill_secret`
when at least four of eight points around that center are free (#458; ADR-0025's
#458 amendment): which layouts, which kinds of element, and that explore's
generator, resolution and a repair's gate give one answer. Each case is composed
from the fixture page `tests/fixtures/pages/fields/address.html`, in real
Chromium through the browser session."""

import asyncio
import html
from collections.abc import Awaitable, Callable, Iterator
from functools import partial
from itertools import combinations
from pathlib import Path
from typing import Final

import pytest
from aqa_core.compiled import (
    Click,
    CompiledScript,
    Fill,
    FillSecret,
    Select,
    Target,
)
from aqa_runner.browser_session import BrowserSession
from aqa_runner.locator_generation import LocatorError, Seen, TargetUses
from aqa_runner.locators import Resolved, StepUse, Unresolved, use_of
from aqa_runner.redaction import Redactor
from aqa_runner.repairs import Acting, OtherSteps, rebind_refusal
from aqa_runner.secret_fields import SecretRefusedError
from playwright.async_api import ElementHandle

from packages.runner.tests.document_fixtures import Sites, browsing, serving_sites
from packages.runner.tests.field_fixtures import (
    CENTER,
    CORNERS,
    COUNTRY,
    FIELDS,
    LAYOUTS,
    LIE,
    PAGE,
    PASSWORD,
    POSTAL_CODE,
    SIDES,
    Field,
    Layout,
    dots,
)
from packages.runner.tests.navigator_fixtures import bound
from packages.runner.tests.pilot_pages import in_session, put, show
from packages.runner.tests.secret_fixtures import FAKE_VALUE

NOT_ACTIONABLE: Final = Unresolved(("not actionable",) * 2)
UNANCHORED: Final = (
    "a repair rebound this step's target to an element no committed locator finds "
    "alone, so the step did not run"
)
# How many of the eight points around a field's center find it, read here by the
# page's own hit test, so a layout is what the table says it is.
FREE: Final = """(field) => {
    const [box] = field.getClientRects();
    const thirds = [1, 3, 5].flatMap((x) => [1, 3, 5].map((y) => [x / 6, y / 6]));
    return thirds.filter(([x, y]) => (x !== 0.5 || y !== 0.5) && field.contains(
        field.getRootNode().elementFromPoint(box.left + box.width * x, box.top + box.height * y)
    )).length;
}"""


def alone(locator: dict[str, object]) -> Target:
    return Target.model_validate({"semantic": "the field", "locators": [locator]})


async def element_of(session: BrowserSession, testid: str) -> ElementHandle:
    # Playwright's css reaches into an open shadow root.
    element = await session.page.query_selector(f"css=[data-testid={testid}]")
    assert element is not None
    return element


async def is_same(one: ElementHandle, other: ElementHandle) -> bool:
    return bool(await one.evaluate("(one, other) => one === other", other))


async def generated(session: BrowserSession, field: Field, use: StepUse) -> bool:
    """Whether explore's generator writes locators for `field` at `use`."""
    uses = TargetUses("the field", checks_text=False)
    try:
        await uses.add(session.page, Seen(await element_of(session, field.testid)), use)
    except LocatorError as error:
        if not str(error).endswith("element alone for an action"):
            raise
        return False
    return True


async def resolved(
    session: BrowserSession, field: Field, use: StepUse, *, every: bool
) -> bool:
    """Whether `field`'s target resolves for `use`, always to the field."""
    found = await session.resolve(field.target, use, every=every)
    if isinstance(found, Unresolved):
        assert found == NOT_ACTIONABLE
        return False
    assert found.locator_index == 0
    assert await is_same(found.element, await element_of(session, field.testid))
    return True


async def rebound(session: BrowserSession, field: Field, use: StepUse) -> bool:
    """Whether a repair's gate lets `field`'s side-effect step act on it."""
    judged = await rebind_refusal(
        session,
        Acting(field.step, use, OtherSteps((), ())),
        await element_of(session, field.testid),
        field.target,
        secret=None,
        budget=5,
    )
    assert judged.refused in {None, UNANCHORED}
    return judged.refused is None


# Each place that asks the rule: resolution, a replay's default and `aqa
# replay`'s, explore's generator, and a repair's gate.
PLACES: Final[
    dict[str, Callable[[BrowserSession, Field, StepUse], Awaitable[bool]]]
] = {
    "in-order": partial(resolved, every=False),
    "with-every-locator": partial(resolved, every=True),
    "explore": generated,
    "repair": rebound,
}


@pytest.mark.parametrize("name", LAYOUTS)
def test_explore_resolution_and_a_repair_agree_on_a_covered_field(name: str) -> None:
    layout = LAYOUTS[name]

    async def scenario(session: BrowserSession) -> dict[str, tuple[object, ...]]:
        answers: dict[str, tuple[object, ...]] = {}
        for field in FIELDS:
            use = use_of(field.step, inserted=False)
            await put(session, layout.page(field))
            answers[field.name] = (
                *[await asked(session, field, use) for asked in PLACES.values()],
                await (await element_of(session, field.testid)).evaluate(FREE),
            )
        return answers

    assert in_session(scenario) == {
        field.name: (*[layout.acted_on] * 4, layout.free) for field in FIELDS
    }


@pytest.mark.parametrize("place", PLACES)
def test_a_page_that_lies_about_numbers_gets_the_same_answer(place: str) -> None:
    layouts = [LAYOUTS[name] for name in ("its floating label", "a full overlay")]

    async def scenario(session: BrowserSession) -> list[object]:
        seen: list[object] = []
        for field in FIELDS:
            use = use_of(field.step, inserted=False)
            for layout in layouts:
                await put(session, layout.page(field) + LIE)
                # The control: a count is lost on this page.
                seen.append(await session.page.evaluate("() => 7"))
                seen.append(await PLACES[place](session, field, use))
        return seen

    assert in_session(scenario) == [None, True, None, False] * len(FIELDS)


POSTAL_USE: Final = use_of(POSTAL_CODE.step, inserted=False)
POINTS: Final = (*CORNERS, *SIDES)


def test_any_four_free_points_are_enough_and_any_three_are_not() -> None:
    # Each choice of points, so one asked twice or never asked shows.
    covered = [*combinations(POINTS, 4), *combinations(POINTS, 5)]
    page = Layout(0, False, dots(CENTER, *POINTS)).page(POSTAL_CODE)

    async def scenario(session: BrowserSession) -> dict[tuple[object, ...], bool]:
        await put(session, page)
        field = alone({"testid": POSTAL_CODE.testid})
        taken: dict[tuple[object, ...], bool] = {}
        for points in covered:
            await session.page.evaluate(
                """(shown) => document.querySelectorAll("[data-testid=postal-code-input] ~ div")
                    .forEach((dot, at) => { dot.hidden = at > 0 && !shown[at - 1]; })""",
                [point in points for point in POINTS],
            )
            found = await session.resolve(field, POSTAL_USE)
            taken[points] = isinstance(found, Resolved)
        return taken

    assert in_session(scenario) == {points: len(points) == 4 for points in covered}


# An inline editable note that wraps: its text's first line, then its second. A
# script puts COVER over a part of the first line's box, wherever it is drawn.
WRAPPED: Final = """<p style="position: relative; width: 300px; font-size: 16px; line-height: 30px">
<span style="display: inline-block; width: 180px"></span><span contenteditable data-testid="note"
>Kindergarten Kindergarten</span><i id="cover" style="position: absolute"></i></p><script>
    const [line, next] = document.querySelector("[contenteditable]").getClientRects();
    const page = document.querySelector("#cover").offsetParent.getBoundingClientRect();
    const put = (left, top, width, height) => Object.assign(document.querySelector("#cover").style, {
        left: `${left - page.left}px`, top: `${top - page.top}px`, width: `${width}px`, height: `${height}px`,
    });
    if (next) COVER;
</script>"""
MIDDLE: Final = (
    "put(line.left + line.width / 2 - 2, line.top + line.height / 2 - 2, 4, 4)"
)
WHOLE: Final = "put(line.left - 1, line.top - 1, line.width + 2, line.height + 2)"


@pytest.mark.parametrize(
    ("over", "free", "acted_on"),
    [
        pytest.param(MIDDLE, 8, True, id="its-first-lines-middle"),
        pytest.param(WHOLE, 0, False, id="its-first-line"),
    ],
)
def test_a_wrapped_field_is_judged_by_its_first_line(
    over: str, free: int, acted_on: bool
) -> None:
    async def scenario(session: BrowserSession) -> tuple[bool, int]:
        await put(session, PAGE + WRAPPED.replace("COVER", over))
        note = await element_of(session, "note")
        assert await note.evaluate("(note) => note.getClientRects().length") == 2
        found = await session.resolve(alone({"testid": "note"}), POSTAL_USE)
        return isinstance(found, Resolved), await note.evaluate(FREE)

    assert in_session(scenario) == (acted_on, free)


def test_a_field_in_a_frame_is_never_found() -> None:
    page = LAYOUTS["its floating label"].page(POSTAL_CODE)
    framed = (
        f'{PAGE.partition("<main>")[0]}<iframe srcdoc="{html.escape(page)}"></iframe>'
    )

    async def scenario(session: BrowserSession) -> object:
        await put(session, framed)
        # The control: the frame has loaded, and holds the field.
        field = session.page.frame_locator("iframe").get_by_test_id(POSTAL_CODE.testid)
        await field.wait_for()
        return await session.resolve(POSTAL_CODE.target, POSTAL_USE)

    assert in_session(scenario) == Unresolved(("no match", "no match"))


# The same small cover over every kind of element, which leaves each its eight
# points but for the last, which no pointer reaches.
SMALL: Final = LAYOUTS["a label at its exact center"]
TAKEN: Final = [
    pytest.param(POSTAL_CODE, "<input NAMED>", "2100", id="a text field"),
    pytest.param(POSTAL_CODE, '<input type="date" NAMED>', "2026-12-24", id="a date"),
    pytest.param(POSTAL_CODE, "<textarea NAMED></textarea>", "2100", id="a textarea"),
    pytest.param(
        POSTAL_CODE, "<div contenteditable NAMED></div>", "2100", id="editable text"
    ),
    pytest.param(
        COUNTRY,
        "<select NAMED><option></option><option>Denmark</option></select>",
        "Denmark",
        id="a select",
    ),
]
HOLDS: Final = "(field) => field.value ?? field.textContent"


@pytest.mark.parametrize(("field", "control", "value"), TAKEN)
def test_a_covered_element_the_step_can_act_on_takes_it(
    field: Field, control: str, value: str
) -> None:
    named = control.replace("NAMED", f'data-testid="{field.testid}"')

    async def scenario(session: BrowserSession) -> object:
        await put(session, SMALL.page(field, control=named))
        found = await session.resolve(
            alone({"testid": field.testid}), use_of(field.step, inserted=False)
        )
        assert isinstance(found, Resolved), found
        act = session.select if field is COUNTRY else session.fill
        await act(found.element, value)
        return await found.element.evaluate(HOLDS)

    assert in_session(scenario) == value


REFUSED: Final = [
    pytest.param(POSTAL_CODE, '<input type="checkbox" NAMED>', 8, id="a checkbox"),
    pytest.param(POSTAL_CODE, '<input type="file" NAMED>', 8, id="a file"),
    pytest.param(
        POSTAL_CODE, '<button type="button" NAMED></button>', 8, id="a button"
    ),
    pytest.param(POSTAL_CODE, "<select NAMED></select>", 8, id="a select"),
    pytest.param(
        POSTAL_CODE,
        '<div role="textbox" tabindex="0" NAMED></div>',
        8,
        id="a textbox that takes no text",
    ),
    pytest.param(POSTAL_CODE, "<input readonly NAMED>", 8, id="read-only"),
    pytest.param(POSTAL_CODE, "<input disabled NAMED>", 8, id="disabled"),
    pytest.param(
        POSTAL_CODE,
        '<input style="pointer-events: none" NAMED>',
        0,
        id="no pointer events",
    ),
    pytest.param(
        COUNTRY, "<select disabled NAMED></select>", 8, id="a disabled select"
    ),
    pytest.param(COUNTRY, "<input NAMED>", 8, id="a text field to select in"),
]


@pytest.mark.parametrize(("field", "control", "free"), REFUSED)
def test_a_covered_element_the_step_cant_act_on_is_not_actionable(
    field: Field, control: str, free: int
) -> None:
    named = control.replace("NAMED", f'data-testid="{field.testid}"')

    async def scenario(session: BrowserSession) -> tuple[object, object]:
        await put(session, SMALL.page(field, control=named))
        found = await session.resolve(
            alone({"testid": field.testid}), use_of(field.step, inserted=False)
        )
        element = await element_of(session, field.testid)
        return found, await element.evaluate(FREE)

    assert in_session(scenario) == (Unresolved(("not actionable",)), free)


def test_a_click_and_what_a_person_sees_still_go_by_the_center() -> None:
    click = Click(seq=1, action="click", target="the field", side_effect=False)

    async def scenario(session: BrowserSession) -> dict[str, tuple[object, ...]]:
        await put(session, PAGE)
        answers: dict[str, tuple[object, ...]] = {}
        for field in FIELDS:
            element = await element_of(session, field.testid)
            answers[field.name] = (
                await session.resolve(field.target, use_of(click, inserted=False)),
                await session.resolve(field.target, use_of(click, inserted=True)),
                await session.unoccluded(element, (1, 1), True),
            )
        return answers

    assert in_session(scenario) == {
        field.name: (NOT_ACTIONABLE, NOT_ACTIONABLE, False) for field in FIELDS
    }


@pytest.fixture
def sites(monkeypatch: pytest.MonkeyPatch) -> Iterator[Sites]:
    with serving_sites(monkeypatch) as served:
        yield served


def test_a_secret_goes_only_into_its_covered_field_on_its_origin(sites: Sites) -> None:
    here, elsewhere = (bound(origin, FAKE_VALUE) for origin in (sites.app, sites.other))
    use = use_of(PASSWORD.step, inserted=False)

    async def scenario() -> list[object]:
        async with browsing(sites, redactor=Redactor([here, elsewhere])) as session:
            await session.navigate(f"{sites.app}/kept")
            await session.page.set_content(PAGE)
            seen: list[object] = []
            for field, secret in ((PASSWORD, elsewhere), (POSTAL_CODE, here)):
                found = await session.resolve(field.target, use, every=True)
                assert isinstance(found, Resolved), found
                with pytest.raises(SecretRefusedError) as refused:
                    await session.fill_secret(found.element, secret)
                seen += [refused.value.check, await found.element.evaluate(HOLDS)]
            password = await session.resolve(PASSWORD.target, use, every=True)
            assert isinstance(password, Resolved), password
            await session.fill_secret(password.element, here)
            for field in (PASSWORD, POSTAL_CODE):
                element = await element_of(session, field.testid)
                seen.append(await element.evaluate(HOLDS))
            return seen

    assert asyncio.run(scenario()) == ["destination", "", "field", "", FAKE_VALUE, ""]


def test_a_first_locators_covered_field_wins_over_a_later_ones_field() -> None:
    covered = {"testid": POSTAL_CODE.testid}
    other = {"css": "input[name=city]"}

    def both(*locators: dict[str, str]) -> Target:
        return Target.model_validate({"semantic": "the field", "locators": locators})

    async def scenario(session: BrowserSession) -> list[object]:
        await put(session, PAGE)
        seen: list[object] = []
        for target in (both(covered, other), both(other, covered)):
            found = await session.resolve(target, POSTAL_USE)
            assert isinstance(found, Resolved), found
            seen += [found.locator_index, await found.element.get_attribute("name")]
            seen.append(await session.resolve(target, POSTAL_USE, every=True))
        return seen

    two_fields = Unresolved(("not unanimous",) * 2)
    assert in_session(scenario) == [
        *(0, "postal_code", two_fields),
        *(0, "city", two_fields),
    ]


COMPILED: Final = Path(__file__).parents[3] / "bench/apps/conduit/qa/.compiled"
# How many steps of each committed script fill a field.
FILLING: Final = {
    "favorite-article": 2,
    "login": 2,
    "post-comment": 3,
    "publish-article": 7,
    "read-article": 0,
}


def test_each_committed_fill_finds_its_field_as_before() -> None:
    scripts = {
        name: CompiledScript.model_validate_json(
            (COMPILED / f"{name}.json").read_text(encoding="utf-8")
        )
        for name in FILLING
    }

    async def found_on(
        session: BrowserSession, script: CompiledScript, step: Fill | FillSecret
    ) -> bool:
        """Whether the page shown holds `step`'s field, which its own use and
        an action's then both find, by every locator."""
        target = script.targets[step.target]
        held = await session.resolve(target, "assertion", every=True)
        if isinstance(held, Unresolved):
            return False
        for use in ("action", use_of(step, inserted=False)):
            found = await session.resolve(target, use, every=True)
            assert isinstance(found, Resolved), (script.spec_id, step.seq, use, found)
            assert found.locator_index == 0
            assert await is_same(found.element, held.element)
        return True

    async def scenario(session: BrowserSession) -> dict[str, int]:
        found = dict.fromkeys(FILLING, 0)
        for page in ("login", "article", "editor"):
            await show(session, page)
            for name, script in scripts.items():
                for step in script.steps:
                    if isinstance(step, Fill | FillSecret):
                        found[name] += await found_on(session, script, step)
        return found

    assert in_session(scenario) == FILLING
    assert {
        name: sum(isinstance(step, Fill | FillSecret | Select) for step in script.steps)
        for name, script in scripts.items()
    } == FILLING
