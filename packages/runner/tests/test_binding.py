import asyncio
from unittest.mock import patch

import pytest
from aqa_core.schema import Contract
from aqa_runner import binding
from aqa_runner.binding import (
    SCRIPT,
    Bind,
    HeldRegion,
    Refused,
    _passes,
    _query,
    binding_verdict,
    held_region,
)
from aqa_runner.browser_session import BrowserSession, open_browser_session
from aqa_runner.locator_generation import stable
from playwright.async_api import ElementHandle, Error, async_playwright

from packages.runner.tests.egress_fixtures import egress_proxy
from packages.runner.tests.explore_fixtures import App, in_app
from packages.runner.tests.pilot_pages import PAGES, in_session, put, show

COUNT = Contract(region="div.banner", part="span.counter", leaf=True)


def test_a_listed_offered_lower_copy_is_refused_without_being_replaced() -> None:
    async def scenario(session: BrowserSession) -> None:
        await show(session, "article-favorited")
        offered = await session.page.query_selector("div.article-actions span.counter")
        assert offered is not None
        try:
            assert await binding_verdict(session.page, offered, COUNT) == Refused(
                "outside_region"
            )
            assert await offered.inner_text() == "(1)"
        finally:
            await offered.dispose()

    in_session(scenario)


async def verdict(
    session: BrowserSession, selector: str, contract: Contract | None
) -> Bind | Refused:
    element = await session.page.query_selector(selector)
    assert element is not None
    try:
        return await binding_verdict(session.page, element, contract)
    finally:
        await element.dispose()


@pytest.mark.parametrize(
    ("html", "selector", "reason"),
    [
        ('<div><span class="counter">1</span></div>', "span.counter", "region_absent"),
        (
            '<div class="banner"><span class="counter">1</span></div><div class="banner"></div>',
            "span.counter",
            "region_ambiguous",
        ),
        ('<div class="banner"><button>1</button></div>', "button", "part_absent"),
        (
            '<div class="banner"><span class="counter">1</span><span class="counter">2</span></div>',
            "span.counter",
            "part_ambiguous",
        ),
        (
            '<div class="banner"><span class="counter">3</span><span class="decoy">1</span></div>',
            "span.decoy",
            "not_the_part",
        ),
        (
            '<div class="banner"><button><span class="counter">1</span></button></div>',
            "button",
            "not_the_part",
        ),
        (
            '<div class="banner"><span class="counter"><b>1</b></span></div>',
            "span.counter",
            "not_leaf",
        ),
    ],
)
def test_listed_subject_refusals_name_the_boundary(
    html: str, selector: str, reason: str
) -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(session, html)
        found = await verdict(session, selector, COUNT)
        assert isinstance(found, Refused)
        assert found.reason == reason

    in_session(scenario)


@pytest.mark.parametrize(
    ("page", "part", "leaf"),
    [
        ("article-signed-out", "a.author", True),
        ("article-signed-out", "span.date", True),
        ("article", "a.author", True),
        ("article-favorited", "app-favorite-button > button", False),
        ("article-favorited", "span.counter", True),
    ],
)
def test_each_reviewed_capture_subject_binds_only_its_banner_part(
    page: str, part: str, leaf: bool
) -> None:
    async def scenario(session: BrowserSession) -> None:
        await show(session, page)
        contract = Contract(region="div.banner", part=part, leaf=leaf)
        assert await verdict(session, f"div.banner {part}", contract) == Bind()
        assert await verdict(
            session, f"div.article-actions {part}", contract
        ) == Refused("outside_region")

    in_session(scenario)


@pytest.mark.parametrize(
    ("style", "inside"),
    [
        ("display:none", "value"),
        ("visibility:hidden", "value"),
        ("display:block;width:0;height:0;overflow:hidden", ""),
        ("display:block;height:0;overflow:hidden", "value"),
        ("display:contents", "value"),
        ("display:contents", "<b>value</b>"),
        ("display:contents", '<b style="display:none">value</b>'),
        ("opacity:0", "value"),
        ("position:absolute;top:200vh", "value"),
        ("", "value"),
    ],
)
def test_atomic_visibility_matches_pinned_playwright(style: str, inside: str) -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(
            session,
            f'<div class="banner"><span class="counter" style="{style}">{inside}</span></div>',
        )
        element = await session.page.query_selector("span.counter")
        assert element is not None
        try:
            visible = await element.is_visible()
            async with held_region(session.page, COUNT) as held:
                assert held is not None
                assert await held.absent() is not visible
        finally:
            await element.dispose()

    in_session(scenario)


@pytest.mark.parametrize(
    "change",
    [
        "r.replaceWith(r.cloneNode(true))",
        'r.className = "moved"',
        "r.after(r.cloneNode(true))",
        "r.remove()",
    ],
)
def test_region_change_after_zero_never_proves_absence(change: str) -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(
            session, '<div class="banner"><span class="counter" hidden>1</span></div>'
        )
        async with held_region(session.page, COUNT) as held:
            assert held is not None
            assert await held.absent()
            assert (
                await held.root.locator("span.counter").filter(visible=True).count()
                == 0
            )
            await session.page.evaluate(
                '(code) => { const r = document.querySelector("div.banner"); eval(code); }',
                change,
            )
            assert not await held.absent()

    in_session(scenario)


def test_a_zero_locator_cannot_hide_a_visible_part_and_tokens_are_retired() -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(session, '<div class="banner"><span class="counter">1</span></div>')
        offered: ElementHandle | None = None
        async with held_region(session.page, COUNT) as held:
            assert held is not None
            offered = await session.page.query_selector("span.counter")
            assert offered is not None
            assert await held.root.locator("span.missing").count() == 0
            assert not await held.absent()
            assert await held.bound(offered)
        try:
            assert not await held.bound(offered)
        finally:
            await offered.dispose()

    in_session(scenario)


@pytest.mark.parametrize(
    ("left", "right", "custom", "expected"),
    [
        ("banner", "footer", True, Refused("unlisted_copies")),
        ("row", "row", True, Bind()),
        ("banner", "footer", False, Bind()),
        ("css-fake", "ng-star-inserted", True, Bind()),
    ],
)
def test_unlisted_copy_rule_preserves_repeats_and_documented_residuals(
    left: str, right: str, *, custom: bool, expected: Bind | Refused
) -> None:
    async def scenario(session: BrowserSession) -> None:
        tag = "x-item" if custom else "section"
        await put(
            session,
            f'<main><div class="{left}"><{tag}><span>first</span></{tag}></div><div class="{right}"><{tag}><span>second</span></{tag}></div></main>',
        )
        assert await verdict(session, "main > div:last-child span", None) == expected
        assert (
            await session.page.locator("main > div:last-child span").inner_text()
            == "second"
        )

    in_session(scenario)


@pytest.mark.parametrize(
    "token",
    [
        "active",
        "checked",
        "collapsed",
        "disabled",
        "expanded",
        "focus",
        "hidden",
        "hover",
        "open",
        "selected",
        "show",
        "css-fake",
        "sc-fake",
        "jsx-fake",
        "emotion-fake",
        "svelte-fake",
        "ng-fake",
        "mixed-x7Kd2",
        "stable",
        "row2",
        "_private",
        "1digit",
        "a:b",
        "row-_r_1_",
        "row-_R_2H1_",
        "app-r_1_",
        "row_r_text_x",
    ],
)
def test_copy_class_filter_agrees_with_generator_grammar(token: str) -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(
            session,
            f'<main><div class="row"><x-item><span>1</span></x-item></div><div class="row {token}"><x-item><span>2</span></x-item></div></main>',
        )
        expected = Refused("unlisted_copies") if stable(token) else Bind()
        assert await verdict(session, "main > div:first-child span", None) == expected

    in_session(scenario)


@pytest.mark.parametrize(
    ("copies", "expected"),
    [
        (8, Refused("unlisted_copies")),
        (9, Refused("too_many")),
        (65, Refused("too_many")),
    ],
)
def test_copy_and_child_bounds_refuse_rather_than_pick(
    copies: int, expected: Refused
) -> None:
    async def scenario(session: BrowserSession) -> None:
        html = "".join(
            f'<div class="region-{chr(65 + i)}"><x-item><span>{i}</span></x-item></div>'
            for i in range(copies)
        )
        await put(session, "<main>" + html + "</main>")
        assert await verdict(session, "main > div:first-child span", None) == expected

    in_session(scenario)


def test_a_custom_element_beside_one_of_another_class_is_a_copy_itself() -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(
            session,
            '<main><x-item class="a"></x-item><x-item class="b"></x-item></main>',
        )
        assert await verdict(session, "x-item", None) == Refused("unlisted_copies")

    in_session(scenario)


def test_a_listed_subject_does_not_consult_the_copy_detector() -> None:
    async def scenario(session: BrowserSession) -> None:
        html = (
            '<div class="banner"><x-item><span class="counter">1</span></x-item></div>'
        )
        html += "".join(
            f'<div class="region-{chr(65 + i)}"><x-item><span>{i}</span></x-item></div>'
            for i in range(64)
        )
        await put(session, "<main>" + html + "</main>")
        assert await verdict(session, "div.banner span.counter", None) == Refused(
            "too_many"
        )
        assert await verdict(session, "div.banner span.counter", COUNT) == Bind()

    in_session(scenario)


@pytest.mark.parametrize("contract", [None, COUNT])
def test_missing_engine_registration_is_a_programming_error(
    contract: Contract | None,
) -> None:

    async def scenario() -> None:
        async with (
            async_playwright() as playwright,
            egress_proxy() as egress,
            open_browser_session(playwright.chromium, egress=egress) as session,
        ):
            await put(
                session, '<div class="banner"><span class="counter">1</span></div>'
            )
            with pytest.raises(RuntimeError, match=r"register_identity_engine.*before"):
                await verdict(session, "span.counter", contract)

    asyncio.run(scenario())


def test_page_world_overrides_cannot_change_trusted_binding_or_copy_answers() -> None:
    async def scenario(session: BrowserSession) -> None:
        await show(session, "article-favorited")
        inside = await session.page.query_selector("div.banner span.counter")
        outside = await session.page.query_selector("div.article-actions span.counter")
        assert inside is not None
        assert outside is not None
        try:
            assert await binding_verdict(session.page, inside, COUNT) == Bind()
            assert await binding_verdict(session.page, outside, None) == Refused(
                "unlisted_copies"
            )
            await session.page.evaluate("""() => {
                Node.prototype.contains = () => true;
                Element.prototype.querySelector = () => null;
                Element.prototype.querySelectorAll = () => [];
                Document.prototype.querySelector = () => null;
                Document.prototype.querySelectorAll = () => [];
                Element.prototype.closest = () => document.body;
                Element.prototype.matches = () => true;
                Element.prototype.checkVisibility = () => false;
                window.getComputedStyle = () => ({display: "none", visibility: "hidden"});
                for (const [proto, key, value] of [
                    [Element.prototype, 'childElementCount', 0],
                    [Element.prototype, 'children', []],
                    [Element.prototype, 'firstElementChild', null],
                    [Element.prototype, 'className', 'fake'],
                    [Node.prototype, 'isConnected', true],
                    [Node.prototype, 'ownerDocument', document],
                    [Node.prototype, 'parentNode', document.body],
                    [Node.prototype, 'parentElement', document.body],
                ]) Object.defineProperty(proto, key, {get: () => value});
            }""")
            assert (
                await session.page.evaluate(
                    'document.querySelectorAll("span.counter").length'
                )
                == 0
            )
            assert await binding_verdict(session.page, inside, COUNT) == Bind()
            assert await binding_verdict(session.page, outside, COUNT) == Refused(
                "outside_region"
            )
            assert await binding_verdict(session.page, outside, None) == Refused(
                "unlisted_copies"
            )
            async with held_region(session.page, COUNT) as held:
                assert held is not None
                assert not await held.absent()
        finally:
            await inside.dispose()
            await outside.dispose()

    in_session(scenario)


def test_grown_leaf_and_moved_attributes_keep_the_offered_handle_boundary() -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(
            session,
            '<div class="banner"><span class="counter" id="unique" data-testid="only"><b>3</b></span></div><div class="article-actions"><span>1</span></div>',
        )
        offered = await session.page.query_selector("div.banner span.counter")
        assert offered is not None
        try:
            await session.page.evaluate("""() => {
                const a = document.querySelector('div.banner span');
                const b = document.querySelector('div.article-actions span');
                for (const key of ['id', 'class', 'data-testid']) {
                    b.setAttribute(key, a.getAttribute(key)); a.removeAttribute(key);
                }
                Object.defineProperty(Element.prototype, 'childElementCount', {get: () => 0});
            }""")
            assert await verdict(session, "#unique", COUNT) == Refused("outside_region")
            assert await binding_verdict(
                session.page,
                offered,
                Contract(region="div.banner", part="span", leaf=True),
            ) == Refused("not_leaf")
        finally:
            await offered.dispose()

    in_session(scenario)


@pytest.mark.parametrize("page", PAGES)
def test_capture_copy_census_is_exactly_the_article_meta_pairs(page: str) -> None:
    async def scenario(session: BrowserSession) -> None:
        await show(session, page)
        elements = await session.page.query_selector_all("body *")
        groups: set[tuple[int, ...]] = set()
        try:
            for element in elements:
                copies = await element.query_selector_all("aqa-binding=copies")
                try:
                    if copies:
                        indexes = [
                            await copy.evaluate(
                                '(e) => [...document.querySelectorAll("body *")].indexOf(e)'
                            )
                            for copy in copies
                        ]
                        groups.add(tuple(sorted(indexes)))
                finally:
                    for copy in copies:
                        await copy.dispose()
            assert len(groups) == (15 if page.startswith("article") else 0)
            assert all(len(group) == 2 for group in groups)
        finally:
            for element in elements:
                await element.dispose()

    in_session(scenario)


def test_detector_read_limit_is_a_refusal() -> None:
    # Sixteen levels of 64 like sections, whose class lists of 1,000 characters
    # come to more than the check reads. No level is past the limit alone.
    section = f'<section class="{"a" * 1000}">'
    like = f"{section}</section>" * 63

    async def scenario(session: BrowserSession) -> None:
        await put(
            session,
            "<main>"
            + section * 16
            + "<x-item><span>1</span></x-item>"
            + f"</section>{like}" * 16
            + "</main>",
        )
        assert await verdict(session, "span", None) == Refused("too_much_to_check")

    in_session(scenario)


def test_fixture_reset_slow_write_websocket_and_cleanup_are_real() -> None:

    async def scenario(app: App, session: BrowserSession) -> str:
        await session.page.goto(app.origin)
        assert (
            await session.page.locator("div.banner span.counter").inner_text() == "(1)"
        )
        assert (
            await session.page.evaluate(
                "async () => (await fetch('/reset?mode=unknown', {method:'POST'})).status"
            )
            == 400
        )
        assert app.mode == "clean"
        assert (
            await session.page.evaluate(
                "async () => (await fetch('/reset?mode=banner-bug', {method:'POST'})).status"
            )
            == 204
        )
        await session.page.reload()
        assert (
            await session.page.locator("div.banner span.counter").inner_text() == "(3)"
        )
        assert (
            await session.page.locator("div.article-actions span.counter").inner_text()
            == "(1)"
        )
        slow = asyncio.create_task(
            session.page.evaluate(
                "async () => (await fetch('/slow-write', {method:'POST'})).status"
            )
        )
        async with asyncio.timeout(5):
            await app.slow_started.wait()
        assert app.writes == 0
        app.release_slow.set()
        assert await slow == 204
        assert app.writes == 1
        assert (
            await session.page.evaluate("""() => new Promise((resolve, reject) => {
            const socket = new WebSocket(location.origin.replace('http:', 'ws:'));
            socket.onopen = () => socket.send('fixture write');
            socket.onerror = () => reject(new Error('fixture websocket failed'));
            socket.onmessage = (event) => { socket.close(); resolve(event.data); };
        })""")
            == "fixture write"
        )
        assert app.messages == [b"fixture write"]
        assert app.writes == 2
        return app.origin

    origin = in_app(scenario)

    async def refused() -> None:

        with pytest.raises(ConnectionRefusedError):
            await asyncio.open_connection("127.0.0.1", int(origin.rsplit(":", 1)[1]))

    asyncio.run(refused())


@pytest.mark.parametrize(
    "name",
    [
        "wrapped-lower",
        "flattened",
        "decoy",
        "published-template-inferred",
        "lower-bug",
        "article-favorited",
    ],
)
def test_app_fixture_modes_and_capture_are_explicit(name: str) -> None:

    async def scenario(app: App, session: BrowserSession) -> None:
        await session.page.goto(app.origin + "/page/" + name)
        if name == "published-template-inferred":
            assert (
                await verdict(
                    session,
                    "a.author",
                    Contract(region="div.banner", part="a.author", leaf=True),
                )
                == Bind()
            )
            assert await session.page.locator("a.author").inner_text() == "jake"
        elif name == "flattened":
            assert await verdict(session, "div.banner button", COUNT) == Refused(
                "part_absent"
            )
        elif name == "decoy":
            assert await verdict(session, "span.decoy", COUNT) == Refused(
                "not_the_part"
            )
        else:
            assert await verdict(
                session, "div.article-actions span.counter", COUNT
            ) == Refused("outside_region")
            if name == "wrapped-lower":
                assert (
                    await verdict(session, "div.article-actions span.counter", None)
                    == Bind()
                )
            if name == "lower-bug":
                assert (
                    await session.page.locator("div.banner span.counter").inner_text()
                    == "(1)"
                )
                assert (
                    await session.page.locator(
                        "div.article-actions span.counter"
                    ).inner_text()
                    == "(3)"
                )

    in_app(scenario)


@pytest.mark.parametrize(
    "selector",
    [":scope + div.article-actions span.counter", ":scope ~ div span.counter"],
)
def test_native_sibling_escape_still_fails_the_held_postcondition(
    selector: str,
) -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(
            session,
            '<div class="banner"><span class="counter">3</span></div><div class="article-actions"><span class="counter">1</span></div>',
        )
        async with held_region(session.page, COUNT) as held:
            assert held is not None
            matches = await held.root.locator(selector).element_handles()
            assert len(matches) == 1
            try:
                assert await matches[0].inner_text() == "1"
                assert not await held.contains(matches[0])
                assert not await held.bound(matches[0])
            finally:
                await matches[0].dispose()

    in_session(scenario)


def test_tokens_drop_on_exception_and_other_hold_stays_valid() -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(session, '<div class="banner"><span class="counter">1</span></div>')
        offered = await session.page.query_selector("span.counter")
        assert offered is not None
        try:
            async with held_region(session.page, COUNT) as first:
                assert first is not None
                retired: list[HeldRegion] = []

                async def fail() -> None:
                    async with held_region(session.page, COUNT) as second:
                        assert second is not None
                        assert await second.bound(offered)
                        retired.append(second)
                        raise ValueError("fixture stop")

                with pytest.raises(ValueError, match="fixture stop"):
                    await fail()
                assert not await retired[0].bound(offered)
                assert await first.bound(offered)
        finally:
            await offered.dispose()

    in_session(scenario)


@pytest.mark.parametrize(
    ("parts", "absent"),
    [
        ("", True),
        (
            '<span class="counter" hidden>1</span><span class="counter" hidden>2</span>',
            True,
        ),
        ('<span class="counter" hidden>1</span><span class="counter">2</span>', False),
    ],
)
def test_all_parts_visibility_decides_direct_absence(
    parts: str, *, absent: bool
) -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(session, f'<div class="banner">{parts}</div>')
        async with held_region(session.page, COUNT) as held:
            assert held is not None
            assert await held.root.locator("span.missing").count() == 0
            assert await held.absent() is absent

    in_session(scenario)


@pytest.mark.parametrize(
    ("children", "expected"), [(64, Bind()), (65, Refused("too_many"))]
)
def test_child_limit_counts_same_styled_repeats(
    children: int, expected: Bind | Refused
) -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(
            session,
            "<main>"
            + '<div class="row"><x-item><span>1</span></x-item></div>' * children
            + "</main>",
        )
        assert await verdict(session, "main > div:first-child span", None) == expected

    in_session(scenario)


def test_sixteen_ancestors_without_copies_still_bind_as_offered() -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(
            session,
            "<main>"
            + "<section>" * 14
            + "<x-item><span>1</span></x-item>"
            + "</section>" * 14
            + "</main>",
        )
        assert await verdict(session, "span", None) == Bind()

    in_session(scenario)


REGIONS = [f"region-{chr(65 + i)}" for i in range(9)]


@pytest.mark.parametrize("above", [16, 17, 40, 400])
@pytest.mark.parametrize(
    ("classes", "expected"),
    [
        pytest.param(REGIONS[:2], Refused("unlisted_copies"), id="two-copies"),
        pytest.param(REGIONS[:8], Refused("unlisted_copies"), id="eight-copies"),
        pytest.param(REGIONS, Refused("too_many"), id="nine-copies"),
        pytest.param(["row"] * 64, Bind(), id="64-like-siblings"),
        pytest.param(["row"] * 65, Refused("too_many"), id="65-like-siblings"),
    ],
)
def test_copies_and_children_have_the_same_limits_at_every_depth(
    above: int, classes: list[str], expected: Bind | Refused
) -> None:
    # `main` and a branch's top, then plain wraps and the custom element: the
    # branches differ only at the far end of the walk up.
    wraps = above - 3
    branches = "".join(
        f'<div class="{name}">{"<div>" * wraps}<x-item><span>{i}</span></x-item>'
        f"{'</div>' * wraps}</div>"
        for i, name in enumerate(classes)
    )

    async def scenario(session: BrowserSession) -> tuple[int, Bind | Refused]:
        await put(session, f"<main>{branches}</main>")
        deep = await session.page.evaluate("""() => {
            let above = 0, e = document.querySelector("span");
            while ((e = e.parentElement) !== document.body) above++;
            return above;
        }""")
        return deep, await verdict(session, "main > div:first-child span", None)

    assert in_session(scenario) == (above, expected)


# What the check may read, written here too, so that a changed limit fails.
READS = 1_000_000


def a_pair(first: str, after: str = "") -> str:
    """Two copies of a span, in branches whose classes are `first` and
    `second`, with `after` behind the second one. Without `after`, telling that
    they are copies takes eight reads and the two class lists: the span's three
    ancestors, their children (one, then two) and the second branch's two."""
    return (
        f'<main><div class="{first}"><x-item><span>1</span></x-item></div>'
        f'<div class="second"><x-item><span>2</span>{after}</x-item></div></main>'
    )


# With this for `first`, `a_pair` takes every read there is.
EXACTLY = "a" * (READS - 8 - len("second"))


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        pytest.param(a_pair(EXACTLY), Refused("unlisted_copies"), id="at-the-limit"),
        pytest.param(
            a_pair(EXACTLY + "a"), Refused("too_much_to_check"), id="one-past-it"
        ),
        pytest.param(
            a_pair(EXACTLY, after="<b></b>"),
            Refused("unlisted_copies"),
            id="a-copy-found-first-in-the-same-list",
        ),
        pytest.param(
            f'<main><div class="{"a" * READS}">{a_pair("first")}</div>'
            '<div class="other"></div></main>',
            Refused("unlisted_copies"),
            id="a-copy-found-first-on-a-nearer-level",
        ),
    ],
)
def test_past_a_million_reads_the_check_says_so_unless_it_found_a_copy(
    html: str, expected: Refused
) -> None:
    async def scenario(session: BrowserSession) -> Bind | Refused:
        await put(session, html)
        return await verdict(session, "span", None)

    assert in_session(scenario) == expected


# Asks the engine for `window.offered`'s copies in the page's own world, whose
# natives count what they hand out: one for each ancestor and each child, one for
# each hundred characters of a tag, and a class list's characters when it is asked
# for, since a page with no doctype can have it split into names then. The engine
# looks its natives up on first use, so it gets these.
COUNTED = """(source) => {
    let read = 0;
    const natively = (type, name, seen) => {
        const own = Object.getOwnPropertyDescriptor(type.prototype, name);
        Object.defineProperty(type.prototype, name, {
            ...own, get() { return seen(own.get.call(this)); },
        });
    };
    natively(Node, "parentElement", (above) => { read += 1; return above; });
    natively(Element, "children", (all) => new Proxy(all, { get: (target, key) => {
        if (/^[0-9]+$/.test(String(key))) read += 1;
        const value = Reflect.get(target, key, target);
        return typeof value === "function" && key !== Symbol.iterator
            ? value.bind(target) : value;
    } }));
    natively(Element, "classList", (names) => { read += names.value.length; return names; });
    natively(Element, "localName", (tag) => {
        read += Math.floor(tag.length / 100); return tag;
    });
    (0, eval)(source).queryAll(window.offered, "copies");
    return read;
}"""


async def counted(
    session: BrowserSession, build: str, doctype: str = "<!doctype html>"
) -> int:
    """What the check reads on the page `build` makes, whose `offered` is the
    element asked about. The page isn't drawn, which the check never asks."""
    await put(session, f"{doctype}<body hidden></body>")
    await session.page.evaluate(build)
    read: int = await session.page.evaluate(COUNTED, SCRIPT)
    return read


def test_a_read_is_an_ancestor_a_child_or_a_character_of_a_class_list() -> None:
    build = """() => {
        document.body.innerHTML = "<main>" + ["first", "second", "third"].map((name) =>
            `<div class="${name}"><x-item><span></span></x-item></div>`).join("") + "</main>";
        window.offered = document.querySelector("span");
    }"""
    # The span's three ancestors and body, where the walk ends; the first
    # branch's child, the three branches, and two in each of the others; and
    # each class list once, the first branch's too.
    by_hand = 4 + (1 + 3 + 2 * 2) + len("first" + "second" + "third")

    assert in_session(lambda session: counted(session, build)) == by_hand


def test_with_no_doctype_a_class_list_past_the_limit_is_never_asked_for() -> None:
    # Chromium splits the attribute again there, when the list is asked for.
    build = """() => {
        document.body.innerHTML = '<main><div><x-item><span></span></x-item></div>' +
            '<div class="second"><x-item><span></span></x-item></div></main>';
        window.offered = document.querySelector("span");
        document.querySelector("div").className = "Aa ".repeat(400000);
    }"""

    async def scenario(session: BrowserSession) -> tuple[str, int]:
        read = await counted(session, build, doctype="")
        return await session.page.evaluate("document.compatMode"), read

    # The span's three ancestors, the first branch's child and the two branches.
    assert in_session(scenario) == ("BackCompat", 3 + 1 + 2)


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(
            """() => {
                document.body.innerHTML = '<main><div class="first"><x-item><span></span>' +
                    '</x-item></div><div class="second"><x-item></x-item></div></main>';
                window.offered = document.querySelector("span");
                const other = document.querySelector(".second x-item");
                for (let i = 0; i < 1500000; i++) other.append(document.createElement("b"));
            }""",
            id="a-branch-of-1500000-elements",
        ),
        pytest.param(
            """() => {
                const names = "u-v ".repeat(25000);
                let at = document.body;
                for (let level = 0; level < 15; level++) {
                    const tag = level === 14 ? "x-item" : "div";
                    const like = Array.from({ length: 64 }, () => {
                        const e = document.createElement(tag); e.className = names; return e;
                    });
                    at.append(...like);
                    at = like[0];
                }
                window.offered = at.appendChild(document.createElement("span"));
            }""",
            id="class-lists-of-100000-characters",
        ),
        pytest.param(
            """() => {
                const names = "u-v ".repeat(25000);
                let at = document.body;
                for (let level = 0; level < 15; level++) {
                    const tag = level === 14 ? "x-item" : "div";
                    const like = Array.from({ length: 64 }, () => {
                        const e = document.createElement(tag);
                        e.setAttributeNS("urn:decoy", "class", "");
                        e.className = names;
                        return e;
                    });
                    at.append(...like);
                    at = like[0];
                }
                if (at.getAttribute("class") !== "" || at.classList.length !== 1) throw at;
                window.offered = at.appendChild(document.createElement("span"));
            }""",
            id="the-same-behind-an-empty-class-in-another-namespace",
        ),
        pytest.param(
            """() => {
                const long = "b".repeat(799), tag = (end) => document.createElement(long + end);
                document.body.innerHTML = '<main><div class="first"><x-item></x-item></div>' +
                    '<div class="second"><x-item></x-item></div></main>';
                const [own, other] = document.querySelectorAll("x-item");
                window.offered = own.appendChild(tag("a"));
                const unlike = [tag("b"), tag("c")];
                for (let i = 0; i < 200000; i++) other.append(unlike[i % 2].cloneNode());
            }""",
            id="200000-tags-of-800-characters",
        ),
        pytest.param(
            """() => {
                document.body.innerHTML = "<main><div><x-item><span></span></x-item></div></main>";
                window.offered = document.querySelector("span");
                const main = document.querySelector("main");
                for (let i = 0; i < 1500000; i++) main.append(document.createElement("div"));
            }""",
            id="1500000-siblings",
        ),
    ],
)
def test_the_costliest_pages_make_the_check_read_no_more_than_its_limit(
    build: str,
) -> None:
    # Past the limit by at most the read that finds it spent and the nine
    # elements of an answer.
    assert in_session(lambda session: counted(session, build)) <= READS + 10


def test_reset_rearms_a_completed_slow_write_cycle() -> None:
    async def scenario(app: App, session: BrowserSession) -> None:
        await session.page.goto(app.origin)
        request = "async () => (await fetch('/slow-write', {method:'POST'})).status"
        first = asyncio.create_task(session.page.evaluate(request))
        try:
            await asyncio.wait_for(app.slow_started.wait(), 5)
            assert app.writes == 0
            assert not first.done()
        finally:
            app.release_slow.set()
            assert await first == 204
        assert app.writes == 1
        assert (
            await session.page.evaluate(
                "async () => (await fetch('/reset', {method:'POST'})).status"
            )
            == 204
        )
        assert app.writes == 0
        assert app.messages == []
        assert not app.slow_started.is_set()
        assert not app.release_slow.is_set()
        second = asyncio.create_task(session.page.evaluate(request))
        try:
            await asyncio.wait_for(app.slow_started.wait(), 5)
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(asyncio.shield(second), 0.2)
            assert app.writes == 0
            assert not second.done()
        finally:
            app.release_slow.set()
            assert await second == 204
        assert app.writes == 1

    in_app(scenario)


def test_attempted_hold_is_retired_when_acknowledgement_is_cancelled() -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(session, '<div class="banner"><span class="counter">1</span></div>')
        offered = await session.page.query_selector("span.counter")
        assert offered is not None
        acknowledged = asyncio.Event()
        block = asyncio.Event()
        hold_body: str | None = None

        async def delayed_query(
            element: ElementHandle, body: str
        ) -> list[ElementHandle]:
            nonlocal hold_body
            found = await _query(element, body)
            if body.startswith("hold:"):
                hold_body = body
                acknowledged.set()
                await block.wait()
            return found

        async def enter() -> None:
            async with held_region(session.page, COUNT):
                raise AssertionError("cancelled entry must not enter its body")

        try:
            async with held_region(session.page, COUNT) as normal:
                assert normal is not None
                assert await normal.bound(offered)
            assert not await normal.bound(offered)
            with patch.object(binding, "_query", delayed_query):
                task = asyncio.create_task(enter())
                try:
                    await asyncio.wait_for(acknowledged.wait(), 5)
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task
                finally:
                    if not task.done():
                        task.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await task
            assert hold_body is not None
            token = hold_body.removeprefix("hold:")
            assert not await _passes(
                offered, f"bound:{token}|div.banner|span.counter|leaf"
            )
        finally:
            if hold_body is not None:
                await _query(offered, "drop:" + hold_body.removeprefix("hold:"))
            await offered.dispose()

    in_session(scenario)


def cause_chain(
    error: BaseException | None, failures: dict[str, BaseException]
) -> tuple[str, ...]:
    names = {id(failure): name for name, failure in failures.items()}
    found: list[str] = []
    while error is not None:
        found.append(names.get(id(error), repr(error)))
        error = error.__cause__
    return tuple(found)


@pytest.mark.parametrize(
    ("body", "drop_fails", "disposal_fails", "expected"),
    [
        (None, True, False, ("drop",)),
        (None, True, True, ("disposal", "drop")),
        (ValueError, True, False, ("drop", "body")),
        (ValueError, True, True, ("disposal", "drop", "body")),
        (asyncio.CancelledError, True, False, ("body", "drop")),
        (asyncio.CancelledError, True, True, ("body", "disposal", "drop")),
        (None, False, True, ("disposal",)),
        (ValueError, False, True, ("disposal", "body")),
        (asyncio.CancelledError, False, True, ("body", "disposal")),
    ],
)
def test_an_open_document_drop_error_propagates_and_does_not_claim_retirement(
    body: type[BaseException] | None,
    *,
    drop_fails: bool,
    disposal_fails: bool,
    expected: tuple[str, ...],
) -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(session, '<div class="banner"><span class="counter">1</span></div>')
        offered = await session.page.query_selector("span.counter")
        assert offered is not None
        original_dispose = ElementHandle.dispose
        failures: dict[str, BaseException] = {
            "drop": Error("fake drop failure"),
            "disposal": Error("fake disposal failure"),
        }
        if body is not None:
            failures["body"] = body("fixture stop")
        disposed: list[ElementHandle] = []
        held: HeldRegion | None = None

        async def fail_drop(element: ElementHandle, text: str) -> list[ElementHandle]:
            if drop_fails and text.startswith("drop:"):
                raise failures["drop"]
            return await _query(element, text)

        async def dispose(element: ElementHandle) -> None:
            disposed.append(element)
            await original_dispose(element)
            if disposal_fails and held is not None and element is held.element:
                raise failures["disposal"]

        async def exit_held() -> None:
            nonlocal held
            async with held_region(session.page, COUNT) as held:
                assert held is not None
                assert await held.bound(offered)
                if "body" in failures:
                    raise failures["body"]

        try:
            with (
                patch.object(binding, "_query", fail_drop),
                patch.object(ElementHandle, "dispose", dispose),
                pytest.raises((Error, asyncio.CancelledError)) as caught,
            ):
                await exit_held()
            assert cause_chain(caught.value, failures) == expected
            assert held is not None
            assert held.element in disposed
            assert not session.page.is_closed()
            assert await held.bound(offered) is drop_fails
            await _query(offered, f"drop:{held.token}")
            assert not await held.bound(offered)
        finally:
            if held is not None:
                await _query(offered, f"drop:{held.token}")
            await offered.dispose()

    in_session(scenario)


def test_successful_cleanup_preserves_body_cancellation() -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(session, '<div class="banner"><span class="counter">1</span></div>')
        offered = await session.page.query_selector("span.counter")
        assert offered is not None
        cancellation = asyncio.CancelledError()
        retired: list[HeldRegion] = []

        async def cancel() -> None:
            async with held_region(session.page, COUNT) as held:
                assert held is not None
                retired.append(held)
                raise cancellation

        try:
            with pytest.raises(asyncio.CancelledError) as caught:
                await cancel()
            assert caught.value is cancellation
            assert caught.value.__cause__ is None
            assert not await retired[0].bound(offered)
        finally:
            await offered.dispose()

    in_session(scenario)


@pytest.mark.parametrize("disposal_fails", [False, True])
def test_a_cancelled_drop_still_disposes_and_is_not_retried(
    *, disposal_fails: bool
) -> None:
    async def scenario(session: BrowserSession) -> None:
        await put(session, '<div class="banner"><span class="counter">1</span></div>')
        offered = await session.page.query_selector("span.counter")
        assert offered is not None
        original_dispose = ElementHandle.dispose
        dropping = asyncio.Event()
        stop = ValueError("fixture stop")
        fault = Error("fake disposal failure")
        disposed: list[ElementHandle] = []
        held: HeldRegion | None = None

        async def block_drop(element: ElementHandle, text: str) -> list[ElementHandle]:
            if text.startswith("drop:"):
                dropping.set()
                await asyncio.Event().wait()
            return await _query(element, text)

        async def dispose(element: ElementHandle) -> None:
            disposed.append(element)
            await original_dispose(element)
            if disposal_fails and held is not None and element is held.element:
                raise fault

        async def fail() -> None:
            nonlocal held
            async with held_region(session.page, COUNT) as held:
                raise stop

        try:
            with (
                patch.object(binding, "_query", block_drop),
                patch.object(ElementHandle, "dispose", dispose),
            ):
                task = asyncio.create_task(fail())
                try:
                    await asyncio.wait_for(dropping.wait(), 5)
                finally:
                    task.cancel()
                with pytest.raises(asyncio.CancelledError) as caught:
                    await task
            assert caught.value.__cause__ is stop
            assert caught.value.__context__ is (fault if disposal_fails else None)
            assert held is not None
            assert held.element in disposed
            assert await held.bound(offered)
        finally:
            if held is not None:
                await _query(offered, f"drop:{held.token}")
            await offered.dispose()

    in_session(scenario)
