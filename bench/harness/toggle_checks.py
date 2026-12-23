"""Per-case toggle checks for the benchmark pilot (ADR-0023).

Runs inside the checks image (checks.Dockerfile) on the app's Compose network;
bench/harness/toggle.py starts it. Each check starts from a reset app, drives
it, and reports whether its case's planted change is there ("planted") or not
("clean"). A check recognises both states exactly: anything else is an error,
never "clean". These checks only prove that a flag switches its change. They
are not the benchmark's oracle, and the system under test never runs them.

Usage (inside the image):
  python3 toggle_checks.py --list
  python3 toggle_checks.py CASE_ID [CASE_ID ...]
Environment: BENCH_APP_URL (default http://frontend) and BENCH_FIXTURE_PASSWORD,
the seeded accounts' public fixture password.
Output: one JSON object per line, {"case", "state", "detail"} or {"case", "error"}.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from urllib.parse import urlsplit

from playwright.sync_api import Browser, Error, Page, Playwright, sync_playwright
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


Check = Callable[[Session], Observation]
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
    response = session.api.put("/api/user", headers=headers, data=body)
    if response.status != 200:
        raise UnexpectedStateError(f"saving returned {response.status}")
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


def observe(session: Session, case_id: str) -> Observation:
    """Run the case's check on a freshly reset app."""
    if case_id not in CHECKS:
        raise UnexpectedStateError("no check for this case")
    session.reset()
    return CHECKS[case_id](session)


def main(argv: list[str]) -> int:
    if argv == ["--list"]:
        print(json.dumps(sorted(CHECKS)))
        return 0
    password = os.environ["BENCH_FIXTURE_PASSWORD"]
    with sync_playwright() as playwright:
        # The sandbox stays on (AGENTS.md §6): a launch that can't sandbox fails
        # instead of silently running without it. The browser gets an empty
        # environment, so BENCH_FIXTURE_PASSWORD and the container's other
        # variables stay out of it. This launch can't go through the sandbox
        # check; ADR-0023's 2026-10-01 amendment (#77) says why.
        browser = playwright.chromium.launch(chromium_sandbox=True, env={})
        session = Session(playwright, browser, password)
        for case_id in argv:
            result: dict[str, str] = {"case": case_id}
            try:
                observation = observe(session, case_id)
                result |= {"state": observation.state, "detail": observation.detail}
            except (UnexpectedStateError, NotSettledError, Error) as exc:
                result["error"] = f"{type(exc).__name__}: {exc}"[:500]
            print(json.dumps(result), flush=True)
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
