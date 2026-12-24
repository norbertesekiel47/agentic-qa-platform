"""A field found by a `name` with dots in it, such as a nested form's
`billing_address.city` (ADR-0025's #456 amendment). The generator writes such a
name quoted, and only from a closed set of characters, so no page can end the
string or add to the selector. Real Chromium: one field explored, compiled,
replayed and healed, and the generator on each name it takes or refuses."""

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aqa_core.compiled import ByCss, ByRole, Locator
from aqa_core.project import load_compiled, load_project, locator_levels
from aqa_runner.browser_session import BrowserSession
from aqa_runner.locator_generation import LocatorError, Seen, TargetUses
from aqa_runner.navigator import AssertCheck, Fill, Finish
from aqa_runner.navigator_tools import Attempt, Finished

from packages.runner.tests.drift_fixtures import order_spec, serving
from packages.runner.tests.executor_fixtures import compiled
from packages.runner.tests.explore_graph_fixtures import tool
from packages.runner.tests.heal_fixtures import NO_POINT, NO_TOOL, healed, outcomes
from packages.runner.tests.navigator_fixtures import on_app
from packages.runner.tests.pilot_pages import in_session, put
from packages.runner.tests.test_every_locator_replay import replayed
from packages.runner.tests.test_held_values import checking
from packages.runner.tests.test_navigator_checks import BY, COMPILED, paragraph, refs

ROOT = Path(__file__).parents[3]
CONDUIT = ROOT / "bench/apps/conduit/qa"
READ_ARTICLE = ROOT / "bench/harness/fixtures/read-article.json"

CITY = "the billing city"
SAID = "what the page says the city is"
NO_LOCATOR = (
    f"{CITY}: no locator of the grammar finds the input element alone for an action"
)


def billing(street: str, city: str) -> str:
    """A form whose two fields only their names, `street` and `city`, tell
    apart: they share a class, their placeholder is blank and their labels
    point to no element. The page says what the second one holds."""
    fields = "".join(
        f'<div><input class="field" placeholder=" " name="{name}">'
        f'<label for="gone">{label}</label></div>'
        for label, name in (("Street", street), ("City", city))
    )
    return (
        f'<form>{fields}</form><p id="said">No city</p><script>'
        'document.querySelectorAll("input")[1].oninput = (event) => {'
        'document.querySelector("#said").textContent = "City: " + event.target.value;'
        "};</script>"
    )


def test_a_field_only_its_dotted_name_tells_apart_is_explored_and_replayed(
    tmp_path: Path,
) -> None:
    html = billing("billing_address.street", "billing_address.city")

    async def scenario(attempt: Attempt) -> tuple[str, Finished]:
        [_, city] = refs(attempt, "- textbox")
        done = await attempt.act(Fill(ref=city, meaning=CITY, text="Aarhus"))
        await attempt.observe()
        await attempt.check(AssertCheck(check_id="a1", ref=paragraph(attempt)))
        return done.text, await attempt.finish(Finish(steps=(1,)), lambda: BY)

    with serving(html) as app:
        told, finished = on_app(
            app,
            tmp_path,
            scenario,
            page="/page/order",
            plan=checking(SAID, text="City: Aarhus"),
        )

        assert told == "step 1 ran, and the page settled"
        assert finished.text == COMPILED
        assert finished.script is not None
        assert [
            target.locators
            for target in finished.script.targets.values()
            if target.semantic == CITY
        ] == [(ByCss(css='input[name="billing_address.city"]'),)]

        run = replayed(app, tmp_path, finished.script, html, every=True)

    assert run.result.outcome == "passed"


def test_a_heal_writes_the_fields_new_dotted_name(tmp_path: Path) -> None:
    script = compiled(
        [
            {
                "seq": 1,
                "action": "fill",
                "target": "city",
                "value": "Aarhus",
                "side_effect": False,
            }
        ],
        targets={
            "city": {
                "semantic": CITY,
                "locators": [{"css": 'input[name="billing_address.city"]'}],
            },
            "said": {"semantic": SAID, "locators": [{"css": "#said"}]},
        },
        assertions=[
            {
                "id": "a1",
                "expect_index": 0,
                "check": "text_in_target",
                "target": "said",
                "text": "City: Aarhus",
            }
        ],
    )

    def second_field(messages: Any) -> dict[str, object]:
        [_, city] = re.findall(r"- textbox \[ref=(e\d+)\]", messages[-1].text)
        return {"ref": city, "confidence": 0.9, "rationale": "it fits"}

    run = healed(
        tmp_path,
        tool("rebind", second_field),
        # Were the pick refused, the healer would give up and the outcome say so.
        NO_TOOL,
        NO_POINT,
        script=script,
        spec_at=lambda root: order_spec(root, "The page says which city was typed"),
        html=billing("invoice.0.street", "invoice.0.city"),
    )

    assert run.document["outcome"] == "drift_consistent"
    assert outcomes(run) == [(0, "completed"), (1, "completed")]
    [repair] = run.result.repairs
    assert repair.script is not None
    assert repair.script.targets["city"].locators == (
        ByCss(css='input[name="invoice.0.city"]'),
    )


async def locators_for(
    session: BrowserSession,
    meaning: str,
    css: str,
    role: str | None = None,
    name: str | None = None,
    *,
    drop: Callable[[Locator], bool] = lambda _: False,
) -> tuple[Locator, ...] | str:
    """The locators an action on the page's first `css` gets under `meaning`,
    the snapshot giving it `role` and `name`, or the refusal's words. Any other
    exception is raised."""
    element = await session.page.query_selector(css)
    assert element is not None
    uses = TargetUses(meaning, checks_text=False, drop=drop)
    try:
        await uses.add(session.page, Seen(element, role, name), "action")
    except LocatorError as refused:
        return str(refused)
    [target] = uses.targets
    return target.locators


def test_a_dotted_name_scopes_what_it_holds() -> None:
    html = (
        '<fieldset name="billing.address"><button>Edit</button></fieldset>'
        "<fieldset><button>Edit</button></fieldset>"
    )

    async def scenario(session: BrowserSession) -> tuple[Locator, ...] | str:
        await put(session, html)
        return await locators_for(
            session, "the billing address's edit button", "button", "button", "Edit"
        )

    billing_address = ByCss(css='fieldset[name="billing.address"]')
    assert in_session(scenario) == (
        ByRole(role="button", name="Edit", scope=billing_address),
        ByCss(css="button", scope=billing_address),
    )


# What an element gets, or the refusal's words, and every candidate offered for
# it: the browser refuses some selectors, so the locators kept alone don't show
# that none was written.
type Told = tuple[tuple[Locator, ...] | str, list[Locator]]


async def told_by(session: BrowserSession, attribute: str, value: str) -> Told:
    """What the page's first input gets with `attribute` holding `value`."""
    field = await session.page.query_selector("input")
    assert field is not None
    await field.evaluate(
        "(field, [name, value]) => field.setAttribute(name, value)", [attribute, value]
    )
    assert await field.get_attribute(attribute) == value
    offered: list[Locator] = []

    def seen(locator: Locator) -> bool:
        offered.append(locator)
        return False

    return await locators_for(session, CITY, "input", drop=seen), offered


def told_apart_by(attribute: str, *values: str) -> dict[str, Told]:
    """What the first of two bare inputs gets when `attribute`, holding each
    of `values` in turn, is all that tells it from the other."""

    async def scenario(session: BrowserSession) -> dict[str, Told]:
        await put(session, "<input><input>")
        return {value: await told_by(session, attribute, value) for value in values}

    return in_session(scenario)


BARE = ByCss(css="input")
NOTHING: Told = (NO_LOCATOR, [BARE])


# Names of segments joined by dots, in ASCII letters, digits, `-` and `_`.
WRITTEN = (
    "billing_address.city",
    "items.0.name",
    "items.1234.name",
    "user._id",
    "address.2nd",
    "user.active",
    # The facts' own bound is the only one.
    "a." + "z" * 1022,
)
REFUSED = (
    # Characters that end the string, chain another selector, or are trimmed or
    # decoded before the browser reads the value, and any other outside the set.
    'a.b"',
    "a.b'",
    "a.b`",
    "a.b[",
    "a.b]",
    "a.b\\",
    "a.b>>c",
    "a.b:c",
    "a.b c",
    "a.b\u00a0",
    "a.b\u2028",
    "a.b\x00",
    "a.b\x01",
    "a.b\x7f",
    "a.\u00e9",
    "a.\u0661",
    "a.b\n",
    "a.b\r",
    "a.b\f",
    # The first segment's set is the same.
    'a"b.c',
    "a[b].c",
    # Empty segments, and starts no plain name has either.
    "a..b",
    ".a",
    "a.",
    "1a.b",
    "_a.b",
    # Segments a tool made: a hash, a record's number, hex digits, a `useId`.
    "x7Kd2.city",
    "city.x7Kd2",
    "lines.48213.qty",
    "lines.deadbeef.qty",
    "f-_r_1_.city",
)


def test_a_name_in_the_closed_set_is_written_quoted() -> None:
    quoted = {name: ByCss(css=f'input[name="{name}"]') for name in WRITTEN}

    assert told_apart_by("name", *WRITTEN) == {
        name: ((locator,), [locator, BARE]) for name, locator in quoted.items()
    }


def test_a_name_outside_the_closed_set_is_never_written() -> None:
    assert told_apart_by("name", *REFUSED) == dict.fromkeys(REFUSED, NOTHING)


def test_a_dot_is_for_a_name_only() -> None:
    assert told_apart_by("id", "billing.city") == {"billing.city": NOTHING}
    assert told_apart_by("type", "a.b") == {"a.b": NOTHING}


# `tag[name=value]` and `tag[type=value]`, as the generator writes them.
ATTRIBUTE = re.compile(r"([a-z]+)\[(name|type)=([^\]]+)\]")


def test_the_committed_scripts_attribute_locators_are_still_what_it_writes() -> None:
    config = load_project(CONDUIT).config
    paths = [*sorted((CONDUIT / ".compiled").glob("*.json")), READ_ARTICLE]
    committed = {
        level.css: written.groups()
        for path in paths
        for target in load_compiled(path, config).targets.values()
        for locator in target.locators
        for _, level in locator_levels("", locator, scope_key="/scope")
        if isinstance(level, ByCss) and (written := ATTRIBUTE.fullmatch(level.css))
    }

    async def scenario(
        session: BrowserSession,
    ) -> dict[str, tuple[Locator, ...] | str]:
        found = {}
        for css, (tag, attribute, value) in committed.items():
            other = f"<{tag}></{tag}>"
            await put(session, f'<{tag} {attribute}="{value}"></{tag}>{other}')
            found[css] = await locators_for(session, "the element", tag)
        return found

    assert len(paths) == 6
    assert sorted(committed) == [
        "button[type=button]",
        "button[type=submit]",
        "input[name=description]",
        "input[name=email]",
        "input[name=password]",
        "input[name=title]",
        "textarea[name=body]",
    ]
    assert in_session(scenario) == {css: (ByCss(css=css),) for css in committed}
