# ADR-0020: Benchmark apps — RealWorld Conduit first, Medusa second

- Status: Accepted
- Date: 2026-09-28

## Context
PRD open question #1: which two open-source apps host the benchmark (ADR-0015). The docs set the criteria:
- **Credibility:** established, externally authored apps, so the benchmark survives the "you wrote the apps" critique.
- **License:** permissive, since the apps are vendored into this Apache-2.0 repo.
- **Modifiable code, front and back:** the six bug categories include backend 5xx and JS errors, and specs need test-only endpoints such as `/test-api/reset` and `/test-api/orders/count`.
- **Accounts and seedable fixtures**, plus an offline payment path for the commerce app.
- **Determinism and no external network at runtime:** the flake target is < 1% of replays, and the agent's browser is egress-restricted.
- **Runs under `docker compose`** on both arm64 (development) and x64 (CI).

## Options (evaluated 2026-09-28)
| Candidate | License | Verdict |
|---|---|---|
| RealWorld Conduit: `realworld-apps` Angular frontend + Nitro/Prisma/Zod backend | MIT, both maintained in 2026 | **Chosen for app 1** |
| RealWorld backends `gothinkster/node-express-…`, `lujakob/nestjs-…` | No license (all rights reserved) | Excluded |
| `gothinkster/react-redux-realworld-example-app` | MIT, archived | Excluded |
| Medusa: `medusajs/dtc-starter` backend + Next.js storefront | MIT (repository Enterprise Edition materials excluded) | **Chosen for app 2** |
| Spree: `spree/spree` + `spree/storefront` | BSD-3 core, MIT dashboards and storefront | Fallback for app 2 |
| Saleor | BSD-3 core, but the storefront is FSL-1.1 | Excluded |
| Vendure / EverShop | GPLv3 / GPL-3.0 | Excluded |
| Sylius, Solidus, Bagisto | MIT / BSD-3 / MIT | Viable, not preferred: PHP or Ruby backends where Medusa keeps the benchmark in TypeScript |

## Decision
- **App 1 (M0 pilot): RealWorld Conduit**, vendored under `bench/apps/conduit/` with the upstream LICENSE files:
  - `realworld-apps/angular-realworld-example-app` @ `dd99ed2` (Angular 21)
  - `realworld-apps/nitro-prisma-zod-realworld-example-app` @ `c8c6685` (Nitro, Prisma on SQLite, Zod)
  - both of which include the `realworld-apps/realworld` spec submodule @ `ffbd690`
  - Both run on Bun inside containers.
- **App 2 (M3): Medusa**, from `medusajs/dtc-starter`, confirmed by a spike like the one below at the start of M3. Spree is the fallback.

## Evidence (Docker spike, 2026-09-28)
- **Backend:** `oven/bun:1` (Bun 1.4.2) installs, generates Prisma, pushes the schema and builds (6.3 MB). It served requests about 15 s after the container started.
  - These all succeed: register 201, login 200, create article 201, comment 201, favorite 200, list by tag 200, tags 200.
  - Errors are correct: no token → 401, invalid body → 422.
- **Frontend:** the production build takes 3.4 s and produces a 560 KB bundle.
  - External hosts in the bundle: `fonts.gstatic.com` (87 references, from the shared theme), `api.realworld.show` (1, the API interceptor), plus namespace strings and plain links (`w3.org`, `github.com`, `angular.dev`) that are never fetched.
- **Size:** about 1.4k lines of TS/HTML/CSS in the backend and 4.6k in the frontend. The frontend ships a Playwright E2E suite, and the backend has Hurl and Bruno API spec suites.

## Consequences
- **Localization before first use:** point the frontend's API interceptor at the local backend, and self-host the Google Fonts (OFL-licensed) so no runtime request leaves the compose network.
- **Determinism:** article slugs carry a random suffix and records carry wall-clock timestamps, so seed fixtures must set both explicitly. Reset means restoring a seeded SQLite file.
- **Bun is a benchmark-app runtime only,** inside containers. It is not part of this project's toolchain (TECH_STACK.md).
- **Our gates will flag vendored third-party code:** upstream suppressions, skipped tests, possible test keys, and deliberately planted dead code. `bench/apps/` needs a deliberate, narrow carve-out in `policy_guard.py`, fallow's `ignorePatterns` (ADR-0018) and gitleaks before vendoring. That is the next change.
- **Credibility:** the Nitro backend is young (few stars). Its standing comes from being the RealWorld organization's spec-compliant reference backend. Running the RealWorld API spec suite against our vendored copy with every flag off shows that the vendoring didn't change behaviour.
- **Medusa at M3:** use the npm packages, never the Enterprise Edition materials. Localize the seed images (currently on a public S3 bucket). Add a fake card provider for payment-failure specs. Plant backend bugs through `pnpm patch` or workflow hooks.

## Amendment (2026-09-28): localization scope, corrected
The spike's external-host check searched only for `https?://` URLs, and it missed protocol-relative ones. Vendoring found a third runtime dependency: **Ionicons**, loaded from `//code.ionicframework.com`. The Google Fonts link is protocol-relative too, which is why the build also fetched from the network (Angular inlines Google Fonts at build time).

All three runtime dependencies are localized:
- **API:** same-origin `/api`.
- **Fonts:** self-hosted woff2 files, with their OFL licenses.
- **Ionicons:** vendored from the npm tarball, whose integrity matches the registry and whose files are byte-identical to the CDN copy.

The upstream backend's hard-coded development `JWT_SECRET` was also replaced with a fixture reference. Details and the Chromium evidence (every request to the app's own origin) are in `bench/apps/conduit/README.md`.

Lesson for the Medusa spike at M3: check for external hosts in a real browser, not with a grep.

## Amendment (2026-12-11): the M3 spike confirms Medusa (#367)

The decision above made Medusa app 2 subject to a spike at the start of M3. The spike ran `medusajs/dtc-starter` @ `91f831e` (2026-12-10) under Docker Compose against this ADR's criteria and #367's acceptance. That is Medusa 2.23.2 on Node 22.24 and Postgres 17.12, with its Next.js 16.3.8 storefront, which lives in the same repository (`apps/storefront`), so one commit pins both. It ran in a gitignored scratch directory with this repository at `0e61a9b7` (the Chromium of its `.venv`'s Playwright 1.63), on an Apple M4 Pro with Docker Desktop 29.8.2 (6 CPUs, 5.8 GiB). No app code entered the repository. The spike's Dockerfiles, Compose files, scripts, dumps, browser logs and screenshots stay in the maintainer's `.scratch/medusa-spike/`, with an `EVIDENCE.md`.

### Two configurations

- **Upstream as shipped:** the backend on `127.0.0.1:9000` and the storefront on `127.0.0.1:9001`, seeded by the starter's own migration script.
- **Localized:** one origin, `127.0.0.1:9000`. An nginx gateway routes `/store`, `/auth`, `/admin`, `/app`, `/hooks`, `/static` and `/test-api` to Medusa and everything else to Next.js. Postgres, the backend and the storefront sit on a Compose network with `internal: true`; only the gateway also joins a normal network, to publish its port. The changes to upstream files are the localizations below.

### The criteria

1. **Compose build on arm64: met.** Cold builds with `docker buildx build --platform linux/arm64` took 154 s for the backend (`pnpm install --frozen-lockfile` 12 s, `medusa build` 23 s) and 202 s for the storefront (`next build` 26 s); the rest is copying and exporting layers. The storefront's build needs no running backend, since no route has `generateStaticParams`. From built images, the four services are healthy in 11.1 s.
2. **amd64: met.** Docker Desktop emulates amd64 here through Rosetta (`/proc/cpuinfo` reads `VirtualApple`). `--platform linux/amd64` builds took 120 s for the backend and 305 s for the storefront. In those images `node -p process.arch` prints `x64`, and they completed a full browser checkout. CI's x64 runners build natively.
3. **External hosts, from a real browser: met, with a localization for each.** Playwright's Chromium ran a full guest checkout: home, the side menu's country selector, the store listing, the search drawer, a product page, add to cart, the cart, checkout (address, Standard Shipping, Manual Payment, review), place order and the confirmation page. It logged every request's origin.
   - **Upstream as shipped: 237 requests to 7 origins.** Besides its own two, it reached five external hosts:
     - `medusa-public-images.s3.eu-west-1.amazonaws.com`, 12 requests: the seed's product image URLs.
     - `cdn.jsdelivr.net`, 7 requests: `react-country-flag`'s default CDN for its SVG flags, in the country selector.
     - `js.stripe.com`, `m.stripe.network` and `m.stripe.com`, 8 requests: Stripe.js, its fraud-signals frame and its beacons. They load on the checkout page although no Stripe key is configured, because `payment-wrapper/index.tsx` imports `loadStripe` from `@stripe/stripe-js`, whose import loads Stripe.js as a side effect.
     - A grep of the storefront's `src/` finds neither the CDN nor Stripe: both come from `node_modules`, which is this ADR's lesson again.
   - **The localizations:**
     - The product images are served from `/bench-media/`, and the fixture's `image.url` and `product.thumbnail` are rewritten before its first boot.
     - `flag-icons` 7.8.0 from npm (MIT) is self-hosted, with `cdnUrl` set on the four `ReactCountryFlag` uses.
     - The import comes from `@stripe/stripe-js/pure`, which loads Stripe.js only when `loadStripe()` runs: for a Stripe payment session, which the benchmark never creates.
   - **Localized: 221 requests, every one to `http://127.0.0.1:9000`.** Six further checkouts in this configuration made 229 to 231 requests each, all to the same origin.
   - **No egress either.** Inside the backend and storefront containers, `fetch('https://registry.npmjs.org/')` fails with `EAI_AGAIN`, so the stack runs a checkout with no egress at all. Telemetry is off (`MEDUSA_DISABLE_TELEMETRY`, `NEXT_TELEMETRY_DISABLED`).
4. **Seed determinism: not met as shipped; met by a committed fixture.** The test was two fresh seeds, each `medusa db:migrate` (which runs the starter's `initial-data-seed` script; 14 to 17 s), dumped with `pg_dump`.
   - **The differences:** 56 of 152 tables differ, in 90 ULID id columns and 106 timestamp columns. Three single values differ too: the publishable key's random token, which the storefront inlines at build time; one value that holds the region's id; and a ULID that a migration bakes into `workflow_execution.run_id`'s default. Row counts and row order agree.
   - **The fixture:** the seed runs once. Then the publishable key gets a fixed public value, the image URLs are rewritten, the backend boots once (its first start fills the Postgres search index from 0 rows to 4), and the database is dumped and committed. Every image build restores the same bytes. Specs address products by handle, never by id.
5. **Two resets in a row: met.** Each reset came after a full browser checkout, which writes a cart, a guest customer, an order and a payment.
   - **Byte-equal:** by either method below, the dumps after two resets in a row are byte-equal. A dump taken at the stack's first start equals the dumps after each method, so a boot writes nothing. The order number shown starts again at 1.
   - **The one named difference:** pg_dump prints the predicate of one partial index (`IDX_workflow_execution_updated_at_retention_time`) differently after a restore, so the committed dump and a dump of the restored database differ in that line. The index and all the data are the same.
6. **Reset time and method: met.** Two methods:
   - **Recreate:** `docker compose up -d --force-recreate --wait`. Postgres copies a pristine data directory, baked into its image, into a tmpfs, and the backend and storefront restart with empty in-memory state and Next.js caches. It took 10.40 and 11.01 s after a checkout.
   - **In place:** `DROP DATABASE medusa WITH (FORCE)`, then `CREATE DATABASE medusa TEMPLATE medusa_pristine`, with every container running. It took 0.288 and 0.259 s. The backend's pool reconnected at once (the next store calls answered 200) and the next checkout passed. It doesn't touch Medusa's in-memory event bus, workflow engine and locks, or Next.js's caches, so it suits a spec's `reset` hook, and the recreate is the reset between cases.
7. **Switch time: met.** Ten switches alternated three flags on and the clean app, each `BENCH_FLAGS=<ids> docker compose up -d --force-recreate --wait`, and every container ID changed each time. Median 5.83 s, range 5.41 to 8.90 s. Conduit's is 2.67 s (ADR-0022).
8. **Flag delivery, leaking no more than Conduit: met.** ADR-0022's contract carries over:
   - The backend reads `BENCH_FLAGS` once at start, and the storefront's server code reads it at render time.
   - For client code, the storefront's root layout renders the list into an inline, non-executed `<script id="app-flags" type="application/json">`.
   - One flag helper serves both sides, so a client component's server render and its hydration agree.
   - **The checks:** there was one spike-only plant per tier: a backend route's status, a server component's text and a client component's button label. Each switched correctly in all ten switches, with no console message or page error.
   - **The leak, checked in the browser:**
     - The served HTML lists every active flag ID, as Conduit's `index.html` does, and so do the RSC payloads of client-side navigations.
     - The client plant's flag ID sits in one script chunk next to its change, as in Conduit's bundle (ADR-0022's 2026-09-29 amendment).
     - The backend's and the server component's flag IDs appear in no script the page loaded. A plant in server-side code therefore reveals less than Conduit's frontend plants do.
     - No flag ID appears in a URL, a cookie or the console.
   - **Limits:**
     - The pages Next.js prerenders at build time (`/_not-found`, `/_global-error`) carry the build's empty list, so no plant can target them.
     - A `force-static` page stays cached for 60 s once rendered, but a switch recreates the storefront, which empties its cache.
9. **Offline fake card path: met (feasible).**
   - **The provider:** a spike provider of about 70 lines (an `AbstractPaymentProvider`, with no network and no key). It was registered in `medusa-config.ts` beside the default manual provider, linked to the region, and driven through the Store API the storefront calls, on the stack with no egress.
   - **The result:** a card ending in `4242` placed an order. One ending in `0002` was declined at authorization: the call returned 400 with "…was not authorized with the provider", and no order was made.
   - **What the spike didn't build:** the storefront needs a card field and a payment button branch for the provider, in `lib/constants.tsx`, `payment-button/index.tsx` and `payment/index.tsx`. Today it disables the button for a provider it doesn't know.
10. **License: met, with a localization.**
    - **The starter** is MIT, and none of its 325 files is an Enterprise Edition path.
    - **Its dependencies:** `@medusajs/medusa` 2.23.2 has hard dependencies on `@medusajs/audit`, `@medusajs/rbac` and `@medusajs/auth-oidc`, each under the proprietary "Medusa Enterprise Edition License". A plain install puts them in `node_modules`.
    - **None of them is loaded by this starter.** `defineConfig` adds RBAC and audit only on Medusa Cloud, under a license that grants them, and never adds auth-oidc. The seeded database has no table of theirs. Its two link tables to RBAC roles (`user_rbac_role`, `invite_rbac_role`) are created with the three packages removed too, so they come from the MIT core.
    - **The localization:** root `pnpm.overrides` set each of the three to `"-"`, which removes them. That install (`pnpm install --no-frozen-lockfile`, with a check that fails the build if any of the three packages, or their license text, remains) built on arm64 and amd64 and ran every localized check. Vendoring commits the regenerated lockfile.
    - **The product images** on S3 carry no stated license: vendoring needs Medusa's confirmation, or images of our own.

The rest of this ADR's criteria hold as the decision assumed: the starter is established and externally authored, its code is TypeScript in both tiers, and it has guest checkout, customer accounts and a seedable store.

### Decision

**Medusa is confirmed as app 2.** Every criterion is met. Three are missed as shipped: external hosts, seed determinism and the Enterprise Edition packages. Each of those has a stated localization that the spike applied and verified, which is the bar #367 set. Spree stays the unused fallback. The maintainer delegated the choice to the factory orchestrator on 2026-12-11; the orchestrator recorded it from this evidence.

### Consequences for vendoring

- **The localizations above become changes to upstream files,** listed in the app's README as Conduit's are:
  - the gateway;
  - the server-side backend URL: `src/lib/config.ts` and `src/middleware.ts` read `MEDUSA_INTERNAL_BACKEND_URL` and, when it is unset, behave as upstream does;
  - the self-hosted images and flags, and the Stripe import;
  - the pnpm overrides;
  - the committed fixture dump, with its fixed publishable key. The key is a public value, since the browser sends it on every store call.
- **Clean-app console errors.** All eight checkouts of the spike logged the same six `Failed to load resource: 404` messages. They come from Next.js 16's per-segment prefetches (`Next-Router-Segment-Prefetch`) of the product route, which is `force-static` without `generateStaticParams`. The `console_errors` invariant would count them on the clean app. Vendoring removes them, and shows a clean checkout with no console errors, before any case is written.
- **Waiting for network idle.** In seven of the eight checkouts, a product page reached Playwright's `networkidle` only after 22 to 25 s. The cause is a segment prefetch whose stream the client holds open; curl completes the same request in 8 ms. The runner must not wait for network idle on this app. *(2026-12-23, #380: the cause was another one, which LAB_NOTES' entry of that date on the toggle checks' `settle()` gives. The rule stands.)*
- **`DATABASE_URL` needs `?sslmode=disable`** on the Compose network (LAB_NOTES, 2026-12-11).
- **Values fixed at build time.** Next.js inlines the `NEXT_PUBLIC_*` values, the browser's backend URL and the publishable key, at build time. So both are fixed per image, like the fixture they match.

## Amendment (2026-12-22): Medusa's backend is vendored, and how its stack differs from Conduit's (#379)

`bench/apps/medusa/` now holds Medusa's backend, its Postgres and a gateway, from `medusajs/dtc-starter` @ `91f831e`, the commit the spike ran. It carries out the 2026-12-11 amendment's consequences for those parts. The app's README lists each imported file, each change to one, and our additions. #379's pull request cites the commands, outputs and commits that prove it.

### Two issues, not one

#379 is the backend slice, and #417 is the storefront's. Everything the roster needs from the store's data is backend work, and it has to be in the dump before the dump is taken. The storefront's half then changes only its own files. Until #417 lands there is no storefront, so a browser can't shop here. Medusa's admin dashboard is there, built into the image and proxied at `/app`, but the seed has no admin user. The spike's localizations of the storefront (the server-side backend URL, the flags, the Stripe import, the 404 console errors) are still to do. Until #380, `flags.py` and `toggle.py` don't work on Medusa.

### Differences from Conduit's stack

| Conduit | Medusa | Why |
|---|---|---|
| Upstream trees in `frontend/` and `backend/` | Upstream's root is `bench/apps/medusa/` itself | It is one pnpm workspace with one lockfile, and the roster's plant paths are `apps/backend/…` and `apps/storefront/…` |
| nginx serves the frontend | A separate `gateway` service | Medusa's storefront is a server of its own (#417) |
| One network | `default` is `internal: true`, and the gateway also joins a second network | Requests from the backend and Postgres to outside hosts fail, and the harness still finds the stack on `<project>_default` |
| The seed script runs in each build | A committed dump | Medusa's IDs and timestamps are random on each seed |
| `restart backend` is the full reset | Recreating the stack is | The data lives in the Postgres container |

The failing requests were tested with HTTP, DNS, IPv6 and `host.docker.internal`. Not tested: whether code running as root in the backend can route through the gateway container, whose IP forwarding is on. #424 has that test.

### Decisions

- **The lockfile** is upstream's, regenerated with the three overrides that remove the Enterprise Edition packages. It keeps upstream's `apps/storefront` importer, though that directory isn't here yet, so #417 needn't regenerate it. pnpm accepts it as frozen when the install is filtered to the backend. The image's build fails if one of the three packages, or their license's text, is installed.
- **The publishable key** is a readable one, `pk_medusa-bench-public-fixture`, not `pk_` and 64 hexadecimal digits as Medusa makes them. Medusa only looks the key up, so its form is free. This one says what it is, and gitleaks reports no finding in the dump.
- **The customer's password hash** is made when the Postgres image is built, from the password in `compose.yaml` with a fixed salt, and isn't in the dump. A committed hash would need a `.gitleaksignore` entry, and the password would then have two sources that could disagree. Conduit hashes at build too.
- **The product photos** are our own. The starter's sit on a public S3 bucket and carry no stated license.
  - *Options:* (a) wait for Medusa to confirm a license for them; (b) make our own.
  - *Chosen: (b).* `media/draw.py` draws ten images under the names the seed uses, one for each garment, color and side. It needs no answer from Medusa, and no commit holds one of the starter's photos.
  - *Who chose:* the factory's intake for #379, under the maintainer's 2026-12-22 delegation to finish M3. The maintainer hasn't reviewed this choice.

## Amendment (2026-12-23): Medusa's storefront joins the stack (#417)

`bench/apps/medusa/apps/storefront/` holds the Next.js storefront from the same commit as the backend, `medusajs/dtc-starter` @ `91f831e`. The gateway serves it at the stack's one origin, so a browser can now shop here. The localizations that the 2026-12-22 amendment left to this issue are done. The app's README lists every changed file with its reason, and #417's pull request cites the commands, outputs and commits that prove it.

**Who chose:** the factory's orchestrator chose the Next.js version and what happens to the agent-facing routes, both on 2026-12-23. The maintainer hasn't reviewed either choice.

### The Next.js version

**Next.js 16.4.5, where upstream pins 16.3.8.** On 2026-12-23, GitHub's advisory database listed two critical advisories for 16.3.8 (GHSA-2464-fhr4-w9xw and GHSA-673q-mjm6-r5xr), one high and six medium. 16.4.1 is the first version without the critical and high ones, but seven medium ones cover it. None covers 16.4.5.

The rule: take the latest patch needed on the nearest fixed minor version, so that no known advisory is open. The 2026-12-22 amendment expected #417 not to regenerate the lockfile. It did, for this change alone: only `next`, `@next/env` and `@next/swc-*` move. `eslint-config-next` stays, because nothing here runs it.

### The agent-facing routes

The starter answers `/ucp`, `/.well-known/ucp` and `/llms.txt`, for shopping agents. They list products and policies, and create and fill carts. They call Medusa's Store API and no outside host, and they can't place an order: `completeCheckout` only returns the session, with a link to the checkout page. Our agent has no tool that sends a POST, so it can't create a cart through them. Its `navigate` tool can open `/llms.txt`, but no page shows a link to it: the routes appear only in a response header and in a `<link>` in the page's head.

| Option | For | Against |
|---|---|---|
| **(a) Keep them. Chosen** | The app stays what Medusa ships, which is this ADR's credibility argument. They reveal no planted bug and bypass no payment | An agent that guesses `/llms.txt` gets a plain list of the store's pages |
| (b) The gateway answers 404 | No plain-text shortcut | It hides the list, not the shortcut: `/buy/<variant>:<quantity>` still fills a cart. The header and the `<link>` would point at nothing |
| (c) Delete the routes | The same as (b) | About a dozen more changed upstream files, for the same gain |

Undoing (a) takes one nginx `location`. It costs nothing until #384 writes the first spec.

### A declined card

A server action that throws answers HTTP 500, and the browser logs an error. That fits a failure, not a decline, which the clean app has to show without either. So the storefront's action for the fake card reads the payment session again after a failed order, and returns upstream's own decline message when the session's status is `error`. Upstream does the same for Adyen. Every other failure is still thrown, so a planted backend 500 reaches the browser as a 5xx.

The action doesn't refresh the cached cart after a decline. With the session shown as failed, upstream's payment step would hide the button that lets the shopper correct the card.

### The 404 console errors

The spike logged six on Next.js 16.3.8, and 16.4.5 logs them too. They come from the framework, not from the starter:

- Next.js can answer a prefetch with several small parts of a page in one response (`experimental.prefetchInlining`, on by default since 16.3.0). It plans that when it builds the page.
- The product page is `force-static` but names no product to build, so the first visitor's request renders it, with no plan. Next.js then stores the page without its parts and marks it as not to be prefetched in parts.
- **Add to cart** is a server action, which answers with a live render of the page. That render lacks the mark. So the cart dropdown's two links to the product ask for its six parts, and each answers 404.
- It happens on every checkout in which the browser last loaded the product page as a document, for example by a reload. `verify_browser.py` reloads the page for that reason. Without the reload it happened in one run of six.

| Option | Result on 16.4.5 |
|---|---|
| **`prefetchInlining: false` in `next.config.js`. Chosen** | No 404 in three checkouts, nor on the home and shipping pages |
| `force-dynamic` on the product route | No 404 in three checkouts, and a shopper sees the same page. But removing an item from the cart dropdown still logged four on the home page and five on the shipping page, which are `force-static` too. It would also drop upstream's caching of the product page |
| `generateStaticParams` returning no product, on the product route | The same six in three checkouts of three |
| `prefetch={false}` on the links | Not tried. Every link to a `force-static` page would need it |

### Consequences

- **The storefront's image is tied to port 4200.** Next.js writes the backend's address, its own and the publishable key into the pages at build time. #380 has to build one image per port, or keep the port.
- **The storefront starts with less privilege than the other three containers:** a non-root user, no capability and no volume. #424 does the same for them.
- **The fake card's field has no accessible name,** like upstream's address fields, because their `Input` doesn't tie its label to the input. A better-labelled field would be the easiest one on the page for our agent.

## Amendment (2026-12-23): The account pages' dead link isn't prefetched (#384)

*The 404 console errors*, above, left one source. Every account page of the starter, the sign-in page included, links to `/customer-service`, a page the starter doesn't have. Next.js prefetches a link once it is in view, so each of those pages logged a 404. The `console_errors` invariant counts it, so #387's three specs, which visit the account pages, would fail on the clean app.

| Option | For | Against |
|---|---|---|
| **(a) Stop the prefetch. Chosen** | One line in `account-layout.tsx`, with the `prefetch: false` that Next.js has for this. The page looks and reads the same, and the invariant stays on | One more changed upstream file. A click on the link still leads to a 404 page |
| (b) Turn `console_errors` off in #387's three specs | No change to the app | Three of Medusa's 17 specs would miss every other console error, in flows that have nothing to do with this link |
| (c) Remove the link | Nothing leads to the missing page | It changes what a visitor and our agent see on every account page |

**Who chose:** the factory's orchestrator, on 2026-12-23. The maintainer hasn't reviewed this choice.

Conduit's `failed-sign-in` turns the invariant off for a different reason: its 401 is the flow under test.

**Evidence:** with the change, the sign-in page and the signed-in overview log no console error at 390 and 1440 px, and their screenshots are identical to the ones from before it. #384's pull request has the commands, outputs and commits.

## Amendment (2026-12-24): The storefront's server reads one clock (#462)

On Medusa's clean app, the page that follows a save could show the cart as it was before the save. Next.js 16.4.5 stamps an expired cache tag with `Date.now()` and compares the stamp with `performance.timeOrigin + performance.now()`, which doesn't follow corrections of the system's clock. While the system's clock is ahead, as it often is in Docker's virtual machine, the tag hasn't expired yet by the other clock, and the old entry is served once more.

A spec that reads such a page ends `inconclusive`. TESTING.md §5 counts that as the tool's answer, so a fault of the test app's would count against the tool.

| Option | For | Against |
|---|---|---|
| **(a) A script that the storefront's server loads before Next.js (`docker/steady-clock.cjs`). Chosen** | `Date.now()` then reads the clock that Next.js compares with, rounded down, so it reaches every copy of the stamp. No upstream file and no lockfile changes | It changes the clock for the whole process, and has the limit below |
| (b) A pnpm patch of the stamp | It changes nothing but the stamp | The stamp is in three built files, two of them minified bundles, and the patch has to be made again for each version. It has the same limit |
| (c) Next.js 16.5 | It fixes the fault itself | It would change the framework under every open batch of cases. It comes with a later upstream update, which drops the script |
| (d) Change the storefront's 32 `revalidateTag` calls | The server's clock stays as it is | It edits the files that the batches plant their cases in |
| (e) Next.js's `minimalMode` | It reads the header that prevents the old page | It changes how the whole server behaves |
| (f) Make the comparison read the wall clock too | Both sides would follow the corrections | A correction backwards between the stamp and the read gives the old page again |

**Upstream made the same change:** commit `3a4477cba1` (vercel/next.js#100357, 2026-10-27), in Next.js 16.5.0. 16.4.6 doesn't have it.

**The limit:** an entry that Next.js reads back from its file is dated by the file, which follows the system's clock. If that clock is ahead, an entry stored just before a save could then be served for good. Upstream's commit also writes the entry's time into the file, and the script doesn't. It takes an entry that has left the memory cache, which holds 50 MB (52,428,800 bytes) and drops the least recently used first. After 200 saves in a row at bfc160bd, the storefront's two cache folders held 570,846 bytes, 1.1% of that. After a walk of the three cart specs, with visits to the other four specs' pages, they held 2,149,111 bytes (4.1%). Each switch of a toggle run recreates the stack, so at the end of the full one they were 18 seconds old and held 172,276 (0.3%).

**What the script doesn't reach:** the middleware, which runs in a context of its own and shares no tag with the pages; `next build`; and the backend, where none of the 76 `@medusajs` packages reads `performance.timeOrigin`.

**Who chose:** the factory's orchestrator, on 2026-12-24. The maintainer hasn't reviewed this choice.

**Evidence:** `measure_old_cart.py` saves a street in checkout and reads the page that follows, with the storefront's system clock shifted below JavaScript by libfaketime. Without the script, at 4105d49b, `--shifts=5:30,20:10,200:10,0:10,-5:10,-20:10,-200:10` gave 15 of 30, 10 of 10 and 10 of 10 old pages at 5, 20 and 200 ms ahead, and none at 0 or back. With it, at bfc160bd, `--shifts=5:30,20:30,200:30,0:10,-5:10,-20:10,-200:10` gave none in 130, and `--tries 200` on the app's own image none in 200. The app's README (*Verification*) has every count with its load, and pull request #471 the outputs.

## Amendment (2026-12-25): The backend, Postgres and the gateway get only the rights they need (#424)

The storefront has run without root and without a capability since #417, and the other three containers ran as root with Docker's default capabilities. They now have what it has. The 2026-12-22 amendment also left open whether code running as root in the backend can route through the gateway container. This one has the answer.

| Container | User | Capabilities kept | Why it needs none |
|---|---|---|---|
| `postgres` | `postgres` | None | It starts as the user that its image would have changed to. Its `tmpfs` belongs to that user |
| `backend` | `node` | None | It listens on port 9000 and writes no file of the app |
| `gateway` | `nginx` | None | Docker lets any user open port 80. The image gives `nginx` the two folders it writes |

All four containers also have `no-new-privileges`. The user is set in `compose.yaml` and not in a Dockerfile, because `docker/shifted-clock.Dockerfile` installs a package as root on top of the backend's image. No service needed one of the fallbacks that #424's spec had ready.

### The route through the gateway

A helper container on the internal network, as root and with `NET_ADMIN`, made the gateway its router and asked for `http://1.1.1.1/`. No container of the stack has `NET_ADMIN`, before #424 either, so this tries more than their code could.

- **On this Docker, there was no way out before #424 either,** with the gateway's forwarding on: the gateway's kernel sent no packet on, and none of the probe's even reached it. The network alone makes the difference. On the same stack with a default network that isn't internal, the gateway sent the packets on and `1.1.1.1` answered. So Docker's rules for an internal network drop them on the way to the gateway. In the source of 29.8.2 that is a rule of the chain `DOCKER-INTERNAL` (`setupInternalNetworkRules`); on the machine only its effect was seen.
- **Forwarding is now off all the same** (`net.ipv4.ip_forward: 0`). nginx only proxies, so nothing needs it, and whether Docker's rules see what two containers of one network send each other depends on the host's kernel (`bridge-nf-call-iptables`). On the network that isn't internal, turning it off closed the route.
- **`verify.py` makes the same try on every run.** It fails when an answer comes back, and also when the gateway's kernel sends a packet on without one. On this Docker it can't tell whether forwarding is on, so `bench/harness/test_medusa_stack.py` holds the setting.

### The `isolated` mode

An internal network still gives Docker's own machine an address on it, and that machine answered a ping from inside the stack.

| Option | For | Against |
|---|---|---|
| **(a) `com.docker.network.bridge.gateway_mode_ipv4: isolated` on the default network. Chosen** | The machine has no IPv4 address there and no longer answers. The port on loopback, the harness and its checks container work as before | It needs Docker Engine 28.0, and 27 refuses it. A stack that is already up has to be taken down once (LAB_NOTES, 2026-12-25) |
| (b) Leave the address | It works on older Engines | Code in the backend, Postgres or the storefront can reach what Docker's machine listens on there |

The gateway container still reaches that machine through `edge`, which it needs to publish the port. No CI job starts this stack, so the Engine's version matters only to whoever runs the benchmark.

**Who chose:** the factory, on 2026-12-25. The maintainer hasn't reviewed these choices.

**Evidence:** at 09cb86ab, with Docker Engine 29.8.2 and Compose 5.5.1 on macOS. `python3 bench/apps/medusa/verify.py medusa-088` passes. Its two new checks were each seen failing on planted faults: the route's on a default network that isn't internal with the gateway's forwarding on (either one alone leaves it passing), and the one on Docker's own machine on a network without `isolated`. The app's README (*Verification*) has the route's four results, and #424's pull request the commands and outputs.

## Amendment (2026-12-25): The internal network has no IPv6, whatever Docker's default is (#522)

`isolated` (#424's amendment, above) is for IPv4 only, and `compose.yaml` didn't say whether the default network has IPv6, so Docker's own default decided. On the Docker used here that is off. With IPv6 planted, #424's security review connected from the backend, as `node` without a capability, to port 111 on Docker's own machine, and no check noticed.

| Option | For | Against |
|---|---|---|
| **(a) `enable_ipv6: false` on the default network. Chosen** | One line. Nothing in the stack needs IPv6, and the services get none there, so they can't reach the link-local address that Docker's machine keeps | A stack that is already up has to be taken down once (LAB_NOTES, 2026-12-25) |
| (b) `com.docker.network.bridge.gateway_mode_ipv6: isolated`, the IPv6 twin of #424's option | By Docker's documentation, the network's bridge is then assigned no IPv6 address either | Docker's default would still decide whether the containers have IPv6 among themselves, which nothing needs |
| (c) Leave it to Docker's default | No change | On a Docker whose default is on, the backend, Postgres and the storefront can reach Docker's own machine |

**The line wins over a default.** In the source of Docker 29.8.2 (`daemon/network.go`), a network's own setting is used and the option that a default sets is dropped. The trial saw the same with that option set on this network alone. Docker's own settings weren't changed, so a real default wasn't tried. For that case `verify.py` also fails when Docker reports IPv6 on the running network.

**In `verify.py`, only a probe itself can now say "no answer",** with an exit code that Docker's client doesn't use. A probe that was killed, a service that isn't running and a Docker that is out of reach were read as "no answer" too, and are now unproven.

#424's amendment is corrected in place, twice: its Evidence line names the faults that each check failed on, and its table says that `isolated` takes away the machine's IPv4 address, not every address.

**Who chose:** the factory, on 2026-12-25. The maintainer hasn't reviewed the choice.

**Evidence:** with Docker Engine 29.8.2 and Compose 5.5.1 on macOS, the IPv6 trial before and after at 1aa24629, and `verify.py` with each of those faults at 5625e2a6. #522's security review asked for IPv6 on both networks: with `main`'s file all three inner services reached Docker's own machine, and with this one none did. It also saw the link-local address. The app's README (*Verification*) has the trial before and after, and #522's pull request the commands and outputs.

## Amendment (2026-12-25): CI guards Medusa's lockfile, and the license script stays as it is (#513)

`docker/no-enterprise-packages.sh` finds the three Enterprise Edition packages by their names, and any other copy by its license's name on one line of a file in plain text. #379's security review pointed out what it misses: a copy under another name whose license text is wrapped or missing. Nothing in an installed tree identifies such a copy. Each image has one install step, which takes only what the lockfile holds, so the guard is on that file. pnpm's `configDependencies` would go around it: pnpm installs them from `package.json` or `pnpm-workspace.yaml` without the lockfile, so the test refuses them there.

| Option | For | Against |
|---|---|---|
| **(a) A CI test on the lockfile: every package comes from the registry, and the `@medusajs/*` packages are a list by name and version. Chosen** | A new Medusa package or version stops CI until someone has read its license, whatever its text says. No image changes | It doesn't see a copy published outside `@medusajs/*` |
| (b) Looser text matching in the script | It finds a wrapped name | Not a missing one. Both images have to be built again |
| (c) The license field of every installed `package.json` | It finds a copy that declares its license there | Not one that doesn't. Both images have to be built again |
| (d) Fingerprints of the three packages' files | They find an exact copy | Only of the version they were made from, and making them means downloading the packages |
| (e) A license allowlist over every installed package | It finds the most | A long list of exceptions, and a job of its own |
| (f) A list of all 1,691 entries | It sees every change | It fails on every update, so it would be made again unread |

**The limit:** a copy published outside `@medusajs/*` whose license text has the license's name wrapped over two lines, or is missing, still passes the test and the script.

**A pnpm patch passes too.** It leaves the package's entry as it was. Its text would be committed to this repository, where review sees it, and neither Dockerfile copies a patch in.

**In the Dockerfiles, the test looks for the lines with `install` or the script's name.** They have to be the frozen install, the script's copy and its run, in that order. Another command that fetches a package, such as `pnpm add`, isn't found, and review has to see it. A list of every allowed `RUN` line would find it, but would also fail on each harmless change to an image.

**The test fails on a layout that it can't read.** It reads the lockfile's text, so it expects one document with one `packages:` block, whose lines are names with a version, fields, and what a field holds. It doesn't check that every field is one that pnpm writes. This is against a change in pnpm's layout that would blind the test. It isn't made to stop someone who forges a lockfile.

The list is the lockfile as it stands. No license was read again for it: the README's counts are from #379 and #417.

**Who chose:** the factory, on 2026-12-25. The maintainer hasn't reviewed the choice.

**Evidence:** at 511d2d93, `.venv/bin/pytest bench/harness/test_medusa_stack.py` gives 24 passed, eight more than on `main`. Of 18 forms planted as pnpm writes them, 14 fail. The other four are the patch and three packages from outside `@medusajs/*`. The 10 planted layouts that pnpm doesn't write fail too. How pnpm writes each form, and that it installs `configDependencies` without the lockfile, is from its source at 10.11.1, the version both images pin; pnpm itself wasn't run. #513's pull request has the planted copies and their results.
