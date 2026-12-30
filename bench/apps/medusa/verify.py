"""Checks a running Medusa stack from outside: through its gateway, and through
`docker compose` (README.md, "Verification"). It needs Docker and Python's standard
library only. It places orders and recreates the containers, so point it at a stack
nothing else is using; it leaves the stack freshly reset.

Run: python3 verify.py <compose project>     # medusa-bench, unless you passed -p
"""

import json
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

APP = Path(__file__).resolve().parent
KEY = "pk_medusa-bench-public-fixture"
CARD = "4242 4242 4242 4242"
DECLINED_CARD = "4000 0000 0000 0002"
EMAIL = "customer@medusa.test"
ADDRESS = {
    "first_name": "Greta",
    "last_name": "Guest",
    "address_1": "Testvej 1",
    "postal_code": "2100",
    "city": "Copenhagen",
    "country_code": "dk",
}
# What the storefront asks for a product page (src/lib/data/products.ts upstream).
STOREFRONT_FIELDS = (
    "*variants.calculated_price,+variants.inventory_quantity,"
    "*variants.images,*variants.options,+metadata,+tags,"
)
OUTSIDE = ("https://registry.npmjs.org/", "http://1.1.1.1/")
# A probe ends in 0 with an answer, and in this code when its own tool says that it got none.
# Nothing else ends in it: not the tools, and not Docker's client, whose 1 can be a lost Docker.
NO_ANSWER = 120


def probe_script(command, *without_answer):
    """A shell script that runs a command, and ends in NO_ANSWER after the exit codes by which
    the command says that it got no answer."""
    codes = "|".join(map(str, without_answer))
    return f"{command}; code=$?; case $code in {codes}) exit {NO_ANSWER};; esac; exit $code"


# What a helper container runs, as root. 90 says that it couldn't set its route. Curl couldn't
# connect (7) or ran out of time (28). BusyBox's ping has one code for every failure.
VIA = probe_script(
    'ip route replace default via "$1" || exit 90; curl -s -o /dev/null --max-time 10 "$2"', 7, 28
)
BESIDE = probe_script(
    'ip route replace "$1" dev eth0 || exit 90; ping -c 1 -W 5 "$1" > /dev/null', 1
)


class Failed(Exception):
    """A check that didn't hold, or a call it needed that didn't answer."""


def expect(holds, message):
    if not holds:
        raise Failed(message)


def answered(run, probe):
    """Whether a probe got an answer. Unless it says so itself, nothing is proven: it may have
    been killed, its service may have stopped, or Docker may have been out of reach."""
    ended = f"{probe} ended in {run.returncode}: {run.stderr.strip()}"
    expect(run.returncode in (0, NO_ANSWER), f"unproven: {ended}")
    return run.returncode == 0


def decoded(call, status, answer):
    """The JSON a call answered. A gateway's error page isn't JSON."""
    try:
        return json.loads(answer)
    except ValueError:
        raise Failed(f"{call}: {status}, not JSON: {answer[:300]!r}") from None


def customer_password():
    """The seeded customer's public fixture password, from its one source."""
    compose = (APP / "compose.yaml").read_text()
    return re.search(r"^\s*MEDUSA_SEED_PASSWORD:\s*(\S+)\s*$", compose, re.MULTILINE)[1]


def inspected(name, template):
    """What `docker inspect` says of a container or a network."""
    command = ["docker", "inspect", "--format", template, name]
    result = subprocess.run(command, capture_output=True, text=True)
    expect(result.returncode == 0, f"docker inspect {name}: {result.stderr.strip()}")
    return result.stdout.strip()


class Stack:
    def __init__(self, project):
        self.project = project
        self.command = ["docker", "compose", "-p", project, "-f", str(APP / "compose.yaml")]
        self.address = self.compose("port", "gateway", "80").strip()

    def run(self, *args):
        return subprocess.run([*self.command, *args], capture_output=True, text=True)

    def compose(self, *args):
        result = self.run(*args)
        expect(result.returncode == 0, f"docker compose {args[0]}: {result.stderr.strip()}")
        return result.stdout

    def as_root_on(self, network, script, *args):
        """Whether a script gets an answer in a helper container on one of the stack's networks,
        as root with one capability, every right over the network. No service has it."""
        command = ["docker", "run", "--rm", "--pull", "never", "--name", f"{self.project}-probe"]
        command += ["--network", f"{self.project}_{network}", "--user", "root"]
        command += ["--cap-drop", "ALL", "--cap-add", "NET_ADMIN"]
        command += ["--security-opt", "no-new-privileges:true"]
        command += ["--entrypoint", "sh", f"{self.project}-gateway"]
        run = subprocess.run([*command, "-c", script, "sh", *args], capture_output=True, text=True)
        return answered(run, f"the probe on {network}")

    def docker_host(self):
        """The address of Docker's own machine on `edge`, which is that network's router."""
        return inspected(f"{self.project}_edge", "{{(index .IPAM.Config 0).Gateway}}")

    def http(self, method, path, body=None, token=None):
        """The answer's status, content type and body."""
        headers = {"content-type": "application/json", "x-publishable-api-key": KEY}
        if token:
            headers["authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            f"http://{self.address}{path}",
            data=None if body is None else json.dumps(body).encode(),
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, response.headers.get_content_type(), response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers.get_content_type(), error.read()

    def call(self, method, path, body=None, token=None):
        status, _, answer = self.http(method, path, body, token)
        expect(status == 200, f"{method} {path}: {status} {answer[:300]!r}")
        return decoded(f"{method} {path}", status, answer)

    def reset(self, fixture="seed"):
        return self.http("POST", f"/test-api/reset?fixture={fixture}")[0]

    def fresh(self):
        status = self.reset()
        expect(status == 204, f"reset answered {status}")

    def recreate(self):
        self.compose("up", "-d", "--force-recreate", "--wait")

    def dump(self):
        args = ("pg_dump", "-U", "medusa", "-d", "medusa", "--no-owner", "--no-privileges")
        text = self.compose("exec", "-T", "postgres", *args)
        # pg_dump writes a random key on these two lines.
        return re.sub(r"^\\(un)?restrict .*\n", "", text, flags=re.MULTILINE)

    def orders(self):
        query = 'SELECT count(*) FROM "order"'
        args = ("exec", "-T", "postgres", "psql", "-U", "medusa", "-At", "-c", query)
        return int(self.compose(*args))

    def region(self):
        return self.call("GET", "/store/regions")["regions"][0]["id"]

    def product(self, handle):
        query = urllib.parse.urlencode(
            {"handle": handle, "region_id": self.region(), "fields": STOREFRONT_FIELDS}
        )
        return self.call("GET", f"/store/products?{query}")["products"][0]

    def cart(self, handle, size, quantity):
        variants = self.product(handle)["variants"]
        variant = next(v for v in variants if v["title"].split(" / ")[0] == size)
        body = {
            "region_id": self.region(),
            "email": "guest@medusa.test",
            "shipping_address": ADDRESS,
            "billing_address": ADDRESS,
            "items": [{"variant_id": variant["id"], "quantity": quantity}],
        }
        return self.call("POST", "/store/carts", body)["cart"]

    def checkout(self, card):
        """A guest's whole checkout. The status and body of its last call."""
        cart = self.cart("t-shirt", "S", 1)["id"]
        options = self.call("GET", f"/store/shipping-options?cart_id={cart}")
        option = {"option_id": options["shipping_options"][0]["id"]}
        self.call("POST", f"/store/carts/{cart}/shipping-methods", option)
        collection = self.call("POST", "/store/payment-collections", {"cart_id": cart})
        collection_id = collection["payment_collection"]["id"]
        session = {"provider_id": "pp_fake-card_fake-card", "data": {"card_number": card}}
        path = f"/store/payment-collections/{collection_id}/payment-sessions"
        self.call("POST", path, session)
        path = f"/store/carts/{cart}/complete"
        status, _, answer = self.http("POST", path, {})
        return status, decoded(f"POST {path}", status, answer)

    def order(self):
        """A guest's order: its number, which the customer reads on the page."""
        status, answer = self.checkout(CARD)
        expect(status == 200 and answer.get("type") == "order", f"no order: {answer}")
        return answer["order"]["display_id"]


def second_order(stack):
    number = stack.order()
    expect(number == 2, f"the next order is number {number}, not 2")


def start_healthy(stack):
    rows = stack.compose("ps", "--format", "json").splitlines()
    health = {row["Service"]: row["Health"] for row in map(json.loads, rows)}
    want = dict.fromkeys(("postgres", "backend", "storefront", "gateway"), "healthy")
    expect(health == want, f"{health}")
    expect(stack.address.startswith("127.0.0.1:"), f"published on {stack.address}")
    return f"four healthy services, published on {stack.address} only"


def start_home_page(stack):
    status, kind, body = stack.http("GET", "/")
    expect((status, kind) == (200, "text/html"), f"GET / answered {status} {kind}")
    expect(b"Medusa Store" in body, "the home page doesn't name the Medusa Store")
    return "GET / answers 200 as HTML that names the Medusa Store"


def start_photos(stack):
    products = stack.call("GET", "/store/products?fields=*images")["products"]
    urls = {image["url"] for product in products for image in product["images"]}
    files = {f"/bench-media/{path.name}" for path in (APP / "media").glob("*.png")}
    expect(urls == files and len(files) == 10, f"the store names {sorted(urls)}")
    for url in sorted(files):
        status, kind, body = stack.http("GET", url)
        expect((status, kind) == (200, "image/png"), f"{url}: {status} {kind}")
        expect(body == (APP / "media" / Path(url).name).read_bytes(), f"{url} differs")
    return "the store's ten photos answer 200 as image/png"


def card_authorized(stack):
    stack.fresh()
    second_order(stack)
    return f"a guest's cart completes with {CARD} as order number 2"


def card_declined(stack):
    stack.fresh()
    before = stack.orders()
    status, answer = stack.checkout(DECLINED_CARD)
    expect(400 <= status < 500, f"the declined card answered {status}: {answer}")
    after = stack.orders()
    expect(before == after == 1, f"orders went from {before} to {after}")
    return f"{DECLINED_CARD} answers {status} and the order count stays {after}"


def reset_is_exact(stack):
    stack.fresh()
    dumps = {}
    for method, reset in (("in place", stack.fresh), ("recreate", stack.recreate)):
        for i in (1, 2):
            second_order(stack)
            reset()
            dumps[f"{method} {i}"] = stack.dump()
    second_order(stack)
    first = dumps["in place 1"]
    different = [name for name, dump in dumps.items() if dump != first]
    expect(not different, f"dumps that differ from the first: {different}")
    size = len(first.encode())
    return f"4 dumps of {size} bytes are equal (2 in place, 2 recreates), each after order 2"


def reset_unknown_fixture(stack):
    stack.fresh()
    second_order(stack)
    before = stack.dump()
    statuses = [stack.reset("nope"), stack.http("POST", "/test-api/reset")[0]]
    expect(statuses == [404, 404], f"answered {statuses}")
    expect(stack.dump() == before, "the database changed")
    expect(stack.orders() == 2, "the second order is gone")
    return "fixture=nope and no fixture answer 404 and change nothing"


def reset_repeatedly(stack):
    def container():
        backend = stack.compose("ps", "-q", "backend").strip()
        return inspected(backend, "{{.Id}} {{.RestartCount}} {{.State.StartedAt}}")

    before = container()
    stack.fresh()
    for _ in range(8):
        second_order(stack)
        stack.fresh()
        stack.region()
    second_order(stack)
    with ThreadPoolExecutor(2) as pool:
        statuses = list(pool.map(stack.reset, ["seed", "seed"]))
    expect(statuses == [204, 204], f"two resets sent together answered {statuses}")
    stack.region()
    second_order(stack)
    expect(container() == before, "the backend's container restarted")
    return "10 in a row, 2 of them together: all 204, the next store call 200, no restart"


def seed_index(stack):
    stack.fresh()
    body = {"entity": "product", "filters": {"q": "t-shirt"}}
    hits = stack.call("POST", "/store/search", body)["results"][0]["hits"]
    entry = next(h["document"] for h in hits if h["document"]["handle"] == "t-shirt")
    prices = (entry["min_price_eur"], entry["max_price_eur"])
    expect(prices == (10, 12), f"the index holds {prices}")
    return "the T-shirt's index entry runs from 10 to 12"


def seed_dearer_size(stack):
    stack.fresh()
    variants = stack.product("t-shirt")["variants"]
    prices = {v["title"]: v["calculated_price"]["calculated_amount"] for v in variants}
    want = {f"{s} / {c}": 10 for s in ("S", "M", "L") for c in ("Black", "White")}
    want |= {"XL / Black": 12, "XL / White": 12}
    expect(prices == want, f"{prices}")
    first = next(v["title"] for v in variants if v["inventory_quantity"] > 0)
    expect(not first.startswith("XL"), f"the page preselects {first}")
    return f"XL costs 12 and the other six 10; the page preselects {first}"


def seed_promotion(stack):
    stack.fresh()
    cart = stack.cart("sweatshirt", "M", 3)
    body = {"promo_codes": ["BENCH20"]}
    path = f"/store/carts/{cart['id']}/promotions"
    discounted = stack.call("POST", path, body)["cart"]
    totals = (cart["total"], discounted["total"])
    expect(totals == (30, 24), f"the totals are {totals}")
    return "three sweatshirts total 30, and 24 with BENCH20"


def seed_customer(stack):
    stack.fresh()
    password = customer_password()
    sign_in = "/auth/customer/emailpass"
    status = stack.http("POST", sign_in, {"email": EMAIL, "password": f"{password}x"})[0]
    expect(status == 401, f"a wrong password answered {status}")
    token = stack.call("POST", sign_in, {"email": EMAIL, "password": password})["token"]

    customer = stack.call("GET", "/store/customers/me", token=token)["customer"]
    address = {
        "first_name": "Astrid",
        "last_name": "Holm",
        "address_1": "Testvej 12",
        "postal_code": "2100",
        "city": "Copenhagen",
        "country_code": "dk",
    }
    name = (customer["first_name"], customer["last_name"])
    expect(name == ("Astrid", "Holm"), f"the customer is {name}")
    found = [{key: a[key] for key in address} for a in customer["addresses"]]
    expect(found == [address], f"the addresses are {found}")

    fields = "display_id,total,*items,*shipping_methods,*payment_collections.payments"
    orders = stack.call("GET", f"/store/orders?fields={fields}", token=token)["orders"]
    order = orders[0]
    facts = {
        "orders": len(orders),
        "number": order["display_id"],
        "total": order["total"],
        "lines": [(i["product_title"], i["variant_title"], i["quantity"]) for i in order["items"]],
        "shipping": [method["name"] for method in order["shipping_methods"]],
        "paid with": [p["provider_id"] for c in order["payment_collections"] for p in c["payments"]],
    }
    want = {
        "orders": 1,
        "number": 1,
        "total": 30,
        "lines": [("Medusa Sweatshirt", "M", 2)],
        "shipping": ["Standard Shipping"],
        "paid with": ["pp_fake-card_fake-card"],
    }
    expect(facts == want, f"{facts}")
    return "the customer signs in, a wrong password doesn't; one address, one order of 30"


def reached_from_the_host(url):
    try:
        urllib.request.urlopen(url, timeout=10).close()
    except urllib.error.HTTPError:
        pass  # an answer, whatever it says
    except OSError:
        return False
    return True


def no_way_out(stack):
    # Without this control, the containers' failures could be the host's own.
    for url in OUTSIDE:
        expect(reached_from_the_host(url), f"unproven: the host itself can't reach {url}")
    node = f"fetch(process.argv[1]).then(() => 0, () => {NO_ANSWER}).then(process.exit)"
    # BusyBox's wget has one code for every failure.
    wget = probe_script('wget -q -T 10 -O /dev/null "$1"', 1)
    probes = {
        "backend": ("node", "-e", node),
        "storefront": ("node", "-e", node),
        "postgres": ("sh", "-c", wget, "sh"),
    }
    # The same probe must work inside the network, or its failure proves nothing.
    inside = "http://gateway/bench-media/tee-black-front.png"
    for service, probe in probes.items():
        run = stack.run("exec", "-T", service, *probe, inside)
        answers = answered(run, f"{service}'s probe")
        expect(answers, f"unproven: {service} can't reach the gateway: {run.stderr.strip()}")
        for url in OUTSIDE:
            run = stack.run("exec", "-T", service, *probe, url)
            expect(not answered(run, f"{service}'s probe"), f"{service} reached {url}")
    return "the host reaches both outside addresses; the three reach the gateway only"


def sent_on(stack):
    """How many packets for other hosts the gateway's kernel has sent on."""
    counters = stack.compose("exec", "-T", "gateway", "cat", "/proc/net/snmp").splitlines()
    names, counts = (line.split() for line in counters if line.startswith("Ip:"))
    return int(counts[names.index("ForwDatagrams")])


def no_way_through_the_gateway(stack):
    outside = OUTSIDE[1]  # by address, since DNS isn't the subject
    # Without these two controls, the probe's failure could be its own.
    answers = stack.as_root_on("edge", VIA, stack.docker_host(), outside)
    expect(answers, f"unproven: {outside} doesn't answer the same probe on edge")
    gateway = stack.compose("ps", "-q", "gateway").strip()
    address = '{{(index .NetworkSettings.Networks "%s_default").IPAddress}}' % stack.project
    router = inspected(gateway, address)
    answers = stack.as_root_on("default", VIA, router, f"http://{router}/")
    expect(answers, f"unproven: the gateway doesn't answer the same probe, at {router}")

    before = sent_on(stack)
    answers = stack.as_root_on("default", VIA, router, outside)
    sent = sent_on(stack) - before
    expect(not answers, f"{outside} answered through the gateway")
    # Packets that leave are a way out, also when no answer finds its way back. That none
    # reached the gateway is no failure: Docker 29.8.2's rules for an internal network drop
    # them on the way there, so no counter in the gateway can show that the probe sent any.
    expect(sent == 0, f"the gateway sent {sent} packets on, though {outside} didn't answer")
    return f"as root: the gateway answers, {outside} doesn't through it, and it sent no packet on"


def no_docker_host_inside(stack):
    machine = stack.docker_host()
    answers = stack.as_root_on("edge", BESIDE, machine)
    expect(answers, f"unproven: Docker's own machine doesn't answer on edge, at {machine}")
    answers = stack.as_root_on("default", BESIDE, machine)
    expect(not answers, f"Docker's own machine answers inside the network, at {machine}")
    return "Docker's own machine answers on edge, and not inside the network"


def no_ipv6_inside(stack):
    # `isolated` is for IPv4 only: with IPv6, the services can reach Docker's own machine again.
    ipv6 = inspected(f"{stack.project}_default", "{{.EnableIPv6}}")
    expect(ipv6 == "false", f"Docker says EnableIPv6 is {ipv6} on the default network")
    return "the running default network has no IPv6"


CHECKS = [
    ("7 start", start_healthy),
    ("7 start", start_home_page),
    ("7 start", start_photos),
    ("8 fake card", card_authorized),
    ("8 fake card", card_declined),
    ("9 reset", reset_is_exact),
    ("9 reset", reset_unknown_fixture),
    ("9 reset", reset_repeatedly),
    ("10 seed", seed_index),
    ("10 seed", seed_dearer_size),
    ("10 seed", seed_promotion),
    ("10 seed", seed_customer),
    ("11 no way out", no_way_out),
    ("11 no way out", no_way_through_the_gateway),
    ("11 no way out", no_docker_host_inside),
    ("11 no way out", no_ipv6_inside),
]


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    failures = 0
    try:
        stack = Stack(sys.argv[1])
        stack.fresh()
        for number, check in CHECKS:
            try:
                print(f"ok    {number}: {check(stack)}", flush=True)
            except (Failed, OSError, KeyError, IndexError, StopIteration) as error:
                failures += 1
                print(f"FAIL  {number}: {check.__name__}: {error!r}", flush=True)
        stack.fresh()
    except Failed as error:
        sys.exit(f"FAIL  {error}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
