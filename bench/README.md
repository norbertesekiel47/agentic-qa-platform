# Benchmark

Planted bugs and benign UI changes in vendored open-source apps, used to measure the agent (TESTING.md §5, ADR-0015). The design is in ADR-0022.

The apps are [Conduit](apps/conduit/README.md) and [Medusa](apps/medusa/README.md) (ADR-0020). Medusa takes flags but has no specs or cases yet: #384 plants the first. Until then `toggle.py medusa` stops with "no cases for app medusa", and `pilot.py` works on Conduit alone.

| Path | What | Policed by our gates |
|---|---|---|
| `apps/<app>/` | Vendored third-party apps, with our flag plumbing, `/test-api/*` routes and planted changes (see each app's README) | No: gitleaks only (ADR-0021) |
| `apps/<app>/qa/` | That app's specs, their dry compile review (`REVIEW.md`), and the scripts `aqa explore` compiled from them (`.compiled/`) | No (inside `apps/`), so review them by hand |
| `harness/` | Our Python harness, a uv workspace member (ADR-0027). `toggle_checks.py` and `medusa_session.py` run in the checks image (`checks.Dockerfile`, `checks-requirements.txt`, `chromium-seccomp.json`) | Yes |
| `manifest.v1.json` | Ground truth, keyed by case ID (format: DATA_MODEL.md §8) | Yes |
| `manifest.v1.split.sha256` | The split freeze (TESTING.md §5) | Yes |
| `roster.v1.json` | Every case and spec of Release 0.1's benchmark, planted or not: IDs, categories, families, splits and plant ideas (*Roster*, below) | Yes |
| `roster.v1.split.sha256` | The roster's split assignment, hashed as the manifest's is; `--assign` writes it with the draw | Yes |

## Commands

```bash
uv run python bench/harness/manifest.py                # validate the manifest and the split freeze
uv run python bench/harness/manifest.py --split-hash   # print the hash after a deliberate split change
uv run python bench/harness/roster.py                  # check the roster: its counts, its draw, its hash, and the manifest against it
uv run pytest bench/harness                            # harness tests (AGENTS.md §4's test gate runs them too)

uv run python bench/harness/flags.py set <case-id>     # switch the case's app to that case (recreates, reseeds, verifies)
uv run python bench/harness/flags.py clean <app>       # the clean app
uv run python bench/harness/flags.py show <app>        # which case is on; fails if the tiers disagree
uv run python bench/harness/flags.py selftest <app>    # alternate the reserved flag 0000 and clean, 10 cycles

uv run python bench/harness/toggle.py <app> --cycles 5 # every check on the clean app and under each case's flag
uv run python bench/harness/toggle.py <app> --case <case-id>   # switch on only that case's flag (repeatable); every check still runs
uv run python bench/harness/toggle.py medusa --smoke   # no case: can a check work on the stack that is up? Resets the store

uv run python bench/harness/pilot.py <app> --out .scratch/<new dir> [--spec <id> ...] [--repeat 3] [--compiled-dir DIR] [--patches DIR]
uv run python bench/harness/pilot.py conduit --spec login --spec read-article --spec post-comment --spec favorite-article --spec publish-article --out .scratch/<new dir> --repeat 3 --patches bench/harness/patches   # M1's exit run: the five pilot specs' committed scripts and the hand-written benign patches
uv run python bench/harness/pilot_read_article.py <dir>/report.json --report .scratch/<new file> [--root DIR]
```

The flag commands need the app's images built (`docker compose build` in `apps/<app>/`). The self-test proves flag delivery to every tier. `toggle.py` proves each case's planted change, and that the case's flag switches nothing else (ADR-0023). It builds the app's images from the working tree and the checks image, then runs every case's check (`toggle_checks.py`, as a non-root user with Chromium's sandbox on) on the clean app and under each case's flag. It fails when a case has no check, or when a check sees anything other than its exact expected state: planted under its own flag, clean otherwise. A pull request that adds or changes cases includes its output.

**What a switch checks.** Every container must be new, and every place that holds the flag list must hold the wanted one. `show` fails when two of them differ, and names them all.

| App | Containers | The list must be the same in |
|---|---|---|
| Conduit | `backend`, `frontend` | The backend's environment, and the served page |
| Medusa | `postgres`, `backend`, `storefront`, `gateway` | The backend's environment, the storefront's environment, and the page at `/`, fetched through the gateway |

Medusa's storefront image is also built for one origin. `flags.py` refuses a stack on another port, and prints the build command that fixes it.

**The smoke** needs no case and switches no flag, so it runs on whatever stack is up. It resets the store, then opens it in the checks' browser as a Medusa check does: the store lists its four products, the T-shirt in XL costs €12.00, and every request goes to the stack's own origin. When it fails, no Medusa check can work on that stack. Conduit has none.

### Writing a toggle check

A check is a function in `toggle_checks.py` under `@check("<case-id>")`, and it gets its own app's session. For Medusa that is a `MedusaSession` (`medusa_session.py`): `reset`, `api` for store calls with the publishable key, `page()` for a page at the stack's origin, `settle(page)` and `open_product(page, handle)`.

```python
@check("<case-id>")
def price_on_the_page(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_product(page, "t-shirt")      # waits for ?v_id= and settles
        price = text(page, "form [data-testid=product-price]")
        return classify(price, "€10.00", "<the planted price>")
```

- **Read a Medusa page only after it has settled.** Next.js sometimes loads a product's page a second time, just after it opens, and a click before that is lost.
- **Never let a caught timeout decide.** On a busy machine the browser can stall for longer than any wait, and "the page never changed" then looks like the planted bug. Let the error out: the result is an error, and you run the check again. `conduit-bug-007` and `conduit-bug-017` do catch a timeout. Don't copy them.
- **A wait that runs out is an error, never a state.** Medusa's waits last 60 s, `expect`'s included.
- **An error line is the first line of the error only.** Playwright lists a failed request's headers below it, a login token among them, and this output is pasted into pull requests. So put what a reader needs in the first line of an error of your own.

### Two stacks side by side

Two variables for each app choose its Compose project and host port, so two stacks can run at once (ADR-0022's 2026-12-11 amendment, and its 2026-12-23 one for Medusa):

| Variable | Unset or empty | Rule |
|---|---|---|
| `CONDUIT_BENCH_PROJECT` | `conduit-bench` | A Compose project name: lowercase ASCII letters, digits, `-` and `_`, starting with a letter or digit |
| `CONDUIT_BENCH_PORT` | `4100` | A port from 1 to 65535 in ASCII digits, with no sign, space or leading zero |
| `MEDUSA_BENCH_PROJECT` | `medusa-bench` | As for Conduit |
| `MEDUSA_BENCH_PORT` | `4200` | As for Conduit |

The stack's network is `<project>_default` and its origin `http://127.0.0.1:<port>`, still bound to loopback. `flags.py`, `toggle.py`, `pilot.py` and `pilot_read_article.py` read the app's variables each time they look the stack up, and refuse an invalid value before any Docker call with a message that names the variable and never quotes the value. Every Compose call they make carries `COMPOSE_PROJECT_NAME` and the app's port variable set to the checked values. So the harness ignores a `COMPOSE_PROJECT_NAME` in your shell, and a `.env` file in the app's directory can't move the stack it acts on; a plain `docker compose` you run yourself still reads both. A project name builds and tags its own images (`<project>-<service>`), so build once under each new name, and `docker compose down --rmi local` under the same variables removes them.

```bash
# Shell A
export CONDUIT_BENCH_PROJECT=conduit-a CONDUIT_BENCH_PORT=4110
(cd bench/apps/conduit && docker compose build)            # conduit-a's own images
uv run python bench/harness/flags.py set conduit-bug-001
uv run python bench/harness/flags.py show conduit          # conduit: conduit-bug-001 (flag 4o6x)
uv run aqa replay bench/apps/conduit/qa/read-article.spec.md --url http://127.0.0.1:4110

# Shell B, at the same time
export CONDUIT_BENCH_PROJECT=conduit-b CONDUIT_BENCH_PORT=4120
(cd bench/apps/conduit && docker compose build)            # conduit-b's own images
uv run python bench/harness/flags.py set conduit-bug-002
uv run python bench/harness/flags.py show conduit          # conduit: conduit-bug-002 (flag 66jd); A's still shows conduit-bug-001
uv run aqa replay bench/apps/conduit/qa/read-article.spec.md --url http://127.0.0.1:4120
```

`aqa replay`, `run` and `explore` don't read the variables. On a port other than 4100, pass the stack's origin as `--url`: the QA project's `base_url` stays `http://127.0.0.1:4100`.

**Medusa's image belongs to a port as well as a project**, because Next.js writes the stack's origin into its pages when the image is built. So build again after changing `MEDUSA_BENCH_PORT`, even under the same project name.

```bash
export MEDUSA_BENCH_PROJECT=medusa-b MEDUSA_BENCH_PORT=4210
(cd bench/apps/medusa && docker compose build)             # medusa-b's own images, for port 4210
uv run python bench/harness/flags.py selftest medusa --cycles 1
uv run python bench/harness/toggle.py medusa --smoke
uv run python bench/apps/medusa/verify_browser.py medusa-b # the app's own checks take the project as an argument, and read the port variable
```

## Roster

`roster.v1.json` fixes every case before it is planted, so planting can't shape the split (#378; the counts are ADR-0015's and the draw ADR-0022's, D1 and D2 in #366). `roster.py` checks it, and `test_roster.py` tests the committed files.

- **Rows, written by hand.** A case has its app, kind, category, family, authoring batch (`pilot`, or the issue that plants it), target specs, a one-line plant idea, and the files the plant is expected to touch, relative to the app's directory. Some have a note for whoever plants them. A spec has its batch, its flow, the number of steps the flow should compile to, and what it needs that the app or the runner doesn't have yet.
- **Families.** A family is one user action's path through the code: the control, the request it sends and the handler that answers it. Cases that are near-duplicates share one too. A family never spans two splits.
- **Target specs.** At least one is from the case's own batch. A bug's targets are specs it makes fail: it breaks something the spec expects, or an invariant the spec runs under, such as "no uncaught error". A bug that only stops another spec's flow partway isn't scored there (DATA_MODEL.md §8).
- **Benign changes.** Each one alters the accessible name, role, test ID, structure or position of an element that its target specs use, and leaves everything they expect true. A change that no target spec's elements would notice is not a case.

### The split draw

- **The seed** is the randomness of one round of drand, a public randomness beacon run by independent organizations: round 35,052,100 of its quicknet chain, published at 2026-12-22 17:14:24 UTC. `roster.v1.json` records the chain's hash, the round, its time, its URL and what it returned. The commit that chose the round also holds the final rows and families, with no split, and was pushed before the round existed, so nobody could know or choose the outcome.
- **The rule.** The seed is the `randomness` field as the URL returns it: 64 lowercase hexadecimal digits, used as text. The pilot's families stay in dev. The other families, in the order of the sha256 of `<seed>:<family>`, join dev whole when they fit and the rest can still fill dev's 20 bugs and 6 benign changes. Each category gets three dev bugs, and the first two in the order of the sha256 of `<seed>:<category>` get a fourth.
- **An earlier draft was discarded.** A draft draw with the seed 378 was thrown away before anything was planted, because an independent review then changed the cases and families. Its author had chosen that seed and seen its result, so the final draw takes its seed from a round nobody could predict.
- **Recording it.** `roster.py --assign` writes the splits once the round's `signature` and `randomness` are in the file. A changed seed, family or split fails the check until `--assign` runs again, which then moves the hash file, so no pull request moves a case unseen.
- **Spec lists.** `--assign` also writes `ten_step_specs`, every spec planned at 10 or more steps, which the 10-step replay time is measured on; `mixed_specs`, the specs that carry cases from both splits; and `twin_specs`, one `visual: model` twin for each spec that a dev visual case targets, with the batch that writes it. The 30 specs don't count the twins. When a spec's planned steps change, run `--assign` again: it rewrites the list and moves no split.

### Planting a case

A planted case keeps its row's app, kind, category, family and split, and its manifest `summary` is the row's idea, word for word. Its manifest entry expects a violation (a bug) or `drift_consistent` (a benign change) in each of its target specs whose file exists, so the pull request that adds a spec also adds it to the cases that target it. It lists any other roster spec it shows in as well. A twin spec (`visual: model`) is listed only under the cases that the roster's `twin_specs` gives it, never under another case that shows in the spec it copies, and its entry counts only in the verified table: detection, the exact-match rate and heal accuracy leave it out (ADR-0022's 2026-12-23 amendment). An idea, a file or a target spec that turns out wrong can change in the planting pull request, in the roster and the manifest together; the family and the split can't. Now that the draw is public, a row's idea changes only for a reason that would hold whichever split the case is in.

An expectation that no check can prove stops its whole spec from compiling, so three kinds need care:

- **A list's order** is proved by a `text_in_target` pattern on the list. The expectation names the items in order.
- **Readable text** is proved by `contrast_min`. The expectation states the ratio, such as 4.5:1.
- **An element's look** is proved by `pixel_diff`, which explore compiles once #369 lands. Four bugs need it: conduit-bug-012, medusa-bug-005, medusa-bug-032 and medusa-bug-033. The check targets an element whose size the bug leaves alone, such as the block around it, because a changed size ends the check without a verdict.

### What the results must say

`harness/scoring.py` judges each finished `aqa run` against its manifest row, and `harness/metrics.py` is where every figure is computed, with its interval, both by TESTING.md §5's definitions. Only the 10-step replay time and the $0 strict replay cost, which have no interval, come from elsewhere (#375).

- **Per app.** The two apps differ in size and in how many cases they have, so results are published for each app, beside the total.
- **Repeated runs** are reported with both outcomes. A run is repeated once, and only when it gave no answer (TESTING.md §5, *How a finished run scores*).
- **Pairs with no row and no answer** are listed apart from the off-target findings, and are in neither their count nor their total. A case's manifest entry omits the spec, and neither run of it gave an answer.
- **Detections by an invariant alone** are published separately. Some bugs throw an error while the page still does what the spec expects, so only an invariant can catch them.
- **Specs with cases from both splits.** In Conduit: `update-settings`, `follow-author`, `retag-article`, `delete-comment`, `failed-sign-in`. In Medusa: `filter-products`, `add-to-cart`, `update-cart`, `checkout-shipping`, `guest-checkout`, `declined-card`, `browse-category`. A runner fix made on a dev case in one of them can also help its test cases.
- **Mechanisms in both splits.** A family keeps one user action's cases together, not one kind of fault, so similar faults sit on both sides. Two pairs are closest, the dev case first: an element stretched over controls (conduit-bug-005 and conduit-bug-014), and text in a gray too light to read (conduit-bug-025 and medusa-bug-027). Both splits also have requests that fail with HTTP 500, TypeErrors thrown after an action worked, TypeErrors that stop one, actions that leave the visitor on a page they should leave, and steps that lead to the wrong page.
- **The test bugs aren't independent.** The 40 of them come from 27 families, and one cause can decide a whole family.
- **Model checks are measured on Conduit only.** Every `visual: model` twin is Conduit's, because every dev visual case is, so the verified table says nothing about Medusa.
- **Heal accuracy leaves out changes our tool correctly ignores.** Every benign case changes something its target specs use, and a plain pass on one counts as a miss.
- **Two dev bugs can't match exactly:** conduit-bug-017 and conduit-bug-018. `delete-article` expects the home page to stop listing the article, and under these two the reader never reaches the home page, so that check has no list to look in and ends neither passed nor failed. An exact match needs every check decided, so the exact-match rate on the dev split can reach 18 of 20 at most. Detection doesn't change, because the check of the address fails under both, and neither does the test split.
- **Three controls our runner can't click today** stay in the flows: Medusa's product options, its store's sort list and the cart's remove buttons. #409 tracks them, and the results say whether it had landed.

### Flows left out

The 30 specs don't cover everything the apps do. What they leave out, and why:

- **Medusa's product page accordion** (Product Information, Shipping & Returns). Its two buttons have no name and are identical, and they open text that never changes.
- **Medusa's sort by price and price filter.** All four seeded products start at €10, so sorting by price changes nothing and the filter doesn't show. Sorting by title is covered.
- **Medusa's collections, labels and store pagination.** The seeded store has no collections or tags, and its four products fit on one page.
- **Medusa's order transfer, email verification and contact pages.** They need email or a second account, or are fixed text.
- **Other forms of a kind already covered**, left out to keep to 17 Medusa and 13 Conduit specs: Medusa's registration, profile edits, address removal, option filter and language choice; and Conduit's unfavorite, unfollow, Favorited Articles tab and errors on the sign-up and article forms.

## Pilot acceptance

`pilot.py` replays compiled pilot scripts through the strict executor, with no model client, and scores them against the manifest (ADR-0023). It admits every input before its first Docker call: a clean source tree, a new `--out` directory, the stack's variables, the manifest, each selected spec's script (`<compiled-dir>/<id>.json`, by default the app's `qa/.compiled/`) and each patch. Replay starts at the stack's derived origin and is confined to it (`host_origin` from `flags.stack_for`, `http://127.0.0.1:<CONDUIT_BENCH_PORT>` for Conduit, so `http://127.0.0.1:4100` by default): it resets, navigates and acts there alone. The QA project's `base_url` must be the app's default origin (`default_origin`, `http://127.0.0.1:4100` for Conduit) on any port, so a `base_url` naming a moved stack's own port is refused too. Both are compared as `aqa_core` reads origins, so a trailing slash doesn't matter but `localhost` isn't `127.0.0.1`. Test secrets bind for the derived origin, so one bound to `start` follows the stack, and one bound to an explicit origin binds only when the stack is there. A spec's `allowed_origins` and the config's `egress.private_origins` and `egress.subresource_hosts` must be empty, even when a declaration names the stack's own origin or host. Admission refuses any other origin or any nonempty declaration with exit 2 before Docker.

- **Selection.** `--spec ID`, repeatable, picks specs in the order given; without it every spec runs, by ID, and the command exits 2 if one has no compiled script or is a `visual: model` twin, so name Conduit's. The report's `selected` lists them, and `omitted` lists every other spec in the app's QA project, sorted. An omitted spec needs no compiled script and gets no pair. A selected spec with no manifest row under a case still gets one, reported `unscored`.
- **Patches.** `--patches DIR` holds `<case-id>.<spec-id>.json` files, one for each `drift_consistent` row of a selected spec under a dev case. Each one replaces target locators only (ADR-0023's rebinding format), and core's heal-patch validator (`aqa_core.heal_patch`) must allow the change. Any other file refuses the run.
- **Order.** It builds the images, switches to the clean app and replays each spec `--repeat` times. Then, in case-ID order, it switches to each dev case's flag and replays each spec once. A `drift_consistent` row with a patch also gets a fresh, patched attempt, but only when its original passed or failed only to find a binding. Test-split cases are never switched. The run stops at the first fatal pair.
- **Ending.** It switches back to the clean app only when nothing stopped short and every attempt's resources are known closed. Otherwise the report says `reservation_release: forbidden`, and whoever holds the stack's reservation reconciles it before releasing it.
- **Outputs.** All under `--out`: `report.json`, one receipt per attempt in `attempts/`, and the private run records in `.aqa/runs/`. The report and each receipt are written once. They hold outcomes, counts, IDs and hashes, never a URL or error text. The run records are the executor's own, may hold page text, and stay private (#50).
- **Limits.** A benign pair whose patched attempt matches is `accepted`; each attempt lists the locator that resolved each step and check, and each drifted step's or unresolved check's misses. A repeat other than 3 is marked `diagnostic`. Exit 0 here is not the M1 exit on its own. A report is citable only from a clean commit with `source_unchanged` true.
- **Not the benchmark's score.** The pilot's match accepts a plain pass on a `drift_consistent` row (`pilot_results.compare`). The benchmark's score (`harness/scoring.py`) counts that pass as a miss, and only a healed pass as a match. On both kinds of row, a bug's exact match also asks what the pilot's does: exactly the named items failed, every step completed with its page settled, and every other check passed. Detection and heal accuracy don't need a settled page.

| Exit | Meaning |
|---|---|
| 0 | Every pair passed, matched, was accepted, or is unscored |
| 1 | A scored pair disagrees with the manifest (`mismatch`), or a benign pair has no patch (`patch_missing`) |
| 2 | Invalid input, found before any Docker call, an invalid stack variable included. stderr shows our own message, or only the type of a manifest, Docker, git or file error, since its text can quote input (git may print its own message, naming paths, first); run `manifest.py` or `flags.py show` for details |
| 3 | A fatal attempt, one the replay couldn't complete (a reset, timeout or cleanup failure) or one that ran with infrastructure events, an egress block, an errored run, an unsettled step or a check timeout. Also a stop short of the end (an unexpected error, a process exit, a failed switch), a source that changed during the run or can't be read at its end, or evidence that couldn't be written |
| 12 | A test secret the spec references can't be used, before the run or at an attempt |
| 130 | Interrupted |

When several apply, the highest-ranked wins: 130, then 12, then 3, then 1.

## Read-article proof

`pilot_read_article.py` proves the hand-written read-article script (`harness/fixtures/`, #51) from the report of `pilot.py conduit --spec read-article --compiled-dir bench/harness/fixtures --repeat 3`. It builds the report a proving run writes from the current source, manifest and fixture, and requires the given report to equal it in every field but its run IDs, which no two attempts may share, and the counts of violated or disabled invariants. That report holds three equal, eligible clean passes, and every check resolved by its first locator. Under `conduit-bug-001` only expectation 2 fails, under `conduit-bug-002` only `js_exceptions` is violated, and every other Conduit dev case passes. A manifest row for read-article that says otherwise is a new contract, which the proof refuses. It never replays, resets or switches the app.

The proof is a new file, written once, with the source commit and tree, the report's sha256, the input hashes, a verdict per case and the names of the problems found, never text from the report. Only a clean source, at the commit the report names, proves, so keep the report and the proof under `.scratch/` or outside the repository.

| Exit | Meaning |
|---|---|
| 0 | Proven |
| 1 | A readable report that isn't the proving one, or a dirty source. A missing field or one of the wrong type counts here, unless the proof then can't read the pairs, run IDs or invariant entries (exit 2). The proof names the problems |
| 2 | Nothing written: a report that can't be read (bad JSON, a repeated key, a non-finite or fractional number, nesting deeper than the parser takes, or pairs, run IDs or invariant entries that don't parse), inputs that don't load (a fixture admission refuses, a plan that isn't the fixture's, an invalid manifest, a root with no commit), an invalid `CONDUIT_BENCH_PROJECT` or `CONDUIT_BENCH_PORT`, whose message names the variable, or a `--report` that exists |
