# ADR-0022: Benchmark feature flags, test-only endpoints and the ground-truth manifest

- Status: Accepted
- Date: 2026-09-28

## Context
M0 task 3 (ROADMAP). The benchmark plants bugs and benign changes in vendored apps (ADR-0015, ADR-0020), and the harness must switch them on one case at a time. Four constraints shape the design:
- **No rebuild per case.** Conduit's frontend is a static Angular build behind nginx, so it can't read environment variables at runtime.
- **Specs need a reset hook and read-only probes** on the app's allowed origins (DATA_MODEL §6).
- **Ground truth lives only in `bench/manifest.v1.json`, keyed by case ID** (ARCHITECTURE §10), and the split is committed with a hash before M1 (TESTING §5).
- **The system under test must not learn the answers.** A flag must not reach what the model observes (the accessibility tree, screenshots, console output, the network log), and the runner must not need to know which case is active.

## Options
**Flag delivery:**
1. **An environment variable plus a container recreate.** Both tiers read `BENCH_FLAGS` once at start. The switch costs a recreate and also resets the database.
2. **Runtime flags** in a shared file or behind a control endpoint, with the frontend fetching them at startup. Switching is almost free, but the fetch appears in every page's network log (which the compiler reads), and flags become shared state that can change, so one case's flag can carry into the next. Flag state must also survive the spec's reset hook.
3. **A cookie or header on each request,** set by the runner. This allows parallel cases on one stack, but the runner under test would have to know the benchmark flags, they show in the browser's stored state, and the database is shared anyway.

**Probes:** narrow endpoints that each answer one question, or one general read-only query endpoint (flexible, but a broad database-read surface on the app origin, and harder-to-read specs).

**Split-freeze hash:** the split assignment only, or every ground-truth field (which also blocks quiet edits to `expected` after the freeze, but changes on every pilot refinement).

**CI for the harness:** extend the existing `guardrails` job, or add a `bench` job (which must also become a required check).

## Decision
**Flags: option 1.**
- `compose.yaml` passes `BENCH_FLAGS` (comma-separated flag IDs, empty by default) to both services. Switching cases means `BENCH_FLAGS=<ids> docker compose up -d --wait`.
- The backend reads the list once, at start. Planted code calls `benchFlag("<id>")` from `backend/server/utils/bench-flags.ts`.
- The frontend container writes the list into `index.html` at start as an inline, non-executed JSON script element. Planted code reads it through `frontend/src/app/bench/`. The list is validated against the flag-ID pattern before it is written, so nothing else can be injected.
- Flag IDs are **opaque**: four lowercase letters or digits, such as `k3q9`, not case IDs, because the frontend's list reaches the browser. The manifest maps each case to its flag. Code comments may cite the case ID: the production frontend build strips comments and ships no source maps, and backend source is never served.
- A flag has no observable effect except the planted change. No DOM attributes, class names, console output, cookies, URLs or requests of its own.
- Flags are neither readable nor writable over HTTP. The harness sets them through Compose and checks them from outside the app: the container environment, and the flag list in the served `index.html`. It refuses flag IDs the manifest doesn't know.

**Test-only endpoints (`/test-api/*`).**
- Served on the app's origin (nginx proxies `/test-api/` to the backend), because specs call them on allowed origins. They stay out of `/api`, which upstream's API spec suite covers.
- `POST /test-api/reset?fixture=<name>` restores that fixture's pristine database inside the running process: close the Prisma client, copy the pristine file over the live one, reopen. Flags are untouched. An unknown fixture returns 404. The first fixture is `seed`, the current seeded data.
- **Probes are narrow:** one read-only `GET` per question, returning a small JSON object (for example `GET /test-api/articles/count?author=jake` → `{"count": 5}`), added in the same change as the spec that needs it. No general query endpoint.
- Our code sits inside the upstream trees under paths that are clearly ours (`backend/server/routes/test-api/`, `backend/server/utils/bench-flags.ts`, `frontend/src/app/bench/`), and the app's README lists them. Planted bugs edit upstream files anyway, so copying our code in at build time wouldn't keep those trees pristine.

**Manifest.** `bench/manifest.v1.json` holds `schema_version` and a `cases` object keyed by case ID. Each case has:
- `app`, `kind` (`bug` or `benign`), and `category` (bugs only: one of the six `findings.category` values)
- `split` (`dev` or `test`), `family`, `flag`, and a one-line `summary`
- `expected`: a list of `{spec, verdict}` entries. A bug needs at least one `expectation_violated` entry that names the violated `expect` indexes (0-based, as `expect_index` in DATA_MODEL §7). Every entry on a benign case is `drift_consistent`.

The validator also checks that each case ID reads `<app>-<kind>-NNN` and agrees with its fields, that flags are unique, and that every case in a family shares one split. DATA_MODEL.md owns the full format once the validator lands.

**Split freeze: the split assignment only.** `bench/manifest.v1.split.sha256` holds the sha256 of the canonical JSON of `{case_id: [split, family]}` (sorted keys, no whitespace). A unit test recomputes it, so moving a case between splits or families means editing the hash file in a reviewed pull request.

**Harness code** lives in `bench/harness/`: Python 3.14, standard library only until M1 brings uv and Pydantic, tested with `unittest`. **CI: the `guardrails` job** runs ruff, `mypy --strict` and the tests over it as well.

## Evidence (2026-09-28, Docker Compose 5.1.4, arm64)
Recreating both Conduit containers with `docker compose up -d --force-recreate --wait` took 6.66–6.75 s over five runs. Restarting the backend alone took 1.2 s. Most of the recreate is health-check polling: 2 s intervals, and the frontend starts only after the backend is healthy.

## Consequences
- **Switching cases costs about 7 s** until the health checks start faster, which is small next to a run. The flake measurement replays clean apps and never switches.
- **Every switch starts from the seeded database,** so no case inherits another case's data.
- **One case at a time per stack.** Parallel cases need separate Compose projects and host ports (the port is fixed at 4100 today).
- **The runner never sees flags.** The M3 bench runner owns switching and imports the manifest loader.
- **Residual exposure:** the served HTML contains the flag list. The accessibility tree, screenshots and the network log don't, and our tools expose nothing else. A model that could read the page source would learn only that some opaque flag is on.
- **The spec `reset` hook works over HTTP,** and `docker compose restart backend` remains a full reset too.
- **Re-vendoring upstream** means re-applying our additions and the planted edits, as README "Updating upstream" already says for the four upstream changes.
- **Medusa (M3)** uses the same contract: `BENCH_FLAGS`, `/test-api/*` on its origin, and cases in the same manifest.

## Amendment (2026-09-28): switch time and the self-test flag
- **Switching now takes 2.67 s** (median of 20 verified switches, range 2.62–2.87 s), down from 6.7 s. Both health checks poll every 250 ms while starting (`start_interval`) instead of waiting for the 2 s interval.
- **`0000` is reserved for the harness self-test.** `flags.py selftest` alternates it with the clean app and verifies both tiers each time. No app code checks it, so it proves delivery only; each case's own on/off check proves its planted change. The manifest validator rejects `0000` for cases.
- **Every switch forces a recreate** (`--force-recreate`): Compose would otherwise skip containers whose configuration is unchanged, and the database would not be reseeded. The harness checks that both container IDs changed.

## Amendment (2026-09-28): invariant ground truth and spec-file checks
- **An `expectation_violated` entry names what fails:** the violated `expect` indexes, the violated `invariants`, or both. Some bugs break no `expect` item and fail only an invariant, for example an uncaught exception on a page that still renders correctly (the `js_error` category). The invariant names are `console_errors`, `js_exceptions`, `http_5xx` and `broken_images` (DATA_MODEL §6).
- **The validator reads each referenced spec file.** The file's `id` must match its name, and every `expect` index must exist in its `expect:` list. There is no YAML parser before M1, so this relies on the spec layout in DATA_MODEL §6: top-level keys at column 0, and each item a `  - ` line.

## Amendment (2026-09-29): residual exposure, corrected
The "Residual exposure" consequence understated what the page's own code reveals. The production bundle keeps each flag ID as a literal next to the code it switches. In the build at `f4531eb`, for example, it reads `this.dateZone=w("4o6x")?"-1200":void 0`. Together with the flag list in the served HTML, the page's source reveals the planted change, not only that some opaque flag is on. The same build ships no source maps, case IDs or ADR references.

So the guarantee rests on the system under test never reading page or script source. The model gets the accessibility tree, screenshots, and console and network metadata, and no tool may fetch arbitrary URLs or read files (AGENTS.md §6). A future tool that returns response bodies or scripts must keep benchmark bundles out of the model's input.

## Amendment (2026-09-29): CI runs the harness under pytest

ADR-0029 moves the harness's CI checks from `guardrails` to the `python` job. They now run from `uv.lock`: `ruff`, `mypy --strict --no-explicit-package-bases` and `pytest`, which collects the harness's unittest tests.

## Amendment (2026-10-01): the validator reads specs with the spec parser

The 2026-09-28 amendment's spec-file checks now read each spec through `aqa_core`'s parser, with its app's `qa/config.yaml`, instead of relying on DATA_MODEL §6's layout, which is gone (ADR-0030, #39). A spec the parser refuses fails the manifest with the parser's own problems. The harness is no longer standard library only, so its scripts run under uv: `uv run python bench/harness/manifest.py` (bench/README.md).

## Amendment (2026-12-10): a roster first, a content hash over the test split's cases, and a `--split test` guard (#366, D2)

This settles who assigns the new cases' splits, what the freeze covers, and how "the test split runs once" is enforced. It shapes the roster (#378), the freeze (#389) and the results files' guard (#374). #378 has since committed the roster with its seeded splits (`bench/roster.v1.json`; bench/README.md, *The split draw*). #374 has since built the `--split test` guard. #389 has since frozen the benchmark and committed the content hash (the 2027-01-01 amendment).

- **Assignment options** (#366):
  - (a) Roadmap-literal: authors set each case's split as they plant, and one freeze PR checks the counts.
  - (b) Roster first: commit the full roster (ID, app, kind, category, family, split) before planting. Splits come from a seeded draw grouped by family and stratified by category, and planting PRs must match the roster.
- **Freeze-scope options** (#366):
  - (i) split and family only, as this ADR's split freeze has it;
  - (ii) also a content hash over the test split's cases' rows, their spec files and their toggle checks, so any edit after the freeze shows up in the results file.
- **The guard** (#366): the runner refuses `--split test` except from a clean commit whose freeze hashes match, and only once per manifest version. A rerun needs a stated reason, which the results file records.
- **Leakage** (#366): the test split's rows and planted code are public in this repository. Tuning tickets are told not to read them, and the dev runner must never switch a test-split flag.
- **Chosen: (b) + (ii) + the guard** (the maintainer, 2026-12-10, #366):
  - #378 commits the full roster before any planting, with each case's split from a seeded draw grouped by family and stratified by category. Each planting PR (#381–#388) must match the roster.
  - #389, the freeze, commits a content hash over the test split's cases' rows, spec files and toggle checks beside `bench/manifest.v1.split.sha256`.
  - #374's runner refuses `--split test` except from a clean commit whose freeze hashes match, and only once per manifest version; a rerun needs a stated reason, which the results file records.
  - The leakage note above is part of the choice.
- **Why** (#366): it removes the author's choice of which cases land in the test split, and makes any edit after the freeze visible.
- **Consequences.** The content hash, which #389 committed with the freeze, widens, without editing it, this ADR's 2026-09-28 Decision "Split freeze: the split assignment only": the split hash stays as it is, and the content hash sits beside it. TESTING.md §5 says how M3 assigns and freezes the split.

## Amendment (2026-12-10): factory builders may run the bench stacks once #368 lands (#366, D11)

This settles whether the factory's builder agents may run the benchmark's Docker stacks, which decides whether the stack, scoring and case tickets can be built in factory jobs. It rests on this ADR's "One case at a time per stack" consequence: parallel cases need separate Compose projects and host ports.

- **Options** (#366):
  - (a) Yes, once #368 gives each job its own Compose project and port.
  - (b) No: #18, #259, #375, #380 and #381–#388 go `ready-for-human`.
- **Chosen: (a)** (the maintainer, 2026-12-10, #366): factory builders may run the bench stacks once #368 gives each job its own Compose project and port.
- **Why** (#366): bench/README requires `toggle.py` output in every pull request that adds or changes cases, and only a run produces it.
- **Conditions.** The permission holds only once #368 lands, and whether the factory's sandbox permits Docker at all was unverified when it was given, for #368 to check. Both have since been settled:
  - #368 landed on 2026-12-22 (PR #403). `CONDUIT_BENCH_PROJECT` and `CONDUIT_BENCH_PORT` now give a Conduit stack its own Compose project and port. The 2026-12-11 amendment below leaves choosing them per factory job to separate work.
  - Docker works in a factory worktree. PR #403 shows a live run of two stacks side by side in one, and the factory orchestrator accepted it as the confirmation under the maintainer's delegation.

## Amendment (2026-12-11): each stack's Compose project and port come from the environment (#368)

"One case at a time per stack" said parallel cases need separate Compose projects and host ports, and the port was fixed at 4100. Factory jobs and runner runs collided on `conduit-bench` and 4100. #366's decisions (D1 to D11) name no variables, so this amendment picks them.

- **Options.**
  - (a) Per-app variables: `CONDUIT_BENCH_PROJECT` and `CONDUIT_BENCH_PORT`, read by compose.yaml and named in Conduit's entry in `flags.STACKS`.
  - (b) Compose's own `COMPOSE_PROJECT_NAME`, with a port variable beside it.
  - (c) Generic `BENCH_PROJECT` and `BENCH_PORT`.
  - *Chosen: a.* One shell can hold both apps' overrides once Medusa joins (#380). (b) steers every Compose project in the shell, so Medusa and Conduit could share one project and clobber each other's `backend` service. (c) can't give two apps different default ports.
- **Decision.** compose.yaml reads `name: ${CONDUIT_BENCH_PROJECT:-conduit-bench}` and publishes the frontend on `"127.0.0.1:${CONDUIT_BENCH_PORT:-4100}:80"`. Unset or empty, they give `conduit-bench` and 4100, and the bind address stays loopback. `flags.STACKS` holds each app's variable names and defaults (`StackConfig`). `flags.stack_for` reads the environment at each call and returns the `Stack`: `network` is `<project>_default`, `host_origin` is `http://127.0.0.1:<port>`, built from the checked integer, `default_origin` is the origin with the defaults, and `compose_env` is the pinned Compose environment below.
- **Validation.** `stack_for` checks both values before any Docker call. The project must fully match `[a-z0-9][a-z0-9_-]*`, Compose's documented rule. The port must be 1 to 65535 in ASCII digits with no sign, space or leading zero: `int()` alone reads `+4100`, ` 4100`, `4_100` and other scripts' digits, and the harness's origin and the string Compose interpolates could then name different ports. A refusal is `StackVariableError`, a `FlagError` whose message names the variable and its rule and never quotes the value. `flags.py` and `toggle.py` exit 1 for it, `pilot.py` and `pilot_read_article.py` exit 2.
- **Pinning.** Every Compose call the harness makes (`build`, `up`, `ps`, `exec` and `port`) carries `COMPOSE_PROJECT_NAME=<project>` and `CONDUIT_BENCH_PORT=<port>`, which `LocalDocker` lays over the inherited environment. A shell's `COMPOSE_PROJECT_NAME` is simply overridden, not refused, and a plain `docker compose` run by hand still reads it.
- **Evidence** (`docker compose config` in `bench/apps/conduit` with this amendment's compose.yaml, Compose v5.5.1, 2026-12-11). `COMPOSE_PROJECT_NAME=other CONDUIT_BENCH_PROJECT=conduit-b` gives `name: other`, so the environment's `COMPOSE_PROJECT_NAME` outranks the interpolated name. `CONDUIT_BENCH_PROJECT=Bad.Name` gives `name: badname` with no error, so Compose normalises an invalid name silently, and the network the harness derived would be wrong. A copy of compose.yaml beside a `.env` holding `CONDUIT_BENCH_PORT=4199` publishes `"4199"` when the process environment doesn't set the port, and `"4110"` when it sets 4110. Unpinned, either would split the stack Compose drives from the network the toggle checks join and the origin the pilot admits.
- **Consequence.** This updates "One case at a time per stack": one case at a time per stack still, and stacks on different projects and ports now run side by side, each with its own network, containers and images (`<project>-backend`, `<project>-frontend`). Choosing a project and port per factory job is separate work. With the variables unset, every command, network and origin is what it was. bench/README.md's "Two stacks side by side" has the usage, and #368's pull request cites the live two-stack run.
- **Approval.** The maintainer delegated this amendment's decisions to the factory orchestrator on 2026-12-11, and the orchestrator approved them as written.

## Amendment (2026-12-23): twins are listed only under their roster cases, and the profile picture gets a plain block (#381)

The first authoring batch raised two questions that #366's decisions leave open: which cases list a twin spec, and what element a check of the profile picture's look can compare.

### Twin specs

A twin is a `visual: model` copy of a spec, written for the dev split's visual cases and run only with `aqa replay --mode verified`, whose results go in a table of their own (ADR-0007's 2026-12-10 amendment, D4). Strict replay, `aqa run` and `aqa heal` refuse such a spec. A twin runs its original's flow, so most cases that show in the original show in the twin too, and DATA_MODEL §8 asked for one entry per spec a case shows in without mentioning twins.

- **Options.**
  - (a) Read §8 literally: list a twin under every case that shows in it.
  - (b) List a twin only under the cases the roster's `twin_specs` gives it, and count its entry with the others.
  - (c) List it as in (b), and count its entry only in the verified table.
  - *Chosen: (c).* A twin spec (`visual: model`) is listed only under the cases that the roster's `twin_specs` gives it, never under another case that shows in the spec it copies, and its entry counts only in the verified table: detection, the exact-match rate and heal accuracy leave it out.
- **Effect on the figures**, by ADR-0015's 2026-12-10 definitions (D3). These are the best figures each option would allow, worked out from the roster. They aren't results.
  - *The rule raises both figures below, on both splits.* A strict run never produces a twin's entry, so a case that lists one can't match exactly, and a benign case that lists one can't have every entry healed.

    | Best figure possible | (a) | (c) |
    |---|---|---|
    | Exact-match rate, test split | 35 of 40 | 40 of 40 |
    | Heal accuracy, test split | 13 of 14 | 14 of 14 |
    | Exact-match rate, dev split | 16 of 20 | 20 of 20 |
    | Heal accuracy, dev split | 5 of 6 | 6 of 6 |

    Under (a) the five test bugs are conduit-bug-008, 009 and 010, which show in `update-settings`, and conduit-bug-022 and 023, which target `failed-sign-in`, whose twin #383 writes. The four dev bugs are the twins' own cases, conduit-bug-005, 012 and 025, and conduit-bug-024, which targets `failed-sign-in` too. The benign cases are conduit-benign-003 in the test split and conduit-benign-008 in dev. Under (b) only the twins' own three can't match, so dev's exact-match rate could reach 17 of 20 and the rest is as under (c).
  - *Headline detection doesn't change:* one detected entry is enough, and each of these cases has one that a strict run can produce.
  - *Nothing is hidden by it.* The same faults are still scored in the original specs, which the strict figures cover in full.
- **Who applies it.** #259 and #374 when they score and count, #383 when it writes its twin, and #393 when it builds the verified table. The scorer applies it: `scoring.score` leaves out the rows of the specs it is told a model checks, and refuses a twin's row it isn't told of, which has no run (#259). The benchmark's run command supplies that list from the spec files (#428). A command that leaves the list out goes wrong on dev cases only, since no test-split case lists a twin.
- **Acceptance.** The factory's orchestrator accepted this rule on 2026-12-23, before any benchmark run. It did so under the maintainer's permission of the same day to accept, for the rest of M3, rules on how a figure is counted where D1 to D11 (#366) leave it open, which ADR-0015's 2026-12-23 amendment records (#373). The maintainer is told of the rule and hasn't reviewed it.

### The profile picture's block

`update-settings` expects the profile page's picture to look right, which a `pixel_diff` proves. `pixel_diff` refuses a crop whose size isn't the baseline's (DATA_MODEL §7), and the run then ends without a verdict.

- **Options.**
  - (a) The picture itself. A picture drawn at another size is what the check is for, and it would end the check with no verdict.
  - (b) The block that exists, `div.user-info`. Its height follows the bio, so another change on the page could end the check too, and it holds the username, the bio and a button, whose changes are other expectations' business.
  - (c) A plain `div.user-picture` around the picture alone.
  - *Chosen: (c).* It follows `div.comment-list` (ADR-0023): no text, CSS rule, route, flag or data. At 1280 px it measures 920 by 116, and stays that size when the picture is drawn at twice its width.
- **It changes the clean app's markup and nothing a visitor sees.** Screenshots of the profile page at 390 and 1440 px, with and without the block, are pixel for pixel the same (#381's pull request).

## Amendment (2026-12-23): Medusa takes flags, with one storefront image per port (#380)

This ADR's contract now holds for Medusa. ADR-0020's 2026-12-11 spike showed that flags can reach its three places (the backend, the storefront's server and the browser); this amendment says how they do, and what a browser check can't rule out. #380's pull request cites the commands, outputs and commits behind it.

**Who chose:** the factory, on 2026-12-23. Its spec writer proposed the choices below and its orchestrator accepted them. The maintainer hasn't reviewed them.

### The contract

- **Who reads the list, and when.** `compose.yaml` passes `BENCH_FLAGS` to the backend and the storefront, and to nothing else.
  - The backend reads it once, when it starts (`apps/backend/src/lib/bench-flags.ts`).
  - The storefront's server reads it each time it renders a page or runs an action. Its root layout writes the list into `<head>` as `<script id="app-flags" type="application/json">`, which nothing executes.
  - The browser's code reads that element each time it asks. So a client component gets the same answer in its server render and in the browser (`apps/storefront/src/lib/bench-flags.ts`).
- **The start check.** `docker/bench-flags.sh` is the entrypoint of both images. A `BENCH_FLAGS` that isn't empty or a comma-separated list of four-character IDs exits 1 before anything starts, so nothing else reaches a page. It is stricter than Conduit's, which lets a trailing comma through.
- **A switch recreates all four containers,** Postgres and the gateway included, and fails when one ID stays the same. It then takes three readings, which must all equal the wanted list: the backend's environment, the storefront's environment, and the list in `/`, fetched through the gateway. `show` fails when any two differ, and names all three. `/` is `force-static`, but nothing renders it before the first visit, so each recreated container renders it with its own list.
- **Conduit's contract, calls and messages don't change.**

### One image per port

Next.js writes the stack's origin into the storefront's pages and scripts when the image is built. `MEDUSA_BENCH_PROJECT` and `MEDUSA_BENCH_PORT` choose a stack's Compose project and port, as the 2026-12-11 amendment has it for Conduit.

| Option | For | Against |
|---|---|---|
| **(a) One image per port. Chosen** | Stacks run side by side, as #384 to #388 need, which are planned three at a time on one Mac. What runs is what `next build` made | A storefront build for each new port, about half a minute with the packages cached |
| (b) Keep port 4200 | One image | One Medusa stack at a time per machine |
| (c) One image, whose files are rewritten when it starts | One build, any port | The container would edit minified scripts, and would then serve something no build made |

With (a), a stack can run an image built for another port, and its pages would then call another stack. So `flags.py` compares the origin that the storefront's image was built for with the stack's own, on every switch and every `show`, and refuses a difference with the command that fixes it.

Two stacks ran side by side on 2026-12-23, on ports 4200 and 4210. `verify_browser.py <project> checkout` ran on both at once, and each browser's requests all went to its own stack. With only one stack on `0000`, `show` told each one's own state, both ways round.

### The residual

`bench/apps/medusa/verify_flags.py` walks one path in a browser on the clean app and with `0000` on, which no code reads, and what the browser can observe is equal. It fails on a build with a planted attribute, console line, request, cookie and storage entry. This is what it can't rule out:

- **The list itself is there to be read.** It is in every document the storefront renders on request, and in its answers to client-side navigations. A plant in a client component also keeps its flag's ID in a script, next to the code it switches, as every plant in Conduit's frontend does (the 2026-09-29 amendment). A plant in the backend, a server component or a server action reaches no script.
- **A document's size changes with the list,** and the runner's network log records the size of each response (`NetworkEntry.size` in `settling.py`). Conduit's `index.html` does the same, which this ADR hadn't said.

  Measured at this pull request's 29da77d0 with `curl -s <origin><path> | wc -c`, and again with `-H 'accept-encoding: gzip'`, with the stack recreated before each reading (three times each way for Medusa, once for Conduit):

  | Page | Clean, bytes / gzip | With `0000`, bytes / gzip |
  |---|---|---|
  | Medusa `/dk/store` | 34,214 / 8,734 | 34,232 / 8,745 |
  | Medusa `/dk/products/t-shirt` | 120,557 / 15,820 | 120,575 / 15,833 |
  | Medusa `/dk/account` | 44,248 / 11,573 | 44,266 / 11,584 |
  | Medusa `/` | 44,866 to 44,909 / 8,592 to 9,222 | 44,970 to 45,013 / 9,233 to 9,236 |
  | Conduit `/` | 1,633, never compressed | 1,639, never compressed |

  Medusa's home page also varies between two clean stacks; the other three pages came out the same each time.

  The flag's ID can't be read from a size, but a reader who knows the clean size can tell that a flag is on. Padding the list to one length would hide it. We don't, because nothing in a run compares sizes with another run's.
- **Two response headers change with it,** `ETag` and `Content-Length`, on the pages that Next.js caches, such as the T-shirt's. `verify_flags.py` doesn't compare headers, and the runner's network log doesn't record them, so nothing in a run sees this today.
- **Two pages carry the build's empty list:** `/_not-found`, which answers any address the store has no page for, and `/_global-error`. So no case can be planted there, and the 404 page also affects what follows it.

  With `0000` on and probe plants built in, a browser that followed the 404 page's link to the store got no new document, so it kept the empty list while the server's part of the next pages showed the plant. A client component on the T-shirt's page then showed no plant in 14 of 16 visits. In the other 2, Next.js rendered the list again when the page added `?v_id=` to its address, and the plant appeared part-way through. A reload always restores the list. So a case's path must not start at, or pass through, an address the store has no page for. An unknown product or category is safe: those pages are rendered on request and carry the right list.

- **The check walks one path:** home, the store, the T-shirt's page, **Add to cart**, the cart, checkout's first step and the sign-in page. It doesn't visit checkout's later steps, the order's confirmation, the signed-in account pages, search, the categories, the fixed texts (shipping, returns, contact, privacy and terms), the 404 page, or the agent-facing routes.
- **It compares requests, console messages and script elements as sets.** An extra request to an address that the clean walk also asks for would go unseen, and so would a second inline script with no attributes.

## Amendment (2026-12-23): what the content hash covers, and how the test split runs once (#374)

The 2026-12-10 amendment (D2) asks for a content hash over the test split's cases, and for a runner that refuses `--split test` except from a clean commit whose hashes match, once per manifest version. It leaves open which files are "their toggle checks", where the hash lives, and what counts as a run. `bench/harness/freeze.py` and `bench/harness/starts.py` settle them. bench/README.md's *The test split* has every refusal and the steps.

### The content hash (reading 1)

It covers each test-split case's whole manifest row, the spec files those rows name, `toggle_checks.py` with every harness file it imports, and `checks.Dockerfile` with every file it copies in. It belongs in `bench/manifest.v1.content.sha256`, which #389 commits.

- **The files are found by reading the code, never from a list.** The walk follows every import, inside a function too. It refuses what it can't follow: an import of a folder in `bench/harness` or of anything there that isn't one plain `.py` file, code loaded by name (`importlib`, `runpy`, `__import__`, `exec`, `eval`), a file read (`open`, `read_text`, `read_bytes`), and a `COPY` or `ADD` that isn't of one plain file. A test copies only the found files to an empty folder and runs the checks' `--list` there. The same test fails when one of them is missing.
  - Turned down: a list of files. A new helper that nobody adds to it would leave the hash without a sign.
- **The checks image's Dockerfile and requirements are in it,** because they choose the browser that answers. The cost: an update of Playwright after the freeze needs new toggle evidence and a new hash before the test split can run.
- **Left out on purpose:**
  - `toggle.py`, `flags.py` and `chromium-seccomp.json`. They start the checks and can't turn "clean" into "planted".
  - The compiled scripts. The hash of a run's plan covers them.
  - The apps' own code, their planted changes and their `qa/config.yaml`. D2 doesn't list them. The commit that a results file names pins them, but the hash doesn't show a change made to them after the freeze.
- **What it can't see.** The walk reads names, so code that hides one, or that changes `sys.path`, gets past it. So does a harness file that is read through a library call (`add_init_script(path=…)`), run with `subprocess`, or mounted by the Dockerfile (`RUN --mount=type=bind`). Nothing does any of these today.

### What counts as a run (reading 2)

A run is counted per app and manifest version, from the moment its start record is in place, finished or not. The record is one file in `bench/results/starts/`, committed with the results.

- **Per app,** where D2 says once per manifest version. The command runs one app, so a count for both would make the second app's first run a rerun with a reason.
- **From the start.**
  - Turned down: counting only committed results. A run that was stopped after its first bad answers would leave no sign.
  - A run counts even if Docker then fails. A later moment would need a rule for how much of a run may be seen for free. The steps in bench/README.md say to check the stack first.
- **A second run needs `--rerun-reason`,** and the results file shows every record. The same reason from the same source is refused, because two runs with one plan would leave a report that belongs to both. "Power cut" twice has to say what was different.
- **Exactly one of two commands gets the record.** The whole record is written to a temporary file, forced to disk, and linked to its final name, which fails when the name exists. The loser never takes the next number.
  - Turned down: writing the record in place, where another command can read half of it; and a rename, which replaces the other command's record.
- **One bad file in the folder, or a missing number, stops both apps.** Nobody can tell which app a bad file belonged to, and a missing number means that a record was deleted.

### Which tree is clean

The clean-tree check on the test split leaves out an untracked file of `bench/results/starts/` when it is a regular file reached through no link, its name matches what is in it, its bytes are exactly what the command writes, and its commit is `HEAD`. Anything else there makes the tree dirty, and so does a record that is staged, or committed and then changed or deleted.

- **Why.** Both apps have to run at one commit. Without this, the first app's record would stop the second app's run, and committing the record would move the commit.
- **Each reading makes one `git status` call,** so a record that appears while the other app runs can't look like a change. The dev split and the pilot keep the check they had.
- Turned down:
  - leaving out the whole folder, which would hide an edited record or any other file in it;
  - ignoring the records in Git, which would make it easy never to commit one;
  - counting every uncommitted record as a change. The same app is refused without that, as a second run, and the other app would be stopped for nothing.

### Which code runs, and what a clean tree hides

A clean tree at `--root` says nothing about the code that runs, or about what Git was told not to show. So the guard also refuses:

- **Code from another checkout.** The harness that runs, and the `aqa_runner` and `aqa_core` it loaded, must be the ones in `--root`. This repository has several worktrees, so another one's command or Python environment is an easy mistake. The report would name a commit that didn't make its numbers, and the app's one run would be spent.
  - Each part must be at its own place in the checkout, not only somewhere below its root: worktrees are often inside the main checkout.
  - Turned down: having `results.py` find this out from the report. By then the run is spent.
- **What `git status` can hide:** a file marked `skip-worktree` or `assume-unchanged`, an `--out` in place of a path that Git tracks, and a hash file that Git ignores. Once none is there, each hash file on disk is the committed one.
- **A start record that Git has and this checkout doesn't:** one in `HEAD` that is gone from the disk, or one that a branch, a remote-tracking branch or a tag has and `HEAD` doesn't. It has to be merged first.
  - Turned down: looking at every ref. Some tools keep snapshots of the working tree under refs of their own, as Codex does here. Such a snapshot can hold the first app's uncommitted record, and would stop the second app's run.
- **An absolute path in the command,** which is published as typed and can't be typed again.

### Limits

- The guard stops an accident and a quiet rerun. It can't stop someone who edits this repository. The newest record of an app leaves nothing behind when it is deleted by hand before it is committed, or by a commit that every branch has. An uncommitted record can be rewritten as another app's.
- A run in another clone isn't seen until its record is pushed and fetched. Two first runs of one app have records of the same name, so Git reports a conflict when they meet. Since #449 the guard also reads this repository's stashes and its other worktrees. That amendment, below, says what it still can't see there.
- A file that Git ignores inside an app's folder isn't seen, and a build can take it in. Conduit's backend ignores `.env`, and its Dockerfile copies the whole folder.
- The split hash and the content hash say that the test cases are the frozen ones. Neither says that nobody has read them. The leakage note of the 2026-12-10 amendment still holds.

**Acceptance.** The factory's orchestrator accepted both readings on 2026-12-23, before any run of the test split. It accepted reading 2 under the maintainer's permission of that day (*Similar rules in the rest of M3*, in ADR-0015's #373 amendment), and reading 1 as the smallest answer that D2 leaves open. Every other choice here comes from #374's spec, and those under *Which code runs, and what a clean tree hides* from the orchestrator's decision of 2026-12-23 after the first review. The maintainer is told of the readings and of that decision, and has reviewed none of this.

**Consequences.** #389 commits the content hash, and #397 runs the test split. #430 can find the record of a stopped run from its plan (`starts.record_of`), and #375 can use the same tree check (`starts.read_source`) to measure at the same commit. *Cost impact:* none.

## Amendment (2026-12-23): stashes, other worktrees and copied harness files (#449)

The guard of the #374 amendment refuses every run until #389 commits the content hash. From then on, four ordinary mistakes could get past it: a stash that hides a start record, a record in another worktree, a copy of `run.py` or of a harness module, and installed packages that aren't the lock's. The guard now refuses the first three, and a documented step covers the fourth. bench/README.md's *The test split* has the refusals and the steps.

**Who chose:** the factory.
- On 2026-12-23 its spec writer proposed the choices below, and its orchestrator accepted them.
- Its builder added some during the build: comparing Git's stash list with the ref's log, judging a `bare` worktree by its folder, following a worktree's path that is itself a link, and naming the limits of `--separate-git-dir` and of reftables.
- On 2026-12-24, after the first review, the orchestrator let these stand. It also asked for the comparison of the list with the ref itself, and for the limits on expired reflogs, a detached `HEAD` and lost worktrees.
- The maintainer is told of all this and has reviewed none of it.

### Records held elsewhere

**The rule:** a file under `bench/results/starts/` that a stash entry or another worktree holds must also be on disk in this checkout, byte for byte. One that isn't refuses the run. It is never counted or numbered, and nothing about it goes into the plan.

- **"On disk here", not "in `HEAD`".** Both apps' records stay uncommitted until both runs have ended. A comparison with `HEAD` would let any snapshot of the working tree stop the second app, which is why the #374 amendment turned down looking at every ref. A stopped run's own record is on disk too, so the rule leaves room for resuming it (#430).
- **Whichever app is asked,** as for a record on another branch. The results file lists every record, and one that isn't here would be left out of it, whichever app runs next. *The cost:* the two apps can't run from two worktrees, since each would lack the other's record.
- **Every tree of every stash entry.** An entry's own tree and its index count as well as its untracked files, because a plain `git stash` hides a record that was staged. `refs/stash` names only the newest entry, so the guard reads the ref's log, as `git stash list` does. That list can be short, with exit 0 and at most a warning (Git 2.56.0):
  - After `git reflog expire`, it is empty, and the ref still leads to the newest entry. The guard reads that one. Nothing leads to the older ones any more, so a record in one of them goes unseen (*Limits*).
  - It leaves out an older entry whose own commit is missing, the newest one when its line in the log is lost, and every entry when `refs/stash` is gone or broken. The guard refuses unless the list has an entry for each line of the log and starts with the ref's commit.
- **A folder there that can't be read is refused by name:** a link, a file, or no permission. Passing over it could hide a record, and its owner can put it right. Only a path that doesn't exist is passed over. The worktree's own path is another matter: when it is a link, it is followed, as `--root` is, and nothing below it is reached through one. Git's own words don't decide: it calls a worktree that it can't read `prunable`, as it does one that is gone. It also calls a checkout `bare` when `core.bare` was set there by mistake. A repository that really is bare has no such folder.
- **A failed Git command ends the run,** as everywhere in the guard. The number of Git commands depends on the number of stash entries and never on the number of records.

### Which file each part of the harness came from

- **The script is judged by `sys.argv[0]`,** because that is what the report publishes. So a wrapper, or `python -c`, that calls `run.main` is refused too.
- **A harness module is known by its name:** any loaded module that has the name of a file in `bench/harness` must have come from that file.
  - Turned down: a list of modules. A new module that nobody adds to it would go unchecked without a sign.

### Installed packages: a step, and no check

The steps in bench/README.md run `uv sync --locked` before the first app, and start each run with `uv run`.

- **What the two commands do** (uv 0.11.15, the version that CI pins, in a throwaway clone). `uv sync --locked` leaves `git status` empty and removes a package that the lock doesn't name. `uv run` puts a wrong version right and leaves the extra package. Neither notices an installed file that was edited in place.
- **Why no check.** `uv run` already installs the lock's versions before Python starts, so what is left is a Python started some other way. A check in the guard would run after `run.py` has imported Playwright, Pydantic and the model client from the environment in question, and could only report what that environment says of itself.
- **Turned down:**
  - comparing with `uv.lock` in the guard. It would have to work out which locked packages apply on this machine, or call `uv`, which judges the project's environment and not necessarily the Python that is running. Either could wrongly stop the one real run, or wrongly pass it;
  - running `uv sync` from the guard, which would replace files under modules that the process has already loaded.

### Limits

- **Worktrees.** One whose path isn't there when the guard looks isn't read, and neither is one that Git has lost track of, so that `git worktree list` no longer has it. Git lists a main checkout whose repository is somewhere else (`--separate-git-dir`, or a `.git` that is a link) by that place, so its records aren't found from a linked worktree. Two worktrees that start one app at the same moment don't see each other, because a record's name is taken in one checkout only.
- **Stashes.** An entry that was dropped isn't seen. Once the reflogs were expired or the stash's log was deleted, neither is any entry but the newest. A stash that was exported (`git stash export`) and then cleared isn't in the list, nor is the autostash of a rebase under way. In a repository that keeps its refs in the reftable format there is no log file to count, so an older entry whose own commit is missing isn't noticed there.
- **A detached `HEAD`.** A record that was committed on one, and that no branch, remote-tracking branch or tag has, isn't seen once another commit is checked out. The steps in bench/README.md say to commit on a branch.
- **Installed packages.** The guard doesn't judge them, and `uv sync --locked` doesn't notice an installed file that was edited. The report names the Chromium version and no package version, and the published command doesn't show which Python ran it.
- **Harness code.** A module that is loaded after the check isn't seen, nor one whose name no file in `bench/harness` has. `aqa_runner` and `aqa_core` are judged by their folder, so a single module inside them that came from elsewhere isn't seen either.
- `results.py write` reads the start records of its own checkout only.
- The limits of the #374 amendment stay: another clone, a record that was edited or deleted by hand, a file that Git ignores inside an app's folder, and someone who edits this repository to defeat the guard.

**Consequences.** #389 can commit the content hash. `starts.guard` returns what it did, and the plan and the start record keep their fields. *Cost impact:* none.

## Amendment (2026-12-24): a stopped run goes on under the start record it has (#430)

Until now, a test run that stopped could only be started again, as a second run with a reason. `run.py --resume` goes on with it instead. This amendment says how it passes the guard and why it stays one run. ADR-0015's #430 amendment says how the runs count, and bench/README.md, *Resuming a stopped run*, has every check.

### How it passes the guard

- **The guard's first nine refusals run unchanged,** in their order: whose code runs, no absolute path, no `--case` or `--spec`, a clean tree, no record hidden in a ref, a stash or another worktree, nothing that `git status` hides, both hashes, and a test case.
- **A stricter check takes the place of the tenth,** "ran before". The plan is built again, with the stopped run's reason. It must have a start record on disk, and that record must be the app's newest. `--rerun-reason` is refused with `--resume`.
- **`--out` has to have the app's last runs.** Without a report, only the numbers in `runs/` say how far a run got. So a copy that didn't finish looked like a killed command's `--out`, and runs that had answered were made again. Now a resume is refused when the app's `qa/.aqa/runs/` has a run record that is newer than the newest one that `--out` names, or lacks that one. The records are named by UUIDv7s, which sort by time. Before the first run, the start record's `started_at` stands in.
  - A record doesn't say what made it, so anything else that runs on the app between the stop and the resume also ends the run. bench/README.md says to run nothing.
  - An empty record doesn't count. A run that was killed before its first step leaves one.
  - Turned down: naming the incomplete copy as a limit. It needs no edit by hand, and the results file would show nothing of it.
- **Nothing is written under `bench/results/starts/`,** and the format of that folder doesn't change.

### Why it stays one run

- **The record names a commit and a plan hash,** and the hash covers all of the plan but `max_usd`. A resume from another commit, input, machine or reason finds no record.
- **The record is still uncommitted.** The tree check lets an untracked record be only while its commit is `HEAD`. So after any commit, even one of the records alone, the run can't go on.
- **Every receipt is kept.** A pair that answered isn't run again, and a pair's two runs are counted over every command.
- **Rule D: only an app's newest start can be resumed.** A fresh start closes the stopped run before it.
  - Turned down: letting both be finished, since one could then be chosen.
- **One command at a time.** Every command holds a lock (`flock`) on its `--out` from the start to the end, and a second one is refused. The lock of a killed command is gone.
  - Turned down: a file that is created exclusively. It can't tell a live command from a killed one.

An `--out` with a plan and no start record is from a command that ended just before its record was in place. It counts as no run, as before, so it can't be resumed.

### Limits

These get past this, and leave no trace in the results file:

- **Two copies of one `--out`,** resumed before either has made another run, or a copy in another checkout, if it was made before the first run, or if the app's run records were copied with it, as in a copy of the whole checkout or a restored backup. That gives two finished reports for one start record. A record of each resume beside the start record could show it, but would change what `starts/` may hold, which #430 leaves out.
- **Files changed by hand so that they still fit together:** the last runs taken out of `--out` and out of the app's run records, the costs of a run under way deleted after a kill, or an older start's receipts put into the newest start's `--out` before that has made a run. They are of the same kind as a start record that is deleted before it is committed (the #374 amendment's *Limits*).
- **A clock that was set back,** since the records are compared by their time.

On dev the run records aren't compared at all.

An update of the operating system or of Chromium between the stop and the resume makes another plan, and ends the run.

**Acceptance.** The factory's orchestrator accepted rule D on 2026-12-24, and asked for the check of the run records and for these limits to be named. That was before any test run. All of these are choices about the command. The orchestrator accepted them under the maintainer's general go-ahead of 2026-12-22 to finish M3, which ADR-0024's #371 amendment quotes, and not under the permission of 2026-12-23, which is for counting rules. The maintainer is told of them and hasn't reviewed them.

**Consequences.** `starts.guard` can return the earlier records without judging them, for a resume. `starts.forced`, which every start record and every file in `--out` goes through, asks macOS to empty the drive's own cache too (`F_FULLFSYNC`). `starts.admit` and the checks of stashes and worktrees don't change, and a record is claimed as before. *Cost impact:* none for this change, whose tests call no provider.

## Amendment (2026-12-24): damaged stash lists, replaced objects, and what a refusal prints (#457)

The guard refuses a stash list that Git can't read whole (the #449 amendment). Its security review found damaged lists that still passed, and repair steps that could lose a start record themselves. This amendment has the choices that settle both. bench/README.md's *The test split* has the refusals, *Repairing the stash list* and *What the guard can't see*.

**Who chose:** the factory, on 2026-12-24.
- Its spec writer proposed the choices below, and its orchestrator accepted them.
- Its builder added the shell's language to the steps, the sentence on `git replace -d`, and the exact commands and messages.
- Its security reviewer asked for the look at a lost entry's parts in every repair, and for a ref's name to be printed as a file's is.
- The maintainer hasn't reviewed any of this.

### Which damage is refused

- **Two more states, with the same message.** `refs/stash` is there as a file and Git lists no entry for it, or the stash's log holds anything and doesn't end with a newline. The checks of #449 stay. They compare numbers of whole lines and entries, and a power cut after a repository's first stash can leave none of either.
- **What stays open,** because nothing is left that tells a lost entry from a dropped one:
  - There is no `refs/stash`, and the log is empty or gone. Dropping, popping or clearing the last entry leaves neither file.
  - The ref is back at an older entry in `packed-refs`, and the log lost its newest line whole. The two agree again.
  - The ref is whole and the log was emptied, as when the reflogs expire. Only the newest entry is seen.
  - A newer stash has covered the damage, or someone changed Git's files by hand.
- `git fsck` still names what is left of an entry that one of the first three lost (corrected 2026-12-25, #490). It names every dropped entry too, so it is a step of the repair and no check of the guard.
- **A ref that Git leaves out is refused by name** (added 2026-12-25, #490). When the file of a branch, a remote-tracking branch or a tag is empty, all NULs or cut short, `git for-each-ref` leaves the ref out, even with an older line for it in `packed-refs`. It exits 0, with a warning that the guard doesn't read (Git 2.56.0, and Apple's 2.54.0). So each file below `refs/heads`, `refs/remotes` and `refs/tags` has to be a ref that Git lists. The rule needs neither Git's words nor its language, and it can name the ref.
  - There are no exceptions: a leftover `.lock`, a `.DS_Store` and an `origin/HEAD` whose branch is gone are refused too. Git also leaves out a sound `origin/HEAD` when the branch that it names is damaged, so the message names the branch first.
  - Turned down: refusing whenever Git prints a warning, which can't name the ref and refuses for unrelated ones; and reading the warning's words.
  - What stays open: a ref that was lost whole, because its file is gone or `packed-refs` was emptied; damaged refs in the `reftable` format; a log that lost its last line in the same accident, and so shows an older commit, which is why the way out begins with the look of the repair's step 9; and a folder of refs that can't be read, which Git skips silently.
  - When the branch that was checked out has no commit left, the way to another one is `git symbolic-ref`, which changes no file. `git checkout` refuses when a file differs, and brings back one that the lost branch had deleted.
  - A sound ref is refused too when Git writes its name in other bytes than the file has, such as a decomposed letter on macOS.
  - The factory chose this on 2026-12-25. The maintainer hasn't reviewed it.
- Turned down: a third refusal, for an empty log with no `refs/stash`. No ordinary command that was tried leaves that state, but the same loss with no log at all would pass anyway.

### Objects that were replaced

- **Every Git command of the guard reads an object as it was stored.** `git replace` has Git read another object in its place, which could hide an entry's record without a sign.
- **It is an environment variable, `GIT_NO_REPLACE_OBJECTS`, and not the option `--no-replace-objects`.** Git documents the two as the same. The option would come before each command's name, where existing tests look for it. Two would need an edit, and a third would no longer notice a dev run that asks about stashes.
- `git stash apply` itself does read the replacement, and then refuses the entry. bench/README.md says how to take it away.

### What a refusal prints

- **A file's name from `bench/results/starts/` is printed as it is only when it is plain:** ASCII letters, digits, `.`, `_`, `-` and `/`. Any other is in quotes, with escapes (Python's `ascii()`), since a name can hold what a terminal obeys. A space or a letter such as `é` is enough. No start record has such a name, and the quotes keep the name apart from the message.
  - The name of a branch or a tag is printed the same way. Git refuses ASCII's control characters in one and allows U+009B, which some terminals obey.
  - A worktree's own path, and the name of a tracked file that Git was told to hide, are printed as before.
- **A stray file in another worktree's folder is still refused,** and the message now says that it can be deleted there. It said "bring it here first" of a `.DS_Store`.
  - A file with a start record's name keeps the old message, whatever it holds. So does one that holds a whole start record under any name. Either could be the only copy.
  - In a stash entry, in `HEAD` and in this checkout's own folder, only the name's printing changed.

### The repair steps

- **They look first.** Nothing is deleted until every entry to store is noted and checked, and the files are copied. While the steps are under way the guard can pass with a record missing, so nothing else may run.
- **The log is cleaned before anything else.** Otherwise the guard refuses for good.
- **The ref goes before anything is stored.** `git stash store` changes nothing for the commit that the ref names. Storing another one first drops the ref's own entry when the log lacks it, and the guard then passes. The ref is deleted as a file, because `git update-ref -d` deletes the log as well.
- **The ref's own entry is stored first,** so that it is back whatever stops the steps next.
- **The log's first column is read too.** Each line starts with the commit of the entry before it, and `git fsck` counts that as in use. So it says nothing of an entry whose own line was damaged when a newer line follows.
- **Every entry that `git fsck` names is stored, dropped ones included.** The cost is a few extra entries, and perhaps a refusal for an old record that has to be looked at.
- **An entry whose own commit is lost** can still give its record back, because its untracked files and its index are commits of their own. The steps look for those every time: when the entry's line in the log is lost too, `git fsck` can list them and say nothing else of the entry. An entry that is there leads to both, so they are never listed for one.
- **Step 5 has Git read the commit itself** (added 2026-12-25, #512). Git can answer from a commit-graph, which `git gc` writes, without a look at the object. So `git rev-list` printed a lost commit that one held (Git 2.56.0, and Apple's 2.54.0). With `core.commitGraph=false` it says `bad object`, and it still tells an entry from a commit with one parent. Turned down: `git cat-file -e`, which prints nothing either way, counts no parents and calls an empty object file present. The factory chose this on 2026-12-25. The maintainer hasn't reviewed it.
- **Step 9 reads every small object that Git has,** and prints each start record among them (added 2026-12-25, #490). It finds one that only a dangling tree or blob still holds, as when an entry's own commit and the one of its untracked files are both missing. Steps 1 to 8 don't find it then, and the guard passes after them. It is also the look before a damaged branch or tag is put right.
  - It doesn't ask what leads to an object. Two earlier looks did, and each missed records. `git fsck --unreachable` lists only what no ref, reflog or index leads to, which leaves out a record that a tool's own ref still holds. `git log`, given the reflogs and the dangling commits, stops at the first commit whose tree is lost. This look misses only a record whose own object was lost.
  - So it also lists the records that are here, and `git hash-object` tells those apart. Step 4 stays, because an entry holds more than its records.
  - It reads objects under 4,000 bytes, so that it takes seconds. The largest record that the code can write here has 2,678 bytes while its number has one digit, and 2,704 in a SHA-256 repository with a number of three: each of the reason's 200 characters can take 12 bytes. `test_the_largest_record_is_under_the_looks_limit` holds it to that.
  - It looks for `"started_at": "` at the start of a record's own line, after the two spaces. Without that, it would also list a small file that quotes the command, or that holds a record inside something else.
  - Its security reviewer proposed it, and its orchestrator chose it on 2026-12-25. The maintainer hasn't reviewed it.
- **A record that comes back is compared byte for byte,** and another file of its name is moved to the copy, where a later one of its name can take its place. So the folder is copied first, and step 9 keeps each record that it finds under its own ID (corrected 2026-12-25, #490). Two whole records of one name are two starts, and the guard can see only one of them.
- **The commands run with `LC_ALL=C`.** `git fsck` translates the words that the steps look for, and macOS's `cut` stops at a line that ends inside a letter.
- **A test types the README's own commands** on damaged lists, with the guard as the judge (`RepairTests`). It fails when either of the two changes alone.
- After a repair, `stash@{N}` can show one entry and delete another, so the steps go by commits.
- Not built: a script that repairs the list. A person types the steps, and looks at what each one prints.

**Consequences.** `starts.guard` returns what it did, and the plan, the start record and the accepted states don't change. `starts.read_source`, which the flake command uses too, also reads objects as they were stored. *Cost impact:* none.

## Amendment (2026-12-25): the command that applies the twin rule (#485)

The 2026-12-23 amendment on twins (#381) lists who applies its rule, and ends with "#393 when it builds the verified table". Read #485 there: #393 became three tickets, and #485 has the verified run of the twins.

Its command, `bench/harness/verified.py`, now enforces the rule. It refuses to start, and names the IDs, unless the roster's twins are exactly the app's `visual: model` specs, the manifest and the roster pair the same cases and twins, and each of those cases is a dev bug whose row on the twin is `expectation_violated`. A test holds the committed manifest and roster to the same check.

## Amendment (2026-12-29): a test run states the content hash (#540)

The test split runs once for each app, and a run counts from its start record, which is written before anything runs. So a start by accident counts too.

Two missing files stop one today: the content hash, which #389 commits, and the compiled scripts, which #390 and #391 commit. After those, a full dev command with `dev` changed to `test` would pass the guard on an app's first run, because no refusal asks for anything that such a command doesn't have.

**Chosen:** `run.py --split test` needs `--content-hash`, the first 12 to 64 characters of the hash in `bench/manifest.v1.content.sha256`. A resume needs it too, and `--split dev` refuses it. The value names what is run, nobody types it by habit, and it changes when a test case does. It guards against a slip. It is no secret, and it is published with the command line.

**Turned down:**
- a plain flag, such as `--yes`: it is typed by habit and names nothing;
- a question at the terminal: a command without a terminal can't answer it, and the published line wouldn't show the answer;
- an environment variable: it stays set for the next command, and it isn't in the published line;
- the split hash: it stays the same when a test case's spec or check changes.

### Where it stands in the guard's order

- **Its form comes last among the options of refusal 3,** before the tree is read. So whoever slipped reads what the option is for, and not that the tree is dirty.
- **Its value comes right after refusal 8.** Only then is the committed hash known to be there, unhidden and right.
  - Turned down: comparing it with the file before refusals 6 and 8. The file can still be missing, uncommitted or stale then, so a match would say nothing.
- **Both have one message.** It says what the option is for and where the value stands. It shows neither the hash nor what was typed, and no command that could be pasted.
- **`starts.guard` takes the value as a required argument,** so no caller can leave it out.

**It isn't in the plan.** The plan has the whole hash already (`freeze`), and a resume that typed another length would look like another run. It shows only in the command line, which is kept as typed.

### The other commands

None of these can reach a test case, so none has the option. Each test in the table failed on a fault planted in a copy on 2026-12-29: a flag switched on in the flake run, and for the others the check in the second column taken out.

| Command | Why it can't reach a test case | The test |
|---|---|---|
| `pilot.py` | It keeps the app's dev cases only, no option names a case, and a patch has to be for one of those cases | `test_pilot.py`, `test_runs_clean_repeats_then_each_dev_flag_serially` |
| `flake.py` | It switches to the clean app only | `test_flake.py`, `test_no_flag_is_switched_on_and_no_file_names_a_split_or_a_case` |
| `verified.py` | Its cases come from the dev split, and a twin under a test case is refused | `test_verified.py`, `test_a_test_split_case_and_a_benign_one_are_refused_though_both_agree` |
| An overlay | `overlays.laid` refuses any split but dev | `test_overlays.py`, `test_the_function_that_lays_one_refuses_any_split_but_dev` |

`toggle.py` does switch test cases on, for its checks. No agent runs there and no start record is written, so that isn't a run of the test split.

### What it doesn't stop

- A test command that is copied whole, from the shell's history or from a published file. There the start record stops a second run.
- A script that reads the file and fills the value in.
- `flags.py set` with a test case, followed by an `aqa run` that is typed by hand.

**State on 2026-12-29:** the hash file isn't committed yet (#389), so no value can pass. One that looks right gets refusal 6.

**Who chose:** the factory, on 2026-12-29. The maintainer hasn't reviewed it.

**Consequences.** The refusals keep their numbers. The plan, the start record, the reports and the exit codes don't change. *Cost impact:* none.

## Amendment (2027-01-01): the benchmark is frozen at a commit on `main`, and what a later change needs (#389)

The 2026-12-10 amendment (D2) asks #389 for the freeze and leaves two questions open: which commit the record names, and what someone has to do who changes a frozen file afterwards. The benchmark is frozen at `08e15ca684272ec38be7aeb4307d15664b7ce4d0`. TESTING.md §5 has the record, and bench/README.md's *The freeze* has the two checks that `main` still has the frozen files.

### Which commit is named

A commit can't hold its own SHA. A pull request lands by rebase or squash here, which gives its commits new ones.

- **Chosen: a commit that is already on `main`,** with the content hash's file, its tests and the record committed after it by #389. Its SHA stays the same however that pull request lands. The commit itself doesn't have the hash file, and the record says so.
- Turned down:
  - a second pull request that only records the first one's SHA. It gains nothing, and in between there would be a hash with no record;
  - the head of #389's own pull request. `main` has no such commit afterwards.

### The toggle runs were made at an earlier commit

#389 asks for toggle runs from the freeze commit. They ran at `cc2687f85125bd62f6de4663a8eb71e257b59fb6`, which was meant to be it. #544 then corrected 14 specs and one row of Conduit's `config.yaml`, and its commit became the freeze commit.

- **Chosen: the runs stand for the freeze commit.** Between the two commits, *The freeze*'s comparison prints those 15 files and no other. A toggle run can't see them: no image copies anything from `qa/`, and no check reads it. `toggle.py` only refuses to start when the manifest names an expectation that a spec doesn't have, or when a spec or the config doesn't parse. Every image built from either commit has the same layers.
- Turned down: all six calls again from the freeze commit. They would run the same images and the same checks, for hours.
- A later change gets no such exception. The steps below hold for a spec too.

### What a later change needs

A change to a file that *The freeze* compares gets a pull request of its own, which:

1. gives a reason that would hold whichever split the case is in, as bench/README.md's *Planting a case* asks of an idea;
2. runs `toggle.py <app> --cycles 5` from its own clean commit, for each app that the file decides. For a file of the checks, that is both;
3. renews `bench/manifest.v1.content.sha256` if the hash moved;
4. adds a line to the record's list in TESTING.md §5: the date, the pull request, the files, the reason and the toggle runs' last lines;
5. has the maintainer's approval in so many words before it merges.

The freeze commit stays the one above, so that one comparison always shows every change since. This ADR already asked for new toggle runs and a new hash (the #374 amendment). The approval and the list are new.

- **What can't change under manifest version 1:** a case's split or family, which cases there are, the draw, and, once the test split has run, anything that decides a test case. Each of these needs a new manifest version (TESTING.md §5, *burned*).
- **What needs none of this:** the compiled scripts and their baselines, the harness's other files, and the apps' README and REVIEW.

### What still stops `--split test`

This is the state on 2027-01-01. The content hash was the last thing that `starts.py` refused for, and it is committed now. Two things still stop a run before any record is written:

- **The missing scripts,** until #390 and #391 commit them. 8 of Conduit's 13 specs and all 17 of Medusa's have none, and `run.py` reads every script of the app before it writes the start record.
- **`--content-hash`** (#540), before and after that. `--split test` needs it, a resume too: at least the first 12 characters of the hash in `bench/manifest.v1.content.sha256`. No dev command takes it, so a dev command with `dev` changed to `test` is refused.

What is left beyond these is what a person types for a dev run too: the key, `--max-usd`, a new `--out` and a clean tree.

### Who chose

- **The maintainer** was asked about the 80 cases and 24 counting rules of the one-page review, and answered on 2026-12-29: "I read it, freeze" ([the comment on #389](https://github.com/norbertesekiel47/agentic-qa-platform/issues/389#issuecomment-8211926307)). With this answer the page's counting rules were read and accepted, which are how a figure is counted in ADR-0015's amendments up to 2026-12-24. Later rules, and everything else in ADR-0015, weren't on the page. Nor were the 14 reworded specs: #544 came after this answer, which doesn't cover it (ADR-0015's #544 amendment, *The maintainer*).
- **The factory** chose everything in this amendment. Its spec writer proposed the kind of commit that is named and the steps for a later change, and its orchestrator accepted them on 2026-12-29. On 2027-01-01 the orchestrator chose #544's commit for the freeze, and that the earlier toggle runs stand for it. The maintainer is told of the rule for later changes, and hasn't reviewed any of this, nor #389's pull request, its toggle runs or its search for receipts.

**Consequences.**
- An update of the checks image's packages, a security fix included, fails the content hash's test until the five steps are done. So does a spec that #390 or #391 has to reword, if a test case names it.
- A new `subjects` row in a `qa/config.yaml` fails no test. Only the comparison shows it, and so it is with an app's code, `toggle.py` and `flags.py`.
- *Cost impact:* none in money. A later change costs the hours that the toggle runs take.
