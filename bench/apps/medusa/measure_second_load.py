"""Counts how often a product's page loads a second time just after it opens, and how often a size
chosen at once is lost (README.md, "Verification"). Each visit opens the T-shirt's page in a fresh
browser context, by its address or through its card in the store, and clicks XL as soon as it can.
A visit whose requests haven't all ended after a minute is counted apart, because its page may
still change.
It needs what verify_browser.py needs, and a clean stack that nothing else is using. It resets the
store first and changes nothing in it.

Run: python measure_second_load.py <compose project> [--visits N] [--no-click]
     --visits is for each way of opening the page, 100 unless given.
     --no-click only opens the page, which shows whether the click has a part in the second load.
     Set MEDUSA_BENCH_PORT when the stack isn't on port 4200.
"""

import argparse
import sys
from collections import Counter

import verify
from playwright.sync_api import Error, expect
from verify import Failed, Stack
from verify_browser import PATIENCE_MS, Shopper, chromium

PRICES = {"€10.00": "S", "€12.00": "XL"}


def visit(browser, stack, by_card, click):
    """How many times the page loaded, once or twice, and the size it settled on. None when it
    never settled."""
    shopper = Shopper(browser, stack, [])
    page, documents = shopper.page, []
    if by_card:
        page.goto("/dk/store")
        shopper.log.settle(page)
    page.on("request", lambda r: r.is_navigation_request() and documents.append(r.url))
    if by_card:
        # The store opens the page without loading a document.
        shopper.on("products-list").get_by_role("link", name="Medusa T-Shirt").click()
    else:
        page.goto("/dk/products/t-shirt", wait_until="commit")
    if click:
        shopper.on("option-button").get_by_text("XL", exact=True).click()
    page.wait_for_url("**?v_id=*")
    try:
        shopper.log.settle(page)
    except Failed:
        shopper.context.close()
        return None
    price = page.locator("form").get_by_test_id("product-price").inner_text()
    verify.expect(price in PRICES, f"the price is {price!r}")
    shopper.context.close()
    return len(documents) + by_card, PRICES[price]


def line(way, seen, click):
    visits, unsettled, parts = seen.total(), seen.pop(None, 0), []
    for loads in sorted({loads for loads, _ in seen} | {1, 2}):
        kept, lost = seen[loads, "XL"], seen[loads, "S"]
        sizes = f" ({kept} kept XL, {lost} lost it)" if click else ""
        parts.append(f"loaded {loads}x: {kept + lost}{sizes}")
    if unsettled:
        parts.append(f"never settled: {unsettled}")
    return f"{way}, {visits} visits: {'; '.join(parts)}"


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("project")
    parser.add_argument("--visits", type=int, default=100)
    parser.add_argument("--no-click", dest="click", action="store_false")
    args = parser.parse_args()
    expect.set_options(timeout=PATIENCE_MS)
    try:
        stack = Stack(args.project)
        stack.fresh()
        with chromium() as browser:
            for by_card, way in ((False, "by its address"), (True, "through its card")):
                visits = (visit(browser, stack, by_card, args.click) for _ in range(args.visits))
                print(line(way, Counter(visits), args.click), flush=True)
    except (Failed, Error, AssertionError) as error:
        sys.exit(f"FAIL  {type(error).__name__}: {error}")


if __name__ == "__main__":
    main()
