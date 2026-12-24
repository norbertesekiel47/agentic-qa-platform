"""Shops in a running Medusa stack with a browser (README.md, "Verification"). It needs
Docker and Playwright with its Chromium, both from the workspace. It places orders, stops
the backend and recreates the containers, so point it at a stack nothing else is using.

Run: python verify_browser.py <compose project> [check ...] [--screens DIR]
     The checks are checkout, declined, reset and failure; without a name, all four run.
     --screens saves the payment step and the decline, 390 px and 1440 px wide, in DIR.
"""

import argparse
import re
import sys
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import verify
from playwright.sync_api import Error, expect, sync_playwright
from verify import ADDRESS, CARD, DECLINED_CARD, EMAIL, Failed, Stack

# The machine may be busy, so a slow step is given this long before it counts as failed.
PATIENCE_MS = 60_000
DECLINED = "Your payment was declined. Please try again or use a different payment method."
GUEST = "guest@medusa.test"


def never_read(response):
    """Whether no script reads this answer, so that its request can stay open for good: the
    browser's own refresh of its cache (the type "other"), or a prefetch that failed, which
    Next.js drops. bench/harness/medusa_session.py has the same rule."""
    request = response.request
    return request.resource_type == "other" or (
        response.status >= 400 and "next-router-prefetch" in request.headers
    )


class Log:
    """What a browser context asked for, and what went wrong in it."""

    def __init__(self, context, origin):
        self.origin = origin
        self.hosts = Counter()
        self.statuses = []
        self.console_errors = []
        self.exceptions = []
        self.service_workers = []
        self.under_way = set()
        self.last_event = time.monotonic()
        context.on("request", self.request)
        context.on("response", self.response)
        context.on("requestfinished", self.ended)
        context.on("requestfailed", self.ended)
        context.on("console", self.console)
        context.on("weberror", lambda error: self.exceptions.append(str(error.error)))
        context.on("serviceworker", lambda worker: self.service_workers.append(worker.url))
        context.on("page", self.opened)

    def opened(self, page):
        page.on("websocket", lambda socket: self.reached(socket.url))

    def reached(self, url):
        parts = urlsplit(url)
        if parts.scheme not in ("data", "blob", "about"):
            self.hosts[f"{parts.scheme}://{parts.netloc}"] += 1

    def request(self, request):
        self.reached(request.url)
        self.under_way.add(request)
        self.last_event = time.monotonic()

    def ended(self, request):
        self.under_way.discard(request)
        self.last_event = time.monotonic()

    def response(self, response):
        if response.status >= 400:
            path = urlsplit(response.url).path
            self.statuses.append((response.status, response.request.method, path))
        if response.request.is_navigation_request():
            # The new document drops the old one's requests without an event for them, and asks
            # for its own scripts only after this answer.
            self.under_way = {response.request}
        elif never_read(response):
            self.under_way.discard(response.request)
        self.last_event = time.monotonic()

    def console(self, message):
        if message.type == "error":
            self.console_errors.append(f"{message.text} ({message.location['url']})")

    def settle(self, page):
        """Waits until every request has ended and none has followed for a second.

        Not network idle: a request that no script reads can stay open for good.
        """
        deadline = time.monotonic() + PATIENCE_MS / 1000
        while self.under_way or time.monotonic() - self.last_event < 1:
            verify.expect(
                time.monotonic() < deadline, f"still under way: {[r.url for r in self.under_way]}"
            )
            page.wait_for_timeout(100)

    def server_errors(self):
        return [answer for answer in self.statuses if answer[0] >= 500]

    def problems(self):
        """Every way the context wasn't clean; empty when it was."""
        outside = {host: n for host, n in self.hosts.items() if host != self.origin}
        found = {
            "requests to other origins": outside,
            "console errors": dict(Counter(self.console_errors)),
            "uncaught exceptions": self.exceptions,
            "answers of 400 and over": dict(Counter(self.statuses)),
            "service workers": self.service_workers,
        }
        return [f"{name}: {value}" for name, value in found.items() if value]

    def expect_clean(self, page):
        self.settle(page)
        verify.expect(not self.problems(), "the browser's log isn't clean")


class Shopper:
    """A page in a fresh browser context, and the steps a shopper takes on it."""

    def __init__(self, browser, stack, logs):
        origin = f"http://{stack.address}"
        self.context = browser.new_context(
            base_url=origin, viewport={"width": 1280, "height": 900}, timezone_id="UTC"
        )
        self.context.set_default_timeout(PATIENCE_MS)
        self.log = Log(self.context, origin)
        logs.append(self.log)
        self.page = self.context.new_page()

    def on(self, test_id):
        return self.page.get_by_test_id(test_id)

    def sees(self, test_id, text):
        expect(self.on(test_id)).to_have_text(text)

    def arrives(self):
        self.page.goto("/")
        # A page answers clicks only once its scripts have run.
        self.log.settle(self.page)

    def goes_to_the_store(self):
        self.on("nav-menu-button").click()
        self.on("nav-menu-popup").get_by_role("button", name="Shipping to").hover()
        expect(self.page.get_by_role("option")).to_have_count(7)
        self.log.settle(self.page)
        self.on("store-link").click()

    def opens_the_t_shirt(self):
        card = self.on("products-list").get_by_role("link", name="Medusa T-Shirt")
        expect(card.get_by_test_id("price")).to_have_text("€10.00 - €12.00")
        card.click()
        # The page repeats its price in a bar for narrow screens, which stays hidden.
        price = self.page.locator("form").get_by_test_id("product-price")
        expect(price).to_have_text("€10.00")
        # Once its script runs, the page adds the size to its address. A click on an option before
        # that can be lost, or make Next.js load the page again (README.md, "Verification").
        self.page.wait_for_url("**?v_id=*")
        self.log.settle(self.page)

    def chooses_xl(self):
        price = self.page.locator("form").get_by_test_id("product-price")
        first_size = self.page.url
        self.on("option-button").get_by_text("XL", exact=True).click()
        expect(price).to_have_text("€12.00")
        # The address follows the size a moment later, and loading it again keeps XL. That load
        # is also what made each prefetch of this page answer 404 (ADR-0020's 2026-12-23
        # amendment).
        expect(self.page).not_to_have_url(first_size)
        self.page.reload()
        expect(price).to_have_text("€12.00")

    def adds_it(self):
        self.on("add-product-button").click()
        dropdown = self.on("nav-cart-dropdown")
        expect(dropdown.get_by_test_id("cart-item")).to_have_count(1)
        # The pointer keeps the dropdown open, while its links prefetch their pages.
        dropdown.hover()
        self.log.settle(self.page)

    def goes_to_the_cart(self):
        self.on("nav-cart-dropdown").get_by_test_id("go-to-cart-button").click()

    def goes_to_checkout(self):
        self.on("checkout-button").click()

    def chooses_an_address_and_delivery(self, email):
        for field, value in (
            ("first-name", ADDRESS["first_name"]),
            ("last-name", ADDRESS["last_name"]),
            ("address", ADDRESS["address_1"]),
            ("postal-code", ADDRESS["postal_code"]),
            ("city", ADDRESS["city"]),
            ("email", email),
        ):
            self.on(f"shipping-{field}-input").fill(value)
        self.on("shipping-country-select").select_option(ADDRESS["country_code"])
        self.on("submit-address-button").click()
        self.page.get_by_role("radio", name="Standard Shipping").click()
        self.on("submit-delivery-option-button").click()

    def types_the_card(self, number):
        field = self.on("card-number-input")
        field.clear()
        expect(self.on("submit-payment-button")).to_be_disabled()
        # Key by key: a payment option's own keys must not swallow the spaces.
        field.press_sequentially(number)
        expect(field).to_have_value(number)

    def reaches_the_payment_step(self, email=GUEST):
        self.arrives()
        self.goes_to_the_store()
        self.opens_the_t_shirt()
        self.chooses_xl()
        self.adds_it()
        self.goes_to_the_cart()
        self.goes_to_checkout()
        self.chooses_an_address_and_delivery(email)
        self.page.get_by_role("radio", name="Credit card").click()

    def pays_with(self, number):
        self.types_the_card(number)
        self.on("submit-payment-button").click()
        self.on("submit-order-button").click()

    def reads_the_order_number(self):
        expect(self.page.get_by_text("Your order was placed successfully.")).to_be_visible()
        return int(self.on("order-id").inner_text())

    def places_an_order(self, email=GUEST):
        self.reaches_the_payment_step(email)
        self.pays_with(CARD)
        return self.reads_the_order_number()

    def signs_in(self):
        self.arrives()
        self.on("nav-account-link").click()
        self.on("email-input").fill(EMAIL)
        self.on("password-input").fill(verify.customer_password())
        self.on("sign-in-button").click()
        expect(self.on("welcome-message")).to_be_visible()

    def reads_the_account_orders(self):
        self.on("nav-account-link").click()
        self.on("account-nav").get_by_test_id("orders-link").click()
        expect(self.on("order-card").first).to_be_visible()
        return [int(number) for number in self.on("order-display-id").all_inner_texts()]


class Session:
    """What a check gets: the stack, freshly reset, and new shoppers on request."""

    def __init__(self, browser, stack, screens):
        self.browser = browser
        self.stack = stack
        self.screens = screens
        self.logs = []

    def shopper(self):
        return Shopper(self.browser, self.stack, self.logs)

    def photograph(self, shopper, name, element):
        if self.screens is None:
            return
        page = shopper.page
        size = page.viewport_size
        for width in (390, 1440):
            page.set_viewport_size({"width": width, "height": 900})
            element.scroll_into_view_if_needed()
            # The field's label slides above the number; disabled, that transition is finished.
            page.screenshot(
                path=self.screens / f"{name}-{width}.png", full_page=True, animations="disabled"
            )
        page.set_viewport_size(size)


def checkout(session):
    shopper = session.shopper()
    number = shopper.places_an_order()
    verify.expect(number == 2, f"the order is number {number}, not 2")
    shopper.log.expect_clean(shopper.page)
    requests = shopper.log.hosts.total()
    return f"order number 2; {requests} requests, all to {shopper.log.origin}, no console error"


def declined(session):
    shopper, stack = session.shopper(), session.stack
    shopper.reaches_the_payment_step()
    before = stack.orders()
    shopper.types_the_card(DECLINED_CARD)
    session.photograph(shopper, "payment", shopper.on("card-number-input"))
    shopper.on("submit-payment-button").click()
    shopper.on("submit-order-button").click()
    message = shopper.page.get_by_text(DECLINED)
    expect(message).to_be_visible()
    expect(shopper.page).to_have_url(re.compile(r"/dk/checkout\?step=review$"))
    session.photograph(shopper, "declined", message)
    shopper.log.expect_clean(shopper.page)
    after = stack.orders()
    verify.expect(before == after, f"orders went from {before} to {after}")

    shopper.on("edit-payment-button").click()
    shopper.pays_with(CARD)
    number = shopper.reads_the_order_number()
    shopper.log.expect_clean(shopper.page)
    total = stack.orders()
    # The decline left no order, but it used up number 2 (README.md, "The fake card").
    verify.expect((number, total) == (3, before + 1), f"order {number}; {total} orders")
    return f"{DECLINED_CARD} is declined on the review step; the corrected card makes order 3"


def reset(session):
    customer = session.shopper()
    customer.signs_in()
    customer.places_an_order(EMAIL)
    numbers = customer.reads_the_account_orders()
    verify.expect(sorted(numbers) == [1, 2], f"the account lists {numbers} before the reset")
    customer.context.close()

    session.stack.fresh()
    returning = session.shopper()
    returning.signs_in()
    numbers = returning.reads_the_account_orders()
    verify.expect(numbers == [1], f"the account lists {numbers} after the reset")
    number = session.shopper().places_an_order()
    verify.expect(number == 2, f"a guest's order is number {number}, not 2")
    return "after a reset in place, new contexts see order 1 only, and the next is number 2"


def failure(session):
    shopper, stack = session.shopper(), session.stack
    shopper.reaches_the_payment_step()
    shopper.types_the_card(CARD)
    shopper.on("submit-payment-button").click()
    button = shopper.on("submit-order-button")
    expect(button).to_be_enabled()
    shopper.log.expect_clean(shopper.page)
    try:
        stack.compose("stop", "backend")
        button.click()
        message = shopper.on("fake-card-payment-error-message")
        expect(message).to_be_visible()
        shopper.log.settle(shopper.page)
        shown = message.inner_text()
    finally:
        stack.recreate()
    errors, console = shopper.log.server_errors(), shopper.log.console_errors
    found = f"5xx answers: {errors}; console errors: {console}; the message: {shown!r}"
    # Placing the order is a server action, so its request is a POST to the page itself.
    failed = any(answer[1:] == ("POST", "/dk/checkout") for answer in errors)
    verify.expect(failed and console and shown != DECLINED, found)
    return f"without a backend, Place order gives {errors} and {len(console)} console errors"


CHECKS = {check.__name__: check for check in (checkout, declined, reset, failure)}


@contextmanager
def chromium():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(chromium_sandbox=True, env={})
        try:
            yield browser
        finally:
            browser.close()


def run(name, browser, stack, screens):
    """Prints the check's line, and under a failure what the browser logged."""
    session = Session(browser, stack, screens)
    try:
        stack.fresh()
        print(f"ok    {name}: {CHECKS[name](session)}", flush=True)
        return True
    except (Failed, Error, AssertionError, OSError) as error:
        print(f"FAIL  {name}: {type(error).__name__}: {error}", flush=True)
        for problem in (p for log in session.logs for p in log.problems()):
            print(f"      {problem}", flush=True)
        return False


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("project")
    parser.add_argument("checks", nargs="*", metavar="check")
    parser.add_argument("--screens", type=Path)
    args = parser.parse_args()
    expect.set_options(timeout=PATIENCE_MS)
    unknown = set(args.checks) - set(CHECKS)
    if unknown:
        parser.error(f"unknown checks: {', '.join(sorted(unknown))}")
    if args.screens:
        args.screens.mkdir(parents=True, exist_ok=True)
    try:
        stack = Stack(args.project)
        with chromium() as browser:
            results = [run(n, browser, stack, args.screens) for n in args.checks or CHECKS]
        stack.fresh()
    except Failed as error:
        sys.exit(f"FAIL  {error}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
