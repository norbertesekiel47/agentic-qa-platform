"""Tests for how toggle_checks.py reports a check, and for Medusa's session, in a
real Chromium against a small local server (ADR-0023). The cases' own checks
need their app, so only toggle.py runs those.

Run: uv run pytest bench/harness/test_toggle_checks.py
"""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from collections.abc import Callable
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import urlsplit

import manifest
import medusa_session
import toggle_checks
from aqa_core import strict_yaml
from medusa_session import MedusaSession
from playwright.sync_api import expect
from toggle_checks import Observation, Session, classify

HEADERS = {"authorization": "Token fake-login-token"}
STORE = """<!doctype html><title>Store</title><div data-testid=products-list></div><script>
fetch("/store/search", {method: "POST", body: "{}"}).then((r) => r.json()).then((titles) => {
  document.querySelector("div").innerHTML =
    titles.map((t) => `<a href="#"><p data-testid=product-title>${t}</p></a>`).join("")
})</script>"""
# As the store's product page does, it adds the size to its address once it has loaded.
PRODUCT = """<!doctype html><title>Product</title><form><p data-testid=product-price>€10.00</p>
<button type=button data-testid=option-button>XL</button></form><script>
history.replaceState(null, "", "?v_id=variant_1")
fetch("/slow").then(() => { document.body.dataset.arrived = "yes" })
document.querySelector("button").onclick = () => {
  document.querySelector("p").textContent = "€12.00"
}</script>"""
SLOW = """<script>fetch("/slow").then(() => { document.body.dataset.arrived = "yes" })
</script>"""
STALLED = "<!doctype html><title>Stalled</title><script>fetch('/never')</script>"
# It shows what /late answers: the headers come at once, and the body 2.5 s later.
LATE = """<!doctype html><p>0</p><script>
fetch("/late", OPTIONS).then((r) => r.text()).then((count) => {
  document.querySelector("p").textContent = count
})</script>"""
PREFETCH = """{headers: {"next-router-prefetch": "1"}}"""
# Next.js drops the answer of a prefetch that failed without reading it.
DROPPED = f"<!doctype html><script>fetch('/gone', {PREFETCH})</script>"
# Conduit's sign-in under conduit-bug-022: the error comes once a refusal has been read.
SIGN_IN = """<!doctype html><form><input name=email><input name=password>
<button type=submit>Sign in</button></form><script>
document.querySelector("form").onsubmit = (event) => {
  event.preventDefault()
  fetch("/api/users/login", {method: "POST", body: "{}"}).then((r) => r.json())
    .then(() => { null.errors })
}</script>"""
# The browser gives the page a stale copy, and refreshes it with a request of its own.
REFRESHED = """<!doctype html><script>
const read = () => fetch("/stale").then((r) => r.text())
read().then(() => new Promise((wait) => setTimeout(wait, 1100))).then(read)
</script>"""
# The guest's address, as medusa/verify.py sends it.
GRETA = {
    "first_name": "Greta",
    "last_name": "Guest",
    "address_1": "Testvej 1",
    "postal_code": "2100",
    "city": "Copenhagen",
    "country_code": "dk",
}

# The store's header, on a page of its own. The list of countries is there only while the
# pointer is on its row, and a choice opens the country's store a moment later.
MENU = """<!doctype html><button data-testid=nav-menu-button>Menu</button><div></div><script>
const menu = document.querySelector("div")
document.querySelector("button").onclick = () => {
  menu.innerHTML = "<p><button>Shipping to: <span>Denmark</span></button></p>"
  const row = menu.querySelector("p")
  row.onmouseleave = () => row.querySelector("ul").remove()
  row.onmouseenter = () => {
    row.insertAdjacentHTML("beforeend", `<ul role=listbox><li role=option id=xg>North Germany
      <li role=option id=de>Germany</ul>`)
    row.querySelector("ul").onclick = (event) => {
      setTimeout(() => { location.href = `/${event.target.id}/store` }, 300)
    }
  }
}</script>"""
# The header's search is a link. Its script makes it open the drawer, and the drawer sends its
# search a moment after the last input.
SEARCH = """<!doctype html><a data-testid=nav-search-button href="/dk/search">Search</a>
<div></div><script>
const drawer = document.querySelector("div")
const type = (event) => {
  drawer.querySelector("p").textContent = "Searching"
  setTimeout(() => fetch("/store/search", {method: "POST", body: "{}"}).then((r) => r.json())
    .then((names) => { drawer.querySelector("p").textContent = names }), 250)
}
fetch("/slow").then(() => {
  document.querySelector("a").onclick = (event) => {
    event.preventDefault()
    drawer.innerHTML = "<input data-testid=search-input><p></p>"
    drawer.querySelector("input").oninput = type
  }
})</script>"""


class Handler(BaseHTTPRequestHandler):
    server: Store

    def answer(
        self,
        status: int,
        body: str = "",
        kind: str = "text/html",
        cached: str = "no-store",
        late: bool = False,
    ) -> None:
        self.send_response(status)
        self.send_header("content-type", f"{kind}; charset=utf-8")
        self.send_header("content-length", str(len(body.encode())))
        self.send_header("cache-control", cached)
        self.end_headers()
        if late:
            self.wfile.flush()
            time.sleep(2.5)
        self.wfile.write(body.encode())

    def do_GET(self) -> None:
        path = self.path.partition("?")[0]
        self.server.asked.append((self.headers["host"], path))
        self.server.sent.append(("GET", self.path, None))
        self.server.cookies.append((path, self.headers["cookie"]))
        self.server.tokens.append((path, self.headers["authorization"]))
        if path == "/never":
            self.server.closing.wait()
            return
        if path == "/slow":
            time.sleep(1.5)
        if path in self.server.api:
            self.answer_api(path)
        elif path == "/gone":
            self.answer(404, "No such page")
        elif path == "/stale":
            self.answer(200, "fresh", cached="max-age=1, stale-while-revalidate=60")
        elif path.startswith("/late"):
            self.answer(200, "<p>1</p>" if path == "/late-page" else "1", late=True)
        else:
            pages = {"/dk/store": STORE, "/dk/products/t-shirt": PRODUCT}
            self.answer(200, (pages | self.server.pages).get(path, ""))

    def answer_api(self, path: str) -> None:
        status, body = self.server.api[path]
        self.answer(status, json.dumps(body), "application/json")

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["content-length"] or 0))
        self.server.keys.append(self.headers["x-publishable-api-key"])
        self.server.tokens.append((self.path, self.headers["authorization"]))
        self.server.posted.append((self.path, json.loads(body or "null")))
        self.server.sent.append(("POST", *self.server.posted[-1]))
        if self.path in self.server.api:
            self.answer_api(self.path)
        elif self.path == "/store/search":
            self.answer(200, json.dumps(self.server.titles), "application/json")
        elif self.path == "/api/users/login":
            self.answer(401, "{}", "application/json", late=True)
        else:
            self.answer(self.server.reset_status)

    def log_message(self, *_: object) -> None:
        """Quiet: the tests read what the server recorded."""


class Store(ThreadingHTTPServer):
    """An app that resets, and the few pages these tests read."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.asked: list[tuple[str, str]] = []
        self.keys: list[str | None] = []
        self.cookies: list[tuple[str, str | None]] = []
        self.posted: list[tuple[str, Any]] = []
        # Every request in the order it came: its method, its path and query, its body.
        self.sent: list[tuple[str, str, Any]] = []
        # The authorization header of each request, by path.
        self.tokens: list[tuple[str, str | None]] = []
        # The answers of the store's API, by path.
        self.api: dict[str, tuple[int, object]] = {}
        self.closing = threading.Event()
        self.reset_status = 204
        self.titles = [f"Medusa {n}" for n in ("Shorts", "Sweatpants", "Sweatshirt")]
        self.titles.append("Medusa T-Shirt")
        self.pages: dict[str, str] = {"/stalled": STALLED}


def closed_port() -> int:
    """A port of this machine that nothing listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


class ChecksTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store()
        self.addCleanup(self.store.server_close)
        serving = threading.Thread(target=self.store.serve_forever, daemon=True)
        serving.start()
        self.addCleanup(self.store.shutdown)
        self.addCleanup(self.store.closing.set)
        # MedusaSession sets the limit of `expect` for the whole process.
        self.addCleanup(expect.set_options, timeout=None)
        # Nothing listens at the origin itself, as in the checks' container.
        self.origin = f"http://127.0.0.1:{closed_port()}"
        # The store under another name, as the gateway is to the checks' container.
        self.address = f"http://localhost:{self.store.server_port}"

    def run_checks(
        self, app: str, *names: str, **checks: Callable[[Any], Observation]
    ) -> list[dict[str, str]]:
        """The result lines of `checks`, then of the registered `names`."""
        environment = {"BENCH_FIXTURE_PASSWORD": "fake-fixture-pw"}
        if app == "medusa":
            environment["BENCH_APP_ORIGIN"] = self.origin
        out = io.StringIO()
        with (
            patch.dict(os.environ, environment),
            patch.object(toggle_checks, "BASE", self.address),
            patch.dict(toggle_checks.CHECKS, checks),
            redirect_stdout(out),
        ):
            self.assertEqual(toggle_checks.main([*checks, *names]), 0)
        return [json.loads(line) for line in out.getvalue().splitlines()]


class ErrorLineTest(ChecksTestCase):
    def test_a_request_that_cant_connect_leaves_its_token_out(self) -> None:
        """Playwright's error lists the request's headers below its first line."""
        nowhere = f"127.0.0.1:{closed_port()}"

        def signed_in(session: Session | MedusaSession) -> Observation:
            session.api.get(f"http://{nowhere}/api/user", headers=HEADERS)
            return Observation("clean", "")

        for app in ("conduit", "medusa"):
            with self.subTest(app=app):
                (line,) = self.run_checks(app, signed_in=signed_in)
                self.assertNotIn("fake-login-token", json.dumps(line))
                error = f"Error: APIRequestContext.get: connect ECONNREFUSED {nowhere}"
                self.assertEqual(line, {"case": "signed_in", "error": error})

    def test_a_failed_expectation_is_an_error_and_the_next_check_runs(self) -> None:
        def missing(session: Session | MedusaSession) -> Observation:
            with session.page() as page:
                page.goto("/dk/store")
                expect(page.locator("#missing")).to_be_visible(timeout=200)
            return Observation("clean", "")

        def fine(_session: Session | MedusaSession) -> Observation:
            return Observation("clean", "'fine'")

        for app in ("conduit", "medusa"):
            with self.subTest(app=app):
                lines = self.run_checks(app, missing=missing, fine=fine)
                error = "AssertionError: Locator expected to be visible"
                failed = {"case": "missing", "error": error}
                after = {"case": "fine", "state": "clean", "detail": "'fine'"}
                self.assertEqual(lines, [failed, after])

    def test_a_long_line_is_cut_at_500_characters(self) -> None:
        def long(_session: Session) -> Observation:
            raise AssertionError("x" * 600)

        (line,) = self.run_checks("conduit", long=long)
        self.assertEqual(line["error"], f"AssertionError: {'x' * 484}")


class RefusedSignInTest(ChecksTestCase):
    def test_its_checks_wait_for_the_refusals_body(self) -> None:
        """The page acts on it only once it has read it."""
        self.store.pages["/login"] = SIGN_IN
        (line,) = self.run_checks("conduit", "conduit-bug-022")
        planted = {"state": "planted", "detail": "['TypeError']"}
        self.assertEqual(line, {"case": "conduit-bug-022"} | planted)


class MedusaSessionTest(ChecksTestCase):
    def test_the_page_is_at_the_stacks_origin(self) -> None:
        def origin(session: MedusaSession) -> Observation:
            with session.page() as page:
                page.goto("/dk/store")
                session.settle(page)
                zone = "Intl.DateTimeFormat().resolvedOptions().timeZone"
                facts = f"[location.origin, isSecureContext, innerWidth, innerHeight, {zone}]"
                seen = page.evaluate(facts)
            return classify(seen, [self.origin, True, 1280, 800, "UTC"], None)

        (line,) = self.run_checks("medusa", origin=origin)
        self.assertEqual(line.get("state"), "clean", line)
        # The browser's calls name the origin, though the connection went to the store.
        host = self.origin.removeprefix("http://")
        self.assertEqual({asked for asked, _ in self.store.asked}, {host})

    def test_the_api_goes_to_the_store_with_the_publishable_key(self) -> None:
        def call(session: MedusaSession) -> Observation:
            session.api.get("/store/regions")
            return Observation("clean", "")

        self.run_checks("medusa", call=call)
        host = self.address.removeprefix("http://")
        self.assertEqual(self.store.asked, [(host, "/store/regions")])
        self.assertEqual(self.store.keys, [medusa_session.KEY])
        app = manifest.REPO_ROOT / manifest.APPS / "medusa"
        compose: Any = strict_yaml.parse((app / "compose.yaml").read_text())
        built = compose["services"]["storefront"]["build"]["args"]
        self.assertEqual(
            medusa_session.KEY, built["NEXT_PUBLIC_MEDUSA_PUBLISHABLE_KEY"]
        )

    def test_a_check_waits_for_a_slow_request(self) -> None:
        def arrived(session: MedusaSession) -> Observation:
            with session.page() as page:
                session.open_product(page, "t-shirt")
                found = page.evaluate("document.body.dataset.arrived ?? null")
            return classify(found, "yes", None)

        (line,) = self.run_checks("medusa", arrived=arrived)
        self.assertEqual(line, {"case": "arrived", "state": "clean", "detail": "'yes'"})

    def test_open_store_waits_for_a_slow_request(self) -> None:
        def arrived(session: MedusaSession) -> Observation:
            with session.page() as page:
                session.open_store(page)
                titles = page.get_by_test_id("product-title").count()
                found = page.evaluate("document.body.dataset.arrived ?? null")
            return classify([titles, found], [4, "yes"], [4, None])

        self.store.pages["/dk/store"] = STORE + SLOW
        (line,) = self.run_checks("medusa", arrived=arrived)
        self.assertEqual(line.get("state"), "clean", line)

    def test_open_store_refuses_a_list_that_isnt_the_four_products(self) -> None:
        def opens(session: MedusaSession) -> Observation:
            with session.page() as page:
                session.open_store(page)
            return Observation("planted", "")

        self.store.titles[3] = "Medusa Cap"
        (line,) = self.run_checks("medusa", opens=opens)
        self.assertEqual(set(line), {"case", "error"})
        self.assertRegex(line["error"], "^StoreError: the store lists .*'Medusa Cap'")

    def test_the_traffic_names_each_uncaught_error(self) -> None:
        def errors(session: MedusaSession) -> Observation:
            with session.page() as page:
                page.goto(path)
                session.settle(page)
                found = session.traffic[page.context].errors
            return classify(found, [], ["TypeError", "RangeError", "Error"])

        # The page catches the first error itself. The last thing it throws has no name.
        self.store.pages["/throws"] = """<!doctype html>
            <script>try { null.caught } catch {}</script><script>null.uncaught</script>
            <script>Promise.reject(new RangeError("late"))</script>
            <script>setTimeout(() => { throw "a string" }, 200)</script>"""
        for path, state in (("/dk/store", "clean"), ("/throws", "planted")):
            with self.subTest(path=path):
                (line,) = self.run_checks("medusa", errors=errors)
                self.assertEqual(line.get("state"), state, line)

    def test_a_check_waits_for_an_answers_body(self) -> None:
        """Its headers alone change nothing on the page."""

        def count(session: MedusaSession) -> Observation:
            with session.page() as page:
                page.goto(path, wait_until="commit")
                session.settle(page)
                shown = page.locator("p").all_inner_texts()
            return classify(shown, ["1"], ["0"])

        self.store.pages["/fetches"] = LATE.replace("OPTIONS", "{}")
        self.store.pages["/prefetches"] = LATE.replace("OPTIONS", PREFETCH)
        # The last is a document whose own body is late.
        for path in ("/fetches", "/prefetches", "/late-page"):
            with self.subTest(path=path):
                (line,) = self.run_checks("medusa", count=count)
                self.assertEqual(line.get("state"), "clean", line)

    def test_an_answer_the_page_never_reads_holds_up_no_check(self) -> None:
        """Chromium holds both of these requests open, for good or for many seconds."""

        def settles(session: MedusaSession) -> Observation:
            ended: list[str] = []
            with session.page() as page:
                page.on("requestfinished", lambda r: ended.append(urlsplit(r.url).path))
                page.goto(path)
                page.wait_for_timeout(1500)
                session.settle(page)
            return Observation("clean", " ".join(ended))

        self.store.pages |= {"/drops": DROPPED, "/refreshes": REFRESHED}
        # The page read /stale twice. The browser's own request for it never ended.
        for path, asked, ended in (
            ("/drops", ["/gone"], "/drops"),
            ("/refreshes", ["/stale", "/stale"], "/refreshes /stale /stale"),
        ):
            with (
                self.subTest(path=path),
                patch.object(medusa_session, "PATIENCE_MS", 5000),
            ):
                self.store.asked.clear()
                (line,) = self.run_checks("medusa", settles=settles)
                self.assertEqual(line.get("detail"), ended, line)
                paths = [path for _, path in self.store.asked]
                self.assertEqual(paths, [path, *asked])

    def test_a_new_page_drops_the_old_pages_requests(self) -> None:
        def settles(session: MedusaSession) -> Observation:
            with session.page() as page:
                page.goto("/stalled")
                page.goto("/dk/store")
                session.settle(page)
                titles = page.get_by_test_id("product-title").count()
            return classify(titles, 4, 0)

        with patch.object(medusa_session, "PATIENCE_MS", 5000):
            (line,) = self.run_checks("medusa", settles=settles)
        self.assertEqual(line.get("state"), "clean", line)

    def test_any_other_answer_left_unread_is_an_error(self) -> None:
        """Nothing tells it from an answer that is still on its way."""

        def settles(session: MedusaSession) -> Observation:
            with session.page() as page:
                page.goto("/leaves")
                session.settle(page)
            return Observation("planted", "")

        self.store.pages["/leaves"] = DROPPED.replace(PREFETCH, "{}")
        with patch.object(medusa_session, "PATIENCE_MS", 3000):
            (line,) = self.run_checks("medusa", settles=settles)
        error = "NotSettledError: the page is still loading after 3.0 s: ['/gone']"
        self.assertEqual(line, {"case": "settles", "error": error})

    def test_a_request_never_answered_is_an_error_not_a_state(self) -> None:
        def settles(session: MedusaSession) -> Observation:
            with session.page() as page:
                page.goto("/stalled")
                session.settle(page)
            return Observation("planted", "")

        def opens(session: MedusaSession) -> Observation:
            with session.page() as page:
                session.open_product(page, "no-size-in-its-address")
            return Observation("planted", "")

        with patch.object(medusa_session, "PATIENCE_MS", 1500):
            stalled, sizeless = self.run_checks("medusa", settles=settles, opens=opens)
        error = "NotSettledError: the page is still loading after 1.5 s: ['/never']"
        self.assertEqual(stalled, {"case": "settles", "error": error})
        self.assertEqual(set(sizeless), {"case", "error"})
        self.assertRegex(sizeless["error"], r"^TimeoutError: .*1500ms exceeded")

    def test_a_reset_that_fails_is_an_error(self) -> None:
        def unreached(_session: MedusaSession) -> Observation:
            return Observation("clean", "")

        self.store.reset_status = 500
        (line,) = self.run_checks("medusa", unreached=unreached)
        error = "StoreError: reset returned 500"
        self.assertEqual(line, {"case": "unreached", "error": error})


class CartTestCase(ChecksTestCase):
    """The store's API, as far as filling a cart needs it."""

    def setUp(self) -> None:
        super().setUp()
        products = [
            {"handle": name, "variants": [{"id": f"{name}_s"}, {"id": f"{name}_m"}]}
            for name in ("shorts", "sweatshirt")
        ]
        self.lines = "/store/carts/cart_1/line-items"
        self.store.api = {
            "/store/regions": (200, {"regions": [{"id": "reg_1"}]}),
            "/store/products": (200, {"products": products}),
            "/store/carts": (200, {"cart": {"id": "cart_1"}}),
            self.lines: (200, {}),
            "/store/carts/cart_1": (200, {}),
        }


class FillCartTest(CartTestCase):
    def filled(self, session: MedusaSession) -> Observation:
        with session.page() as page:
            cart = session.fill_cart(page, {"sweatshirt": 3, "shorts": 1}, "BENCH20")
        return Observation("clean", cart)

    def test_the_store_gets_each_line_in_order_and_then_the_code(self) -> None:
        def without_a_code(session: MedusaSession) -> Observation:
            with session.page() as page:
                return Observation("clean", session.fill_cart(page, {"shorts": 2}))

        lines = self.run_checks(
            "medusa", filled=self.filled, without_a_code=without_a_code
        )
        self.assertEqual([line.get("detail") for line in lines], ["cart_1"] * 2, lines)
        reset = ("/test-api/reset?fixture=seed", None)
        cart = ("/store/carts", {"region_id": "reg_1"})
        self.assertEqual(
            self.store.posted,
            [
                reset,
                cart,
                (self.lines, {"variant_id": "sweatshirt_s", "quantity": 3}),
                (self.lines, {"variant_id": "shorts_s", "quantity": 1}),
                ("/store/carts/cart_1", {"promo_codes": ["BENCH20"]}),
                reset,
                cart,
                (self.lines, {"variant_id": "shorts_s", "quantity": 2}),
            ],
        )

    def test_the_pages_first_request_carries_the_cart(self) -> None:
        def opened(session: MedusaSession) -> Observation:
            with session.page() as page:
                session.fill_cart(page, {"shorts": 1})
                page.goto("/dk/cart")
            return Observation("clean", "")

        self.run_checks("medusa", opened=opened)
        first = next(asked for asked in self.store.cookies if asked[0] == "/dk/cart")
        self.assertEqual(first, ("/dk/cart", "_medusa_cart_id=cart_1"))

    def test_a_refused_request_is_an_error_not_a_state(self) -> None:
        def refused(path: str, status: int) -> Callable[[MedusaSession], Observation]:
            def check(session: MedusaSession) -> Observation:
                with patch.dict(self.store.api, {path: (status, {})}):
                    return self.filled(session)

            return check

        checks, errors = {}, []
        for path in self.store.api:
            method = "GET" if path in ("/store/regions", "/store/products") else "POST"
            for status in (202, 500):
                name = f"{method} {path} {status}"
                checks[name] = refused(path, status)
                error = f"StoreError: {method} {path} returned {status}"
                errors.append({"case": name, "error": error})
        self.assertEqual(self.run_checks("medusa", **checks), errors)


class FillCheckoutTest(CartTestCase):
    """The requests of one step are those of the step before it, and its own."""

    CART = "/store/carts/cart_1"
    OPTIONS = "/store/shipping-options?cart_id=cart_1"
    SESSIONS = "/store/payment-collections/paycol_1/payment-sessions"

    def setUp(self) -> None:
        super().setUp()
        options = [
            {"id": "so_standard", "name": "Standard Shipping"},
            {"id": "so_express", "name": "Express Shipping"},
        ]
        collection = {"payment_collection": {"id": "paycol_1"}}
        self.store.api |= {
            "/store/shipping-options": (200, {"shipping_options": options}),
            f"{self.CART}/shipping-methods": (200, {}),
            "/store/payment-collections": (200, collection),
            self.SESSIONS: (200, {}),
        }

    def sent_for(self, step: str, **chosen: Any) -> list[tuple[str, str, Any]]:
        """What the store gets for a cart at ``step``, after the cart's own requests."""

        def filled(session: MedusaSession) -> Observation:
            with session.page() as page:
                return Observation("clean", session.fill_checkout(page, step, **chosen))

        self.store.sent.clear()
        (line,) = self.run_checks("medusa", filled=filled)
        self.assertEqual(line.get("detail"), "cart_1", line)
        line_item = {"variant_id": "sweatshirt_s", "quantity": 1}
        start = self.store.sent.index(("POST", self.lines, line_item))
        return self.store.sent[start + 1 :]

    def test_each_step_adds_its_requests_in_order(self) -> None:
        both = {"shipping_address": GRETA, "billing_address": GRETA}
        method = {"option_id": "so_express"}
        card = {"card_number": "4242 4242 4242 4242"}
        session = {"provider_id": "pp_fake-card_fake-card", "data": card}
        delivery = [("POST", self.CART, {"email": "guest@medusa.test", **both})]
        payment = [
            *delivery,
            ("GET", self.OPTIONS, None),
            ("POST", f"{self.CART}/shipping-methods", method),
        ]
        review = [
            *payment,
            ("POST", "/store/payment-collections", {"cart_id": "cart_1"}),
            ("POST", self.SESSIONS, session),
        ]
        steps = {"delivery": delivery, "payment": payment, "review": review}
        for step, requests in steps.items():
            with self.subTest(step=step):
                self.assertEqual(self.sent_for(step), requests)

    def test_a_billing_address_and_a_card_of_its_own_are_sent(self) -> None:
        bruno = GRETA | {"first_name": "Bruno", "city": "Berlin"}
        sent = self.sent_for("review", billing=bruno, card="4000 0000 0000 0002")
        _, _, addresses = sent[0]
        self.assertEqual(addresses["shipping_address"], GRETA)
        self.assertEqual(addresses["billing_address"], bruno)
        _, _, payment = sent[-1]
        self.assertEqual(payment["data"], {"card_number": "4000 0000 0000 0002"})

    def test_the_pages_first_request_carries_the_cart(self) -> None:
        def opened(session: MedusaSession) -> Observation:
            with session.page() as page:
                session.fill_checkout(page, "delivery")
                page.goto("/dk/checkout?step=delivery")
            return Observation("clean", "")

        self.run_checks("medusa", opened=opened)
        pages = [asked for asked in self.store.cookies if asked[0] == "/dk/checkout"]
        self.assertEqual(pages, [("/dk/checkout", "_medusa_cart_id=cart_1")])

    def test_a_refused_request_is_an_error_not_a_state(self) -> None:
        def refused(path: str, status: int) -> Callable[[MedusaSession], Observation]:
            def check(session: MedusaSession) -> Observation:
                with (
                    patch.dict(self.store.api, {path: (status, {})}),
                    session.page() as page,
                ):
                    session.fill_checkout(page, "review")
                return Observation("planted", "")

            return check

        checks, errors = {}, []
        for method, path in (
            ("POST", self.CART),
            ("GET", "/store/shipping-options"),
            ("POST", f"{self.CART}/shipping-methods"),
            ("POST", "/store/payment-collections"),
            ("POST", self.SESSIONS),
        ):
            for status in (202, 500):
                name = f"{method} {path} {status}"
                checks[name] = refused(path, status)
                error = f"StoreError: {method} {path} returned {status}"
                errors.append({"case": name, "error": error})
        self.assertEqual(self.run_checks("medusa", **checks), errors)

    def test_a_completion_that_places_no_order_is_an_error_not_a_state(self) -> None:
        """The store answers it with 200 and the cart."""
        for status, kind, state in (
            (200, "order", "clean"),
            (500, "unknown_error", "planted"),
            (200, "cart", None),
        ):
            answer = {f"{self.CART}/complete": (status, {"type": kind})}
            with (
                self.subTest(status=status, kind=kind),
                patch.dict(self.store.api, answer),
            ):
                (line,) = self.run_checks("medusa", "medusa-bug-018")
                self.assertEqual(line.get("state"), state, line)

    def test_an_unknown_step_is_refused_before_any_request(self) -> None:
        for step in ("address", "Review", ""):
            with (
                self.subTest(step=step),
                self.assertRaisesRegex(ValueError, f"^no cart .* step {step!r}$"),
            ):
                self.sent_for(step)
            self.assertEqual(
                [path for _, path, _ in self.store.sent],
                ["/test-api/reset?fixture=seed"],
            )


SIGNED_IN = "/auth/customer/emailpass"
SEEDED_ORDER = "/store/orders/order_01MAFYX387XK0YH6TDH287SZ7R"
# What the seeded customer's saved address holds, as medusa/verify.py reads it.
ASTRID = {
    "first_name": "Astrid",
    "last_name": "Holm",
    "address_1": "Testvej 12",
    "postal_code": "2100",
    "city": "Copenhagen",
    "country_code": "dk",
}


class SignInTest(ChecksTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.store.api = {SIGNED_IN: (200, {"token": "fake-login-token"})}

    def test_only_the_returned_context_sends_the_token(self) -> None:
        def signed_in(session: MedusaSession) -> Observation:
            customer = session.sign_in()
            customer.post("/store/carts")
            session.api.get("/store/regions")
            return Observation("clean", "")

        self.run_checks("medusa", signed_in=signed_in)
        customer = {"email": "customer@medusa.test", "password": "fake-fixture-pw"}
        self.assertEqual(
            self.store.sent,
            [
                ("POST", "/test-api/reset?fixture=seed", None),
                ("POST", SIGNED_IN, customer),
                ("POST", "/store/carts", None),
                ("GET", "/store/regions", None),
            ],
        )
        self.assertEqual(
            self.store.tokens[1:],
            [
                (SIGNED_IN, None),
                ("/store/carts", "Bearer fake-login-token"),
                ("/store/regions", None),
            ],
        )
        self.assertEqual(self.store.keys, [medusa_session.KEY] * 3)

    def test_the_pages_first_request_carries_the_token(self) -> None:
        def opened(*, signed_in: bool) -> Callable[[MedusaSession], Observation]:
            def check(session: MedusaSession) -> Observation:
                with session.page() as page:
                    session.sign_in(page) if signed_in else session.sign_in()
                    page.goto("/dk/account")
                return Observation("clean", "")

            return check

        # A page that wasn't named stays signed out, in a check of its own and after one.
        checks = {"named": opened(signed_in=True), "unnamed": opened(signed_in=False)}
        self.run_checks("medusa", **checks)
        pages = [cookie for path, cookie in self.store.cookies if path == "/dk/account"]
        self.assertEqual(pages, ["_medusa_jwt=fake-login-token", None])

    def test_a_refused_sign_in_is_an_error_not_a_state(self) -> None:
        def signed_in(session: MedusaSession) -> Observation:
            session.sign_in()
            return Observation("planted", "")

        for status in (202, 401, 500):
            with self.subTest(status=status):
                self.store.api[SIGNED_IN] = (status, {"token": "fake-login-token"})
                (line,) = self.run_checks("medusa", signed_in=signed_in)
                error = f"StoreError: POST {SIGNED_IN} returned {status}"
                self.assertEqual(line, {"case": "signed_in", "error": error})

    def test_a_sign_in_without_a_token_is_an_error_that_quotes_nothing(self) -> None:
        def signed_in(session: MedusaSession) -> Observation:
            session.sign_in()
            return Observation("planted", "")

        def fine(_session: MedusaSession) -> Observation:
            return Observation("clean", "'fine'")

        answers: list[dict[str, object]] = [{}, {"token": None}]
        answers.append({"location": "fake-login-token"})
        for answer in answers:
            with self.subTest(answer=answer):
                self.store.api[SIGNED_IN] = (200, answer)
                lines = self.run_checks("medusa", signed_in=signed_in, fine=fine)
                error = f"StoreError: POST {SIGNED_IN} returned no token"
                failed = {"case": "signed_in", "error": error}
                after = {"case": "fine", "state": "clean", "detail": "'fine'"}
                self.assertEqual(lines, [failed, after])

    def test_no_error_holds_the_password_or_the_token(self) -> None:
        nowhere = f"http://127.0.0.1:{closed_port()}"

        def refused(session: MedusaSession) -> Observation:
            echoed = {"message": "fake-fixture-pw", "token": "fake-login-token"}
            with patch.dict(self.store.api, {SIGNED_IN: (401, echoed)}):
                session.sign_in()
            return Observation("clean", "")

        def unreached(session: MedusaSession) -> Observation:
            api = session.playwright.request.new_context(base_url=nowhere)
            with patch.object(session, "api", api):
                session.sign_in()
            return Observation("clean", "")

        def then_the_store_fails(session: MedusaSession) -> Observation:
            session.sign_in().get(f"{nowhere}/store/orders")
            return Observation("clean", "")

        def then_the_page_fails(session: MedusaSession) -> Observation:
            with session.page() as page:
                session.sign_in(page)
                page.goto(f"{nowhere}/dk/account")
            return Observation("clean", "")

        checks = (refused, unreached, then_the_store_fails, then_the_page_fails)
        lines = self.run_checks("medusa", **{c.__name__: c for c in checks})
        for line in lines:
            with self.subTest(case=line["case"]):
                self.assertEqual(set(line), {"case", "error"})
                self.assertNotIn("fake-", line["error"])


class LoadableOrderTest(ChecksTestCase):
    CART = "/store/carts/cart_1"
    SESSIONS = "/store/payment-collections/paycol_1/payment-sessions"

    def setUp(self) -> None:
        super().setUp()
        sizes = [{"id": f"shirt_{size}", "title": size} for size in ("S", "M", "L")]
        products = [
            {"handle": "shorts", "variants": [{"id": "shorts_M", "title": "M"}]},
            {"handle": "sweatshirt", "variants": sizes},
        ]
        options = [
            {"id": "so_express", "name": "Express Shipping"},
            {"id": "so_standard", "name": "Standard Shipping"},
        ]
        collection = {"payment_collection": {"id": "paycol_1"}}
        self.placed = {"type": "order", "order": {"id": "order_2"}}
        self.store.api = {
            SIGNED_IN: (200, {"token": "fake-login-token"}),
            SEEDED_ORDER: (500, {}),
            "/store/regions": (200, {"regions": [{"id": "reg_1"}]}),
            "/store/products": (200, {"products": products}),
            "/store/carts": (200, {"cart": {"id": "cart_1"}}),
            "/store/shipping-options": (200, {"shipping_options": options}),
            f"{self.CART}/shipping-methods": (200, {}),
            "/store/payment-collections": (200, collection),
            self.SESSIONS: (200, {}),
            f"{self.CART}/complete": (200, self.placed),
        }

    def found(self, session: MedusaSession) -> Observation:
        return Observation("clean", session.loadable_order(session.sign_in()))

    def line(self) -> dict[str, str]:
        """The check's result line, after which `store.sent` starts with its first
        request for an order."""
        self.store.sent.clear()
        self.store.tokens.clear()
        (line,) = self.run_checks("medusa", found=self.found)
        del self.store.sent[:2]  # the reset and the sign-in
        del self.store.tokens[:2]
        return line

    def test_a_seeded_order_that_loads_is_the_one_and_none_is_placed(self) -> None:
        self.store.api[SEEDED_ORDER] = (200, {"order": {}})
        seeded = SEEDED_ORDER.removeprefix("/store/orders/")
        self.assertEqual(self.line().get("detail"), seeded)
        self.assertEqual(self.store.sent, [("GET", SEEDED_ORDER, None)])

    def test_a_500_places_one_order_like_it_with_the_manual_provider(self) -> None:
        line = self.line()
        self.assertEqual(line.get("detail"), "order_2", line)
        cart = {
            "region_id": "reg_1",
            "email": "customer@medusa.test",
            "items": [{"variant_id": "shirt_M", "quantity": 2}],
            "shipping_address": ASTRID,
            "billing_address": ASTRID,
        }
        sessions = {"provider_id": "pp_system_default"}
        self.assertEqual(
            self.store.sent,
            [
                ("GET", SEEDED_ORDER, None),
                ("GET", "/store/regions", None),
                ("GET", "/store/products?fields=handle,*variants", None),
                ("POST", "/store/carts", cart),
                ("GET", "/store/shipping-options?cart_id=cart_1", None),
                (
                    "POST",
                    f"{self.CART}/shipping-methods",
                    {"option_id": "so_standard"},
                ),
                ("POST", "/store/payment-collections", {"cart_id": "cart_1"}),
                ("POST", self.SESSIONS, sessions),
                ("POST", f"{self.CART}/complete", None),
            ],
        )
        sent = {token for _, token in self.store.tokens}
        self.assertEqual(sent, {"Bearer fake-login-token"})

    def test_any_other_answer_is_an_error_and_places_nothing(self) -> None:
        for status in (202, 401, 404, 503):
            with self.subTest(status=status):
                self.store.api[SEEDED_ORDER] = (status, {})
                error = f"StoreError: GET {SEEDED_ORDER} returned {status}"
                self.assertEqual(self.line(), {"case": "found", "error": error})
                self.assertEqual(self.store.sent, [("GET", SEEDED_ORDER, None)])

    def test_an_order_that_isnt_placed_is_an_error(self) -> None:
        gets = ("/store/regions", "/store/products", "/store/shipping-options")
        for path in list(self.store.api)[2:]:
            method = "GET" if path in gets else "POST"
            for status in (202, 500):
                with (
                    self.subTest(path=path, status=status),
                    patch.dict(self.store.api, {path: (status, {})}),
                ):
                    error = f"StoreError: {method} {path} returned {status}"
                    self.assertEqual(self.line(), {"case": "found", "error": error})
        # The store answers 200 with the cart when its payment isn't authorized.
        refused = {"type": "cart", "cart": {}, "error": {}}
        self.store.api[f"{self.CART}/complete"] = (200, refused)
        error = f"StoreError: POST {self.CART}/complete placed no order"
        self.assertEqual(self.line(), {"case": "found", "error": error})


class ChooseCountryTest(ChecksTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.store.pages |= {"/dk": MENU, "/de/store": f"<!doctype html>{SLOW}"}

    def choice(self, name: str) -> dict[str, str]:
        """The result line of a check that chooses this country."""

        def chosen(session: MedusaSession) -> Observation:
            with session.page() as page:
                page.goto("/dk")
                session.settle(page)
                session.choose_country(page, name)
                arrived = page.evaluate("document.body.dataset.arrived ?? null")
                found = [urlsplit(page.url).path, arrived]
            return classify(found, ["/de/store", "yes"], ["/dk", None])

        (line,) = self.run_checks("medusa", chosen=chosen)
        return line

    def test_it_opens_the_menu_and_the_list_and_picks_the_country(self) -> None:
        line = self.choice("Germany")
        self.assertEqual(line.get("state"), "clean", line)

    def test_a_country_that_isnt_listed_is_an_error_not_a_state(self) -> None:
        with patch.object(medusa_session, "PATIENCE_MS", 3000):
            line = self.choice("Norway")
        self.assertEqual(set(line), {"case", "error"})
        self.assertRegex(line["error"], r"^TimeoutError: .*3000ms exceeded")


class SearchInDrawerTest(ChecksTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.store.titles = ["Medusa Sweatshirt"]
        search_page = "<!doctype html><h1 data-testid=search-container>Search"
        self.store.pages |= {"/dk": SEARCH, "/dk/search": search_page}

    def search(self) -> dict[str, str]:
        """The result line of a check that searches in the drawer."""

        def found(session: MedusaSession) -> Observation:
            with session.page() as page:
                session.search_in_drawer(page, "sweatshirt")
                typed = page.get_by_test_id("search-input").input_value()
                shown = [typed, page.locator("p").inner_text()]
            results = ["sweatshirt", "Medusa Sweatshirt"]
            return classify(shown, results, ["sweatshirt", "Searching"])

        (line,) = self.run_checks("medusa", found=found)
        return line

    def test_it_types_once_the_page_has_settled(self) -> None:
        """Until its script has run, the link opens the search page."""
        line = self.search()
        self.assertNotIn("error", line)
        self.assertNotIn("/dk/search", [path for _, path in self.store.asked])

    def test_it_reads_the_result_of_a_search_sent_after_the_typing(self) -> None:
        line = self.search()
        self.assertEqual(line.get("state"), "clean", line)

    def test_a_click_that_opens_the_search_page_is_an_error(self) -> None:
        self.store.pages["/dk"] = SEARCH.partition("<script>")[0]
        line = self.search()
        error = "StoreError: the search opened /dk/search, not the drawer"
        self.assertEqual(line, {"case": "found", "error": error})


class SmokeTest(ChecksTestCase):
    def smoke(self) -> dict[str, str]:
        (line,) = self.run_checks("medusa", "medusa-smoke")
        return line

    def test_it_passes_on_a_store_that_works(self) -> None:
        line = self.smoke()
        self.assertEqual(line.get("state"), "clean", line)
        self.assertRegex(line["detail"], rf"\d+ requests, all to {self.origin}$")

    def test_each_part_must_hold(self) -> None:
        elsewhere = f"<img src='{self.address}/bench-media/tee.png'>"
        for pages, titles, error in (
            ({}, [*self.store.titles[:3], "Medusa Cap"], "StoreError: the store lists"),
            ({}, [], "AssertionError: Locator expected to have count '4'"),
            (
                {"/dk/products/t-shirt": PRODUCT.replace("€12.00", "€10.00")},
                self.store.titles,
                "AssertionError: Locator expected to have text",
            ),
            (
                {"/dk/products/t-shirt": PRODUCT + elsewhere},
                self.store.titles,
                "StoreError: requests to other origins: ['http://localhost:",
            ),
        ):
            with (
                self.subTest(error=error),
                patch.object(medusa_session, "PATIENCE_MS", 3000),
                patch.object(self.store, "titles", titles),
                patch.object(self.store, "pages", pages),
            ):
                line = self.smoke()
                self.assertTrue(line.get("error", "").startswith(error), line)

    def test_the_browser_itself_must_call_the_search(self) -> None:
        titles = "".join(
            f"<a><p data-testid=product-title>{t}" for t in self.store.titles
        )
        self.store.pages["/dk/store"] = f"<div data-testid=products-list>{titles}</div>"
        error = "StoreError: the browser sent no POST /store/search"
        self.assertEqual(self.smoke(), {"case": "medusa-smoke", "error": error})


class ImportTest(unittest.TestCase):
    """toggle_checks.py runs as __main__, so a module of its own that imported it
    back would load a second copy, whose checks are lost."""

    def run_python(self, *args: str) -> str:
        harness = Path(toggle_checks.__file__).parent
        done = subprocess.run(
            [sys.executable, *args],
            cwd=harness,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout

    def test_the_session_module_doesnt_import_the_checks(self) -> None:
        code = "import sys, medusa_session; print('toggle_checks' in sys.modules)"
        self.assertEqual(self.run_python("-c", code), "False\n")

    def test_the_list_holds_both_apps_checks(self) -> None:
        listed = json.loads(self.run_python("toggle_checks.py", "--list"))
        self.assertIn("conduit-bug-001", listed)
        self.assertIn("medusa-smoke", listed)


if __name__ == "__main__":
    unittest.main()
