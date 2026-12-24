"""Checks that a flag leaves no trace in the store (ADR-0022; README.md, "Verification"). A
browser walks one path on the clean app, and again with the self-test flag on, which no code
reads. Everything it can observe on the two walks must be equal. It needs what
verify_browser.py needs. It recreates the containers and places items in a cart, so point it at
a stack nothing else is using; it leaves the stack clean.

Run: python verify_flags.py <compose project>
     Set MEDUSA_BENCH_PORT when the stack isn't on port 4200.
"""

import difflib
import json
import os
import re
import sys
from urllib.parse import urlsplit

from playwright.sync_api import Error, expect
from verify import APP, Failed, Stack
from verify_browser import PATIENCE_MS, Shopper, chromium

SELFTEST = "0000"
WALKS = {"clean": [], f"with {SELFTEST} on": [SELFTEST]}
MEDUSA_ID = re.compile(r"\b([a-z]+)_01[0-9A-HJKMNP-TV-Z]{24}\b")
# A page holds the seeded data's IDs, which are the same on every run and stay as they are.
SEEDED = {match[0] for match in MEDUSA_ID.finditer((APP / "seed/fixture.sql").read_text())}
PAGE = """() => ({
  flags: document.getElementById("app-flags").textContent,
  elements: Array.from(document.querySelectorAll("*"), (element) =>
    [element.localName, ...Array.from(element.attributes, (a) => `${a.name}=${JSON.stringify(a.value)}`)].join(" ")),
  "local storage": Object.entries(localStorage).map(String).sort(),
  "session storage": Object.entries(sessionStorage).map(String).sort(),
})"""


def normalised(text):
    """The text without what differs between any two runs: the IDs Medusa makes during one, the
    cache cookie's UUID and the hash that Next.js adds to a request for page data."""
    text = MEDUSA_ID.sub(lambda id: id[0] if id[0] in SEEDED else f"{id[1]}_<new>", text)
    text = re.sub(r"\b[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", "<uuid>", text)
    return re.sub(r"\b_rsc=[\w-]+", "_rsc=<hash>", text)


class Walk:
    """One walk through the store, and what the browser observed on it: the lines of each
    record, by kind and stop."""

    def __init__(self, browser, stack, flags):
        self.flags = flags
        self.records = {}
        self.wrong_lists = []
        self.documents = []
        self.shopper = Shopper(browser, stack, [])
        self.log = self.shopper.log
        self.requests = []
        self.console = []
        self.shopper.context.on("request", self.request)
        self.shopper.context.on(
            "console", lambda message: self.console.append(f"{message.type}: {message.text}")
        )

    def request(self, request):
        self.requests.append(f"{request.method} {request.url}")
        if request.is_navigation_request():
            self.documents.append(request)

    def record(self, kind, stop, lines):
        self.records[kind, stop] = [normalised(line) for line in lines]

    def record_set(self, kind, stop, lines):
        self.records[kind, stop] = sorted({normalised(line) for line in lines})

    def stop(self, name):
        page = self.shopper.page
        self.log.settle(page)
        found = page.evaluate(PAGE)
        served = json.loads(found.pop("flags"))
        if served != self.flags:
            self.wrong_lists.append(f"{name}: the page's list is {served}, not {self.flags}")
        # Next.js sends a page's data in as many inline scripts as the stream had chunks, and adds
        # the others as they load, so the scripts' number and order differ between any two runs.
        elements = found.pop("elements")
        scripts = [line for line in elements if line.split()[0] == "script"]
        self.record("elements", name, [line for line in elements if line.split()[0] != "script"])
        self.record_set("script elements", name, scripts)
        for kind, lines in found.items():
            self.record(kind, name, lines)
        self.record("accessibility snapshot", name, page.aria_snapshot(mode="ai").splitlines())
        # An expiry is a moment, so it differs between any two runs. Whether there is one doesn't.
        cookies = [c | {"expires": c["expires"] != -1} for c in self.shopper.context.cookies()]
        self.record("cookies", name, sorted(json.dumps(c, sort_keys=True) for c in cookies))

    def take(self):
        shopper = self.shopper
        shopper.arrives()
        self.stop("home")
        shopper.goes_to_the_store()
        expect(shopper.on("products-list").get_by_role("link")).to_have_count(4)
        self.stop("store")
        shopper.opens_the_t_shirt()
        self.stop("T-shirt")
        shopper.chooses_xl()
        self.stop("T-shirt in XL, reloaded")
        shopper.adds_it()
        self.stop("T-shirt, added to the cart")
        shopper.goes_to_the_cart()
        expect(shopper.on("product-row")).to_have_count(1)
        self.stop("cart")
        shopper.goes_to_checkout()
        expect(shopper.on("shipping-first-name-input")).to_be_visible()
        self.stop("checkout's first step")
        shopper.page.goto("/dk/account")
        expect(shopper.on("sign-in-button")).to_be_visible()
        self.stop("sign-in page")
        # Next.js cancels and repeats prefetches, and sometimes loads the product page twice, so
        # the number and order of requests and console messages differ between any two runs.
        self.record_set("requests", "the walk", self.requests)
        self.record_set("console", "the walk", self.console)
        self.record("uncaught exceptions", "the walk", self.log.exceptions)

    def sizes(self):
        return [
            f"{urlsplit(request.url).path} {request.sizes()['responseBodySize']}"
            for request in self.documents
        ]


def walk(browser, stack, flags):
    os.environ["BENCH_FLAGS"] = ",".join(flags)
    stack.recreate()
    taken = Walk(browser, stack, flags)
    taken.take()
    print(f"      document sizes in bytes: {', '.join(taken.sizes())}", flush=True)
    taken.shopper.context.close()
    return taken


def differences(clean, flagged):
    """Every line that is in one walk's records only, by kind."""
    found = {}
    for kind, stop in clean.records:
        before, after = clean.records[kind, stop], flagged.records[kind, stop]
        for line in difflib.unified_diff(before, after, n=0, lineterm=""):
            if not line.startswith(("---", "+++", "@@")):
                found.setdefault(kind, []).append(f"{stop}: {line}")
    lists = clean.wrong_lists + flagged.wrong_lists
    return ({"flag list": lists} if lists else {}) | found


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    expect.set_options(timeout=PATIENCE_MS)
    try:
        stack = Stack(sys.argv[1])
        try:
            with chromium() as browser:
                walks = []
                for name, flags in WALKS.items():
                    print(f"walk  {name}", flush=True)
                    walks.append(walk(browser, stack, flags))
        finally:
            os.environ["BENCH_FLAGS"] = ""
            stack.recreate()
    except (Failed, Error, AssertionError) as error:
        sys.exit(f"FAIL  {type(error).__name__}: {error}")
    found = differences(*walks)
    for kind, lines in found.items():
        print(f"FAIL  {kind}: {len(lines)} differences (- clean, + with {SELFTEST} on)")
        for line in lines:
            print(f"      {line}")
    if found:
        return 1
    records = walks[0].records
    lines = sum(map(len, records.values()))
    print(f"ok    the two walks are equal: {len(records)} records, {lines} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
