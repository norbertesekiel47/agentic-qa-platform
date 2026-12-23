# Medusa (benchmark app 2)

Medusa's starter store, vendored as the second benchmark app (ADR-0020). It is third-party code: `policy_guard.py` and fallow skip this directory, and gitleaks still scans it (ADR-0021).

**The backend only, so far.** This directory holds the store's API, its database and a gateway. The storefront, and with it any page a browser can shop on, comes with #417. The benchmark commands (`flags.py`, `toggle.py`) don't work on Medusa until #380.

## Run

```bash
cd bench/apps/medusa
docker compose up --build --wait     # first build takes a few minutes; later starts take seconds
open http://127.0.0.1:4200/bench-media/tee-black-front.png           # bound to loopback only
docker compose up -d --force-recreate --wait   # reset to the seeded state
curl -X POST 'http://127.0.0.1:4200/test-api/reset?fixture=seed'   # the same reset in place
docker compose down
```

The whole app is served from one origin, the `gateway` service. nginx sends `/store`, `/auth`, `/admin`, `/app`, `/hooks`, `/static` and `/test-api` to the backend, serves the product photos at `/bench-media/`, and answers 404 to anything else. Postgres and the backend publish no port, and their network is `internal: true`, so their requests to outside hosts fail (*Verification*, below, says how far that was tested). Only the gateway joins a second network, to publish its port. Calls to `/store` need the publishable key (*Seeded data*, below) in an `x-publishable-api-key` header.

### Differences from Conduit

| Conduit | Medusa | Why |
|---|---|---|
| Upstream trees in `frontend/` and `backend/` | Upstream's root is this directory | It is one pnpm workspace with one lockfile, and the roster's plant paths are `apps/backend/…` and `apps/storefront/…` |
| nginx serves the frontend | A separate `gateway` service | Medusa's storefront is a server of its own (#417) |
| One network | `default` is `internal: true`, and the gateway also joins `edge` | Requests from the backend and Postgres to outside hosts fail, and the harness still finds the stack on `<project>_default` |
| The seed script runs in each build | A committed dump, `seed/fixture.sql` | Medusa's IDs and timestamps are random on each seed |
| `restart backend` is the full reset | Recreating the stack is | The data lives in the Postgres container |

## Test-only endpoints (`/test-api/*`)

Ours, for spec `reset` hooks (DATA_MODEL.md §6, ADR-0022). They sit outside Medusa's own `/store` and `/admin`.

| Endpoint | Returns |
|---|---|
| `POST /test-api/reset?fixture=seed` | `204` after restoring the pristine database in place. Any other fixture, or none, returns `404` and changes nothing. Resets run one at a time; a request in flight during a reset may fail, so reset between attempts |

The reset drops the live database and copies it again from `medusa_pristine`, a template database in the same Postgres. The backend keeps running, so what it holds in memory (its event bus, workflow engine and locks) isn't reset. Recreating the stack resets that too.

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

- The customer's password is `medusa-bench-password`. It is a **public benchmark fixture** for a local app, not a secret. Specs should get it as a test secret, as Conduit's do, so it never reaches model input.
- **The dump holds no password hash.** The Postgres image's build makes it from `MEDUSA_SEED_PASSWORD` in `compose.yaml`, with a fixed salt (`docker/password-hash.js`), so the harness and the database read one value.
- **The dump holds no `workflow_execution` rows.** A finished checkout leaves one, and the backend deletes it once it expires, so the database would change by itself.
- Before any sorting, the store lists its products by ID, which in this dump is shorts, T-shirt, sweatshirt, sweatpants. Sorting by title from A to Z changes that order and moves the T-shirt last.
- Rows created *during* a run get a random ID and a real timestamp. Specs must not assert on either.

## The fake card

`apps/backend/src/modules/fake-card/` is a payment provider with no network and no key. For #417:

- **Its ID is `pp_fake-card_fake-card`.** The dump links that ID to the region, so it can't change without a new dump.
- **It reads `card_number` from the payment session's `data`:** `POST /store/payment-collections/<id>/payment-sessions` with `{"provider_id": "pp_fake-card_fake-card", "data": {"card_number": "4242 4242 4242 4242"}}`.
- A number that ends in `0002`, spaces ignored, is declined at authorization: `POST /store/carts/<id>/complete` answers 400 and makes no order. Any other number is authorized. The decline's message holds a random session ID, so specs must not assert on its text.

## Provenance and licenses

| What | Where it comes from | License |
|---|---|---|
| `apps/backend/`, `package.json`, `pnpm-lock.yaml`, `pnpm-workspace.yaml`, `.npmrc`, `LICENSE` | [medusajs/dtc-starter](https://github.com/medusajs/dtc-starter) at `91f831eaf831dfc43bf80058d915dc97bf11ba0e` (2026-12-10), Medusa 2.23.2 | MIT (`LICENSE`) |
| `seed/fixture.sql` | Medusa's schema and the starter's seed text, plus our rows | MIT (`LICENSE`); our rows are this repository's Apache-2.0 |
| `media/`, and the rest under *Our additions* | Ours, made for this benchmark | This repository's Apache-2.0 |
| npm packages | Installed into the backend's image from the lockfile, never committed here | Each package's own |

- **Three proprietary packages are removed.** `@medusajs/medusa` depends on `@medusajs/audit`, `@medusajs/rbac` and `@medusajs/auth-oidc`, which carry the "Medusa Enterprise Edition License". The root `package.json` overrides each with `"-"`, which removes it, and the image's build fails if one of them, or that license's text, is installed (`docker/no-enterprise-packages.sh`).
- **All but four of the `@medusajs/*` packages left declare MIT.** The image installs 76 of them, two (`icons` and `ui`) in two versions each, which makes 78 package versions: 74 declare MIT. The other four (`admin-bundler`, `admin-sdk`, `admin-shared` and `admin-vite-plugin`) declare no license and ship no license file. Their `package.json` names [medusajs/medusa](https://github.com/medusajs/medusa), Medusa's MIT-licensed monorepo. The lockfile lists a 77th package, `@medusajs/instantsearch-adapter` (MIT), which only the storefront uses.
- **The starter's product photos aren't here.** The seed links to them on a public S3 bucket, with no license stated. Ours replace them under the same file names, drawn by `media/draw.py` and not traced or derived from them (ADR-0020's 2026-12-22 amendment).

**Left out of the upstream tree:**
- `apps/storefront/`: #417 imports it.
- `.github/`: upstream CI, which never runs from a subdirectory.
- `AGENTS.md` and `CLAUDE.md`: agents load nested instruction files, so upstream's would enter our sessions.
- `README.md`: this file takes its place. `apps/backend/README.md` is upstream's.
- `.gitignore`, `eslint.config.ts` and `turbo.json`: tooling for the whole workspace, which nothing here runs.

## Changes to upstream files

1. **`package.json`**: three `pnpm.overrides` remove the Enterprise Edition packages.
2. **`pnpm-lock.yaml`**: regenerated with those overrides. It loses the three packages and two of their dependencies (`oauth4webapi` and `openid-client`), and gains the overrides and two `deprecated:` notices. Every other version is upstream's. It still holds the `apps/storefront` importer, so #417 needn't regenerate it.
3. **`apps/backend/medusa-config.ts`**: the payment module gets the fake card provider.

## Our additions

Inside the upstream tree, new files only:

- **`apps/backend/src/api/test-api/`**: the test-only endpoint above.
- **`apps/backend/src/modules/fake-card/`**: the fake card provider.

Beside it:

- **`compose.yaml`**, **`.dockerignore`** and this README.
- **`docker/`**: the three images, nginx's configuration, the license check, and what builds and starts the pristine database.
- **`seed/`**: the dump, and the script that made it with its two sets of additions.
- **`media/`**: the ten photos and the script that draws them.
- **`verify.py`**: the checks below.

## Verification

`verify.py` checks a running stack from outside, through the gateway and `docker compose`. It prints a line per check and exits 1 if one fails. It places orders and recreates the containers, so nothing else should be using the stack. `bench/harness/test_medusa_stack.py` holds what CI checks without starting the stack: the lockfile's overrides, and which services the host can reach.

```bash
python3 verify.py medusa-bench       # the Compose project's name
```

- **Start:** three healthy services, one port on loopback, no welcome page, and the ten photos.
- **Fake card:** a guest's checkout makes order number 2, and a declined card answers 4xx and makes no order.
- **Reset:** after an order each time, two resets in place and two recreates give four byte-equal `pg_dump`s. An unknown fixture changes nothing. Ten resets in a row, two of them sent together, each leave the next store call working, and the backend never restarts.
- **Seed:** the search index's price range, XL's price, the promotion on a cart, and the customer's sign-in, address and order.
- **No way out:** the backend and Postgres reach the gateway, and their HTTP requests to two outside hosts fail.

DNS, IPv6 and `host.docker.internal` fail from both containers too: #379's security review tried them by hand. Nobody has tested whether code running as root in the backend can route through the gateway container, whose IP forwarding is on. #417 has that test.

The running database's dump differs from `seed/fixture.sql` in two lines only: the customer's password hash, and how `pg_dump` prints one partial index's condition after a restore (`IDX_workflow_execution_updated_at_retention_time`). The index is the same.

### Upstream's test suites

The starter ships a Jest configuration and no test files. Run in the backend's container on 2026-12-22 with `docker compose run --rm --no-deps -e NODE_ENV=test -w /repo/apps/backend backend pnpm <script>`:

| Script | Exit code | Message |
|---|---|---|
| `test:unit` | 1 | `No tests found, exiting with code 1` |
| `test:integration:http` | 1 | `No tests found, exiting with code 1` |
| `test:integration:modules` | 1 | `No tests found, exiting with code 1` |

## Updating upstream

Export the same files at the new commit, then make the changes listed above again and restore our additions. After that:
- Regenerate the lockfile from upstream's with pnpm 10.11.1 (`pnpm install --lockfile-only`), in a scratch copy that also holds upstream's `apps/storefront/package.json`.
- Make the dump again if a migration or the seed changed. Every ID changes with it.
- Re-run the checks above and `gitleaks dir .`.
