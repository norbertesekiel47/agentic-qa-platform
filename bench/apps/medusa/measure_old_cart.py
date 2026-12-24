"""Counts how often a page shows what was there before the visitor's own last save, with the wall
clock of one service shifted (README.md, "Verification"). Every try saves a value that wasn't used
before, and reads it on the page that follows once that page has settled: "new" is that value,
"old" is an earlier one, and "neither" is anything else. The store's API must hold the new value
each time.
It needs what verify_browser.py needs, and a stack that nothing else is using. With --shifts or
--leave it builds docker/shifted-clock.Dockerfile over the service's image and recreates the
containers with it. It puts the app's own containers back at the end, except after --leave.

Run: python measure_old_cart.py <compose project> --shifts=5:30,-5:10   # ms ahead or back:tries
     python measure_old_cart.py <compose project> --tries 200           # the stack as it is
     python measure_old_cart.py <compose project> --leave 200           # shift it, make no try
     --save phone changes the customer's phone number, not the street in checkout.
     --service backend shifts the backend's clock, not the storefront's.
     Set MEDUSA_BENCH_PORT when the stack isn't on port 4200.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

import verify
from playwright.sync_api import Error, expect
from verify import ADDRESS, APP, EMAIL, KEY, Failed, Stack
from verify_browser import PATIENCE_MS, Shopper, chromium

# Docker corrects its clock too, so a save counts only when the wall clock was this near the shift.
NEAR_MS = 3
# What each service answers without a page, to read its clocks.
PROBES = {"storefront": "/robots.txt", "backend": "/store/regions"}


class Address:
    """A guest in checkout edits the street, and the delivery step shows it."""

    def __init__(self, stack, shopper):
        self.shopper, self.values = shopper, [ADDRESS["address_1"]]
        cart = stack.cart("sweatshirt", "M", 1)["id"]
        cookie = {"name": "_medusa_cart_id", "value": cart, "url": f"http://{stack.address}"}
        shopper.context.add_cookies([cookie])
        self.path, self.headers = f"/store/carts/{cart}", {}
        shopper.page.goto("/dk/checkout?step=delivery")
        shopper.log.settle(shopper.page)

    def save(self):
        self.values.append(f"Testvej {len(self.values) + 1}")
        self.shopper.on("edit-address-button").click()
        street = self.shopper.on("shipping-address-input")
        expect(street).to_be_visible()
        self.shopper.log.settle(self.shopper.page)
        street.fill(self.values[-1])
        self.shopper.on("submit-address-button").click()

    def shown(self):
        summary = self.shopper.on("shipping-address-summary")
        expect(summary).to_be_visible()
        self.shopper.log.settle(self.shopper.page)
        return [line.strip() for line in summary.inner_text().splitlines()]

    def stored(self, answer):
        return answer["cart"]["shipping_address"]["address_1"]


class Phone:
    """The customer changes her phone number, and opens her profile again at once."""

    def __init__(self, stack, shopper):
        self.shopper, self.values = shopper, ["null"]  # what the page shows without a number
        account = {"email": EMAIL, "password": verify.customer_password()}
        token = stack.call("POST", "/auth/customer/emailpass", account)["token"]
        self.path, self.headers = "/store/customers/me", {"authorization": f"Bearer {token}"}
        shopper.signs_in()
        self.shown()

    def save(self):
        self.values.append(f"+45 2000 {len(self.values):04}")
        editor = self.shopper.on("account-phone-editor")
        # By keyboard: the closed editor above lays its unseen Save button over this Edit button.
        editor.get_by_test_id("edit-button").press("Enter")
        editor.get_by_test_id("phone-input").fill(self.values[-1])
        editor.get_by_test_id("save-button").press("Enter")

    def shown(self):
        self.shopper.page.goto("/dk/account/profile")
        self.shopper.log.settle(self.shopper.page)
        return [self.shopper.on("account-phone-editor").get_by_test_id("current-info").inner_text()]

    def stored(self, answer):
        return answer["customer"]["phone"]


SAVES = {"address": Address, "phone": Phone}


def get(shopper, path, headers):
    headers = {"x-publishable-api-key": KEY, **headers}
    response = shopper.context.request.get(path, headers=headers)
    verify.expect(response.ok, f"GET {path}: {response.status}")
    return response


def clocks(response):
    """How far the wall clock and Date.now() are ahead of the steady clock, in ms."""
    return tuple(float(response.headers[name]) for name in ("x-wall-ahead", "x-date-now-ahead"))


def shift(stack, service, shopper, ms):
    """Shifts the clock, and takes out what Docker's corrections added since the service started."""
    offset = ms
    for _ in range(10):
        write = f"echo {offset / 1000:+.4f} > /tmp/clock-shift"
        stack.compose("exec", "-T", service, "sh", "-c", write)
        time.sleep(1.5)  # the service reads the file once a second
        wall, _ = clocks(get(shopper, PROBES[service], {}))
        if abs(wall - ms) < NEAR_MS / 2:
            return
        offset -= wall - ms
    raise Failed(f"the clock is {wall:+} ms ahead, not {ms:+}")


def attempt(saver, service):
    """Saves once. How the page after it is judged, and the clocks that the service then had."""
    with saver.shopper.page.expect_response(lambda r: r.request.method == "POST") as answer:
        saver.save()
    shown = saver.shown()
    *earlier, new = saver.values
    kind = "new" if new in shown else "old" if set(earlier) & set(shown) else "neither"
    if kind == "neither":
        print(f"      neither, after {new!r} was saved: {shown}", flush=True)
    api = get(saver.shopper, saver.path, saver.headers)
    stored = saver.stored(api.json())
    verify.expect(stored == new, f"the backend holds {stored!r} after {new!r} was saved")
    return kind, service and clocks(api if service == "backend" else answer.value)


def spread(name, values):
    return f"{name} {min(values):.1f} to {max(values):.1f}"


def measure(browser, stack, args, tries, ms=None):
    """Prints one line. Whether every page was new, those of the repeated saves too."""
    shopper = Shopper(browser, stack, [])
    where, service = "the stack as it is", None
    if ms is not None:
        where, service = f"{args.service} {ms:+} ms", args.service
        shift(stack, service, shopper, ms)
    saver = SAVES[args.save](stack, shopper)
    counted, repeated, seen, loads, start = Counter(), Counter(), [], [], time.monotonic()
    while counted.total() < tries:
        kind, clock = attempt(saver, service)
        loads.append(os.getloadavg()[0])
        if clock and abs(clock[0] - ms) > NEAR_MS:
            repeated[kind] += 1
            verify.expect(repeated.total() <= tries, "the clock doesn't stay near the shift")
            shift(stack, service, shopper, ms)
            continue
        counted[kind] += 1
        seen.append(clock)
    each = (time.monotonic() - start) / len(loads)
    shopper.context.close()
    parts = [", ".join(f"{counted[kind]} {kind}" for kind in ("new", "old", "neither"))]
    if service:
        wall, now = zip(*seen, strict=True)
        parts += [spread("x-wall-ahead", wall), spread("x-date-now-ahead", now)]
        parts.append(f"repeated: {repeated.total()} {dict(repeated) or ''}".strip())
    parts += [f"{each:.1f} s a try", spread("load", loads)]
    print(f"{args.save}, {where}, {tries} tries: {'; '.join(parts)}", flush=True)
    return set(counted) | set(repeated) <= {"new"}


@contextmanager
def shifted_image(stack, args):
    """The stack with the test layer over the service's image, on each recreate in here."""
    image, own = f"{args.project}-{args.service}", stack.command
    layer = APP / "docker" / "shifted-clock.Dockerfile"
    build = ["docker", "build", "--build-arg", f"IMAGE={image}", "-t", f"{image}-shifted"]
    built = subprocess.run(
        [*build, "-f", str(layer), str(layer.parent)], capture_output=True, text=True
    )
    verify.expect(built.returncode == 0, f"docker build: {built.stderr}")
    with tempfile.TemporaryDirectory() as folder:
        override = Path(folder) / "shifted.yaml"
        override.write_text(json.dumps({"services": {args.service: {"image": f"{image}-shifted"}}}))
        stack.command = [*own, "-f", str(override)]
        try:
            yield
        finally:
            stack.command = own


def run(stack, args):
    if args.tries:
        with chromium() as browser:
            return measure(browser, stack, args, args.tries)
    left = False
    try:
        with shifted_image(stack, args), chromium() as browser:
            results = []
            for ms, tries in args.shifts or ():
                stack.recreate()
                results.append(measure(browser, stack, args, tries, ms))
            if args.leave is not None:
                stack.recreate()
                shift(stack, args.service, Shopper(browser, stack, []), args.leave)
                left = True
                print(f"{args.service} {args.leave:+} ms, left up", flush=True)
            return all(results)
    finally:
        if not left:
            stack.recreate()


def shifts(text):
    return [(int(ms), int(tries)) for ms, tries in (part.split(":") for part in text.split(","))]


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("project")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--shifts", type=shifts, metavar="MS:TRIES,...")
    what.add_argument("--tries", type=int)
    what.add_argument("--leave", type=int, metavar="MS")
    parser.add_argument("--save", choices=SAVES, default="address")
    parser.add_argument("--service", choices=PROBES, default="storefront")
    args = parser.parse_args()
    expect.set_options(timeout=PATIENCE_MS)
    try:
        return 0 if run(Stack(args.project), args) else 1
    except (Failed, Error, AssertionError) as error:
        sys.exit(f"FAIL  {type(error).__name__}: {error}")


if __name__ == "__main__":
    sys.exit(main())
