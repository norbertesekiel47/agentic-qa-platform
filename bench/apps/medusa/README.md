# Medusa (benchmark app 2)

Medusa's starter store, vendored as the second benchmark app (ADR-0020). It is third-party code: `policy_guard.py` and fallow skip this directory, and gitleaks still scans it (ADR-0021).

A browser can shop here, at `http://127.0.0.1:4200`: this directory holds the store's pages, its API, its database and a gateway. **A page's address starts with a country code**, such as `/dk/store` or `/dk/products/t-shirt`, because a bare `/store` is the backend's. `/` shows the home page for Denmark, the default.

## Run

```bash
cd bench/apps/medusa
docker compose up --build --wait     # first build takes a few minutes; later starts take seconds
open http://127.0.0.1:4200           # bound to loopback only
docker compose up -d --force-recreate --wait   # reset to the seeded state
curl -X POST 'http://127.0.0.1:4200/test-api/reset?fixture=seed'   # the same reset in place
docker compose down
```

**It needs Docker Engine 28.0 or later.** The default network is `isolated`, which that version added: Docker's own machine gets no IPv4 address on it. `isolated` is for IPv4 only, so `compose.yaml` also turns IPv6 off on that network, whatever Docker's own default is. That machine keeps an IPv6 link-local address there (`fe80::…`), but Postgres, the backend and the storefront get no IPv6 to reach it with. So none of the three can reach that machine's services. The gateway still can, through `edge`. Engine 27 refuses `isolated`.

**Take a stack from before #522 down once: `docker compose down`, then `docker compose up --build --wait`.** #522 changed the network's settings, and #424 before it the images too. With Compose 5.5.1, a plain `docker compose up -d --wait` over a running stack makes the network again, but a container whose own settings didn't change loses its service's name on it. The others then can't find it, and the stack doesn't come up (LAB_NOTES, 2026-12-25).

**Benchmark flags (ADR-0022).** Each planted change sits behind an opaque flag ID. Switch from the repository root with the harness, which recreates all four containers with `BENCH_FLAGS` set, and so resets the store. It then checks that the backend, the storefront and the served page all got exactly that list:

```bash
uv run python bench/harness/flags.py clean medusa            # the clean app
uv run python bench/harness/flags.py show medusa             # which case is on; fails if the three disagree
uv run python bench/harness/flags.py selftest medusa         # the self-test flag and the clean app, 10 cycles
uv run python bench/harness/toggle.py medusa --smoke         # can a toggle check work on this stack?
```

`flags.py` doesn't rebuild images, so run `docker compose build` here after changing app code. A plain `docker compose up` takes `BENCH_FLAGS` from your shell; unset means the clean app. A container given anything but a comma-separated list of flag IDs doesn't start.

**No case on the 404 page, or on a path through it.** The page for an unknown address is made when the image is built, so it always carries an empty flag list, and a browser keeps that list when it follows a link from there. An unknown product's or category's page is fine (ADR-0022's 2026-12-23 amendment for Medusa).

The whole app is served from one origin, the `gateway` service. nginx sends `/store`, `/auth`, `/admin`, `/app`, `/hooks`, `/static` and `/test-api` to the backend, serves the product photos and the country flags at `/bench-media/`, and sends every other path to the storefront. Postgres, the backend and the storefront publish no port, and their network is `internal: true`, so their requests to outside hosts fail (*Verification*, below, says how far that was tested). Only the gateway joins a second network, to publish its port. Calls to `/store` need the publishable key (*Seeded data*, below) in an `x-publishable-api-key` header.

**No container runs as root or keeps a Linux capability,** and none can gain one (`no-new-privileges`):

| Container | User | Capabilities kept | What it can write |
|---|---|---|---|
| `postgres` | `postgres` | None. It starts as the user that its image would change to | Its home folder, `/var/lib/postgresql`, with the data directory in it, a `tmpfs`; `/pristine`, the seeded copy that each start fills that directory from; and its socket's folder |
| `backend` | `node` | None. It listens on port 9000 and reads its files | `temp/`, in its working directory. The running app leaves it empty: `seed/make-fixture.sh` runs a script from there |
| `storefront` | `node` | None. It listens on port 8000 | `.next`, where Next.js keeps its caches |
| `gateway` | `nginx` | None. Docker lets any user open port 80 | `/run`, for its pid file, and `/var/cache/nginx`, for its temporary files |

Each can also write `/tmp` and `/var/tmp`, and `/dev/shm` and `/dev/mqueue`, which Docker mounts. `node` can also write `/run/lock` and its home folder, where the backend's Medusa keeps a small settings file. The storefront has no volume, so recreating the stack empties Next.js's caches. The gateway's kernel passes no packets on (`net.ipv4.ip_forward: 0`), because nginx only proxies. An upload through Medusa's admin API would fail, since `node` can't make the `static/` folder it goes to, and the seed has no admin who could send one.

**`MEDUSA_BENCH_PROJECT` and `MEDUSA_BENCH_PORT` choose another Compose project and host port**, `medusa-bench` and 4200 by default, so two stacks can run side by side (bench/README.md). **The storefront's image is built for one port.** Next.js writes the backend's address, the store's own and the publishable key into the pages and scripts when the image is built, so another port or key needs another image. They are build arguments in `compose.yaml`. `flags.py` refuses a stack whose image was built for another origin.

### Differences from Conduit

| Conduit | Medusa | Why |
|---|---|---|
| Upstream trees in `frontend/` and `backend/` | Upstream's root is this directory | It is one pnpm workspace with one lockfile, and the roster's plant paths are `apps/backend/…` and `apps/storefront/…` |
| nginx serves the frontend | A separate `gateway` service | Medusa's storefront is a server of its own |
| One network | `default` is `internal: true`, and the gateway also joins `edge` | Requests from the storefront, the backend and Postgres to outside hosts fail, and the harness still finds the stack on `<project>_default` |
| The seed script runs in each build | A committed dump, `seed/fixture.sql` | Medusa's IDs and timestamps are random on each seed |
| `restart backend` is the full reset | Recreating the stack is | The data lives in the Postgres container |

## Test-only endpoints (`/test-api/*`)

Ours, for spec `reset` hooks and `probes` (DATA_MODEL.md §6, ADR-0022). They sit outside Medusa's own `/store` and `/admin`.

| Endpoint | Returns |
|---|---|
| `POST /test-api/reset?fixture=seed` | `204` after restoring the pristine database in place. Any other fixture, or none, returns `404` and changes nothing. Resets run one at a time; a request in flight during a reset may fail, so reset between attempts |
| `GET /test-api/orders/count?email=<address>` | `{"count": n}`: the orders placed with that email, a guest's or a customer's (`0` for an email with none). It answers right after a reset. `400` unless `email` is one non-empty string: missing, empty, repeated and `email[$ne]=…` all return it. The match is exact, capitals included |

The reset drops the live database and copies it again from `medusa_pristine`, a template database in the same Postgres. The backend keeps running, so what it holds in memory (its event bus, workflow engine and locks) isn't reset. Recreating the stack resets that too.

## Specs (`qa/`)

The benchmark specs (DATA_MODEL.md §6) for M3's flows here, 17 in all. Four are over the store and its products: `filter-products`, `sort-products`, `product-details` and `choose-variant`. Three are over the cart: `add-to-cart`, `update-cart` and `remove-from-cart`. Four are over checkout: `checkout-address`, `checkout-shipping`, `guest-checkout` and `declined-card`. Three are over countries, search and categories: `switch-region`, `search-products` and `browse-category`. `qa/REVIEW.md` is their dry compile-rules review (ADR-0023), and `qa/config.yaml` the project's settings. Specs are system-under-test input, so neither they nor the review mention any case or planted change; ground truth lives only in `bench/manifest.v1.json`. None has a compiled script until #390.

Three more specs sign the seeded customer in, and then use her account: `sign-in`, `manage-addresses` and `order-history`. They need her password in a variable (*Seeded data*, below).

## Seeded data

`seed/fixture.sql` is a dump of a store that upstream's own migrations and seed script made, plus the additions below. The Postgres image is built from it, and every Postgres start copies the pristine data into a `tmpfs`. So IDs, timestamps and order never change between builds or runs.

**Make the dump again only on purpose.** Medusa gives every row a random ID, so `seed/make-fixture.sh` changes all of them, along with every timestamp, and a spec or case that targets one (such as a photo's frame, which differs from the next only by its image ID) breaks. The script seeds a throwaway stack of its own (`medusa-bench-seed`), and removes it at the end.

From upstream's seed: four products (T-shirt, sweatshirt, sweatpants, shorts) in four categories, one region of seven countries in euros, Standard and Express Shipping at €10.00 each, and stock for every variant. Our additions:

| What | Value |
|---|---|
| Publishable key | `pk_medusa-bench-public-fixture`. It is public by design: a storefront sends it with every store call |
| Photos | `image.url` and `product.thumbnail` point at `/bench-media/<upstream's file name>` |
| A dearer size | T-shirt XL, in both colors, costs €12.00. Every other variant costs €10.00 |
| Promotion | `BENCH20` takes 20% off every item in the cart. It isn't automatic, and has no dates or usage limit |
| Customer | Astrid Holm, `customer@medusa.test`, with one saved address: Testvej 12, 2100 Copenhagen, Denmark |
| Past order | Hers, and the only one, number 1: 2 × Medusa Sweatshirt M, Standard Shipping, paid with the fake card, €30.00. The next order is number 2 |
| Payment | The fake card provider, linked to the region beside upstream's manual one |

- The customer's password is the value of `MEDUSA_SEED_PASSWORD` in `compose.yaml`. It is a **public benchmark fixture** for a local app, not a secret. The specs that sign her in still type it as a test secret, `MEDUSA_CUSTOMER_PASSWORD` (`qa/config.yaml`), so it never reaches model input. Its value comes from the variable `AQA_SECRET_MEDUSA_CUSTOMER_PASSWORD`. Don't hold it in any other variable of that shell: the runner stops when it finds a secret's value in one.
- **The dump holds no password hash.** The Postgres image's build makes it from `MEDUSA_SEED_PASSWORD` in `compose.yaml`, with a fixed salt (`docker/password-hash.js`), so the harness and the database read one value.
- **The dump holds no `workflow_execution` rows.** A finished checkout leaves one, and the backend deletes it once it expires, so the database would change by itself.
- Before any sorting, the store lists its products by ID, which in this dump is shorts, T-shirt, sweatshirt, sweatpants. Sorting by title from A to Z changes that order and moves the T-shirt last.
- Rows created *during* a run get a random ID and a real timestamp. Specs must not assert on either.

## The fake card

`apps/backend/src/modules/fake-card/` is a payment provider with no network and no key:

- **Its ID is `pp_fake-card_fake-card`.** The dump links that ID to the region, so it can't change without a new dump.
- **It reads `card_number` from the payment session's `data`:** `POST /store/payment-collections/<id>/payment-sessions` with `{"provider_id": "pp_fake-card_fake-card", "data": {"card_number": "4242 4242 4242 4242"}}`.
- A number that ends in `0002`, spaces ignored, is declined at authorization: `POST /store/carts/<id>/complete` answers 400 and makes no order. Any other number is authorized. The decline's message holds a random session ID, so specs must not assert on its text.
- **A decline uses up an order number,** though it leaves no order. After one decline on the seeded store, the next order is number 3.

**Use test numbers only,** because the number is stored as typed in the stack's database until a reset.

The storefront lists it as "Credit card" and shows one field, **Card number**, on the payment step:

- **Continue to review** stays disabled while the field is empty, because the provider would authorize an empty number.
- Continuing always starts a new payment session, so the number in the field is the one that is charged.
- A declined card leaves the shopper on the review step, under upstream's own text: "Your payment was declined. Please try again or use a different payment method." It is the same every time, so specs can assert on it. **Edit** on the payment step corrects the card.
- Any other failure still answers 5xx, as upstream's does, in a fresh checkout. After a decline, a second **Place order** without **Edit** first can hide one: the payment session still says that it failed, so the page shows the decline's text for another failure too (read in the code, not measured).

## Provenance and licenses

| What | Where it comes from | License |
|---|---|---|
| `apps/backend/`, `apps/storefront/`, `package.json`, `pnpm-lock.yaml`, `pnpm-workspace.yaml`, `.npmrc`, `LICENSE` | [medusajs/dtc-starter](https://github.com/medusajs/dtc-starter) at `91f831eaf831dfc43bf80058d915dc97bf11ba0e` (2026-12-10), Medusa 2.23.2 | MIT (`LICENSE`) |
| `seed/fixture.sql` | Medusa's schema and the starter's seed text, plus our rows | MIT (`LICENSE`); our rows are this repository's Apache-2.0 |
| `media/flags/4x3/` | The region's seven flags, from [flag-icons](https://github.com/lipis/flag-icons) 7.8.0's npm package | MIT (`media/flags/LICENSE`) |
| The rest of `media/`, and of *Our additions* | Ours, made for this benchmark | This repository's Apache-2.0 |
| npm packages | Installed into the backend's and the storefront's images from the lockfile, never committed here | Each package's own |

- **Three proprietary packages are removed.** `@medusajs/medusa` depends on `@medusajs/audit`, `@medusajs/rbac` and `@medusajs/auth-oidc`, which carry the "Medusa Enterprise Edition License". The root `package.json` overrides each with `"-"`, which removes it, and both images' builds fail if one of them, or that license's text, is installed (`docker/no-enterprise-packages.sh`).
- **What keeps them out.** Each image has one install step, which takes only what `pnpm-lock.yaml` holds. CI reads that file (`bench/harness/test_medusa_stack.py`), and each build runs the script on what it installed:
  - **One of the three:** CI fails, and so do the builds. CI also fails when one is there under an alias, because the lockfile keeps its real name.
  - **Any other `@medusajs/*` package or version that isn't on the test's list:** CI fails until someone has read its license and added it.
  - **A package from a tarball address, a Git repository or a local folder:** CI fails. Every package comes from the registry.
  - **A copy under another name, with "Medusa Enterprise Edition License" on one line of a file in plain text:** the builds fail.

  **Not found:** a copy published outside `@medusajs/*` whose license text has that name wrapped over two lines, or is missing. It passes CI and the builds.

  **In the Dockerfiles, CI looks for the lines with `install` or the script's name.** They have to be the frozen install, the script's copy and its run, in that order. Another command that fetches a package, such as `pnpm add`, isn't found, and review has to see it.
- **All but four of the `@medusajs/*` packages left declare MIT.** The backend's image installs 76 of them, two (`icons` and `ui`) in two versions each, which makes 78 package versions: 74 declare MIT. The other four (`admin-bundler`, `admin-sdk`, `admin-shared` and `admin-vite-plugin`) declare no license and ship no license file. Their `package.json` names [medusajs/medusa](https://github.com/medusajs/medusa), Medusa's MIT-licensed monorepo. The storefront's image installs six, all MIT: `eslint-plugin`, `icons`, `instantsearch-adapter`, `js-sdk`, `types` and `ui-preset`. Only `instantsearch-adapter` isn't in the backend's image.
- **The starter's product photos aren't here.** The seed links to them on a public S3 bucket, with no license stated. Ours replace them under the same file names, drawn by `media/draw.py` and not traced or derived from them (ADR-0020's 2026-12-22 amendment).

**Left out of the upstream tree:**
- `.github/`: upstream CI, which never runs from a subdirectory.
- `AGENTS.md` and `CLAUDE.md`: agents load nested instruction files, so upstream's would enter our sessions.
- `README.md`: this file takes its place. `apps/backend/README.md` is upstream's.
- `.gitignore`, `eslint.config.ts` and `turbo.json`: tooling for the whole workspace, which nothing here runs.

Nothing is left out of `apps/storefront/`. Its 281 files held no agent instruction file.

## Changes to upstream files

These are the clean app's. A planted change isn't listed here: a comment at its flag names the case, and the case's row in `bench/manifest.v1.json` names the files.

1. **`package.json`**: three `pnpm.overrides` remove the Enterprise Edition packages.
2. **`pnpm-lock.yaml`**: regenerated twice. Every version not named here is upstream's.
   - With those overrides, it loses the three packages and two of their dependencies (`oauth4webapi` and `openid-client`), and gains the overrides and two `deprecated:` notices.
   - With the storefront's Next.js 16.4.5, only the `next`, `@next/env` and `@next/swc-*` entries change. pnpm also moved three packages under `next` and its `postcss` to newer patches (`baseline-browser-mapping`, `caniuse-lite` and `nanoid`). They are back at upstream's versions, which pnpm accepts as frozen.
3. **`apps/backend/medusa-config.ts`**: the payment module gets the fake card provider.

In `apps/storefront/`:

| File | Change | Why |
|---|---|---|
| `package.json` | `next` goes from 16.3.8 to 16.4.5 | On 2026-12-23, GitHub's advisory database listed two critical, one high and six medium advisories for 16.3.8, and none for 16.4.5 |
| `next.config.js` | `prefetchInlining: false` | With it on, prefetches of the product, home and shipping pages answer 404 after a change to the cart (ADR-0020's 2026-12-23 amendment) |
| `src/lib/config.ts`, `src/middleware.ts` | On the server, the backend's address is `MEDUSA_INTERNAL_BACKEND_URL` when it is set | The browser reaches the backend through the gateway, which the storefront's container doesn't |
| `src/app/layout.tsx` | Writes the active flags into `<head>` as `<script id="app-flags" type="application/json">` | The browser's code reads the list there (ADR-0022) |
| `src/app/sitemap.ts` | Rendered on request | With `NEXT_PUBLIC_BASE_URL` set, `next build` renders it, which needs a running backend |
| `src/modules/layout/components/country-select/index.tsx`, `src/modules/layout/components/language-select/index.tsx` | The flags come from `/bench-media/flags/4x3/` | They came from cdn.jsdelivr.net |
| `src/modules/account/templates/account-layout.tsx` | The link to `/customer-service` isn't prefetched | The starter has no such page, so every account page logged a 404 (ADR-0020's 2026-12-23 amendment on that link) |
| `src/modules/checkout/components/payment-wrapper/index.tsx` | Imports `@stripe/stripe-js/pure` | The plain import loads a script from js.stripe.com on every checkout, with or without a Stripe key |
| `src/lib/constants.tsx` | Names the fake card provider "Credit card", and adds `isFakeCard()` | The payment step shows a provider's raw ID otherwise |
| `src/modules/checkout/components/payment/index.tsx` | The card field, and a new payment session on every **Continue to review** | *The fake card*, above. The field sits outside the radio group, which would swallow the spaces typed in it |
| `src/modules/checkout/components/payment-button/index.tsx` | A **Place order** button for the provider | *The fake card*, above |

**No upstream file changed for the storefront's clock.** The storefront's server loads `docker/steady-clock.cjs` before Next.js, so that `Date.now()` reads the clock that Next.js compares its cache's stamps with. Without the script, the page after a save can show the cart as it was before ([ADR-0020's 2026-12-24 amendment](../../../ADRs/0020-benchmark-apps-conduit-medusa.md#amendment-2026-12-24-the-storefronts-server-reads-one-clock-462)).

After the Mac has slept, recreate the stack (`docker compose up -d --force-recreate --wait`): the server's clock may stand still during a sleep, so a cache entry that Next.js reads back from its file could be dated ahead of the next save. The script also doesn't help with a read of the cart that begins before a save and is stored after it; both come from reading Next.js's code, and neither has been seen.

**The clean app logs no console error** on the path from the store's list to the order's confirmation, nor on the account pages, the sign-in page included. Each account page still links to `/customer-service`, a page the starter doesn't have, so a click on that link logs a 404.

**A size chosen while the product page is still opening can be lost.** With the page opened by its address and XL clicked as soon as it showed, 28 of 250 visits went back to S (`measure_second_load.py`, below). The page is rendered on the server, so its sizes can be clicked before its script runs. Once the script does, it adds the first size to the address as `?v_id=`. So wait for `?v_id=` and for the page's requests to end before choosing one, as `verify_browser.py` does, and `open_product` in the toggle checks' session (`bench/harness/medusa_session.py`).

## Our additions

Inside the upstream tree, new files only:

- **`apps/backend/src/lib/bench-flags.ts`**: `benchFlag(id)` for the backend, read once from `BENCH_FLAGS` when it starts.
- **`apps/storefront/src/lib/bench-flags.ts`**: `benchFlag(id)` for server components, server actions and client components alike. On the server it reads `BENCH_FLAGS`, and in the browser the list in the page, both when it is called. So a client component gets one answer in both of its renders. Call it inside the component or the action: a value read once, at a module's top level, could be the build's or an earlier page's.
- **`apps/storefront/src/lib/data/fake-card.ts`**: places the order, and returns a decline as data. Every other failure is thrown.
- **`apps/backend/src/api/test-api/`**: the test-only endpoints above.
- **`apps/backend/src/modules/fake-card/`**: the fake card provider.

Beside it:

- **`compose.yaml`**, **`.dockerignore`**, **`.gitignore`** and this README.
- **`docker/`**: the four images, nginx's configuration, the license check, what builds and starts the pristine database, and `bench-flags.sh`, the entrypoint of the backend's and the storefront's images. It exits 1 when `BENCH_FLAGS` isn't a list of flag IDs, before anything starts. `steady-clock.cjs` is the script that the storefront's server loads (*Changes to upstream files*, above). `shifted-clock.Dockerfile` is a test-only layer for `measure_old_cart.py`: neither `compose.yaml` nor an image of the app uses it.
- **`seed/`**: the dump, and the script that made it with its two sets of additions.
- **`media/`**: the ten photos, the script that draws them, and the seven flags.
- **`qa/`**: the specs, above.
- **`verify.py`**, **`verify_browser.py`** and **`verify_flags.py`**: the checks below.
- **`measure_second_load.py`**: how often a product's page loads twice, below.
- **`measure_old_cart.py`**: how often a page shows what was there before the visitor's last save, below.

## Verification

`verify.py` checks a running stack from outside, through the gateway and `docker compose`. It prints a line per check and exits 1 if one fails. It places orders and recreates the containers, so nothing else should be using the stack. `bench/harness/test_medusa_stack.py` holds what CI checks without starting the stack: the lockfile's overrides, its sources and its Medusa packages, that the one line with `install` in each app's Dockerfile is the frozen one and the license check follows it, what that check finds, which services the host can reach, each container's user and privileges, the gateway's IP forwarding, the default network's mode and that it has no IPv6, where the flags and the stack's two variables go, what `bench-flags.sh` refuses, and that only the storefront's server loads `steady-clock.cjs`.

```bash
python3 verify.py medusa-bench       # the Compose project's name
```

- **Start:** four healthy services, one port on loopback, the storefront's home page at `/`, and the ten photos.
- **Fake card:** a guest's checkout makes order number 2, and a declined card answers 4xx and makes no order.
- **Reset:** after an order each time, two resets in place and two recreates give four byte-equal `pg_dump`s. An unknown fixture changes nothing. Ten resets in a row, two of them sent together, each leave the next store call working, and the backend never restarts.
- **Seed**, each check on a freshly reset store: the search index's price range, XL's price, the promotion on a cart, and the customer's sign-in, address and order.
- **No way out:** the storefront, the backend and Postgres reach the gateway, and their HTTP requests to two outside hosts fail. The host itself must reach both, or the check fails as unproven. Two more checks use a helper container as root whose one capability is `NET_ADMIN`, every right over the network, which no container of the stack has:
  - **Through the gateway:** with the gateway as its router, the helper gets an answer from the gateway and none from an outside address, and the gateway's kernel sends no packet on. The same probe must reach that address from the `edge` network, or the check is unproven.
  - **Docker's own machine** answers the helper's ping on `edge`, or the check is unproven, and doesn't inside the network.
  - **Only the probe itself can say "no answer",** in all three checks. It ends in 120 when curl couldn't connect or ran out of time (7 or 28), or when ping, `wget` or `fetch` failed, whatever the reason. After any other code but 0, the check fails as unproven and names the code: 137 from a probe that was killed, or 1 when a service isn't running or Docker is out of reach. In the first check, an outside host also reads as no answer when it hangs up, answers `wget` with an HTTP error, or redirects to a name that doesn't resolve. What keeps the network closed all the same is its `internal: true`, which `test_medusa_stack.py` holds.
- **No IPv6:** Docker reports none on the running default network. The three checks above passed with IPv6 planted, so this one asks for it.

`verify_browser.py` shops in the store with Playwright's Chromium, whose sandbox is on, so run it with the workspace's Python. It also places orders and recreates the containers. Name one or more checks to run only those:

```bash
uv run python bench/apps/medusa/verify_browser.py medusa-bench                      # from the repository's root
uv run python bench/apps/medusa/verify_browser.py medusa-bench declined --screens .scratch/screens
```

- **`checkout`:** a guest goes from the side menu to the order's confirmation, with the T-shirt in XL. Every request goes to the stack's origin, and there is no console error, uncaught exception or answer of 400 and over.
- **`declined`:** the declined card shows its message on the review step and makes no order, and the corrected card makes one.
- **`reset`:** the customer's new order is gone after a reset in place, for a new browser context, and the next order is number 2 again.
- **`failure`:** with the backend stopped, **Place order** itself, the `POST` to `/dk/checkout`, answers 5xx and logs a console error, and the message isn't the declined card's. This also proves that the script sees both.

`verify_flags.py` checks that a flag leaves no trace of its own. A browser walks one path on the clean app, and again with the self-test flag `0000` on, which no code reads. Everything it can observe must be equal on the two walks:

```bash
uv run python bench/apps/medusa/verify_flags.py medusa-bench
```

- **The path:** home, the store, the T-shirt's page, the same in XL after a reload, **Add to cart**, the cart, checkout's first step and the sign-in page.
- **At each stop, once it has settled:** every element's tag and attributes, the accessibility snapshot our agent reads, the cookies, and the local and session storage. **Over the walk:** each request's method and address, each console message and each uncaught exception.
- **It also fails when a page doesn't hold the list it should,** since two clean walks would be equal too.
- **What differs between any two runs is normalised, not dropped:** the IDs Medusa makes during a run (the seeded ones stay), the cache cookie's UUID, the `_rsc` value on requests for page data, and a cookie's expiry, of which only "has one or not" is compared. Requests and console messages are compared as sets, because Next.js cancels and repeats prefetches. So are script elements: Next.js sends a page's data in as many inline scripts as the stream had chunks, and adds the others as they load. ADR-0022's 2026-12-23 amendment for Medusa says what this can't see.
- It prints every difference, grouped by kind, and the size of each loaded document, which it doesn't compare.

`measure_second_load.py` isn't a check. It opens the T-shirt's page 200 times, each in a fresh browser context: 100 times by its address and 100 through its card in the store. Each time it clicks XL as soon as it can. It counts how often Next.js loaded the page a second time, and how often the size was back to S once the page had settled:

```bash
uv run python bench/apps/medusa/measure_second_load.py medusa-bench              # --visits N for another count each way
uv run python bench/apps/medusa/measure_second_load.py medusa-bench --no-click   # the same visits, without the click
```

Measured at 0f1e437d on 2026-12-24, on the committed build, which has `prefetchInlining: false`, and on a throwaway build with it on. The storefront's server didn't load `docker/steady-clock.cjs` yet, so "the committed build" here is the image without that script. On each, both commands ran once as above, 100 visits each way. Then the first ran three more times per build with `--visits 50`, in the order on, off, off, on, on, off:

| Opened | XL clicked | `prefetchInlining` | Visits | Loaded once | Loaded twice |
|---|---|---|---|---|---|
| By its address | At once | `false`, as committed | 250 | 54, of which 28 lost XL | 196, none lost XL |
| By its address | At once | On | 250 | 85, of which 35 lost XL | 165, of which 3 lost XL |
| Through its card | At once | `false`, as committed | 250 | 250, none lost XL | 0 |
| Through its card | At once | On | 250 | 248, none lost XL | 2, none lost XL |
| Either way, 100 each | Never | `false`, as committed | 200 | 200 | 0 |
| Either way, 100 each | Never | On | 200 | 200 | 0 |

- **The second load follows a click that comes too early.** It isn't what loses the size: 63 of the 66 lost sizes were in visits without one.
- **Both builds do both, so `prefetchInlining: false` isn't the cause,** and turning it back on wouldn't help.
- **These counts are neither rates nor a ranking of the two builds.** Runs of the same build differed as much as the builds did. The committed build lost no size in its run of 100 visits by address, and 7, 14 and 7 in its runs of 50. The other lost 14 in 100, and 0, 22 and 2 in 50. The Mac was busy, with a load average of 9 to 69 during the committed build's runs with a click and 12 to 113 during the other's. An earlier run at d6f4bf15, on the committed build, had 49 second loads and 23 lost sizes in 100 visits by address, 22 of them without a second load.
- **To build the other one,** copy this directory to a scratch folder and set the option to `true` in the copy's `apps/storefront/next.config.js`. In the copy, with the same `MEDUSA_BENCH_PROJECT` and `MEDUSA_BENCH_PORT`, run `docker compose build storefront` and `docker compose up -d --force-recreate --wait`. Its image replaces the first. Run the script from this repository, then build and start the stack here again.

`measure_old_cart.py` isn't a check either. It counts how often a page shows what was there before the visitor's own last save. In each try a guest in checkout saves a street that wasn't used before, and the script reads the street on the delivery step that follows. With `--save phone`, the customer saves a new phone number and opens her profile again at once. The store's API must hold the new value each time.

To bring the fault on, the script shifts the clock that a service reads from the system, below JavaScript, with libfaketime in a layer over the service's image (`docker/shifted-clock.Dockerfile`). It never touches the clock of Docker's virtual machine. Every answer of the shifted service says how far its clocks are apart, and a save counts only when the system's clock was within 3 ms of the shift. The script recreates the containers, and puts the app's own back at the end:

```bash
uv run python bench/apps/medusa/measure_old_cart.py medusa-bench --shifts=5:30,20:30,200:30,0:10,-5:10,-20:10,-200:10   # ms ahead, or back:tries
uv run python bench/apps/medusa/measure_old_cart.py medusa-bench --save phone --shifts=200:10,-200:10
uv run python bench/apps/medusa/measure_old_cart.py medusa-bench --service backend --shifts=200:10,-200:10
uv run python bench/apps/medusa/measure_old_cart.py medusa-bench --tries 200    # the stack as it is, with no shift
uv run python bench/apps/medusa/measure_old_cart.py medusa-bench --leave 200    # shift it and stop, for another script; recreate the stack afterwards
```

Measured on 2026-12-24 with these commands, on the project medusa-066 at port 5760: without the script at 4105d49b (the phone at 57ffa39d), and with it at bfc160bd. Without it, only the storefront was shifted, and at 20 and 200 ms ahead 10 tries were enough.

| Clock shifted | By | Saved | Old pages without the script | Old pages with it |
|---|---|---|---|---|
| The storefront's | 5 ms ahead | The street | 15 of 30 | 0 of 30 |
| The storefront's | 20 ms ahead | The street | 10 of 10 | 0 of 30 |
| The storefront's | 200 ms ahead | The street | 10 of 10 | 0 of 30 |
| The storefront's | 0 ms | The street | 0 of 10 | 0 of 10 |
| The storefront's | 5, 20 and 200 ms back | The street | 0 of 10 each | 0 of 10 each |
| The storefront's | 200 ms ahead | The phone number | 10 of 10 | 0 of 10 |
| The storefront's | 200 ms back | The phone number | 0 of 10 | 0 of 10 |
| The backend's | 200 ms ahead and 200 ms back | The street | Not run | 0 of 10 each |
| None, on the app's own image | | The street | Not run | 0 of 200 |

- **Every page that wasn't old showed the new value,** and the API held it after every save.
- **The shift was real in both halves.** Over the shifted runs of the storefront, its system clock was within 3 ms of the shift on every counted save. `Date.now()` was as far ahead without the script, and between 1.0 ms behind the steady clock and level with it with the script.
- **The Mac was busy:** a load average of 39 to 171 during the runs without the script, 17 to 127 during the shifted runs with it, and 44 to 247 during the 200 saves in a row. The run at 5 ms ahead had 39 to 133 without the script and 117 to 127 with it.

**On a port other than 4200, set `MEDUSA_BENCH_PORT` for all five scripts.** `measure_second_load.py` opens the store there. The other four also recreate the containers, and without it Compose would move the stack to 4200.

DNS, IPv6 and `host.docker.internal` fail from the backend and Postgres too: #379's security review tried them by hand.

**The route through the gateway** was tested on 2026-12-25 at 09cb86ab, with Docker Engine 29.8.2 on macOS (#424). `verify.py`'s helper made the gateway its router and asked for `http://1.1.1.1/`, on four stacks:

| The default network | The gateway's IP forwarding | Packets it sent on | An answer |
|---|---|---|---|
| Internal, as committed | Off, as committed | 0 | No |
| Internal | On, as it was before #424 | 0 | No |
| Not internal | On | 6 | Yes |
| Not internal | Off | 0 | No |

The third row's 6 packets are from a run in which the test threw the answer away, to see that `verify.py` also fails on packets that leave without one. So two things each close the route alone. Docker's rules for an internal network drop the packets before they reach the gateway, and a gateway with forwarding off drops those that do. The second counts on a host whose kernel doesn't show Docker's rules what two containers of one network send each other (`bridge-nf-call-iptables`). On this machine only the effect was seen: the two stacks with forwarding on differ in the network alone. In Docker's source it is a rule of the chain `DOCKER-INTERNAL`, which drops what an internal network sends to an address outside it. **On this Docker, `verify.py` therefore passes with forwarding on too,** and it's `test_medusa_stack.py` that keeps it off.

**IPv6 on the default network** was tried on 2026-12-25 at 1aa24629, with Docker Engine 29.8.2 and Compose 5.5.1 on macOS (#522). An override file asked for it with the driver option `com.docker.network.enable_ipv6`, which is what a default in Docker's settings sets. Docker's settings themselves weren't changed:

| `enable_ipv6` in `compose.yaml` | The network's IPv6 | The backend, to port 111 on Docker's own machine |
|---|---|---|
| Not there, as before #522 | On | Connected |
| `false`, as committed | Off | `ENETUNREACH` |

So the line in the file wins over the option. With the line set to `true`, `verify.py` fails on *No IPv6* and on nothing else (seen again at 5625e2a6).

The running database's dump differs from `seed/fixture.sql` in two lines only: the customer's password hash, and how `pg_dump` prints one partial index's condition after a restore (`IDX_workflow_execution_updated_at_retention_time`). The index is the same.

### Upstream's test suites

The starter ships a Jest configuration and no test files. Run in the backend's container on 2026-12-25, at 09cb86ab, with `docker compose run --rm --no-deps --user root -e NODE_ENV=test -w /repo/apps/backend backend pnpm <script>`:

| Script | Exit code | Message |
|---|---|---|
| `test:unit` | 1 | `No tests found, exiting with code 1` |
| `test:integration:http` | 1 | `No tests found, exiting with code 1` |
| `test:integration:modules` | 1 | `No tests found, exiting with code 1` |

The storefront ships no test script and no test file. On 2026-12-23, `docker compose run --rm --no-deps --user root storefront pnpm run test` exited 1 with `ERR_PNPM_NO_SCRIPT  Missing script: test`. pnpm needs root in both containers: it is cached for root only, and the network has no way out to fetch it again.

## Updating upstream

Export the same files at the new commit, then make the changes listed above again and restore our additions. After that:
- Look up Next.js's advisories for the version that upstream pins: `gh api 'advisories?ecosystem=npm&affects=next@<version>'`.
- Regenerate the lockfile from upstream's with pnpm 10.11.1 (`pnpm install --lockfile-only`), in a scratch copy.
- Read the license of each `@medusajs/*` package and version that the new lockfile adds, redo the counts in *Provenance and licenses*, and only then change `LICENSES_READ` in `bench/harness/test_medusa_stack.py`. CI fails until the two match.
- From Next.js 16.5.0 on, drop `docker/steady-clock.cjs`, its `COPY` line and its `NODE_OPTIONS` in `docker/storefront.Dockerfile`, and its test, because Next.js then reads one clock itself. Run `measure_old_cart.py` again after that.
- Make the dump again if a migration or the seed changed. Every ID changes with it.
- Re-run the checks above and `gitleaks dir .`.
