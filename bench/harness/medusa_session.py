"""Medusa's side of the toggle checks (ADR-0023): the store's API, its pages at the
origin they were built for, and waits that end as an error.

toggle_checks.py imports it inside the checks image, so it needs Playwright and
polling.py only. It must not import toggle_checks.py: that file runs as __main__,
so the import would load a second copy, whose CHECKS are not the ones that run.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    Request,
    Response,
    WebError,
    expect,
)
from polling import NotSettledError

# compose.yaml's publishable key. It is public by design: every page holds it.
KEY = "pk_medusa-bench-public-fixture"
# The machine may be busy, so a slow step is given this long before it is an error.
PATIENCE_MS = 60_000
PRODUCTS = [
    f"Medusa {name}" for name in ("Shorts", "Sweatpants", "Sweatshirt", "T-Shirt")
]


class StoreError(Exception):
    """The store did something no check can read a state from."""


def browser_args(origin: str, address: str) -> list[str]:
    """Chromium's switch that opens ``origin`` at ``address``.

    The storefront's pages call the origin their image was built for, the stack's
    address on the host, and the backend answers that origin only. On the stack's
    own network it leads nowhere, so the browser connects to the gateway instead.
    To the page, and to its cookies, the origin stays what it is on the host.
    """
    gateway = urlsplit(address)
    target = f"{gateway.hostname}:{gateway.port or 80}"
    return [f"--host-resolver-rules=MAP {urlsplit(origin).netloc} {target}"]


def never_read(response: Response) -> bool:
    """Whether no script reads this answer, so that its request can stay open for good.

    - The type "other" is the browser's own: it gave the page a stale copy from its
      cache (`stale-while-revalidate`), and now refreshes the copy for the next time.
    - Next.js drops the answer of a prefetch that failed. It reads any other prefetch,
      and may show a page from it.
    """
    request = response.request
    return request.resource_type == "other" or (
        response.status >= 400 and "next-router-prefetch" in request.headers
    )


class Traffic:
    """What a browser context asked for, which requests are still under way, and the
    names of the uncaught errors in its pages, such as ``["TypeError"]``."""

    def __init__(self, context: BrowserContext) -> None:
        self.requests: list[tuple[str, str]] = []
        self.under_way: set[Request] = set()
        self.errors: list[str] = []
        self.last_event = time.monotonic()
        context.on("request", self._request)
        context.on("response", self._response)
        context.on("requestfinished", self._ended)
        context.on("requestfailed", self._ended)
        context.on("weberror", self._uncaught)

    def _request(self, request: Request) -> None:
        self.requests.append((request.method, request.url))
        self.under_way.add(request)
        self.last_event = time.monotonic()

    def _response(self, response: Response) -> None:
        """An answer's headers. Its body, which can change the page, is still to come."""
        if response.request.is_navigation_request():
            # The new document drops the old one's requests without an event for them,
            # and asks for its own scripts only after this answer.
            self.under_way = {response.request}
        elif never_read(response):
            self.under_way.discard(response.request)
        self.last_event = time.monotonic()

    def _ended(self, request: Request) -> None:
        self.under_way.discard(request)
        self.last_event = time.monotonic()

    def _uncaught(self, error: WebError) -> None:
        self.errors.append(error.error.name or "Error")

    def settled(self) -> bool:
        return not self.under_way and time.monotonic() - self.last_event >= 1


class MedusaSession:
    """A sandboxed browser plus the store's API, for one run of the checks."""

    def __init__(
        self, playwright: Playwright, browser: Browser, address: str, origin: str
    ) -> None:
        self.api = playwright.request.new_context(
            base_url=address,
            extra_http_headers={"x-publishable-api-key": KEY},
            timeout=PATIENCE_MS,
        )
        self.browser = browser
        self.origin = origin
        self.traffic: dict[BrowserContext, Traffic] = {}
        expect.set_options(timeout=PATIENCE_MS)

    def reset(self) -> None:
        response = self.api.post("/test-api/reset?fixture=seed")
        if response.status != 204:
            raise StoreError(f"reset returned {response.status}")

    @contextmanager
    def page(self) -> Iterator[Page]:
        """A page in a fresh context at the stack's origin."""
        context = self.browser.new_context(
            base_url=self.origin,
            viewport={"width": 1280, "height": 800},
            timezone_id="UTC",
        )
        context.set_default_timeout(PATIENCE_MS)
        self.traffic[context] = Traffic(context)
        try:
            yield context.new_page()
        finally:
            context.close()

    def settle(self, page: Page) -> None:
        """Wait until every request has ended and none has followed for a second.

        Read a state only after this. It isn't network idle: a request that no script
        reads can stay open for good (`never_read`).
        """
        traffic = self.traffic[page.context]
        deadline = time.monotonic() + PATIENCE_MS / 1000
        while not traffic.settled():
            if time.monotonic() >= deadline:
                waiting = sorted(urlsplit(r.url).path for r in traffic.under_way)
                raise NotSettledError(
                    f"the page is still loading after {PATIENCE_MS / 1000} s: {waiting}"
                )
            page.wait_for_timeout(100)

    def open_store(self, page: Page) -> None:
        """Open the store's list and wait until it has settled on the four products."""
        page.goto("/dk/store")
        titles = page.get_by_test_id("products-list").get_by_test_id("product-title")
        expect(titles).to_have_count(len(PRODUCTS))
        listed = sorted(titles.all_inner_texts())
        if listed != PRODUCTS:
            raise StoreError(f"the store lists {listed}, not {PRODUCTS}")
        self.settle(page)

    def open_product(self, page: Page, handle: str) -> None:
        """Open a product's page and wait until it has settled on its first size."""
        # Until its script has added the size to its address, a click on an option can be
        # lost, or make Next.js load the page again (the app's README, "Verification").
        page.goto(f"/dk/products/{handle}", wait_until="commit")
        page.wait_for_url("**?v_id=*")
        self.settle(page)

    def choose_country(self, page: Page, name: str) -> None:
        """Choose a shipping country in the header's menu, and settle on what follows."""
        page.get_by_test_id("nav-menu-button").click()
        # The countries are in the page only while the pointer is on their row, as it is
        # after this click.
        page.get_by_role("button", name=re.compile("^Shipping to:")).click()
        page.get_by_role("option", name=name, exact=True).click()
        self._settle_late(page)

    def search_in_drawer(self, page: Page, words: str) -> None:
        """Open the home page, type these words in the header's search, and settle."""
        page.goto("/dk")
        # Until its script has run, the search is a link to a page of its own.
        self.settle(page)
        page.get_by_test_id("nav-search-button").click()
        field = page.get_by_test_id("search-input")
        # The search page has a field too, under another ID.
        field.or_(page.get_by_test_id("store-search-input")).wait_for()
        path = urlsplit(page.url).path
        if path != "/dk":
            raise StoreError(f"the search opened {path}, not the drawer")
        field.fill(words)
        self._settle_late(page)

    def _settle_late(self, page: Page) -> None:
        """Settle after an action that can send its first request late, or none at all.

        ``settle`` counts from the last request, so on a page that has been idle for a
        second it returns at once. The drawer sends its search 250 ms after the typing.
        """
        page.wait_for_timeout(1000)
        self.settle(page)

    def fill_cart(
        self, page: Page, lines: Mapping[str, int], code: str | None = None
    ) -> str:
        """Give the page's shopper a cart with these products, and return the cart's ID.

        ``lines`` maps each product's handle to a quantity, in the order they are added.
        Each gets the product's first variant. ``code`` is a promotion code to apply.

        Call it before the page is opened: the storefront keeps the cart it has read, and
        a change made here afterwards doesn't show, even after a reload. The cart is made
        through the store's API, so no flag on the store's pages touches it, and the
        browser gets its ID in the storefront's own cookie.
        """
        (region,) = self._ask("GET", "/store/regions")["regions"]
        listed = self._ask("GET", "/store/products?fields=handle,*variants")["products"]
        first = {p["handle"]: p["variants"][0]["id"] for p in listed}
        made = self._ask("POST", "/store/carts", region_id=region["id"])
        cart: str = made["cart"]["id"]
        for handle, quantity in lines.items():
            # One request for each: the page sorts the lines by the time they were added.
            line = {"variant_id": first[handle], "quantity": quantity}
            self._ask("POST", f"/store/carts/{cart}/line-items", **line)
        if code is not None:
            self._ask("POST", f"/store/carts/{cart}", promo_codes=[code])
        page.context.add_cookies(
            [{"name": "_medusa_cart_id", "value": cart, "url": self.origin}]
        )
        return cart

    def _ask(self, method: str, path: str, **data: object) -> Any:
        """The store's answer, once it is 200."""
        response = self.api.fetch(path, method=method, data=data or None)
        if response.status != 200:
            asked = f"{method} {path.partition('?')[0]}"
            raise StoreError(f"{asked} returned {response.status}")
        return response.json()


def smoke(session: MedusaSession) -> str:
    """Whether a check can work on this stack at all; needs a store that was just reset."""
    with session.page() as page:
        session.open_store(page)
        session.open_product(page, "t-shirt")
        page.get_by_test_id("option-button").get_by_text("XL", exact=True).click()
        price = page.locator("form").get_by_test_id("product-price")
        expect(price).to_have_text("€12.00")
        session.settle(page)

        requests = session.traffic[page.context].requests
    outside = sorted({u for _, u in requests if not u.startswith(f"{session.origin}/")})
    if outside:
        raise StoreError(f"requests to other origins: {outside}")
    if ("POST", f"{session.origin}/store/search") not in requests:
        raise StoreError("the browser sent no POST /store/search")
    return f"four products, XL at €12.00, {len(requests)} requests, all to {session.origin}"
