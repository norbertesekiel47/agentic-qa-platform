"""Per-case toggle checks for the benchmark pilot (ADR-0023).

Runs inside the checks image (checks.Dockerfile) on the app's Compose network;
bench/harness/toggle.py starts it. Each check starts from a reset app, drives
it, and reports whether its case's planted change is there ("planted") or not
("clean"). A check recognises both states exactly: anything else is an error,
never "clean". These checks only prove that a flag switches its change. They
are not the benchmark's oracle, and the system under test never runs them.

A Medusa check gets a MedusaSession (medusa_session.py) and lives by two rules:
- Read a state only after the page has settled: `session.settle(page)`, or
  `session.open_store(page)` and `session.open_product(page, handle)`, which open
  a page and settle it.
- Never let a caught timeout decide. A wait that runs out is an error, because a
  stalled browser would otherwise report "planted". conduit-bug-007,
  conduit-bug-017 and conduit-bug-021 do catch one; don't copy that.

Usage (inside the image):
  python3 toggle_checks.py --list
  python3 toggle_checks.py CASE_ID [CASE_ID ...]
Environment: BENCH_APP_URL (default http://frontend), BENCH_FIXTURE_PASSWORD, the
seeded accounts' public fixture password, and for Medusa BENCH_APP_ORIGIN, the
origin its pages were built for.
Output: one JSON object per line, {"case", "state", "detail"} or {"case", "error"}.
An error is the first line of the exception's text: Playwright lists a failed
request's headers below it, a login token among them.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import medusa_session
from medusa_session import MedusaSession, StoreError
from playwright.sync_api import (
    APIResponse,
    Browser,
    Error,
    Locator,
    Page,
    Playwright,
    Response,
    Route,
    sync_playwright,
)
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from polling import NotSettledError, settled

CLEAN = "clean"
PLANTED = "planted"
BASE = os.environ.get("BENCH_APP_URL", "http://frontend")
# Hit test at the element's center, as DATA_MODEL §7's visible_unoccluded does.
UNOCCLUDED = """el => {
  el.scrollIntoView({block: 'center'});
  const r = el.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return !!hit && (hit === el || el.contains(hit));
}"""


class UnexpectedStateError(Exception):
    pass


@dataclass(frozen=True)
class Observation:
    state: str
    detail: str


def classify(observed: object, clean: object, planted: object) -> Observation:
    """Which state ``observed`` is; raises if it is neither exactly."""
    if observed == clean:
        return Observation(CLEAN, repr(observed))
    if observed == planted:
        return Observation(PLANTED, repr(observed))
    message = f"observed {observed!r}; clean is {clean!r}, planted is {planted!r}"
    raise UnexpectedStateError(message)


def text(page: Page, selector: str) -> str:
    locator = page.locator(selector).first
    locator.wait_for()
    return " ".join(locator.inner_text().split())


def answered[R: (APIResponse, Response)](response: R, status: int, request: str) -> R:
    """The response, once its status is the one that ``request`` should get."""
    if response.status != status:
        raise UnexpectedStateError(f"{request} returned {response.status}")
    return response


class Session:
    """A sandboxed browser plus the app's API, for one run of the checks."""

    def __init__(self, playwright: Playwright, browser: Browser, password: str) -> None:
        self.api = playwright.request.new_context(base_url=BASE)
        self.browser = browser
        self.password = password

    def reset(self) -> None:
        response = self.api.post("/test-api/reset?fixture=seed")
        if response.status != 204:
            raise UnexpectedStateError(f"reset returned {response.status}")

    def token(self, email: str) -> str:
        body = {"user": {"email": email, "password": self.password}}
        response = self.api.post("/api/users/login", data=body)
        token: str = response.json()["user"]["token"]
        return token

    def probe(self, path: str) -> int:
        count: int = self.api.get(path).json()["count"]
        return count

    @contextmanager
    def page(self, email: str | None = None) -> Iterator[Page]:
        """A fresh context and page, signed in as ``email`` when given."""
        context = self.browser.new_context(
            base_url=BASE, viewport={"width": 1280, "height": 800}, timezone_id="UTC"
        )
        if email is not None:
            token = json.dumps(self.token(email))
            context.add_init_script(
                f"window.localStorage.setItem('jwtToken', {token});"
            )
        try:
            yield context.new_page()
        finally:
            context.close()


# A check takes its own app's session: a Session, or a MedusaSession.
Check = Callable[[Any], Observation]
CHECKS: dict[str, Check] = {}


def check(case_id: str) -> Callable[[Check], Check]:
    def register(function: Check) -> Check:
        CHECKS[case_id] = function
        return function

    return register


@check("conduit-bug-001")
def article_date(session: Session) -> Observation:
    with session.page() as page:
        page.goto("/article/testing-without-flakes")
        date = text(page, ".banner .date")
        return classify(date, "January 4, 2026", "January 3, 2026")


@check("conduit-bug-002")
def article_page_errors(session: Session) -> Observation:
    with session.page() as page:
        errors: list[str] = []

        def record(error: Error) -> None:
            errors.append(error.name or "Error")

        page.on("pageerror", record)
        page.goto("/article/testing-without-flakes")
        page.locator(".card-text").first.wait_for()
        page.wait_for_load_state("networkidle")
        return classify(sorted(set(errors)), [], ["TypeError"])


@check("conduit-bug-003")
def favorite_status(session: Session) -> Observation:
    token = session.token("reader@conduit.test")
    response = session.api.post(
        "/api/articles/flaky-tests-are-bugs/favorite",
        headers={"authorization": f"Token {token}"},
    )
    return classify(response.status, 200, 500)


@check("conduit-bug-004")
def articles_saved_per_publish(session: Session) -> Observation:
    with session.page("jake@conduit.test") as page:
        page.goto("/editor")
        page.get_by_placeholder("Article Title").fill("Toggle check")
        page.get_by_placeholder("What's this article about?").fill("A toggle check.")
        page.get_by_placeholder("Write your article (in markdown)").fill("Body.")
        page.get_by_role("button", name="Publish Article").click()
        page.wait_for_url(re.compile(r"/article/"))
        # A duplicate create request can still be in flight after the page has
        # navigated, and "networkidle" has usually fired long before this
        # client-side navigation, so read the count until it stops changing.
        count = settled(lambda: session.probe("/test-api/articles/count?author=jake"))
        return classify(count - 5, 1, 2)


@check("conduit-bug-005")
def header_links_covered(session: Session) -> Observation:
    with session.page("reader@conduit.test") as page:
        page.goto("/")
        nav = page.locator("nav.navbar")
        # Substring names: an icon-font glyph starts each accessible name (qa/REVIEW.md).
        links = [
            nav.get_by_role("link", name=n)
            for n in ("New Article", "Settings", "reader")
        ]
        covered = [not link.evaluate(UNOCCLUDED) for link in links]
        return classify(covered, [False, False, False], [True, True, True])


@check("conduit-bug-006")
def registration_status(session: Session) -> Observation:
    # As the sign-up form sends it: no bio and no picture.
    user = {
        "username": "toggle",
        "email": "toggle@conduit.test",
        "password": session.password,
    }
    response = session.api.post("/api/users", data={"user": user})
    return classify(response.status, 201, 500)


@check("conduit-bug-007")
def page_after_signing_up(session: Session) -> Observation:
    # The registration is answered here, so one that fails on the server (its own
    # case) can't leave the visitor on the form.
    user = {"username": "reader", "email": "reader@conduit.test"}
    user |= {"token": session.token("reader@conduit.test")}
    with session.page() as page:
        page.route(
            "**/api/users", lambda route: route.fulfill(status=201, json={"user": user})
        )
        page.goto("/register")
        page.locator("[name=username]").fill("toggle")
        page.locator("[name=email]").fill("toggle@conduit.test")
        page.locator("[name=password]").fill(session.password)
        page.locator("form button[type=submit]").click()
        # The header shows the new user in either state. The home page follows at
        # once, or never.
        page.locator('nav a[href="/profile/reader"]').wait_for()
        with suppress(PlaywrightTimeoutError):
            page.wait_for_url(f"{BASE}/", timeout=10_000)
        return classify(urlsplit(page.url).path, "/", "/register")


@check("conduit-bug-008")
def bio_after_saving(session: Session) -> Observation:
    headers = {"authorization": f"Token {session.token('jake@conduit.test')}"}
    body = {"user": {"bio": "Toggle check."}}
    answered(session.api.put("/api/user", headers=headers, data=body), 200, "saving")
    saved = session.api.get("/api/user", headers=headers).json()["user"]["bio"]
    return classify(saved, "Toggle check.", "I write about dragons and training.")


@check("conduit-bug-009")
def errors_after_saving_settings(session: Session) -> Observation:
    with session.page("reader@conduit.test") as page:
        errors: list[str] = []

        def record(error: Error) -> None:
            errors.append(error.name or "Error")

        page.on("pageerror", record)
        page.goto("/settings")
        page.locator(".settings-page button[type=submit]").click()
        # The profile page is reached in either state.
        page.wait_for_url(f"{BASE}/profile/reader")
        page.locator(".user-info h4").wait_for()
        page.wait_for_load_state("networkidle")
        return classify(errors, [], ["TypeError"])


@check("conduit-bug-010")
def header_after_renaming(session: Session) -> Observation:
    with session.page("reader@conduit.test") as page:
        page.goto("/settings")
        page.locator("[name=username]").fill("toggle")
        page.locator(".settings-page button[type=submit]").click()
        page.wait_for_url(f"{BASE}/profile/toggle")
        page.locator(".user-info h4").wait_for()
        name = text(page, 'nav a[href^="/profile/"]')
        return classify(name, "toggle", "reader")


@check("conduit-bug-011")
def follow_saved(session: Session) -> Observation:
    headers = {"authorization": f"Token {session.token('reader@conduit.test')}"}
    answer = session.api.post("/api/profiles/anna/follow", headers=headers)
    saved = session.api.get("/api/profiles/anna", headers=headers)
    following = [r.json()["profile"]["following"] for r in (answer, saved)]
    return classify(following, [True, True], [True, False])


@check("conduit-bug-012")
def picture_proportions(session: Session) -> Observation:
    with session.page() as page:
        page.goto("/profile/anna")
        # The box as drawn: offsetWidth leaves out a transform.
        size = page.locator(".user-info .user-img").evaluate(
            "e => { const r = e.getBoundingClientRect(); return [r.width, r.height]; }"
        )
        return classify([round(n) for n in size], [100, 100], [200, 100])


def feed_slugs(session: Session, offset: int) -> list[str]:
    path = f"/api/articles?limit=10&offset={offset}"
    listed = answered(session.api.get(path), 200, "listing articles")
    return [article["slug"] for article in listed.json()["articles"]]


@check("conduit-bug-013")
def second_page_of_articles(session: Session) -> Observation:
    first, second = feed_slugs(session, 0), feed_slugs(session, 10)
    oldest = ["how-to-train-your-dragon-2", "how-to-train-your-dragon"]
    if len(first) != 10:
        raise UnexpectedStateError(f"page 1 lists {len(first)} articles")
    return classify(second, oldest, first)


@check("conduit-bug-014")
def page_numbers_covered(session: Session) -> Observation:
    with session.page() as page:
        page.goto("/?page=2")
        page.wait_for_load_state("networkidle")
        # By class, so a number that moved or became a link is still found.
        numbers = page.locator(".pagination .page-link")
        numbers.first.wait_for()
        covered = [not number.evaluate(UNOCCLUDED) for number in numbers.all()]
        return classify(covered, [False, False], [True, True])


@check("conduit-bug-015")
def tags_on_a_card(session: Session) -> Observation:
    with session.page() as page:
        page.goto("/")
        page.wait_for_load_state("networkidle")
        card = page.locator("app-article-preview", has_text="Writing accessible forms")
        tags = card.locator(".tag-list li")
        tags.first.wait_for()
        shown = [tag.strip() for tag in tags.all_inner_texts()]
        return classify(shown, ["accessibility", "css"], ["accessibility"])


@check("conduit-bug-016")
def tags_after_saving(session: Session) -> Observation:
    headers = {"authorization": f"Token {session.token('anna@conduit.test')}"}
    path = "/api/articles/flaky-tests-are-bugs"
    article = answered(session.api.get(path), 200, "reading").json()["article"]
    # As the editor sends it: the whole form, with the old tag and a new one.
    sent = {key: article[key] for key in ("slug", "title", "description", "body")}
    sent["tagList"] = [*article["tagList"], "toggle"]
    answer = session.api.put(path, headers=headers, data={"article": sent})
    slug = answered(answer, 200, "saving").json()["article"]["slug"]
    saved = answered(session.api.get(f"/api/articles/{slug}"), 200, "reading it back")
    tags = sorted(saved.json()["article"]["tagList"])
    return classify(tags, ["testing", "toggle"], ["toggle"])


@check("conduit-bug-017")
def page_after_deleting(session: Session) -> Observation:
    # The deletion is answered here, so one that fails on the server (its own case)
    # can't leave the author on the article.
    def delete(route: Route) -> None:
        if route.request.method == "DELETE":
            route.fulfill(status=204)
        else:
            route.fallback()

    path = "/article/notes-on-reading-lists"
    with session.page("reader@conduit.test") as page:
        page.route("**/api/articles/notes-on-reading-lists", delete)
        page.goto(path)
        with page.expect_response(lambda answer: answer.request.method == "DELETE"):
            page.locator(".banner button", has_text="Delete Article").click()
        # The home page follows at once, or never.
        with suppress(PlaywrightTimeoutError):
            page.wait_for_url(f"{BASE}/", timeout=10_000)
        return classify(urlsplit(page.url).path, "/", path)


@check("conduit-bug-018")
def deletion_status(session: Session) -> Observation:
    response = session.api.delete(
        "/api/articles/notes-on-reading-lists",
        headers={"authorization": f"Token {session.token('reader@conduit.test')}"},
    )
    return classify(response.status, 204, 500)


@check("conduit-bug-019")
def page_behind_a_popular_tag(session: Session) -> Observation:
    with session.page() as page:
        page.goto("/")
        # By place, so a tag with another label is still found. "dragons" is first in
        # any order: no other tag has three articles.
        page.locator(".sidebar .tag-list a").first.click()
        # Both states leave "/" at once. A click that did nothing is an error.
        page.wait_for_url(lambda url: url != f"{BASE}/", timeout=10_000)
        address = page.url.removeprefix(BASE)
        return classify(address, "/tag/dragons", "/?tag=dragons")


@check("conduit-bug-020")
def comment_deletion_status(session: Session) -> Observation:
    path = "/api/articles/testing-without-flakes/comments"
    listed = answered(session.api.get(path), 200, "listing comments")
    response = session.api.delete(
        f"{path}/{listed.json()['comments'][0]['id']}",
        headers={"authorization": f"Token {session.token('reader@conduit.test')}"},
    )
    left = session.probe("/test-api/comments/count?article=testing-without-flakes")
    # A comment left behind is an error in either state.
    return classify((response.status, left), (204, 0), (500, 0))


@check("conduit-bug-021")
def comments_after_deleting(session: Session) -> Observation:
    with session.page("reader@conduit.test") as page:
        # The deletion is answered here, so one that fails on the server (its own case)
        # can't leave the comment on the page.
        page.route(
            "**/api/articles/testing-without-flakes/comments/*",
            lambda route: route.fulfill(status=204),
        )
        page.goto("/article/testing-without-flakes")
        with page.expect_response(lambda answer: answer.request.method == "DELETE"):
            # By place, so a control of another kind is still found.
            page.locator(".mod-options > *").click()
        comments = page.locator(".comment-list app-article-comment")
        # The comment goes at once, or never.
        with suppress(PlaywrightTimeoutError):
            comments.wait_for(state="detached", timeout=10_000)
        return classify(comments.count(), 0, 1)


@contextmanager
def refused_sign_in(session: Session) -> Iterator[tuple[Page, list[str]]]:
    """The page once a wrong password has been refused, and its uncaught errors."""
    with session.page() as page:
        errors: list[str] = []

        def record(error: Error) -> None:
            errors.append(error.name or "Error")

        page.on("pageerror", record)
        page.goto("/login")
        page.locator("[name=email]").fill("reader@conduit.test")
        page.locator("[name=password]").fill("open sesame")
        # The page acts on the answer's body, not on its headers.
        with (
            page.expect_request_finished(
                lambda request: urlsplit(request.url).path == "/api/users/login"
            ),
            page.expect_response("**/api/users/login") as refusal,
        ):
            page.locator("form button[type=submit]").click()
        answered(refusal.value, 401, "a wrong password")
        yield page, errors


@check("conduit-bug-022")
def errors_after_a_refused_sign_in(session: Session) -> Observation:
    with refused_sign_in(session) as (page, errors):

        def uncaught() -> list[str]:
            page.evaluate("0")  # the page's events arrive during a call
            return list(errors)

        return classify(settled(uncaught), [], ["TypeError"])


@check("conduit-bug-023")
def page_after_a_refused_sign_in(session: Session) -> Observation:
    with refused_sign_in(session) as (page, _):
        sign_in = page.locator("nav.navbar").get_by_role("link", name="Sign in")

        def shown() -> tuple[bool, str]:
            offered = sign_in.count() == 1
            return offered, urlsplit(page.url).path  # up to date after a call

        return classify(settled(shown), (True, "/login"), (True, "/"))


@contextmanager
def refused_article(session: Session) -> Iterator[Locator]:
    """The line in the editor's error list once an article with no title is refused."""
    with session.page("jake@conduit.test") as page:
        page.goto("/editor")
        page.get_by_placeholder("What's this article about?").fill("A toggle check.")
        page.get_by_placeholder("Write your article (in markdown)").fill("Body.")
        with page.expect_response("**/api/articles") as refusal:
            page.get_by_role("button", name="Publish Article").click()
        answered(refusal.value, 422, "publishing with no title")
        yield page.locator(".editor-page .error-messages li")


@check("conduit-bug-024")
def error_line_text(session: Session) -> Observation:
    with refused_article(session) as line:
        return classify(line.inner_text().strip(), "title can't be blank", "title")


@check("conduit-bug-025")
def error_line_color(session: Session) -> Observation:
    with refused_article(session) as line:
        color = line.evaluate("e => getComputedStyle(e).color")
        return classify(color, "rgb(184, 92, 92)", "rgb(187, 187, 187)")


@check("conduit-benign-001")
def comment_button_label(session: Session) -> Observation:
    with session.page("reader@conduit.test") as page:
        page.goto("/article/welcome-to-conduit")
        label = text(page, "form.comment-form button[type=submit]")
        return classify(label, "Post Comment", "Add Comment")


@check("conduit-benign-002")
def favorites_count_placement(session: Session) -> Observation:
    with session.page() as page:
        page.goto("/article/flaky-tests-are-bugs")
        button = text(page, ".banner app-favorite-button button")
        beside = page.locator(".banner .favorites-count")
        label = " ".join(beside.inner_text().split()) if beside.count() else None
        return classify(
            (button, label),
            ("Favorite Article (0)", None),
            ("Favorite Article", "0 favorites"),
        )


@check("conduit-benign-003")
def settings_button_label(session: Session) -> Observation:
    with session.page("reader@conduit.test") as page:
        page.goto("/settings")
        label = text(page, ".settings-page button[type=submit]")
        return classify(label, "Update Settings", "Save Changes")


@check("conduit-benign-004")
def follow_button_label(session: Session) -> Observation:
    with session.page() as page:
        page.goto("/profile/anna")
        label = text(page, "app-follow-button button")
        return classify(label, "Follow anna", "Follow @anna")


@check("conduit-benign-005")
def page_numbers_kind_and_place(session: Session) -> Observation:
    with session.page() as page:
        page.goto("/")
        page.wait_for_load_state("networkidle")
        numbers = page.locator(".pagination .page-link")
        numbers.first.wait_for()
        found = numbers.evaluate_all(
            """numbers => {
              const cards = [...document.querySelectorAll('.article-preview')]
                .map(card => card.getBoundingClientRect());
              return numbers.map(number => {
                const box = number.getBoundingClientRect();
                const kind = number.matches('a[href]') ? 'link'
                  : number.matches('button') ? 'button' : 'neither';
                const place = cards.every(card => box.bottom <= card.top) ? 'above'
                  : cards.every(card => box.top >= card.bottom) ? 'below' : 'among';
                return `${kind} ${place}`;
              });
            }"""
        )
        return classify(found, ["button below"] * 2, ["link above"] * 2)


@check("conduit-benign-006")
def popular_tag_label(session: Session) -> Observation:
    with session.page() as page:
        page.goto("/")
        label = text(page, ".sidebar .tag-list a").replace(" ", "")
        return classify(label, "dragons", "#dragons")


@check("conduit-benign-007")
def comment_delete_control(session: Session) -> Observation:
    with session.page("reader@conduit.test") as page:
        page.goto("/article/testing-without-flakes")
        control = page.locator(".mod-options > *")
        control.wait_for()
        found = control.evaluate("e => [e.localName, e.textContent.trim()]")
        return classify(found, ["i", ""], ["button", "Delete"])


@check("conduit-benign-008")
def log_out_place(session: Session) -> Observation:
    with session.page("reader@conduit.test") as page:
        page.goto("/settings")
        page.locator(".settings-page form").wait_for()
        page.locator('nav a[href="/profile/reader"]').wait_for()
        control = page.locator("a, button", has_text=re.compile("[Ll]og ?out"))
        places = [page.locator(p) for p in (".settings-page", "nav.navbar")]
        # In both places or in neither is an error.
        found = [place.locator(control).count() for place in places]
        return classify(found, [1, 0], [0, 1])


# Where the store's API keeps the signed-in customer's addresses.
ADDRESSES = "/store/customers/me/addresses"


def submit(session: MedusaSession, page: Page, button: str) -> None:
    """Click a form's button and settle, once the page's own `POST` has been answered.

    Don't read the answer's body, or wait for `response.finished()`: the page drops the
    rest of the body (LAB_NOTES, 2026-12-24).
    """
    path = urlsplit(page.url).path

    def answers(response: Response) -> bool:
        posted = response.request.method == "POST"
        return posted and urlsplit(response.url).path == path

    with page.expect_response(answers):
        page.get_by_test_id(button).click()
    session.settle(page)


def open_order(session: MedusaSession, page: Page) -> None:
    """Sign the customer in and open the details of an order of hers by their address.

    Under medusa-bug-028 the store can't load the seeded order, so this one is placed
    here and paid the other way. Under every other flag it is the seeded one and none is
    placed, medusa-bug-018 included, which stops every order from being placed. Both hold
    the same item and quantity, and have the same status.
    """
    order = session.loadable_order(session.sign_in(page))
    page.goto(f"/dk/account/orders/details/{order}")
    session.settle(page)


@check("medusa-bug-001")
def card_price(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_store(page)
        card = page.get_by_test_id("products-list").locator("li", has_text="Shorts")
        price = card.get_by_test_id("price").inner_text()
        return classify(price, "€10.00", "$10.00")


@check("medusa-bug-002")
def search_statuses(session: MedusaSession) -> Observation:
    def search(**query: object) -> int:
        body = {"queries": [{"entity": "product", **query}]}
        return session.api.post("/store/search", data=body).status

    # As a click on the store's category filter sends it.
    statuses = (search(), search(filters={"category": {"$eq": "Shirts"}}))
    return classify(statuses, (200, 200), (200, 500))


@check("medusa-bug-003")
def titles_from_a_to_z(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_store(page)
        with page.expect_response("**/store/search"):
            page.get_by_text("Title: A -> Z", exact=True).click()
        session.settle(page)
        listed = page.get_by_test_id("products-list").get_by_test_id("product-title")
        from_a_to_z = medusa_session.PRODUCTS
        return classify(listed.all_inner_texts(), from_a_to_z, from_a_to_z[::-1])


@check("medusa-bug-004")
def errors_after_picking_a_color(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_product(page, "t-shirt")
        # By place, so an option with another name is still found.
        opened = page.url
        page.locator("form fieldset").nth(1).locator("label").nth(1).click()
        # The address names the new variant in either state.
        page.wait_for_url(lambda url: url != opened)
        session.settle(page)
        return classify(session.traffic[page.context].errors, [], ["TypeError"])


@check("medusa-bug-005")
def photo_heights(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_product(page, "sweatpants")
        shares = page.locator("main div[id^=img_]").evaluate_all(
            """frames => frames.map(frame => {
              const photo = frame.querySelector('img').getBoundingClientRect();
              return photo.height / frame.getBoundingClientRect().height;
            })"""
        )
        return classify([round(n, 2) for n in shares], [1.0, 1.0], [0.5, 0.5])


@check("medusa-bug-006")
def card_links(session: MedusaSession) -> Observation:
    path = "/store/products?fields=id,handle"
    products = answered(session.api.get(path), 200, "listing products").json()
    with session.page() as page:
        session.open_store(page)
        links = page.get_by_test_id("products-list").locator("a")
        found = links.evaluate_all("links => links.map(a => a.getAttribute('href'))")
        by_handle, by_id = (
            sorted(f"/dk/products/{product[key]}" for product in products["products"])
            for key in ("handle", "id")
        )
        return classify(sorted(found), by_handle, by_id)


@check("medusa-bug-007")
def product_heading(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_product(page, "sweatpants")
        heading = text(page, "#product-info h1")
        return classify(heading, "Medusa Sweatpants", "sweatpants")


@check("medusa-benign-001")
def card_text_order(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_store(page)
        parts = ("product-title", "product-price")
        either = ", ".join(f"[data-testid={part}]" for part in parts)
        found = page.get_by_test_id("products-list").locator(either)
        order = found.evaluate_all("parts => parts.map(part => part.dataset.testid)")
        return classify(order, [*parts] * 4, [*parts[::-1]] * 4)


@check("medusa-benign-002")
def category_filter_kind_and_place(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_store(page)
        found = page.get_by_test_id("refinement-category").evaluate_all(
            """controls => {
              const sort = document.querySelector('[data-testid=sort-by-container]')
                .getBoundingClientRect();
              return controls.map(control => {
                const box = control.getBoundingClientRect();
                const kind = control.matches('input[type=checkbox]') ? 'checkbox'
                  : control.matches('button') ? 'button' : 'neither';
                const place = box.bottom <= sort.top ? 'above'
                  : box.top >= sort.bottom ? 'below' : 'beside';
                return `${kind} ${place}`;
              });
            }"""
        )
        return classify(found, ["checkbox below"] * 4, ["button above"] * 4)


@check("medusa-benign-003")
def color_names(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_product(page, "t-shirt")
        colors = page.locator("form fieldset").nth(1).aria_snapshot()
        names = re.findall(r'radio "([^"]*)"', colors)
        return classify(names, ["Black", "White"], ["Color Black", "Color White"])


@contextmanager
def opened_cart(
    session: MedusaSession, lines: dict[str, int], code: str | None = None
) -> Iterator[tuple[Page, str]]:
    """The cart's page, settled, for a shopper with ``lines`` in it, and the cart's ID."""
    with session.page() as page:
        cart = session.fill_cart(page, lines, code)
        page.goto("/dk/cart")
        session.settle(page)
        yield page, cart


def acted(response: Response) -> bool:
    """Whether it answers one of the storefront's actions, such as a removal."""
    return response.request.method == "POST"


@check("medusa-bug-008")
def items_left_after_a_removal(session: MedusaSession) -> Observation:
    with opened_cart(session, {"sweatshirt": 1, "shorts": 1}) as (page, _):
        items = page.locator("main table tbody tr")
        link = page.locator('a[href="/dk/products/sweatshirt"]')
        with page.expect_response(acted):
            items.filter(has=link).locator("button").click()
        session.settle(page)
        left = items.get_by_test_id("product-title").all_inner_texts()
        return classify(left, ["Medusa Shorts"], ["Medusa Sweatshirt"])


@check("medusa-bug-009")
def cart_item_statuses(session: MedusaSession) -> Observation:
    with session.page() as page:
        cart = f"/store/carts/{session.fill_cart(page, {'shorts': 1})}"
    listed = answered(session.api.get(cart), 200, "reading the cart").json()
    (item,) = listed["cart"]["items"]
    another = {"variant_id": item["variant_id"], "quantity": 1}
    lines, line = f"{cart}/line-items", f"{cart}/line-items/{item['id']}"
    statuses = (
        session.api.post(lines, data=another).status,
        session.api.post(line, data={"quantity": 3}).status,
        session.api.delete(line).status,
    )
    return classify(statuses, (200, 200, 200), (200, 500, 200))


@check("medusa-bug-010")
def errors_after_adding_a_shirt(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_product(page, "t-shirt")
        # It has a size and a color, and the page has chosen both.
        page.locator("form").get_by_test_id("add-product-button").click()
        header = page.get_by_test_id("nav-cart-link")
        header.get_by_text("Cart (1)", exact=True).wait_for()
        session.settle(page)
        return classify(session.traffic[page.context].errors, [], ["TypeError"])


@check("medusa-bug-011")
def total_with_a_discount(session: MedusaSession) -> Observation:
    with opened_cart(session, {"sweatshirt": 3}, "BENCH20") as (page, _):
        shown = [text(page, f"[data-testid=cart-{n}]") for n in ("discount", "total")]
        return classify(shown, ["- €6.00", "€24.00"], ["- €6.00", "€30.00"])


@check("medusa-bug-012")
def checkout_button_place(session: MedusaSession) -> Observation:
    with opened_cart(session, {"sweatshirt": 1}) as (page, _):
        place = page.get_by_test_id("checkout-button").locator("button")
        found = place.evaluate(
            """button => {
              const box = button.getBoundingClientRect();
              const inside = box.width > 0 && box.left >= 0 && box.top >= 0
                && box.right <= innerWidth && box.bottom <= innerHeight;
              return inside ? 'in the viewport'
                : box.left >= innerWidth ? 'past its right edge'
                : `${box.width} px wide at ${box.left}, ${box.top}`;
            }"""
        )
        return classify(found, "in the viewport", "past its right edge")


@check("medusa-bug-013")
def header_cart_link(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_product(page, "sweatshirt")
        href = page.get_by_test_id("nav-cart-link").get_attribute("href")
        return classify(href, "/dk/cart", "/dk/store")


@check("medusa-bug-014")
def codes_after_applying_one(session: MedusaSession) -> Observation:
    with opened_cart(session, {"sweatshirt": 1}) as (page, cart):
        # By its place, whatever the control reads: it is the form's one plain button.
        page.locator("main form button[type=button]").click()
        field = page.locator("#promotion-input")
        field.fill("BENCH20")
        with page.expect_response(acted):
            page.get_by_test_id("discount-apply-button").click()
        session.settle(page)
        # In both states the form ends as it does when a code is taken.
        left = field.input_value()
        errors = page.get_by_test_id("discount-error-message").all_inner_texts()
        if left or errors:
            raise UnexpectedStateError(f"the field holds {left!r}, errors: {errors}")
    path = f"/store/carts/{cart}?fields=*promotions"
    read = answered(session.api.get(path), 200, "reading the cart").json()
    codes = [promotion["code"] for promotion in read["cart"]["promotions"]]
    return classify(codes, ["BENCH20"], [])


@check("medusa-benign-004")
def quantity_picker_place_and_name(session: MedusaSession) -> Observation:
    with opened_cart(session, {"sweatshirt": 1}) as (page, _):
        picker = page.locator("main table select")
        cell = picker.evaluate("picker => picker.closest('td').cellIndex")
        named = re.match(r'- combobox(?: "([^"]*)")?', picker.aria_snapshot())
        name = named[1] if named else "not a combobox"
        found = [cell, name, picker.get_attribute("data-testid")]
        moved = [1, "Quantity", "line-item-quantity"]
        return classify(found, [2, None, "product-select-button"], moved)


@check("medusa-benign-005")
def promotion_control_text(session: MedusaSession) -> Observation:
    with opened_cart(session, {"sweatshirt": 1}) as (page, _):
        control = text(page, "main form button[type=button]")
        return classify(control, "Add Promotion Code(s)", "Have a discount code?")


# Another address than the guest's (medusa_session.ADDRESS), in every line.
BILLING = {
    "first_name": "Bruno",
    "last_name": "Buyer",
    "address_1": "Musterweg 5",
    "postal_code": "10115",
    "city": "Berlin",
    "country_code": "de",
}
# A public test number, which the app's fake card declines.
DECLINED_CARD = "4000 0000 0000 0002"


def open_checkout(session: MedusaSession, page: Page, step: str) -> None:
    """Open a step of checkout by its address. The page's shopper needs a cart first."""
    page.goto(f"/dk/checkout?step={step}")
    session.settle(page)


def fill_address(page: Page, form: str, address: dict[str, str]) -> None:
    """Fill the address step's "shipping" or "billing" form."""
    for name, value in address.items():
        # By name: the labels name no field, and the billing city has no test ID.
        field = page.locator(f'[name="{form}_address.{name}"]')
        if name == "country_code":
            field.select_option(value)
        else:
            field.fill(value)


@check("medusa-bug-015")
def cities_saved_by_the_form(session: MedusaSession) -> Observation:
    with session.page() as page:
        cart = session.fill_cart(page, {"sweatshirt": 1})
        open_checkout(session, page, "address")
        fill_address(page, "shipping", medusa_session.ADDRESS)
        page.get_by_test_id("billing-address-checkbox").click()
        fill_address(page, "billing", BILLING)
        page.get_by_test_id("shipping-email-input").fill(medusa_session.GUEST)
        page.get_by_test_id("submit-address-button").click()
        # The next step opens once both addresses are saved, in either state.
        page.wait_for_url("**/dk/checkout?step=delivery")
    read = answered(session.api.get(f"/store/carts/{cart}"), 200, "reading the cart")
    saved = read.json()["cart"]
    cities = [saved[f"{form}_address"]["city"] for form in ("shipping", "billing")]
    return classify(cities, ["Copenhagen", "Berlin"], ["Copenhagen", "Copenhagen"])


@check("medusa-bug-016")
def city_in_the_shipping_summary(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.fill_checkout(page, "delivery", billing=BILLING)
        open_checkout(session, page, "delivery")
        shipping = page.get_by_test_id("shipping-address-summary")
        city = shipping.locator("p", has_text="2100").inner_text()
        return classify(city, "2100, Copenhagen", "2100, Berlin")


@check("medusa-bug-017")
def step_after_delivery(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.fill_checkout(page, "payment")
        open_checkout(session, page, "delivery")
        page.get_by_test_id("submit-delivery-option-button").click()
        # Both states leave the step.
        page.wait_for_url(lambda url: not url.endswith("?step=delivery"))
        address = page.url.removeprefix(session.origin)
        payment, back = (f"/dk/checkout?step={step}" for step in ("payment", "address"))
        return classify(address, payment, back)


@check("medusa-bug-018")
def completion_status(session: MedusaSession) -> Observation:
    with session.page() as page:
        cart = session.fill_checkout(page, "review")
    # A card that is declined answers 400, which is an error here.
    completion = session.api.post(f"/store/carts/{cart}/complete", data={})
    # An order that wasn't placed answers 200 as well, with the cart.
    placed = completion.status == 200 and completion.json()["type"] == "order"
    return classify((completion.status, placed), (200, True), (500, False))


@check("medusa-bug-019")
def errors_after_the_payment_step(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.fill_checkout(page, "payment")
        open_checkout(session, page, "payment")
        page.get_by_role("radio", name="Credit card").click()
        page.get_by_test_id("card-number-input").fill(medusa_session.CARD)
        page.get_by_test_id("submit-payment-button").click()
        # The review step opens in either state.
        page.wait_for_url("**/dk/checkout?step=review")
        session.settle(page)
        return classify(session.traffic[page.context].errors, [], ["TypeError"])


@check("medusa-bug-020")
def page_after_a_decline(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.fill_checkout(page, "review", card=DECLINED_CARD)
        open_checkout(session, page, "review")
        with page.expect_response(acted) as answer:
            page.get_by_test_id("submit-order-button").click()
        # An order that fails on the server (its own case) also leaves the shopper there.
        if answer.value.status not in (200, 500):
            raise UnexpectedStateError(f"placing returned {answer.value.status}")
        session.settle(page)
        return classify(urlsplit(page.url).path, "/dk/checkout", "/dk/cart")


@check("medusa-bug-021")
def order_button_colors(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.fill_checkout(page, "review")
        open_checkout(session, page, "review")
        # The label's color, then the button's. No pointer has been on it.
        colors = page.get_by_test_id("submit-order-button").evaluate(
            "e => [getComputedStyle(e).color, getComputedStyle(e).backgroundColor]"
        )
        white, black = "rgb(255, 255, 255)", "rgb(0, 0, 0)"
        return classify(colors, [white, black], [black, black])


@check("medusa-benign-006")
def address_button_label(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.fill_cart(page, {"sweatshirt": 1})
        open_checkout(session, page, "address")
        label = text(page, "[data-testid=submit-address-button]")
        return classify(label, "Continue to delivery", "Save and choose delivery")


@check("medusa-benign-007")
def order_button_label(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.fill_checkout(page, "review")
        open_checkout(session, page, "review")
        label = text(page, "[data-testid=submit-order-button]")
        return classify(label, "Place order", "Complete purchase")


@check("medusa-bug-022")
def page_after_signing_in(session: MedusaSession) -> Observation:
    with session.page() as page:
        page.goto("/dk/account")
        session.settle(page)
        page.get_by_test_id("email-input").fill(medusa_session.CUSTOMER)
        page.get_by_test_id("password-input").fill(session.password)
        submit(session, page, "sign-in-button")
        overview, form = "overview-page-wrapper", "login-page"
        # A form that shows an error is neither state.
        parts = (overview, form, "login-error-message")
        shown = [part for part in parts if page.get_by_test_id(part).count()]
        return classify(shown, [overview], [form])


@check("medusa-bug-023")
def cities_after_an_edit(session: MedusaSession) -> Observation:
    with session.page() as page:
        customer = session.sign_in(page)
        page.goto("/dk/account/addresses")
        session.settle(page)
        page.get_by_test_id("address-edit-button").click()
        page.get_by_test_id("city-input").fill("Aarhus")
        submit(session, page, "save-button")
    saved = medusa_session.ask(customer, "GET", ADDRESSES)["addresses"]
    cities = sorted(address["city"] for address in saved)
    return classify(cities, ["Aarhus"], ["Aarhus", "Copenhagen"])


@check("medusa-bug-024")
def address_statuses(session: MedusaSession) -> Observation:
    customer = session.sign_in()
    (saved,) = medusa_session.ask(customer, "GET", ADDRESSES)["addresses"]
    added = customer.post(ADDRESSES, data=medusa_session.CUSTOMER_ADDRESS)
    edited = customer.post(f"{ADDRESSES}/{saved['id']}", data={"city": "Aarhus"})
    return classify((added.status, edited.status), (200, 200), (500, 200))


@check("medusa-bug-025")
def errors_after_adding_an_address(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.sign_in(page)
        page.goto("/dk/account/addresses")
        session.settle(page)
        page.get_by_test_id("add-address-button").click()
        # Every field that the form requires, so no phone number.
        for field, value in (
            ("first-name-input", "Maja"),
            ("last-name-input", "Lindgren"),
            ("address-1-input", "Storgatan 5"),
            ("postal-code-input", "11455"),
            ("city-input", "Stockholm"),
        ):
            page.get_by_test_id(field).fill(value)
        page.get_by_test_id("country-select").select_option("se")
        # The errors are read whether or not the store took the address: its card isn't
        # waited for, because under medusa-bug-024 there is none.
        submit(session, page, "save-button")
        return classify(session.traffic[page.context].errors, [], ["TypeError"])


@check("medusa-bug-026")
def order_quantity(session: MedusaSession) -> Observation:
    with session.page() as page:
        open_order(session, page)
        quantity = page.get_by_test_id("product-quantity").inner_text()
        return classify(quantity, "2", "3")


@check("medusa-bug-027")
def order_status_color(session: MedusaSession) -> Observation:
    with session.page() as page:
        open_order(session, page)
        status = page.get_by_test_id("order-status")
        color = status.evaluate("status => getComputedStyle(status).color")
        return classify(color, "rgb(82, 82, 91)", "rgb(161, 161, 170)")


@check("medusa-bug-028")
def order_statuses(session: MedusaSession) -> Observation:
    customer = session.sign_in()
    seeded = customer.get(f"/store/orders/{medusa_session.SEEDED_ORDER}")
    listed = customer.get("/store/orders")
    return classify((seeded.status, listed.status), (200, 200), (500, 200))


@check("medusa-benign-008")
def sign_in_label(session: MedusaSession) -> Observation:
    with session.page() as page:
        page.goto("/dk/account")
        session.settle(page)
        label = page.get_by_test_id("sign-in-button").inner_text()
        return classify(label, "Sign in", "Continue")


@check("medusa-benign-009")
def add_address_label(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.sign_in(page)
        page.goto("/dk/account/addresses")
        session.settle(page)
        label = page.get_by_test_id("add-address-button").inner_text().strip()
        return classify(label, "New address", "Add address")


@check("medusa-benign-010")
def order_details_label(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.sign_in(page)
        page.goto("/dk/account/orders")
        session.settle(page)
        button = page.get_by_test_id("order-details-link")
        label = (button.inner_text(), button.get_attribute("aria-label"))
        return classify(label, ("See details", None), ("", "View order"))


@check("medusa-bug-029")
def category_product_statuses(session: MedusaSession) -> Observation:
    path = "/store/product-categories?handle=sweatshirts"
    found = answered(session.api.get(path), 200, "reading the category").json()
    (category,) = found["product_categories"]
    listing = f"/store/products?category_id[0]={category['id']}"
    # A category's page names an order only when its products are in the default one.
    paths = (f"{listing}&order=created_at", listing)
    statuses = tuple(session.api.get(path).status for path in paths)
    return classify(statuses, (200, 200), (500, 200))


@check("medusa-bug-030")
def country_chosen_on_a_product(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_product(page, "sweatshirt")
        session.choose_country(page, "Germany")
        errors = session.traffic[page.context].errors
        # The country too: a click that did nothing leaves no error either.
        country = urlsplit(page.url).path.split("/")[1]
        return classify((errors, country), ([], "de"), (["TypeError"], "dk"))


@check("medusa-bug-031")
def results_of_a_capitalized_search(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.search_in_drawer(page, "Sweatshirt")
        errors = session.traffic[page.context].errors
        names = page.get_by_test_id("search-hit-link").all_inner_texts()
        found = (errors, names)
        return classify(found, ([], ["Medusa Sweatshirt"]), (["TypeError"], []))


@contextmanager
def category_by_price(session: MedusaSession) -> Iterator[Page]:
    """The Sweatshirts category's page, settled, in an order that isn't the default."""
    with session.page() as page:
        page.goto("/dk/categories/sweatshirts?sortBy=price_asc")
        session.settle(page)
        yield page


@check("medusa-bug-032")
def category_heading(session: MedusaSession) -> Observation:
    with category_by_price(session) as page:
        heading = page.get_by_test_id("category-page-title")
        cut = heading.evaluate("title => title.scrollWidth > title.clientWidth")
        found = (heading.inner_text(), "cut" if cut else "whole")
        return classify(found, ("Sweatshirts", "whole"), ("Sweatshirts", "cut"))


@check("medusa-bug-033")
def search_result_photo(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.search_in_drawer(page, "sweatshirt")
        found = page.get_by_test_id("search-hit-link").evaluate(
            """result => {
              const [photo, name] = [...result.children]
                .map(part => part.getBoundingClientRect());
              return photo.right <= name.left ? 'apart'
                : photo.left <= name.left && photo.right < name.right ? 'covers'
                : `photo ${photo.left} to ${photo.right}, name ${name.left} to ${name.right}`;
            }"""
        )
        return classify(found, "apart", "covers")


@check("medusa-bug-034")
def page_after_choosing_a_country(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_store(page)
        session.choose_country(page, "Germany")
        return classify(urlsplit(page.url).path, "/de/store", "/de")


@check("medusa-bug-035")
def category_card_price(session: MedusaSession) -> Observation:
    with category_by_price(session) as page:
        cards = page.get_by_test_id("products-list")
        prices = cards.get_by_test_id("price").all_inner_texts()
        return classify(prices, ["€10.00"], ["€100.00"])


@check("medusa-benign-011")
def menu_button_place_and_name(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_store(page)
        button = page.get_by_test_id("nav-menu-button")
        place = button.evaluate(
            """button => {
              const box = part => part.getBoundingClientRect();
              const link = name => box(document.querySelector(`[data-testid=${name}]`));
              const menu = box(button);
              return menu.right <= link('nav-store-link').left ? "left of the store's name"
                : menu.left >= link('nav-cart-link').right ? "right of the cart's link"
                : `from ${menu.left} to ${menu.right}`;
            }"""
        )
        found = (place, button.get_attribute("aria-label"), button.inner_text())
        moved = ("right of the cart's link", "Open menu", "")
        return classify(found, ("left of the store's name", None, "Menu"), moved)


@check("medusa-benign-012")
def footer_categories(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_store(page)
        footer = page.get_by_test_id("footer-categories")
        labels = footer.get_by_test_id("category-link").all_inner_texts()
        listed = ["Shirts", "Pants", "Sweatshirts", "Merch"]
        counted = [f"{name} (1)" for name in sorted(listed)]
        return classify(labels, listed, counted)


@check("medusa-smoke")
def medusa_smoke(session: MedusaSession) -> Observation:
    """No case: `toggle.py medusa --smoke` runs it."""
    return Observation(CLEAN, medusa_session.smoke(session))


def observe(session: Session | MedusaSession, case_id: str) -> Observation:
    """Run the case's check on a freshly reset app."""
    if case_id not in CHECKS:
        raise UnexpectedStateError("no check for this case")
    session.reset()
    return CHECKS[case_id](session)


# What makes a check's result an error. Playwright's `expect` raises AssertionError.
FAILURES = (UnexpectedStateError, NotSettledError, StoreError, Error, AssertionError)


def main(argv: list[str]) -> int:
    if argv == ["--list"]:
        print(json.dumps(sorted(CHECKS)))
        return 0
    password = os.environ["BENCH_FIXTURE_PASSWORD"]
    origin = os.environ.get("BENCH_APP_ORIGIN")
    args = medusa_session.browser_args(origin, BASE) if origin else None
    with sync_playwright() as playwright:
        # The sandbox stays on (AGENTS.md §6): a launch that can't sandbox fails
        # instead of silently running without it. The browser gets an empty
        # environment, so BENCH_FIXTURE_PASSWORD and the container's other
        # variables stay out of it. This launch can't go through the sandbox
        # check; ADR-0023's 2026-10-01 amendment (#77) says why.
        browser = playwright.chromium.launch(chromium_sandbox=True, env={}, args=args)
        session = (
            MedusaSession(playwright, browser, BASE, origin, password)
            if origin
            else Session(playwright, browser, password)
        )
        for case_id in argv:
            result: dict[str, str] = {"case": case_id}
            try:
                observation = observe(session, case_id)
                result |= {"state": observation.state, "detail": observation.detail}
            except FAILURES as exc:
                first_line = f"{type(exc).__name__}: {exc}".splitlines()[0]
                result["error"] = first_line[:500]
            print(json.dumps(result), flush=True)
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
