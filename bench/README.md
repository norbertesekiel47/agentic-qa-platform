# Benchmark

Planted bugs and benign UI changes in vendored open-source apps, used to measure the agent (TESTING.md §5, ADR-0015). The design is in ADR-0022.

The apps are [Conduit](apps/conduit/README.md) and [Medusa](apps/medusa/README.md) (ADR-0020). Medusa's specs and cases came in five batches: the store's catalog (#384), the cart (#385), the checkout (#386), the account (#387), and countries, search and categories (#388). None of its specs has a compiled script until #390, so `run.py` and `pilot.py` refuse Medusa before any Docker call: they name the first script they can't read, `bench/apps/medusa/qa/.compiled/add-to-cart.json`.

| Path | What | Policed by our gates |
|---|---|---|
| `apps/<app>/` | Vendored third-party apps, with our flag plumbing, `/test-api/*` routes and planted changes (see each app's README) | No: gitleaks only (ADR-0021) |
| `apps/<app>/qa/` | That app's specs, their dry compile review (`REVIEW.md`), and the scripts `aqa explore` compiled from them (`.compiled/`) | No (inside `apps/`), so review them by hand |
| `harness/` | Our Python harness, a uv workspace member (ADR-0027). `toggle_checks.py` and `medusa_session.py` run in the checks image (`checks.Dockerfile`, `checks-requirements.txt`, `chromium-seccomp.json`) | Yes |
| `overlays/` | The eight ablation configurations (*Overlays*, below): six that `run.py --overlay` takes, and two that `verified.py --overlay` does | Yes |
| `manifest.v1.json` | Ground truth, keyed by case ID (format: DATA_MODEL.md §8) | Yes |
| `manifest.v1.split.sha256` | The split freeze (TESTING.md §5) | Yes |
| `roster.v1.json` | Every case and spec of Release 0.1's benchmark, planted or not: IDs, categories, families, splits and plant ideas (*Roster*, below) | Yes |
| `roster.v1.split.sha256` | The roster's split assignment, hashed as the manifest's is; `--assign` writes it with the draw | Yes |
| `manifest.v1.content.sha256` | The content hash over the test split's cases, their specs and the toggle checks (DATA_MODEL.md §8). `freeze.py` prints it and #389 commits it. Until then there is no such file, and `run.py` refuses `--split test` | Yes |
| `results/` | The results files: a JSON file and its Markdown table (*Results files*, below). Also the comparison of a dev baseline with its ablations, a Markdown file alone (*The comparison table*, below) | Yes |
| `results/starts/` | The start record of each run of the test split, and nothing else (*The test split*, below) | Yes |

## Commands

```bash
uv run python bench/harness/manifest.py                # validate the manifest and the split freeze
uv run python bench/harness/manifest.py --split-hash   # print the hash after a deliberate split change
uv run python bench/harness/freeze.py [--root DIR]     # print the content hash over the test split; it writes no file
uv run python bench/harness/roster.py                  # check the roster: its counts, its draw, its hash, and the manifest against it
uv run pytest bench/harness                            # harness tests (AGENTS.md §4's test gate runs them too)

uv run python bench/harness/flags.py set <case-id>     # switch the case's app to that case (recreates, reseeds, verifies)
uv run python bench/harness/flags.py clean <app>       # the clean app
uv run python bench/harness/flags.py show <app>        # which case is on; fails if the tiers disagree
uv run python bench/harness/flags.py selftest <app>    # alternate the reserved flag 0000 and clean, 10 cycles

uv run python bench/harness/toggle.py <app> --cycles 5 # every check on the clean app and under each case's flag
uv run python bench/harness/toggle.py <app> --case <case-id>   # switch on only that case's flag (repeatable); every check still runs
uv run python bench/harness/toggle.py medusa --smoke   # no case: can a check work on the stack that is up? Resets the store

uv run python bench/harness/run.py <app> --split dev --max-usd USD --out .scratch/<new dir> [--case <case-id> ...] [--spec <id> ...] [--overlay NAME] [--root DIR]   # the dev split through aqa run's path, scored; it makes paid model calls (Benchmark run, below), on the committed config or on an ablation's (Overlays, below)
uv run python bench/harness/run.py <app> --split test --max-usd USD --out .scratch/<new dir> --content-hash <start of the content hash> [--rerun-reason TEXT]   # the test split, which runs once for each app; read The test split, below, first
uv run python bench/harness/results.py write .scratch/<run dir> [.scratch/<run dir> ...] [--flake .scratch/<flake dir> ...] [--verified .scratch/<verified dir> ...] [--root DIR]   # finished runs, one for each app, into one results file, with each app's flake run or none and, for a dev baseline, the twins' verified runs (Results files, below)
uv run python bench/harness/results.py table bench/results/<name>.json   # write the Markdown again from the JSON alone
uv run python bench/harness/comparison.py bench/results/<name>.json [bench/results/<name>.json ...] [--root DIR]   # the committed files of a dev baseline and its ablations, side by side in one Markdown file (The comparison table, below)
uv run python bench/harness/flake.py <app> --out .scratch/<new dir> [--diagnostic [--repeat N] [--spec <id> ...]]   # flake, replay time and the $0 strict replay cost on the clean app, with no model call (Flake and replay time, below)
uv run python bench/harness/verified.py <app> --max-usd USD --out .scratch/<new dir> [--overlay NAME]   # the app's twins in verified mode, scored, under a limit of their own; it makes paid model calls (The twins, in verified mode, below)
uv run python bench/harness/bench_release.py make bench/results/<test name>.json [bench/results/<file> ...] --freeze <full commit> --out .scratch/<new dir> [--root DIR]   # Benchmark v1's release, its text and its files, from committed files alone; it publishes nothing (Benchmark v1, below)
uv run python bench/harness/bench_release.py check .scratch/<dir> [--root DIR]   # compare a release that was made or downloaded with what Git gives (Benchmark v1, below)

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

A check is a function in `toggle_checks.py` under `@check("<case-id>")`, and it gets its own app's session. For Medusa that is a `MedusaSession` (`medusa_session.py`): `reset`, `api` for store calls with the publishable key, `page()` for a page at the stack's origin, and `settle(page)`. `open_store(page)` and `open_product(page, handle)` open the store's list or a product's page and settle it. `traffic[page.context].errors` lists the names of the page's uncaught errors, such as `["TypeError"]`: read it after `settle`.

```python
@check("<case-id>")
def price_on_the_page(session: MedusaSession) -> Observation:
    with session.page() as page:
        session.open_product(page, "t-shirt")  # waits for ?v_id= and settles
        price = text(page, "form [data-testid=product-price]")
        return classify(price, "€10.00", "<the planted price>")
```

- **Read a Medusa page only after it has settled.** A product's page isn't ready for a click as soon as it shows: until its script has put the first size in the address, a choice can be lost, or make Next.js load the page a second time (measured in the app's README, *Verification*). `open_product` waits for the address, and `settle` for the body of every answer. So a plant that sends a request has to read the answer too (`await response.text()`), or the browser holds the request open and the check ends in an error.
- **Never let a caught timeout decide.** On a busy machine the browser can stall for longer than any wait, and "the page never changed" then looks like the planted bug. Let the error out: the result is an error, and you run the check again. `conduit-bug-007`, `conduit-bug-017` and `conduit-bug-021` do catch a timeout. Don't copy them.
- **A wait that runs out is an error, never a state.** Medusa's waits last 60 s, `expect`'s included.
- **An error line is the first line of the error only.** Playwright lists a failed request's headers below it, a login token among them, and this output is pasted into pull requests. So put what a reader needs in the first line of an error of your own.
- **Never pass a token or a password to `goto`, or to any `expect(...)` that takes a value,** such as `to_have_value`, `to_have_text` or `to_have_url`. The first line of the error quotes it.
- **Fill a Medusa cart before its page is opened.** `fill_cart(page, {"sweatshirt": 3}, "BENCH20")` makes a cart through the store's API, gives it to the page's shopper and returns its ID. The check then opens the page it needs, such as `/dk/cart`. No flag on the store's pages touches that cart. A change made through the API after the page has read the cart doesn't show, even after a reload (LAB_NOTES, 2026-12-23).
- **Bring a Medusa shopper to a step of checkout with one call.** `fill_checkout(page, "review")` gives the page's shopper a cart of one sweatshirt that is ready for the "delivery", "payment" or "review" step, through the store's API, and returns its ID. `billing=` gives it a billing address of its own, and `card=` the number of its fake card. Call it before the page is opened, then open `/dk/checkout?step=review`. For the first step, `fill_cart` is enough. A check that completes a cart starts from a cart of its own, never from one that has met a decline (apps/medusa/README.md, *The fake card*).
- **Check whether a cookie or a token is there, and never pass the token itself** to `classify`, a locator's text, `press` or an error message of your own. `classify` prints what it is given, in a check that succeeds too. A locator that matches several elements quotes its own text, and `press` quotes a key it doesn't know.
- **Sign Medusa's customer in before a page is opened.** `sign_in(page)` signs the seeded customer in through the store's API, gives the page's shopper her session, and returns a client of the API that acts for her. The check then opens the page it needs, such as `/dk/account/addresses`. Without a page, only the client is signed in. Only a check of the sign-in form itself goes through that form.
- **Get an order from `loadable_order(customer)`,** where `customer` is what `sign_in` returned, and open `/dk/account/orders/details/<its ID>`. It is the seeded order. Only when the store answers 500 for that one is it a new order for the same things, paid with upstream's manual provider, so a check of an order's page still has one to read under medusa-bug-028.
- **After a Medusa page submits a form, wait for its `POST` to be answered, then `settle`,** as `submit` does in `toggle_checks.py`. Don't read the answer's body, and don't wait for `response.finished()`: the page drops the rest of the body, so the first is an error and the second may never return (LAB_NOTES, 2026-12-24).
- **Choose a country and search with one call each.** `choose_country(page, "Germany")` picks a shipping country in the header's menu, on the page that is open. `search_in_drawer(page, "sweatshirt")` opens the home page and types into the header's search. Both settle.
- **Wait a second before `settle` when a check's last action can send its request late.** `settle` counts from the last request, so on a page that has been idle for a second it returns at once. The search drawer sends its search 250 ms after the typing. The two helpers above wait first. Don't wait for the request itself: a planted error may keep it from being sent.

### Two stacks side by side

Two variables for each app choose its Compose project and host port, so two stacks can run at once (ADR-0022's 2026-12-11 amendment, and its 2026-12-23 one for Medusa):

| Variable | Unset or empty | Rule |
|---|---|---|
| `CONDUIT_BENCH_PROJECT` | `conduit-bench` | A Compose project name: lowercase ASCII letters, digits, `-` and `_`, starting with a letter or digit |
| `CONDUIT_BENCH_PORT` | `4100` | A port from 1 to 65535 in ASCII digits, with no sign, space or leading zero |
| `MEDUSA_BENCH_PROJECT` | `medusa-bench` | As for Conduit |
| `MEDUSA_BENCH_PORT` | `4200` | As for Conduit |

The stack's network is `<project>_default` and its origin `http://127.0.0.1:<port>`, still bound to loopback. `flags.py`, `toggle.py`, `run.py`, `pilot.py` and `pilot_read_article.py` read the app's variables each time they look the stack up, and refuse an invalid value before any Docker call with a message that names the variable and never quotes the value. Every Compose call they make carries `COMPOSE_PROJECT_NAME` and the app's port variable set to the checked values. So the harness ignores a `COMPOSE_PROJECT_NAME` in your shell, and a `.env` file in the app's directory can't move the stack it acts on; a plain `docker compose` you run yourself still reads both. A project name builds and tags its own images (`<project>-<service>`), so build once under each new name, and `docker compose down --rmi local` under the same variables removes them.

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

A planted case keeps its row's app, kind, category, family and split, and its manifest `summary` is the row's idea, word for word. Its manifest entry expects a violation (a bug) or `drift_consistent` (a benign change) in each of its target specs whose file exists, so the pull request that adds a spec also adds it to the cases that target it. It lists any other roster spec it shows in as well. What it lists must show on every run, and nothing else may show, whichever spec ran first. `run.py` switches the app once per case and then runs the specs on it in the order of their IDs, and a spec's reset doesn't clear Medusa's storefront's own cache. The storefront answers the first prefetch of a missing page with 404 and later ones from that cache with 200, so a prefetched link to a missing page would log an error only in the first spec that shows it. A planted link like that isn't prefetched (`prefetch={false}`), as in medusa-bug-006: its 404 then comes with the click, on every visit (LAB_NOTES, 2026-12-23). Walk a case in each spec as the first visit after a switch, and as a later one. A twin spec (`visual: model`) is listed only under the cases that the roster's `twin_specs` gives it, never under another case that shows in the spec it copies, and its entry counts only in the verified table: detection, the exact-match rate and heal accuracy leave it out (ADR-0022's 2026-12-23 amendment). An idea, a file or a target spec that turns out wrong can change in the planting pull request, in the roster and the manifest together; the family and the split can't. Now that the draw is public, a row's idea changes only for a reason that would hold whichever split the case is in.

An expectation that no check can prove stops its whole spec from compiling, so three kinds need care:

- **A list's order** is proved by a `text_in_target` pattern on the list. The expectation names the items in order.
- **Readable text** is proved by `contrast_min`. The expectation states the ratio, such as 4.5:1.
- **An element's look** is proved by `pixel_diff`, which explore compiles once #369 lands. Four bugs need it: conduit-bug-012, medusa-bug-005, medusa-bug-032 and medusa-bug-033. The check targets an element whose size the bug leaves alone, such as the block around it, because a changed size ends the check without a verdict.

### What the results must say

`harness/scoring.py` judges each finished `aqa run` against its manifest row, and `harness/metrics.py` is where every figure is computed, with its interval, both by TESTING.md §5's definitions. Only the 10-step replay time and the $0 strict replay cost, which have no interval, come from elsewhere: `harness/flake.py` reports them for each app, beside that app's flake (*Flake and replay time*, below), and `results.py write --flake` reads its reports into the results file.

- **Per app.** The two apps differ in size and in how many cases they have, so results are published for each app, beside the total.
- **Repeated runs** are reported with both outcomes. A run is repeated once, and only when it gave no answer (TESTING.md §5, *How a finished run scores*).
- **Pairs with no row and no answer** are listed apart from the off-target findings, and are in neither their count nor their total. A case's manifest entry omits the spec, and neither run of it gave an answer.
- **Detections by an invariant alone** are published separately. Some bugs throw an error while the page still does what the spec expects, so only an invariant can catch them.
- **Specs with cases from both splits.** In Conduit: `update-settings`, `follow-author`, `retag-article`, `delete-comment`, `failed-sign-in`. In Medusa: `filter-products`, `add-to-cart`, `update-cart`, `checkout-shipping`, `guest-checkout`, `declined-card`, `browse-category`, `switch-region`. A runner fix made on a dev case in one of them can also help its test cases.
- **Fourteen specs were reworded before the freeze,** on 2026-12-30, because plans from the clean specs gave no check, or the wrong one, or left it to chance ([ADR-0015](../ADRs/0015-benchmark-design.md)'s #544 amendment). In Medusa: `guest-checkout`, `declined-card`, `checkout-address`, `manage-addresses`, `order-history`, `switch-region`, `product-details`, `browse-category`, `checkout-shipping`, `update-cart`, `filter-products`. In Conduit: `follow-author`, `page-through-articles`, `retag-article`. One `subjects` row of `update-settings-model` was removed too.
  - *Who had seen what:* the wordings follow `REVIEW.md`'s checks, which were there before, and the plans were made with no app, browser or flag. But those who chose them weren't blind. The orchestrator had seen what every test case on all fourteen changes. The two builders who wrote some of the texts had seen planted changes too, on several of these specs. The amendment says who had seen what. Each of the fourteen has a test case.
  - *How sure the plans are:* each final text has at least two plans that are right in the reworded rows. `manage-addresses` has 4 of 5, and 6 of 7 with two earlier plans of the same sentence: the fifth checked expectation 1 on the whole page and named no element. `declined-card` has 2 of 3. Explore refuses both odd plans before its first action. `page-through-articles`, `checkout-shipping` and `filter-products` have 4 of 4, and the other nine 3 of 3.
  - *`manage-addresses` 1 names its pattern,* so its result says nothing about how the tool plans such a claim in plain words.
  - The maintainer hasn't reviewed the wordings.
- **Mechanisms in both splits.** A family keeps one user action's cases together, not one kind of fault, so similar faults sit on both sides. Two pairs are closest, the dev case first: an element stretched over controls (conduit-bug-005 and conduit-bug-014), and text in a gray too light to read (conduit-bug-025 and medusa-bug-027). Both splits also have requests that fail with HTTP 500, TypeErrors thrown after an action worked, TypeErrors that stop one, actions that leave the visitor on a page they should leave, and steps that lead to the wrong page.
- **The test bugs aren't independent.** The 40 of them come from 27 families, and one cause can decide a whole family.
- **Model checks are measured on Conduit only.** Every `visual: model` twin is Conduit's, because every dev visual case is, so the verified table says nothing about Medusa.
- **Heal accuracy leaves out changes our tool correctly ignores.** Every benign case changes something its target specs use, and a plain pass on one counts as a miss.
- **Four dev bugs can't match exactly:** conduit-bug-017, conduit-bug-018, medusa-bug-029 and medusa-bug-034. An exact match needs every check decided, so the exact-match rate on the dev split can reach 16 of 20 at most.
  - *conduit-bug-017 and conduit-bug-018:* `delete-article` expects the home page to stop listing the article, and under these two the reader never reaches the home page. So that check has no list to look in, and ends neither passed nor failed.
  - *medusa-bug-029:* `browse-category` reads the category's heading, its list and the heading's look, and Next.js's own error page takes the place of the whole page. So those three checks end neither passed nor failed.
  - *medusa-bug-034:* `switch-region` reads the product's heading, and the shopper ends on a country's home page, which has none. So that check ends neither passed nor failed.
  - Detection doesn't change, because another check fails under each of the four, and neither does the test split.
- **Seven test bugs can't match exactly:** conduit-bug-022, conduit-bug-023, medusa-bug-006, medusa-bug-013, medusa-bug-020, medusa-bug-028 and medusa-bug-031. No wording avoids it without claiming less.
  - *conduit-bug-022 and conduit-bug-023:* `failed-sign-in` expects its error message to be readable, and there is no message to measure: the form's error list stays empty, or the visitor is already on the home page. So the contrast check ends neither passed nor failed.
  - *medusa-bug-006:* `product-details` reads the heading, the price, the sizes and the look of the first photo, and the shopper ends on a page with no product. So those four checks end neither passed nor failed. Other wording could decide the first three, but a photo can't be compared where there is none.
  - *medusa-bug-013:* `add-to-cart` reads the cart page's list of items, and the shopper ends on the store's page, which has no such list. So that check ends neither passed nor failed. The header's panel is open there and shows the same words, so a check of the whole page would pass.
  - *medusa-bug-020:* `declined-card` expects the button that places the order to be readable, and the shopper ends on the cart's page, which has no such button. So the contrast check ends neither passed nor failed.
  - *medusa-bug-028:* `order-history` reads the order's items and the look of its status, and the customer ends on a page that says the order doesn't exist. So those two checks end neither passed nor failed.
  - *medusa-bug-031:* `search-products` reads the drawer's list of results and the look of one of them, and the drawer never gets a list. So both checks end neither passed nor failed, and only the uncaught error tells.
  - *The ceilings:* the exact-match rate can reach 33 of 40 on the test split, 21 of 26 for Medusa and 12 of 14 for Conduit, at most. Detection doesn't change, because under each of the seven another check fails or an invariant is violated.
- **Three controls our runner couldn't click when the flows were written** stay in them, all Medusa's: the store's sort list, the button that removes an item from the cart, and a country in the menu's list. The sort list's radios are `display: none`, and a click on such a radio stays refused (ADR-0025's #409 amendment). Since #463 a click that is refused on an option's row means the option's label, which is found by its `for` (ADR-0025's #463 amendment). That was tested on a page of our own with rows like the list's, and not on Medusa's. The remove buttons have no name and are the same in every row, so until #434 explore had no way to say which row's it meant. Now it can find one by the row that holds the spec's own words, and a strict replay presses the same one or drifts, but for the cases that SECURITY.md §4 lists (ADR-0025's #434 amendment). That was tested on pages of our own, and not on Medusa's cart. A country sits 17 levels deep in the page, and until #464 the runner refused anything deeper than 16 as if the page repeated it. That limit is gone, and one on the work of the check took its place (ADR-0025's #464 amendment). Nobody has run it on Medusa's own menu yet. The results say whether the runner could click them by then. The product options were one too, until #409 let a click go through a hidden radio's own label. No agent has run on Medusa yet: this comes from its markup, tried with the runner's own code on a copy, or for the countries on the running app.
- **One field our runner couldn't fill** until #458 stays in `manage-addresses`: the empty Postal code field of Medusa's Add address dialog, whose floating label covers its center. A fill now needs four free points of eight around the center, and this label leaves seven (ADR-0025's #458 amendment). That was tested on a page of our own with the same layout, and not on Medusa.

### Flows left out

The 30 specs don't cover everything the apps do. What they leave out, and why:

- **Medusa's product page accordion** (Product Information, Shipping & Returns). Its two buttons have no name and are identical, and they open text that never changes.
- **Medusa's sort by price and price filter.** All four seeded products start at €10, so sorting by price changes nothing and the filter doesn't show. Sorting by title is covered.
- **Medusa's collections, labels and store pagination.** The seeded store has no collections or tags, and its four products fit on one page.
- **Medusa's order transfer, email verification and contact pages.** They need email or a second account, or are fixed text.
- **Other forms of a kind already covered**, left out to keep to 17 Medusa and 13 Conduit specs: Medusa's registration, profile edits, address removal, option filter and language choice; and Conduit's unfavorite, unfollow, Favorited Articles tab and errors on the sign-up and article forms.

## Benchmark run

`run.py` runs one split of an app's cases through `aqa run`'s path and scores it with `harness/scoring.py` (#428; ADR-0015's #428 amendment has the choices and what was turned down). This section holds for both splits. `--split test` also has a guard, which *The test split*, below, describes. It makes a paid model call whenever a run tries to heal, up to `--max-usd` and one call's responses. A full Conduit run is refused until each spec that isn't a twin has a compiled script (#390), so until then name the specs:

```bash
uv run python bench/harness/run.py conduit --split dev --max-usd 5 --out .scratch/<new dir> --case conduit-benign-001 --case conduit-benign-002 --spec post-comment --spec favorite-article
```

That is 6 planned runs, with a worst case of 1.80 USD and an expected limit of 0.60 USD (*Money*, below). Like `aqa run`, it reads the provider key from `ANTHROPIC_API_KEY` and each test secret from its `AQA_SECRET_<NAME>` variable, for Conduit `AQA_SECRET_TEST_PASSWORD` (apps/conduit/README.md has the fixture's password), and for Medusa `AQA_SECRET_MEDUSA_CUSTOMER_PASSWORD` (apps/medusa/README.md, *Seeded data*, says where to find it).

- **Refusals.** Everything is read before the first Docker call and before `--out` exists, so a refusal (exit 2 or 12) changes nothing. Its message names a path, an ID or a variable, and never quotes a file or a value. It refuses:
  - no `ANTHROPIC_API_KEY`, or a command that holds its value anywhere, since the command is kept as you type it. That is checked before anything else, and the message doesn't show the key;
  - no `--split`, or one other than `dev` and `test`;
  - no `--max-usd`, or one that isn't a finite amount, is above 1,000 USD or is less than one run's `heal_model_usd`. The bound of 1,000 USD catches a slip in the typing. It is no permission to spend;
  - a dirty source tree, an `--out` that exists (`--resume` takes one, *Resuming a stopped run*, below), an app with no stack, or an invalid stack variable;
  - a `--case` that isn't a dev case of the app, and a `--spec` that isn't one of its specs or is a twin;
  - a `--rerun-reason` or a `--content-hash` with `--split dev`;
  - an `--overlay` that *Overlays*, below, says is refused, once the app's QA project has loaded and before the named cases and specs are looked up;
  - a selected spec that the pilot's admission refuses (*Pilot acceptance*, below), such as one with no compiled script;
  - on a full run, a case that no result could score, such as a bug whose `expectation_violated` rows are all on twins. The command finds out by scoring a plain pass of every planned pair;
  - a Chromium that doesn't start with its sandbox on. The command starts one to read its version;
  - a test secret that can't be used (exit 12), once nothing else here is wrong. It isn't set or is too short, its value is in another variable too, or Playwright would log it (`DEBUG`, `DEBUGP`). One whose value is the provider key's, or a part of it, is refused as well (*The key*, below).
- **Order.** It builds the images once, then switches to the clean app and to each selected case, in case-ID order. Under each, every selected spec runs once, in spec-ID order. There is one switch for each, and none between specs or for a repeat. Before it switches a case on, it checks that the next run fits the limit and that the source hasn't changed. A dev run never switches a test-split case, and a test run never a dev one.
- **Each run is one `aqa run` of one spec,** with a Playwright driver and a healer of its own, built from the config values that `aqa run` reads. Its record goes where `aqa run` puts it, `apps/<app>/qa/.aqa/runs/`, which git ignores. The records may hold page text and stay private.
- **Twins.** A spec with a `visual: model` expectation never runs, since `aqa run` refuses it. The command finds the twins in the spec files, lists them in the plan, and names them to the scorer, which leaves their rows out. `verified.py` runs them, on its own and under its own limit (*The twins, in verified mode*, below).
- **Narrowing.** `--case` and `--spec`, both repeatable, narrow a dev run. The clean app still runs, for the selected specs. The plan and the report are then marked `partial`, whatever was named, and the report holds each pair's score but no app-level records.
- **The repeat.** A run that gave no answer (TESTING.md §5, *How a finished run scores*) is run once more, after its reset hook like any run. An answered run is never repeated, and both runs are kept. Two unanswered runs on the clean app stop the command before any case is switched on. Under a case it goes on, and the pair is scored.
- **Money.** `--max-usd` is the limit for the whole run, whatever number of commands make it. No run starts, a repeat included, unless the money spent so far plus one whole `heal_model_usd` fits in it, and otherwise the command stops. The run can then be resumed with a larger limit. Two more figures are printed and recorded before the first Docker call, and refuse nothing:
  - *Worst case:* every planned run spends its whole budget. Planned runs are the selected specs × (1 + the selected cases), so repeats aren't in it.
  - *Expected limit:* only the selected pairs with a `drift_consistent` row spend theirs.

  The total can pass `--max-usd` by one call's responses, because a run checks its budget after each response (ADR-0024's #244 amendment). A call that got no response isn't priced, so if the provider bills it, the command can't see it. A limit equal to the expected limit can stop a run early: each run needs a full `heal_model_usd` left, even one that will spend nothing, and a bug that blocks a step also causes a heal.
- **The key** is out of the environment while the command runs, so Docker, git and Playwright's driver never inherit it. It is there only while a model client is being built. The test secrets (`AQA_SECRET_<NAME>`) are another matter: they stay in the environment, so all three do inherit them. That is why a test secret that holds the key's value is refused. Only the secrets that a selected spec uses are looked at, so the key still reaches all three from any other variable, and from a longer secret that contains it. By the time of the refusal, git and the driver have started and inherited the value, and Docker hasn't.
- **Time.** Runs have no time limit, as `aqa run` has none. Ctrl-C stops the command. The run can then be resumed, or `flags.py clean <app>` resets the app.

Everything it writes is under `--out`, but for the run records and, on the test split, the start record. Each file is JSON with `schema_version: 1`, written once, and dollar amounts are strings, as in `costs.jsonl`. A file that the command can't finish, on a full disk for example, is removed, so only a power cut or a kill can leave half of one. No file, and nothing printed, holds a URL, error text or a reason from a run, page text, or more of a heal proposal than whether there was one. The command line and the `--rerun-reason` are kept as you type them.

| File | Written | Holds |
|---|---|---|
| `commands/0001.json` | Before the plan | The first command: its `number`, `command`, the line as typed, quoted for a shell, and `stop`, which is null |
| `commands/NNNN.json` | By each resumed command, before its first Docker call | The same, with `stop` holding the stop that it resumes from, `after_run` and `why` |
| `commands/NNNN.report.json` | By a resumed command, before its first Docker call | The `report.json` of the command `NNNN`, renamed and not changed |
| `plan.json` | Before the first Docker call | The app, split, commit and tree; the cases and specs selected and omitted, with the twins listed apart (`model_checked`); the hashes of the manifest and of each selected spec and script; the healer's `models`; `overlay`, the `name`, `values` (by the config's dotted keys) and `hash` (of the file's bytes) of what was laid over the config, null without one; `perception`, the run's `heal.perception`; the price map's version and the money figures; `machine`, its `os` (system and release), `architecture` and `chromium` (the version), with no host name; `freeze`, what the two committed hash files hold (`split` and `content`), null for one that doesn't exist; and `rerun_reason`, null but on a second run of the test split. Nothing in it is read from a clock |
| `runs/NNNN.started.json` | Once a run has its record, before it acts | The start mark: the run's `number`, `case` (null on the clean app), `spec`, `attempt` (1, or 2 for a repeat) and `run_id` |
| `runs/NNNN.json` | As the run ends, before anything else starts | The receipt: the start mark's fields; what the scorer read of the run (`FinishedRun`'s fields), each null when it refused the run's document or journal; `seconds`; `calls`, each priced response; `repeats`, the number and outcome of the run it repeats; `switch_seconds`, how long the switch just before it took, checks included; and `digest`, the canonical hash of the rest. The receipt of a run that a stop cut short is written by the command that resumes (*Resuming a stopped run*) |
| `report.json` | At the end, or at a stop | The plan's fields, `overlay` and `perception` among them; `runs`, every receipt; `unfinished`, the start mark and `calls` of a run that was under way at a stop; `pairs`, each with its run numbers and score; `scores`, the scorer's records after a completed full run; `spent_usd`; `completed`; `stops`; `source_unchanged`; `switched_back_seconds`; `exit`; `commands`, each command as typed, quoted for a shell; and `ended_at`, in UTC to the second. After a resume it covers the whole run: `runs`, `spent_usd`, `stops` and `commands` hold every command's, the plan's fields are the first command's, and `exit`, `switched_back_seconds` and `ended_at` the last one's |

A pair's score has a `kind`: `bug`, `benign`, `unscored`, `unanswered`, `clean`, or `model_checked` for a switched case's row on a twin. `stops` has one entry for each command that stopped, so `commands[n]` resumed after `stops[n-1]`. Each has `after_run`, the number of the last run that had a receipt at the stop (0 for none), and `why`: `interrupted`, `spend_limit`, `clean_unanswered`, `switch_failed` (a failed image build included), `source_changed`, `unexpected`, which includes evidence that couldn't be written or that the scorer refused, or `no_report`, for a command that ended without a report, as after a kill, a closed terminal or a power cut. A command has one stop, its first: a second Ctrl-C adds none.

| Exit | Meaning |
|---|---|
| 0 | Every planned run ended and was scored, the report is written, the source didn't change and the app is back to clean. A miss is a result, so it doesn't change this |
| 2 | Refused before any Docker call. A resumed command that can't write one of its files ends so too, with `--out` as it was. So does any command whose first line can't be printed, because its stdout is closed, but its files are written by then: resume it. stderr shows our own message, or only the type of an error that isn't ours, since its text can quote input (git may print its own message, naming paths, first) |
| 3 | Stopped short, the source changed or couldn't be read at the end, the switch back to the clean app failed, or the report couldn't be written. After a stop the app is left as it is, and the run can be resumed. Once the report is written, a last line that can't be printed changes nothing |
| 12 | A test secret can't be used, and nothing in exit 2's list was wrong up to then (*The test split* has two refusals that come later). Also found before any Docker call |
| 130 | Interrupted, during a switch included. It wins over 3 |

### Overlays

An ablation is a dev run with one thing changed: in the app's heal config for `run.py`, or the verifier's model for `verified.py` (*The twins, in verified mode*, below). `--overlay NAME` lays one committed file, `overlays/<name>.yaml`, over `apps/<app>/qa/config.yaml` in memory (#393 and #485; ADR-0007's 2026-12-24 amendment on overlays and its 2026-12-25 one have the choices and what was turned down):

```bash
uv run python bench/harness/run.py conduit --split dev --max-usd USD --out .scratch/<new dir> --overlay healer-haiku
uv run python bench/harness/verified.py conduit --max-usd USD --out .scratch/<new dir> --overlay verifier-haiku
```

| Overlay | Its one value | The command that takes it |
|---|---|---|
| `tree-only` | `heal.perception`: `tree_only` | `run.py` |
| `vision-only` | `heal.perception`: `vision_only` | `run.py` |
| `healer-haiku` | `roles.healer.model`: `claude-haiku-4-5` | `run.py` |
| `healer-opus` | `roles.healer.model`: `claude-opus-5-5` | `run.py` |
| `vision-fallback-haiku` | `roles.vision_fallback.model`: `claude-haiku-4-5` | `run.py` |
| `vision-fallback-opus` | `roles.vision_fallback.model`: `claude-opus-5-5` | `run.py` |
| `verifier-haiku` | `roles.verifier.model`: `claude-haiku-4-5` | `verified.py` |
| `verifier-opus` | `roles.verifier.model`: `claude-opus-5-5` | `verified.py` |

- **What a file may set** is a closed list: the four keys in the table, nested as the config nests them. No overlay sets a provider, a fallback, an effort, a budget, a price or another role. All that a file doesn't name stays as the app's config has it.
- **The config file is never written,** and it is read once. So the plan and every run's healer, or its verifier, have the same config, whatever happens to the file meanwhile.
- **The limits don't move.** One run's budget is still the committed `heal_model_usd`, or `verified_model_usd` for `verified.py`, and each command still needs `--max-usd`. Each response is priced at the rates of the model that gave it: those of a `models:` entry in the app's config or, without one, the pinned price map's. Neither app has such an entry and no overlay can add one, so a dearer model reaches both limits in fewer calls.
- **One configuration** of a heal is one `run.py` command for each app, with the same overlay, and then one `results.py write` over their folders. The baseline is the same without the option. Make every run that you want at one commit before the first `write`, since its two new files make the tree dirty. One configuration of the verifier is one `verified.py` command, and `write` puts its report into the baseline's results file by `--verified` (*Results files*, below). So make that run before the baseline's `write` too. *The comparison table*, below, puts the baseline and its ablations side by side, and takes files of one commit alone.
- **The name is shown** in the line that the command prints before the first run (`conduit, dev split, overlay healer-haiku, ...` or `conduit, verified, overlay verifier-haiku, ...`), and it is in the plan, the report and the results file. A `run.py` configuration has a file of its own, with the overlay in its name and at its top. A verifier's overlay is in its own table of the baseline's file.
- **In `run.py` it works with** `--case`, `--spec`, `--root` and `--resume`, and never on the test split, which runs on the committed config alone. `verified.py` has none of these options, and no split to choose.

**Refusals.** Each is exit 2, before the first Docker call, and leaves no `--out`, or a resumed one as it was. None repeats what you typed or what a file holds. In this order:
1. A name other than the eight, an empty one and a path among them. The names are a constant in `harness/overlays.py`, so nothing that you type is ever made into a path.
2. A file that is missing or can't be read, that is a link or behind a linked folder, or that isn't a regular file.
3. A file that isn't an overlay: not UTF-8, refused by the config's own parser (a key twice, an alias, a tag), with any key outside the list or a listed key written flat (`heal.perception: tree_only`), with a value that the config wouldn't take, or with no value at all.
4. A model that its role can't use: not in the price map, another provider's, or without what the role needs.
5. A value that the app's config has already, so that the run would be a baseline by another name.
6. A value that doesn't count in the command's runs. In `run.py`, that is a model for a role that no heal calls under the run's `heal.perception`: the healer's under `vision_only`, for example, and the verifier's under any. In `verified.py`, it is every value but the verifier's model, so it refuses each of the six heal overlays.

The last three hold for each value, so one that counts doesn't excuse one that doesn't. The message names the file and the key.

### Resuming a stopped run

`--resume` goes on with the run that stopped in `--out` (#430). Type the same command again, with the option at its end:

```bash
uv run python bench/harness/run.py conduit --split dev --max-usd 5 --out .scratch/<its dir> --case conduit-benign-001 --case conduit-benign-002 --spec post-comment --spec favorite-article --resume
```

It works on both splits, as often as needed, after a Ctrl-C, an error, the spending limit, a kill, a closed terminal or a power cut. `--max-usd` can differ. `--rerun-reason` can't be given, because the run keeps the reason it has. On the test split, `--content-hash` has to be typed again (*The test split*, below), and may have another length.

- **What is kept.** Every receipt. No run that has one is made again, and nothing that an earlier command wrote is changed or deleted.
- **What runs.** The runs that are missing, in the plan's order. The images are built once, just before the command's first switch. A case whose runs are all there isn't switched on. When no run is missing, the command builds nothing and checks no money: it switches back to the clean app and writes the report.
- **What it prints.** In place of the plan's line, `resumed after run <N>, <spent> USD already spent, stops at --max-usd <limit> USD`.

**What it checks,** in this order and before the first Docker call. The first check that fails is the answer: exit 2, or 12 for a test secret that can't be used. `--out`, the start records and the app are then as they were, and the message names a file, an option, an ID or a field.
1. The provider key and the arguments.
2. On dev, a clean tree. On the test split, the guard's refusals 1 to 9 (*The test split*, below).
3. `--out` is a folder with a `plan.json` that can be read, and no other command is using it. Every command locks its `--out` until it ends. So a run that is still going can't be resumed, and of two commands that resume one `--out` at once, one is refused. A killed command leaves no lock.
4. What every run refuses (*Refusals*, above).
5. The plan built now is the stopped run's, in everything but `max_usd`. So another commit, tree, app, split, selection, manifest, spec, script, model, overlay, perception, price map, run budget, machine, freeze hash or reason is another run. The message names the plan's fields that differ.
6. On the test split, the run has a start record, and it is the app's newest. The records are read once more just before the command writes its first file.
7. `commands/` and `runs/` are plain folders, not links, and the files in them are whole and fit together: numbers with no gap, a receipt for every run but the last, each receipt with its own `digest` and start mark, and stops that never go back.
8. The run that was under way, if one was: its start mark leads to a run record that is still there and is no other run's, and every line of that record's `costs.jsonl` can be read and holds an amount that a run can cost. A record without the file means that no response was priced.
9. The stopped command's `report.json`, if it wrote one: the run didn't complete, and the report says what the files beside it say.
10. The receipts are the runs that the plan has, in its order, and no spec gave no answer twice on the clean app.
11. On the test split, the source didn't change during the run, and `--out` has the app's last runs. The newest run that `--out` knows has a record in `apps/<app>/qa/.aqa/runs/`, and no record there is newer. Before the first run, the time in the start record stands in for that run. A record that is empty is of a run that ended before its first step, and doesn't count. The message names the record.
12. When a run is missing, one more fits in `--max-usd`.

**When it is refused.** Some causes can be put right, such as a variable that isn't set, an argument typed otherwise, a dirty tree, a lock or too low a limit. Put it right and resume. In five cases there is nothing to resume here, and a new start isn't the answer either:
- **The run completed** (check 9). Its runs are all there and its `report.json` is final, whatever its `exit`: give a full run's to `results.py write`. If the app is still on a case, `flags.py clean <app>` puts it back. Only a completed test run with `source_unchanged` false is over, as below.
- **The app was started again after this run** (check 6). The newer start is the one that counts, so resume that one if it stopped.
- **The run has no start record** (check 6), and it was made in this checkout. It never counted, so type its first command again with a new `--out`.
- **The app has a newer run record** (check 11), and this `--out` is a copy. Resume the `--out` that has all of the runs.
- **The run was made in another checkout,** and this `--out` is a copy. Its start record and its run records are there, so resume it there. A new start here would use up another run of the test split. Here the refusal is one of three that read as if the run were over: `no start record is this run's` (check 6), `run_id: its run record can't be read` (check 8), or `missing, and it's the last run's` (check 11).

Otherwise the run is over: on dev, start again with a new `--out`; on the test split, start again with a new `--out` and a `--rerun-reason`.

**Between a stop and its resume, run nothing else on that app:** no `aqa run`, `aqa replay` or `aqa explore`, and no other benchmark command. Its record would be newer than the run's last one, so a test run couldn't go on. Don't delete the app's run records either.

**What it writes** before its first Docker call, in this order: its file in `commands/`, the receipt of the run that was cut short, and the earlier `report.json` under its new name. When one can't be written, the command undoes those before it. A kill between two of them leaves an `--out` that can be resumed.

**The receipt of a run that was cut short** has the run's own number and start mark; `outcome`, which is `stopped_while_running`; no failed check; `complete` false, `settled` true and `proposed` false; null `seconds` and `switch_seconds`; its `calls`, from its run record; and `repeats` when it was a repeat. Nothing else of the run's record is used, not even an answer.

**How it counts.** The factory's orchestrator accepted these rules on 2026-12-24. The maintainer is told of them and hasn't reviewed them. A, B and C say how a figure is counted, and come under the maintainer's permission of 2026-12-23 for such rules (*Similar rules in the rest of M3*, in ADR-0015's #373 amendment). D, E and F are choices about the command, which the orchestrator accepted under the maintainer's general go-ahead of 2026-12-22 to finish M3. ADR-0015's #430 amendment has the reasons, and ADR-0022's those for rule D.
- **A.** A run that was under way at a stop gave no answer, whatever its own record holds. Its pair gets the one repeat that any run without an answer gets, and both are listed.
- **B.** A repeat that was under way at a stop was the pair's last run. A row under a case is then a miss, and a pair with no row is unanswered. On the clean app the run is over.
- **C.** What such a run spent counts in the total and towards `--max-usd`, and not in the median cost of a repair attempt.
- **D.** On the test split only an app's newest start can be resumed.
- **E.** A run that stopped on evidence that the scorer refused can't be resumed.
- **F.** After a stop because the source changed, a test run can't be resumed. A dev run can, and its `source_unchanged` stays false. A stopped report with `source_unchanged` false counts as such a stop, whatever else stopped the command.

**Limits:**
- **On dev, nothing compares `--out` with the app's run records.** An `--out` that lost its last files, in a copy that didn't finish for example, reads as a killed command's. The runs that it lacks are made again, and what they cost isn't counted.
- **On the test split, some changes still pass** and leave no trace in the results file:
  - Two copies of one `--out` both go on when they are resumed before either has made another run, since each has a lock of its own. That gives two reports for one start. So does a copy in another checkout, if it was made before the first run, or if the app's run records were copied with it, as in a copy of the whole checkout or a restored backup.
  - Files changed by hand so that they still fit together: the last runs taken out of `--out` and out of the app's run records; `costs.jsonl` deleted, or cut at the end of a line, after a kill, which hides what the run under way spent; or an older start's `runs/` put into the newest start's `--out` before that has made a run.
  - A clock that was set back, since a run's record is newer by the time in its name.
- When only the last receipt is missing, deleted by hand or lost in a copy together with the stopped report, its start mark reads as a run cut short. Rules A and B apply to it, and the results file lists it as cut short.
- Deleting `report.json` by hand hides why the run stopped, a changed source included. After a kill, a source that changed since the last switch and was changed back isn't seen either.
- Don't press Ctrl-C again once the command is stopping. During the last read of the source, while the report is being made, it reads as a changed source although nothing changed, and that ends a test run. Just after a receipt is written, it can leave a report that disagrees with the files beside it, which ends the run on either split.
- On macOS, a run's own `costs.jsonl` is written with a plain `fsync`, which can leave its last lines in the drive's cache. A power cut can then hide what the run under way spent. The files in `--out` and the start records are forced past that cache (`F_FULLFSYNC`), where the file system can do that.
- A file that a power cut or a kill tore ends the run. So does an update of the operating system or of Chromium between the stop and the resume.
- Each kill can hide the cost of one response, one that wasn't written down yet.
- A spec that was cut short twice on the clean app ends the run. On the test split the way on is then a new start with a reason.
- The images are built again, and nothing compares them with the earlier ones. The stack is new after the switch.
- A resumed run equals one that never stopped in its plan, its earlier receipts and its order and, with a scripted healer, in its scores. A pair that needed its repeat anyway can differ. Money, times, later run numbers and a real model's answers aren't equal.

### The test split

`--split test` runs an app's test cases the same way, behind a guard (`harness/starts.py`; ADR-0022's #374, #449, #457 and #540 amendments have the reasons). The test split is meant to run once for each app and manifest version.

**What the guard refuses.** Each refusal is exit 2, before the first Docker call, and leaves no `--out` and no start record. A refused resume leaves both as they were. It says `--split test:` and names a path, a ref, a stash entry, a worktree, an app or an option. The path of a file in `results/starts/` and the name of a branch or a tag are in quotes, with escapes, unless they have only ASCII letters, digits, `.`, `_`, `-` and `/`. Refusal 6 prints a path as it is. In this order:
1. Code from another checkout, or a copy of it. The harness, `aqa_runner` and `aqa_core` that run have to be the ones of the checkout whose commit the report names. So `--root` can't name another checkout, and the Python environment can't belong to one. The script you start has to be that checkout's `bench/harness/run.py`, and each harness module it loads has to come from its own file there.
2. An absolute path in `--out`, `--root` or the script's own path, because the command line is published as you type it.
3. `--case` or `--spec`: the test split runs whole. Then `--overlay`, whatever its name, an empty or unknown one included: the test split runs on the committed config alone (*Overlays*, above). Last, no `--content-hash`, or one that isn't 12 to 64 characters, each of them `0` to `9` or `a` to `f`.
4. A dirty tree. As on dev, untracked files count and `--out` doesn't. One thing more is left out: an untracked start record of a run at the commit that is checked out, byte for byte as the command writes it. So one app's record doesn't stop the other's run, and it can appear while the other runs. Any other file or change in `results/starts/` makes the tree dirty. An `--out` that holds that folder or is inside it is refused too, however it is spelled.
5. A start record that Git or another worktree has, or may have, and this checkout doesn't, whichever app you ask for:
   - one in `HEAD` that is gone from the disk;
   - one that a branch, a remote-tracking branch or a tag has and `HEAD` doesn't. Merge that ref first;
   - one in a stash entry that isn't on disk here, byte for byte, whether it was tracked, staged, untracked or ignored. Bring it back with the command in the message, `git stash apply stash@{N}`. A record that was staged comes back staged, which makes the tree dirty until you unstage it (`git restore --staged <path>`). The entry can stay. The guard reads every object as it was stored. So when `git stash apply` calls the entry "not a stash-like commit", first take away what `git replace` put in its place (`git replace -d <commit>`);
   - one in another worktree of this repository that isn't on disk here, byte for byte. Copy it here when both checkouts are at one commit, or else commit it there and merge it. A `bench/results/starts/` there that can't be read as a plain folder, or a file in it that can't be read, is refused too. So is any other file in it, such as a `.DS_Store`. The message says that this file can be deleted there, unless it has a start record's name or holds a whole one;
   - a file of a branch, a remote-tracking branch or a tag that Git can't read, such as one that a power cut left empty, since a record there would go unseen. The message is `<ref>: this file isn't a ref that Git can read, so put it right first (bench/README.md says how)`. When the damaged branch is the one that is checked out, it is `CalledProcessError`, after Git's `ambiguous argument 'HEAD'`, and the way out is the same. In the main checkout, in this order:
     1. **Look, before you delete anything:** do step 9 of *Repairing the stash list*, below, with a folder that you make under `.scratch/` as `<copy>`.
     2. **Delete** the file `.git/<ref>`.
     3. **Put the ref back.** For a branch, type `git update-ref <ref> <commit>`, with the commit in the second column of the last line of `.git/logs/<ref>`. When that line has none, put nothing back. In a checkout that was on the branch, then type `git symbolic-ref HEAD refs/heads/main`, which takes it to `main` and changes no file. (`git checkout main` can refuse, which is safe.) The log can have lost lines too, so later commits may be on no branch then, but `git log --reflog` or `git fsck` still names them. For the other two, type `git fetch --tags`, which brings a tag back only if it was pushed.
     4. **Commit** the records under `bench/results/starts` that step 9 brought back or that are staged, since Git refuses to merge a branch over them otherwise. Do it on a branch, not on a detached `HEAD`, and commit nothing else: the index can still hold the lost branch's other changes.

     Any other file among the refs, such as a leftover `.lock`, a `.DS_Store` or an `origin/HEAD` whose branch is gone, can be deleted. Look into it first: when it holds a commit, as a branch's file that a sync tool renamed does, give that commit a branch;
   - a stash list that Git can't read whole, whatever its entries hold, since a record in the lost part would go unseen. The message is `refs/stash: Git can't read all of its entries`. When the newest entry's own commit is missing, it is `CalledProcessError`, after Git's `missing object`. Stash nothing more, because a new entry can hide the damage, and follow *Repairing the stash list*, below.

   Apart from what can't be read and any other file in that folder, a stash or a worktree without such a record refuses nothing, and neither does a `*.partial` file in one.
6. What a clean `git status` can hide: a file marked `skip-worktree` or `assume-unchanged`, an `--out` in place of a path that Git tracks, or a hash file that isn't committed.
7. A split hash that is missing, or that isn't the manifest's.
8. A content hash that is missing, or that isn't what `freeze.py` computes now. Then a `--content-hash` that isn't the start of it. The message is the one that refusal 3 has for this option, and shows neither the hash nor what you typed.
9. An app with no test case.
10. An app that ran before, with no `--rerun-reason`. The reason is 1 to 200 printable characters on one line, with no space at either end. It is refused on a first run.
    - `--resume` starts no run, so a stricter check takes this one's place: the plan built now must have a start record here, and it must be the app's newest. The run goes on under that record, with the reason it has. No record is written, and it stays one run.

What every run refuses comes next, except a missing key, which is found first of all. Two refusals need the finished plan, so they come last, after an unusable secret's exit 12: a reason that an earlier run from the same source already gave, and a start record that another command put in place first.

**Repairing the stash list.** Git keeps the list in two files of the main checkout: `.git/refs/stash` names the newest entry, and its log, `.git/logs/refs/stash`, has a line for each. A power cut can damage either. These steps keep every entry that Git can still find, and `RepairTests` in `harness/test_starts.py` runs their commands on damaged lists. Type them in the main checkout, in one shell and in this order. `<copy>` is a new folder, such as `.scratch/stash-1`. An error that says there is no such file is fine, since some of the files may be gone.
1. **Hold still.** Stash nothing, start no benchmark run and run no `git gc` until step 9 is done. Until then, type no Git command but those below, since some start a `gc` themselves (`git fetch` and `git commit` do). A `gc` can delete a lost entry for good, and in between the guard can pass while a record is missing. No step uses `git stash clear`, `git stash pop`, `git stash drop` or `git update-ref -d`, because each of them deletes entries.
2. **Copy** the files, whichever there are. The first line is for the later steps. When an error names `<copy>`, that was mistyped: type the line again.
   ```bash
   export LC_ALL=C
   mkdir -p .scratch && mkdir <copy>
   cp .git/refs/stash <copy>/ref
   cp .git/logs/refs/stash <copy>/log
   cp .git/packed-refs <copy>/packed-refs
   cp -R bench/results/starts <copy>/starts
   ```
3. **Clean the log,** if there is one. The first command shows the lines that Git can't read, such as one of NULs or a last one cut short. The second writes the log again without them, from the copy. It keeps a line that was cut short only in its message, and gives it its newline back. If the second says that there is no such file, `<copy>` was mistyped and the log is empty now: type it again.
   ```bash
   grep -avE '^[0-9a-f]{40} [0-9a-f]{40} [^>]*> [0-9]+ [+-][0-9]{4}' <copy>/log | cat -v
   grep -aE '^[0-9a-f]{40} [0-9a-f]{40} [^>]*> [0-9]+ [+-][0-9]{4}' <copy>/log > .git/logs/refs/stash
   ```
4. **Note what may be lost:** the commits that these commands print, in this order:
   - the commit that `refs/stash` names, when that is an entry. If it isn't, this prints an error or nothing:
     ```bash
     git rev-list --no-walk --min-parents=2 refs/stash
     ```
   - each commit in the first column of the log that no second column has, zeros aside:
     ```bash
     awk '{old[$1]; new[$2]} END {for (id in old) if (!(id in new) && id !~ /^0+$/) print id}' .git/logs/refs/stash
     ```
   - each commit that nothing leads to and that a stash made, oldest first, with its date and subject:
     ```bash
     git fsck --no-progress | sed -n 's/^dangling commit //p' | git log --reverse --no-walk --stdin --format='%H %cI %s' | grep -aE '^[^ ]+ [^ ]+ (WIP on|On|untracked files on|index on) ' | cat -v
     ```
     `WIP on` and `On` are entries. Some may have been dropped on purpose. The two can't be told apart, and an entry too many does no harm.

     `untracked files on` and `index on` are what is left of an entry whose own commit is missing, whatever else `git fsck` says. Don't note one of these, but bring back every start record in it that isn't here, byte for byte. The first command lists its records. The third prints nothing when a record is here. When it prints anything, type the last two, which keep another file of that name in `<copy>`. If that one is a whole record too, the app was started twice and the guard sees one of the two, so keep both:
     ```bash
     git ls-tree -r --name-only <commit> bench/results/starts/
     mkdir -p bench/results/starts
     git show <commit>:<path> | cmp - <path>
     mv <path> <copy>/
     git show <commit>:<path> > <path>
     ```

   When `git fsck` stops at an object, or says `invalid reflog entry` or `invalid sha1 pointer` with a commit, follow *An entry whose own commit is missing*, below. `invalid sha1 pointer` with nothing but zeros is only the broken ref.
5. **Check that each noted commit can be stored:** it can be read, and it has a second parent. This prints it when both hold. Leave out one that it doesn't print, since that is no entry. `bad object` means a missing commit (below).
   ```bash
   git -c core.commitGraph=false rev-list --no-walk --min-parents=2 <commit>
   ```
6. **When no commit is left,** note the one in the second column of the log's last line. When the log has no line either, Git can find no entry any more, and step 7 only deletes.
   ```bash
   tail -n 1 .git/logs/refs/stash | cut -d ' ' -f 2
   ```
7. **Only then delete the ref,** which is the file `.git/refs/stash`, the line in `.git/packed-refs` that ends with `refs/stash`, or both. At once store each commit that is left, the ref's own first, so that it is back whatever stops you next. `sed` leaves the old file as `.git/packed-refs.bak`. When `git stash store` says that `.git/refs/stash.lock` exists, a power cut left that file: delete it, and store the commit again.
   ```bash
   rm .git/refs/stash
   sed -i.bak '/ refs\/stash$/d' .git/packed-refs
   git stash store <commit>
   ```
8. **Check the result.** The first command has to list every commit that you stored and every one that the second prints. If it doesn't, or if anything stopped you on the way, begin again at step 1 with a new `<copy>`: `git fsck` then names what the ref and the log no longer do.
   ```bash
   git rev-list -g refs/stash
   cut -d ' ' -f 2 .git/logs/refs/stash
   ```
9. **Look for missing records.** The first command prints the ID of each record that Git still has. `git hash-object bench/results/starts/*.json` prints those here. For any other, the second shows the record, whose `manifest`, `app` and `number` give `<path>`, such as `bench/results/starts/v1.conduit.1.json`. The third puts it there, unless that name is taken. The last prints nothing when that worked. Otherwise the app was started twice: keep both, this one as `<copy>/<id>`.
   ```bash
   git cat-file --batch-all-objects --batch-check='%(objecttype) %(objectsize) %(objectname)' | awk '$1 == "blob" && $2 < 4000 {print $3}' | while read -r id; do git cat-file blob "$id" | grep -q '^  "started_at": "' && echo "$id"; done
   git cat-file blob <id> | tee <copy>/<id>
   mkdir -p bench/results/starts && cp -n <copy>/<id> <path>
   cmp <copy>/<id> <path>
   ```
   After an entry was lost for good, a passing guard doesn't prove that the app never ran.

From then on, give `git stash apply` a commit from that first list, and never use `git stash pop` or `git stash drop` with `stash@{N}`: it can show one entry and delete another. The guard's `stash@{N}` is line N of the list, counted from 0.

*An entry whose own commit is missing.* Get the object `.git/objects/<first two digits>/<the rest>` back from a copy of the repository, such as a backup, and type step 4's commands again. A clone has no stash. When no copy has it, the entry is lost, but its untracked files and its index are commits of their own, so step 4 can still find a start record in them, and step 9 when those are missing too:
- An object file that is empty stops `git fsck`, which then names it. Move it out of the way. `<object>` is its place below `.git/objects/`:
  ```bash
  mv .git/objects/<object> <copy>/
  ```
- Take the entry's own line out of the log, if it is there, and type step 4's commands again:
  ```bash
  sed '/^[0-9a-f]* <commit> /d' .git/logs/refs/stash > <copy>/left && cp <copy>/left .git/logs/refs/stash
  ```
  They can go on naming the commit, because `refs/stash` or the log's next line still does. That is no entry any more, so go on, and leave it out at step 5.

**A start record** is `results/starts/v1.<app>.<n>.json`, with `n` counted from 1 for each app. It holds `schema_version`, `app`, `manifest`, `number`, `commit`, `plan` (the plan's hash), `reason` (null on a first run) and `started_at`. From the moment it is in place, the run counts, finished or not. The guard reads every record, committed or not. It refuses the whole folder when a file in it isn't a record, or when an app's numbers have a gap, which is what a deleted record leaves. A `*.partial` file is a record that never got into place. Git ignores it, and so does the guard.

**The content hash in the command.** Each `--split test` command of the steps below needs `--content-hash`, a resumed one too. It says which frozen benchmark you mean, so that a dev command with one word changed can't start the test split. The value stands in `manifest.v1.content.sha256`: open the file, read the hash there, and type its first 12 characters or more. The value is no secret, and it is published with the command. A script, an alias or a `$(…)` that fills it in takes the protection away.

**Steps.**
1. Run `git fetch`, so that the guard sees the records on GitHub. In the checkout of the frozen commit that the runs start from, run `uv sync --locked` before the first app. It installs what `uv.lock` names and removes any other package. Check each stack with `flags.py clean <app>`, since a run counts even if Docker then fails. Start each app from the root of that checkout, in turn or at once from two shells. The two apps can't run from two worktrees, since each would lack the other's record. Start each run with `uv run`, as above, never with the environment's Python directly or with `--no-sync`. Put `--out` under `.scratch/`, which git ignores, so that neither run makes the other's tree dirty.
2. Until step 4 has committed the records, commit nothing, stash nothing, and let nothing into the tree but what these steps write. That holds during the flake runs of step 3 too. Resume a run that stopped (*Resuming a stopped run*, above) first, before anything is committed or stashed: after a commit, even of the start records alone, it can't go on. A new commit makes an uncommitted record one of another commit, which makes the tree dirty. `git stash -u` takes the first app's record off the disk, which stops the second app.
3. Make each app's flake run at the same commit first, one after the other (*Flake and replay time*, below). Then run `results.py write` with both folders and both `--flake` folders.
4. Commit the start records, the JSON and the Markdown together, on a branch. The checkout of the frozen commit can be on a detached `HEAD`, and the guard doesn't find a commit that no branch or tag has.

**What the guard can't see:**
- a run in another clone, until its record is pushed and fetched here. Two first runs of one app have records of the same name, so Git reports a conflict when they meet. It reports none when both clones hold the same record, as after a copy of the whole checkout;
- a record in a worktree whose path isn't there when the guard looks, such as one on a disk that isn't mounted, or in one that Git has lost track of, so that `git worktree list` no longer has it, or has it at another path. Two worktrees that start one app at the same moment don't see each other either, since a record's name is taken in one checkout only;
- a stash entry that was dropped or, once the reflogs were expired (`git reflog expire`) or the stash's log was deleted, any entry but the newest;
- what `git rebase --autostash` or `git merge --autostash` put away, until the rebase or the merge ends;
- a stash entry that a power cut lost so that neither `refs/stash` nor its log names it any more. There is no `refs/stash` and the log is empty or gone, or the log alone was emptied, which leaves only the newest entry, or the ref is back at an older entry in `packed-refs` and the log lost its newest line whole. Nothing that is left tells such an entry from one that was dropped. Until Git clears it away, steps 4 and 9 of the repair find what is left of it;
- damage to the stash list that a newer stash has covered: two lines of the log that ran into one, or a newest line that was lost;
- a whole line that was taken out of the stash's log by hand, or a graft file (`.git/info/grafts`) or a `.git/shallow` that was written by hand;
- a branch, a remote-tracking branch or a tag that was lost whole, because its file is gone, or `packed-refs` was emptied or has zeros in it. Git then leaves it out, or lists it at an older commit from `packed-refs`, and gives no warning;
- a start record of a damaged branch or tag that was put right without refusal 5's look, when its log had lost the commit too. The look finds every record but one whose own object was lost, and that one is lost here;
- damaged refs in a repository with Git's `reftable` format, which keeps them in other files;
- a start record that was committed on a detached `HEAD` and that no branch, remote-tracking branch or tag has, once another commit is checked out;
- a record edited or deleted by hand before it is committed, or deleted by a commit that every branch has;
- some copies of a stopped run's `--out`, and some changes to one by hand (*Resuming a stopped run*, above, *Limits*);
- installed packages, which it doesn't judge. That is what `uv sync --locked` is for, and even that doesn't notice an installed file that was edited in place. The report names the Chromium version and no package version, and the published command doesn't show which Python ran it;
- a harness module that is loaded after the check, or one whose name no file in `bench/harness` has. `aqa_runner` and `aqa_core` are judged by their folder, so a single module inside them that came from elsewhere isn't seen;
- a file that Git ignores inside an app's folder, such as a `.env` in its build context, which the image can take in.

`results.py write` reads the start records of its own checkout only.

## Results files

`results.py write` turns the `report.json` of finished runs, one for each app, into `results/<date>-<sha>-<split>.json` and a Markdown table beside it. `<date>` is the UTC date on which the last of the runs ended, never today's, and `<sha>` is the commit's first 12 digits, so the same reports always give the same name. An ablation's files have the overlay's name after the split, as in `<date>-<sha>-dev-healer-haiku.json`, so they never take the place of the baseline's. It starts no Docker, no browser and no model, and `metrics.py` computes every figure. When a report has an overlay, it reads that overlay's file from Git, at the report's commit, and nothing else from there. ADR-0015's #374 amendment has the choices and what was turned down.

The Markdown is made from the JSON alone. `results.py table` writes it again, over the one that is there. No option replaces a JSON file: when the JSON or the Markdown exists, `write` refuses. On dev, a file can lack an app that has dev cases, and then says so at the top. On the test split it can't. The Markdown of an ablation says at the top that it isn't the baseline, which overlay its benchmark runs had, and what that sets. With verified reports, the Markdown has a section of their own, *The verified tables*, and the list of the rows on twins points to it.

**Flake reports.** `--flake` takes the `--out` of a finished `flake.py` run (*Flake and replay time*, below), and is given once for each app (#454; ADR-0015's #454 amendment has the choices). With them the file also has flake, the replay times and the strict replay cost.
- Give none, or exactly one for each app that the file holds. A figure over some of the apps would read as the whole.
- Give them at the one `write`. The file's name and date come from the split runs alone, even when a flake run ended on a later day, and `write` refuses a name that exists.
- Make the flake runs before that `write`, since its two new files make the tree dirty.
- Every figure is computed again from the reports' plans and receipts. A report's own `figures` are compared with that, and never copied.
- An ablation's file can have them too. `flake.py` takes no overlay, since a strict replay calls no model and nothing that an overlay sets could change it.

**Verified reports.** `--verified` takes the `--out` of a finished `verified.py` run (*The twins, in verified mode*, below), and can be given more than once (#486; ADR-0015's #486 amendment has the choices). Each gives the file one table, with its three figures, its runs and its own cost.
- Only the file of a dev baseline takes them. An ablation changes how a heal is made, and a verified replay heals nothing. The test split has no case of a twin.
- Give at most one for each app and each verifier: the config's own, `verifier-haiku` and `verifier-opus`. None of them needs another or a flake report, and an app needs none. An app that has one needs a split run in the file.
- Make them at the split run's commit, and give them at the one `write`, as with flake reports. The file's name and date still come from the split runs alone.
- Every figure and amount is computed again from the receipts. The report's own `pairs`, `table` and `spent_usd` are compared with that, and never copied.
- The cost stays in its table. It is added to no other amount: not to what a run spent, to the median cost of a repair attempt or to the strict replay cost. `write` and `table` both refuse a file with a verified table beside a strict replay cost that isn't 0 USD, or beside one with a model client built.

| Key | Holds |
|---|---|
| `schema_version` | 1 |
| `date`, `split`, `commit` | As in the file's name, the commit in full |
| `manifest`, `freeze` | The manifest's `version` and `hash`, and what the two hash files held (`split`, `content`) |
| `overlay` | What was laid over every app's config, as in the reports (`name`, `values`, `hash`), null in a baseline |
| `apps` | `given`, the apps in this file, and `missing`, those with cases in the split that aren't |
| `runs` | For each app: `commands`, `machine`, `models`, `perception`, `price_map`, `hashes`, `spent_usd`, `source_unchanged` (the clean-tree flag), `stops`, `exit` and `ended_at`, as in its report, where `commands[n]` resumed after `stops[n-1]`; `cases` (`bugs` and `benign`) and `specs`, how many ran; `stopped_runs`, each run that a stop cut short, with its `run`, `case`, `spec` and `spent_usd`; and `start`, its start record's number, null on dev |
| `starts` | On the test split, every start record for this manifest version, whole, so a run that stopped or was repeated shows. On dev, null |
| `figures` | `total` and `by_app`: `detected`, `exact_match`, `invariants_only`, `heal_accuracy`, `false_positives`, `off_target` and `median_heal_cost`. `by_category`: the first three for each of the six categories. `median_heal_cost` leaves out the runs that a stop cut short. `flake`, `replay_time` and `strict_replay_cost` come from the flake reports, and without any each says "not measured" and `No flake report was given`:<br>`flake` has `pooled` and `incidence`, over the specs of every app together, and `broken` and `flaky`, lists of `app` and `spec`.<br>`replay_time` has `specs`, one entry for each designated spec: `app`, `spec`, `steps`, `ten_steps`, and `cold` and `back_to_back` apart. Each of these two has `samples`, `passed`, `outcomes`, and the `median` and the `slowest` of `seconds` and of `wall_seconds`.<br>`strict_replay_cost` has `usd` ("0"), `clients_built` (0) and `replays`, how many ran under the watch |
| `flake_runs` | There only with flake reports. For each app: its flake run's `commands`, `machine` and `ended_at`, as in its report |
| `verified` | The checks that a model makes, and their own cost. Without a verified report it says "not measured" and `No verified report was given`. With them it has `tables`, one for each report, by app and then by the overlay's name, the one without an overlay first:<br>`app`; `model`, the verifier's `provider`, `model`, `effort` and `fallback`, as resolved; and `overlay` (`name`, `values`, `hash`), null without one.<br>`runs`, each with its `run`, `case`, `spec`, `outcome` and `cost_usd`.<br>`detected`, `exact_match` and `false_positives`, as in `figures`, and `cost_usd`, what every priced response cost.<br>`command`, `machine` and `ended_at`, and `notes`, the four fixed sentences of every such report |
| `pairs` | Every pair, with its app, its run numbers and its score, as in the report |
| `misses` | `bugs_not_detected`, `bugs_not_matched_exactly`, `changes_not_repaired`, `clean_app_findings` and `off_target_findings`. Each entry has `app`, `case`, `spec` and `run`; `expected`, the manifest row (null when there is none); and `given`, what the scored run said |
| `repeated`, `unanswered`, `model_checked` | Listed apart: pairs run twice, with both `runs` and `outcomes`, where a run that a stop cut short is `stopped_while_running`; pairs with no row and no answer; and rows on twins. The last two are in no figure |

**Not measured.** Each figure has `measured`. When it is true, the rest is what `metrics.py` returned: a rate with its interval and that interval's `method`, `sidedness`, `level` and `assumption`, a plain count, or a median with its `seed` and `resamples`. When it is false, the only other key is `reason`, a fixed sentence, and the Markdown prints "not measured" and the reason. So nothing that wasn't measured can be read as a zero. With flake reports, a rate says so when no spec passed even once, and a time when none of its samples passed. The Markdown shows a time to a tenth of a second, as `aqa replay` does, and the JSON has it whole.

**Refusals.** Exit 2, with nothing written, and a message that names a file, an app or a field and never a value:
- a report that is missing, unreadable or badly shaped, or that is partial or didn't complete. One without `overlay` or `perception` is badly shaped, and so is one whose overlay sets a key outside the closed list;
- a receipt that its `digest` doesn't match, or `pairs` or `scores` that aren't what `scoring.py` gives for the receipts;
- reports that differ in commit, split, manifest hash, freeze hashes or overlay (its name, its values or its hash, or one with an overlay and one without), or an app given twice;
- a manifest that isn't the one the runs were made with, or a report without all of its app's cases and pairs;
- once all of the rest is right, a report whose own account doesn't add up: `runs` that aren't numbered from 1 up; `commands` that aren't one more than `stops`; an `after_run` that goes down or is no run's number; a run cut short where no command stopped; `source_unchanged` true beside a `source_changed` stop; a `spent_usd` that isn't the sum of the receipts' calls; an `overlay` with a value that the report's own `perception` and `models` don't have; or `models` whose roles aren't exactly the ones that its `perception` calls;
- after that, a call in a receipt that the report's `models` don't make: one of another mode than `heal`, of a role that isn't among them, or of another provider or model than that role's. A call by the role's fallback passes only right after a refusal by the role's own model in the same receipt, since the tool makes one in no other way;
- and an `overlay` that isn't its committed file. Its name has to be one of the eight, and its values and its hash those of `overlays/<name>.yaml` as Git has it at the report's commit. A commit that this repository doesn't have is refused here too. That catches a name typed over another overlay's values, and a run made with an edited file that Git was told not to show (`skip-worktree`);
- on the test split, also: an `overlay` that isn't null, `source_unchanged` false, no start record for the report's plan, a `results/starts/` that the guard would refuse, or an app with test cases or a start record and no report;
- a name that exists;
- with `--flake`, once the split runs' reports are right:
  - a flake report that is missing, unreadable or badly shaped, or a split run's folder in its place. A flake run's folder in place of a split run's is refused too;
  - one that is diagnostic, that stopped, didn't complete or didn't exit 0, that has more or fewer commands than one, whose source changed, or in which anything asked for a model client;
  - two flake reports of one app, one of an app with no split run here, or an app without one beside an app that has one;
  - a `commit`, a `tree` or `hashes` other than those of the app's split run. Only the hashes show a script that was edited where Git doesn't look (`skip-worktree`);
  - `specs` or `ten_step_specs` that aren't exactly the roster's for the app, each once and in ID order. The roster is read from the checkout, as the manifest is. When it doesn't load, the message is the error's type alone;
  - a receipt that its `digest` doesn't match, or one with an unknown outcome, a `clients_built` that isn't the integer 0, or a time that is negative or not finite;
  - a `repeat` other than 20 or a `timing_samples` other than 5, and rounds that aren't each there once and in order;
  - `figures` that aren't what the plan and the receipts give;
- with `--verified`, once the split runs' and the flake reports are right:
  - a verified report that is missing, unreadable or badly shaped, or the folder of a split run or a flake run in its place. A verified run's folder in place of either is refused too;
  - any, for a file of the test split or of an ablation;
  - one of an app with no split run here, or two of one app and one verifier;
  - one that stopped, didn't complete or didn't exit 0, that has more or fewer commands than one, whose source changed, that has a call without a priced response (`unpriced`), or whose `notes` aren't the four;
  - a checkout whose twins break the twin rule (*The twins, in verified mode*, below), or an app without a twin. The roster is read as for `--flake`;
  - a `commit`, a `tree` or a manifest hash other than those of the app's split run;
  - `specs` that aren't exactly the roster's twins for the app, `cases` that aren't exactly their dev cases, or `runs` that aren't numbered from 1 up or aren't each twin on the clean app and under its own cases;
  - a receipt that its `digest` doesn't match, or `pairs`, a `table` or a `spent_usd` that aren't what the receipts give;
  - a call of another role than `verifier`, of another mode than `verified`, or of another provider or model than the report's verifier. A call by its fallback passes only right after a refusal by its own model, as above;
  - an `overlay` that sets anything but the verifier's model, that sets another model than the report's own, or that isn't its committed file, as above.

`table` reads the JSON alone. It refuses, and leaves the Markdown as it was, when that isn't a results file, or when its `date`, `commit`, `split` and overlay's name don't make a name of the shape above. It asks for the shape alone, not for one of the eight names.

**What it can't see in a split run's report, or in a verified one.** These checks catch an accident or a careless edit as well, and nothing here proves that a report wasn't edited by hand.
- **A digest covers one receipt,** and not the report around it.
- **An ablation's report that was edited so that `overlay` is null is published as a baseline.** When that alone was edited, its *Models* and *Command* lines still show the truth. When `perception` and `models` were edited too (another `perception`, below), only its *Command* line does, and `comparison.py` doesn't print that. A verified report whose `overlay` alone was edited to null has its table where the config's own verifier goes, still with the model and the command that it had.
- **On the dev split, `commit`, `tree`, `source_unchanged` and the hashes of the specs and the scripts are the report's own word.** Git isn't asked about the commit of a report without an overlay. Of an ablation's commit, it is asked for the overlay's file and nothing else. The comparison's rule of one commit (*The comparison table*, below) rests on these fields.
- **`models` is held to the calls, and in a split run's report to `perception` too.** A role that no run called can have any model there, a fallback that no run called can be any model too, and no call says which `effort` it had.
- **On the dev split, a report passes under another `perception` once `models` was edited to have exactly its roles,** and `overlay` to match, unless a run called a role that `models` then lacks. It works both ways:
  - A `hybrid` report passes as `tree-only` or `vision-only` only when no run called the role that was deleted.
  - A `tree-only` or `vision-only` report passes as a `hybrid` configuration whatever its runs called, since only a role was added: as the baseline, or as an ablation that changes the added role's model.
- **`machine`, `commands` and `ended_at` are the report's own word.** Any value of the right shape will do.
- **Of a verified report's `hashes`, only the manifest's is compared.** No other report has the twins' specs and scripts, so an edited twin script that Git was told not to show isn't seen here. `verified.py` refuses to start on one.
- **With the digests computed again,** a receipt can hold any ending that a run can have, any model and any cost, as long as the rest of the report follows from it.
- **A receipt doesn't say which command it came from.** The receipts of two verified runs of the same source can be mixed by hand, with the rest of the report to match, and `write` can't tell. A verified report with an overlay, and a copy of it that was edited so that `overlay` is null, are taken as two runs, so the file lists one run's cost twice. Nothing adds the two up.
- **Nobody counts how often a verified run was made,** and its table says so.

**What it can't see in a flake report.** The checks catch an accident: a folder of another commit or another command, one given twice, a run that wasn't a full one, or a careless edit. Nothing here proves that a report wasn't edited by hand.
- **A digest covers one receipt.** It covers neither the report around it nor the run that it came from. So every field outside the receipts is the report's own word: `commit`, `tree`, `hashes`, `diagnostic`, `completed`, `stops`, `source_unchanged`, `exit` and `clients_built` as much as `steps`, `machine`, `commands` and `ended_at`. The first nine have to say the right thing. Any value of the right shape will do for `machine`, `commands` and `ended_at`, while `steps` can be changed only with `figures` to match.
- **These get past with every receipt's digest as `flake.py` wrote it:**
  - a report of an earlier commit, with the split run's `commit`, `tree` and `hashes` copied in. Its `figures` stay as they were;
  - a failed replay's receipt replaced by one of the same kind, spec and round from another flake run, with `figures` to match;
  - a run that stopped, with the receipts it lacks taken from another flake run, the fields that say so changed, and `figures` filled in;
  - a full-size diagnostic, a run whose source changed, or one that was interrupted after its last replay, with the fields that say so changed and `figures` filled in.
- **With the digests and `figures` computed again,** a receipt can hold any ending that a replay can have, and any time that isn't negative.
- **No start record holds a flake report,** on the test split either. There, a split run's `commit`, `tree` and `hashes` have to be the ones that its start record was made with.
- **`hashes` covers the manifest, the specs and the compiled scripts alone.** An edit that Git doesn't show, to any other file, isn't seen here. `flake.py` refuses such an edit when it starts, and `run.py` does so on the test split alone.
- **Nobody counts how often a flake run was made,** and the Markdown says so.

Exit 0 means that both files are written.

### The comparison table

`comparison.py` puts a dev baseline and its ablations side by side in one Markdown file, `results/comparison-<sha>.md`, where `<sha>` is the first 12 digits of the runs' commit (#509; ADR-0015's #509 amendment has the counting rules and what was turned down):

```bash
uv run python bench/harness/comparison.py bench/results/<name>.json [bench/results/<name>.json ...] [--root DIR]
```

- **It reads** the results files that you name, as Git has them at `HEAD` and never from the disk, so commit them first. Type each as its place from the repository's root, `bench/results/<name>.json`, with a name of the shape that `write` gives. The order doesn't matter. It starts no Docker, no browser and no model, and the one program that it runs is `git`.
- **It works out nothing.** Every figure in the rows is one that a file holds in `figures.total`, printed as that file's own Markdown prints it, or "not measured" with the file's reason. There is no difference between two rows, no ranking, no best row and no default.
- **It writes** the Markdown alone, over one that is there. The same files always give the same bytes. At the top it says that these are development numbers, and it has the command and the runs' commit.
- **Two tables have the same rows,** the baseline first and then the ablations by name. The first has what each overlay sets and the seven figures, the median model cost of a repair attempt among them. The second has the perception, the models and the file of each. Below them is how the intervals were computed.
- **The verified tables stand apart,** below: one line for each table in the baseline's `verified`, with its own cost, which is added to nothing.

**In what order to work.** Every file has to be of one commit, and a file that `write` leaves is a change that Git sees. So make the runs of the baseline and of every ablation first, all at one commit, before the first `write` in that checkout, or make them in a second worktree of that commit. Then `write` each file, commit them all, and compare. When the tool changes after the baseline's runs, the ablations need a baseline of their own commit.

**Refusals.** Exit 2, with nothing written, and a message that names a file or a key and never what was typed or held. In this order:
1. a place of another shape: another folder, a `./` or a `..` in it, an absolute path or another suffix. The message has only its number among the files;
2. a file whose name says `test`. Nothing of it is read;
3. a file that Git doesn't have at `HEAD`;
4. one that isn't a results file of this `schema_version`, or that has a list or an object where one string is printed;
5. one whose name isn't the one that its `date`, `commit`, `split` and overlay give, such as a test-split file that was renamed;
6. one with a run whose `source_unchanged` is false;
7. files without a baseline among them;
8. two files of one configuration, or one file given twice;
9. a `commit` other than the baseline's, in full;
10. a `manifest`, `apps` or an app's `hashes` other than the baseline's.

The files are read in the order typed, and the first that one of 1 to 6 refuses ends the command. An option that the command doesn't have is exit 2 too, in `argparse`'s own words, which repeat it.

**What it can't see.**
- **A results file that was edited by hand and then committed.** Nothing is judged against the reports again: `write` did that once.
- **The machine of each row.** The file has it for each app's run, and the table doesn't show it.
- **How often a configuration was run.** Nothing counts the runs of the dev split, and the Markdown says so.
- **Which `HEAD` it read.** The Markdown has the runs' commit and the files' names, and not the commit that the files were read at.

Exit 0 means that the file is written, and its path is the one line on stdout.

## Flake and replay time

`flake.py` replays an app's specs on the clean app, over and over, with no healer, no verifier and no model. It reports that app's flake, its replay times and its $0 strict replay cost (#375; ADR-0015's #375 amendment has the counting rules and what was turned down). It makes no paid call and needs no provider key, but it needs each selected spec's test secrets, as `run.py` does. A full run needs a compiled script for each of the app's specs that isn't a twin, so a full Conduit run is refused until #390. A diagnostic run needs only the scripts of the specs it names:

```bash
uv run python bench/harness/flake.py conduit --out .scratch/<new dir>
uv run python bench/harness/flake.py conduit --out .scratch/<new dir> --diagnostic --repeat 2 --spec login
```

Start it with `uv run` from the checkout's root, with relative paths (*Refusals*, below). Run the two apps one after the other: a second stack on the machine would slow the timed replays. Full runs of both leave more than 600 run records under `apps/<app>/qa/.aqa/runs/`, which git ignores. They may hold page text and stay private.

- **Refusals.** Everything is read before the first Docker call and before `--out` exists, so a refusal (exit 2 or 12) changes nothing. Its message names a path, an ID, an option or a variable, and never quotes a file or a variable's value. An error from the roster, the manifest, a spec or the operating system shows its type alone. The checks of the code, the paths and the tree hold with `--diagnostic` too. It refuses:
  - before anything of the checkout is read, code that isn't this checkout's own. `aqa_runner`, `aqa_core` and each harness module that is loaded have to come from their place in it, and the script you start has to be its `bench/harness/flake.py`;
  - then an absolute path in the script's own path or in `--out`, because the report publishes the command line as you type it;
  - a `--repeat` other than 20, or any `--spec`, without `--diagnostic`, and a `--repeat` below 1 with or without it;
  - a dirty source tree, or an `--out` that holds `results/starts/` or is inside it. The tree is judged as the test split's guard judges it, but for the two hash files, since a flake run reads no split. So an untracked start record of a run at this commit is no change;
  - what a clean `git status` can hide: a file marked `skip-worktree` or `assume-unchanged`, or an `--out` in place of a path that Git tracks;
  - an `--out` that exists;
  - an app with no stack, or an invalid stack variable;
  - a `--spec` that isn't one of the app's specs or is a twin, and a selected spec that the pilot's admission refuses (*Pilot acceptance*, below), such as one with no compiled script;
  - a roster or a manifest that doesn't load;
  - without `--diagnostic`, an app whose specs, twins aside, aren't exactly the roster's for it. The message names those that differ;
  - a Chromium that doesn't start with its sandbox on;
  - a test secret that can't be used (exit 12), once nothing else is wrong.
- **Order.** It builds the images once. Then come two passes, each with its specs in ID order:
  - *The timing pass:* five rounds over the designated specs, the roster's `ten_step_specs`. Each spec gets a stack recreated clean, one replay (cold), and at once a second one (back to back).
  - *The flake pass:* the stack recreated clean once more, then 20 rounds, each of which replays every selected spec once.
- **Each replay** is one strict replay after the spec's reset hook, with a Playwright driver and a browser of its own. None is ever made again because of how it ended.
- **No split.** It never switches a flag on, so it reads neither split, and it leaves no start record.
- **Stops.** It reads the source again before each round and at the end, and a change stops it. Nothing resumes. A run that stopped or was interrupted is void, and the replay that was under way counts neither way. Start again with a new `--out`. No replay has a time limit, and Ctrl-C ends a run that hangs.
- **Diagnostic.** `--diagnostic` allows another `--repeat`, which changes the flake pass alone, and `--spec`, repeatable. Its report holds each replay's outcome and times and no figure, even when it replayed every spec 20 times.
- **No model client.** From before the first Docker call until the end, building a `ModelRouter`, an `AnthropicClient`, a `ChatAnthropic` or any client of the Anthropic SDK, such as `AnthropicBedrock`, in the command's process is refused, and each one counts once. The first one stops the run with exit 3, and the report then states no cost. One that is asked for as the source is read for the last time also stops it: the run then didn't complete, and `stops` has a `client_built` entry. So `$0` means that the count was 0 over every replay. It is never a sum of costs. The provider key is out of the environment for the whole command.

**A full run, step by step:**
1. In the checkout of the commit that the split runs are made at, from its root, run `uv sync --locked`. Beside a test-split run, that was step 1 of *The test split*, above, and this is its step 3: still commit nothing and stash nothing.
2. See that Git hides nothing:
   - `git status --short --untracked-files=all` prints nothing but the split runs' own start records, a line for each. Without `--untracked-files=all` it can print one line for their whole folder, whatever else is in it.
   - `git ls-files -v | grep -v '^H '` prints nothing. Take a mark off with `git update-index --no-skip-worktree <path>` or `git update-index --no-assume-unchanged <path>`, one command for each, and look at what the file then shows.
   - `git ls-files --others --ignored --exclude-standard -- 'bench/apps/*/qa/*' ':(exclude)bench/apps/*/qa/.aqa/*'` prints nothing. It lists each file that Git ignores in an app's `qa` folder, but for the run records. `flake.py` doesn't look for them, so it would replay a compiled script that Git ignores, though the commit in the report doesn't have it.
3. Set the test secret of each app (`AQA_SECRET_<NAME>`, as for `run.py`). The provider key isn't needed.
4. Let no other stack and no other benchmark command run meanwhile.
5. Start one app, with relative paths: `caffeinate -i uv run python bench/harness/flake.py conduit --out .scratch/<new dir>`. `caffeinate -i` keeps a Mac awake. Leave it out on Linux.
6. Wait for the last line, `completed, exit 0: .scratch/<new dir>/report.json`. After any other exit the run is void, and so are its times when the machine slept (`pmset -g log` on a Mac): start that app again with a new `--out`. Nothing resumes.
7. Then do the same for `medusa`.
8. Keep both folders, and give both to one `results.py write` with `--flake` (*Results files*, above).

**What the figures say, and what they don't:**
- **They cover one app.** They aren't the 30-spec figures. Those are computed from both apps' reports together, by `results.py write` with a `--flake` for each app (*Results files*, above).
- **A spec that never passed is broken, not flaky.** It is listed by ID and is in neither flake total. When every spec is broken there is no rate. `flaky` lists the specs that passed at least once and failed at least once.
- **Any ending but `passed` is a replay that didn't pass,** the endings that gave no answer included (`no_sandbox`, `reset_unsafe`, `unreachable`, `record_error`, `egress_blocked`).
- **What the time leaves out.** `seconds` is the replay's time as the tool gives it, in `aqa replay`'s own line and as `duration_seconds` in `run.json`. It leaves out starting Python, admitting the spec, the start and stop of Playwright's driver, and writing `run.json` and `replay.json`. The spec's reset hook is in it. `wall_seconds`, beside it, adds the driver and those two files, and still isn't the whole `aqa` process.
- **What cold means.** It is the first replay after the containers were recreated, in a new driver and a new browser. It isn't a cold machine: the disk cache and Docker may be warm. The app isn't untouched either, because Compose's health checks, the switch's own check and the reset hook have called it by then.
- **Only a replay that passed gives a time.** A failed sample is never replaced. It stays in `samples` and `outcomes`, beside the median and the slowest of the rest, and there is no time when none passed. It isn't a flake either: neither flake rate counts it. The results file shows it in *Replay times*, by its place and its ending.
- **`ten_steps` is false** for a designated spec whose script has fewer than 10 steps. Its time is not a 10-step time, and no time is scaled to 10 steps.
- **There is no single time** over several specs, no average of cold and back to back, no interval on a time, and no comparison with a target.

**What nothing checks:**
- **How often a flake run is made.** Nothing counts them. One can be made again, and only the report that is handed on shows. Every report says so.
- **A file that is hidden after the start.** Git is asked once, before the first Docker call, which files it was told not to show. Each later look at the source is a `git status`, which a file that is marked and edited meanwhile doesn't change.
- **Some of the code.** As on the test split (*What the guard can't see*, above): installed packages, a harness module that is loaded later, a single module inside `aqa_runner` or `aqa_core` that came from elsewhere, and a file that Git ignores inside an app's folder.
- **Other ways to a model.** The watch can't see another process, or a provider that is reached without a client that *No model client* names.

Everything it writes is under `--out`, but for the run records. Each file is JSON with `schema_version: 1`, written once. None of them, and nothing printed, holds a URL, error text, a reason or page text from a replay. Where `run.py`'s report has a field for the same thing, the name and the shape are the same.

| File | Written | Holds |
|---|---|---|
| `plan.json` | Before the first Docker call | `kind`, always `flake`; the app, commit and tree; `diagnostic`, `repeat` and `timing_samples` (5); `specs`, those `selected` and `omitted`, with the twins apart (`model_checked`); `ten_step_specs`, each designated spec that is timed, with the number of `steps` in its script; the hashes of the manifest and of each selected spec and script; and `machine` |
| `runs/NNNN.json` | As the replay ends, before the next one starts | The receipt: `number`, from 1 over the whole command; `kind` (`cold`, `back_to_back` or `flake`) and `round`, from 1 in its pass; `spec`; `run_id`, null when no run record could be made; `outcome`; `seconds`; `wall_seconds`; `clients_built`; and `digest`, the canonical hash of the rest |
| `report.json` | At the end, or at a stop | The plan's fields; `runs`, every receipt; `unfinished`, the `number`, `kind`, `round` and `spec` of a replay under way at a stop; `clients_built` over the whole run; `figures`; `completed`; `stops`; `source_unchanged`; `exit`; `commands`; `ended_at`; and `notes`, two fixed sentences: that nothing counts flake runs, and what `seconds` leaves out |

`figures` is null unless a run without `--diagnostic` completed and exits 0. It is computed from the plan and the receipts alone (`flake_report.figures`), and holds:
- `flake`, what `metrics.flake` returns, and `flaky`;
- `replay_time`, for each designated spec its `steps`, `ten_steps`, and `cold` and `back_to_back` apart. Each of these has `samples`, `passed`, `outcomes`, and the `median` and the `slowest` of `seconds` and of `wall_seconds`;
- `strict_replay_cost`: `usd`, `clients_built` and `replays`, how many ran under the watch.

Each entry in `stops` has `after_run`, the number of the last finished replay (0 for none), and `why`: `interrupted`, `switch_failed` (a failed image build included), `source_changed`, `client_built` or `unexpected`. When `clients_built` is above 0, one entry is always `client_built`.

| Exit | Meaning |
|---|---|
| 0 | Every planned replay ended, the report is written and the source didn't change. A flaky or a broken spec is a result, so it doesn't change this |
| 2 | Refused before any Docker call. stderr shows our own message, or only the type of an error that isn't ours (git may print its own message, naming paths, first) |
| 3 | Stopped short, something asked for a model client, the source changed or couldn't be read at the end, or the report couldn't be written, which leaves no `report.json`. When only the last line can't be printed, the whole `report.json` is there, and the shell sees 120 (#491) |
| 12 | A test secret can't be used, and nothing in exit 2's list was wrong. Also found before any Docker call |
| 130 | Interrupted, after the last replay included, up to the moment when the command has read the source for the last time and starts on its report. It wins over 3. A Ctrl-C after that moment is too late: the report keeps its figures and its `exit` |

The app is left clean and used: no flag was ever on, and no switch follows the last replay.

## The twins, in verified mode

`verified.py` runs an app's twins, which `run.py` never runs, and scores them (#485; ADR-0015's #485 amendment has the counting rules and what was turned down). A twin is a copy of a spec whose visual expectation a model checks (`visual: model`). The report says how many of the twins' bugs that model caught, how often it saw one on the clean app, and what its calls cost. It makes a paid model call for each such check, up to `--max-usd` and one call's responses.

```bash
uv run python bench/harness/verified.py conduit --max-usd 5 --out .scratch/<new dir>
```

That is 6 planned runs with a worst case of 1.80 USD: Conduit's three twins once each on the clean app, and each once under its one case. No twin has a compiled script until #391, so until then the command is refused before any Docker call. Medusa has no twin, so it is always refused.

Start it with `uv run` from the checkout's root, with relative paths. It reads the provider key from `ANTHROPIC_API_KEY` and each twin's test secret from its `AQA_SECRET_<NAME>` variable, as `run.py` does.

- **Refusals.** Everything is read before the first Docker call and before `--out` exists, so a refusal (exit 2 or 12) changes nothing. Its message names a path, an ID, an option or a variable, and never quotes a file or a value. An error that isn't ours shows its type alone. In this order, it refuses:
  1. a command that holds the provider key's value anywhere, any option but `--max-usd`, `--out` and `--overlay`, a `--max-usd` that isn't a finite amount or is above 1,000 USD, and no `ANTHROPIC_API_KEY`;
  2. code that isn't this checkout's own, and an absolute path in the script's own path or in `--out`, as `flake.py` does (*Flake and replay time*, above);
  3. a dirty source tree, judged as `flake.py` judges it, then what a clean `git status` can hide;
  4. an `--out` that exists;
  5. an app with no stack, or an invalid stack variable;
  6. a roster, a QA project or a manifest that doesn't load, an app without a twin in the roster, and twins that break the rule below;
  7. an `--overlay` that *Overlays*, above, says is refused;
  8. a `--max-usd` below one run's `verified_model_usd`;
  9. a Chromium that doesn't start with its sandbox on, and a twin that admission refuses, such as one with no compiled script. It is `aqa replay --mode verified`'s admission, with the pilot's rules on top (*Pilot acceptance*, below);
  10. a test secret that can't be used (exit 12), once nothing else is wrong. One whose value is the provider key's, or a part of it, is refused as well.
- **The twin rule** (ADR-0022's 2026-12-23 amendment). A twin runs under its own dev bugs alone. The command reads the whole manifest to check this, the test split's cases included, and names the IDs that break it. The cases that it runs come from the dev split alone.
  - The roster's twins for the app are exactly its `visual: model` specs.
  - The manifest and the roster pair the same cases and twins.
  - Each such case is a dev bug, and each row on a twin is `expectation_violated`. A verified replay heals nothing, so a `drift_consistent` row could only be a miss.
- **Order.** It builds the images once, switches to the clean app, and runs each twin once, in spec-ID order. Then it switches to each case that has a twin, in case-ID order, and runs that case's twins once. Then the app goes back to clean. Before it switches a case on, it checks that the next run fits the limit and that the source hasn't changed.
- **Each run** is one verified replay of the twin's compiled script, after its reset hook. It has no healer, and a Playwright driver and a verifier of its own, built from the config values that `aqa replay --mode verified` reads. Its record goes to `apps/<app>/qa/.aqa/runs/`, which git ignores. The records may hold page text and stay private.
- **Scoring** is `scoring.py`'s, as for `run.py`. A run that gave no answer is run once more, and the repeat is scored. Two of them are a miss under a case, and stop the command on the clean app. `inconclusive` is an answer: a miss under a case, and no finding on the clean app.
- **Money.** `--max-usd` is this command's alone, and `run.py`'s spending isn't in it. No run starts, a repeat included, unless every priced response so far plus one whole `verified_model_usd` fits in it, and otherwise the command stops. The worst case is every planned run spending its whole budget, repeats aside. It is printed and recorded before the first Docker call, and refuses nothing. The total can pass the limit by one call's responses, because a run checks its budget before each call.
- **A cost that isn't known** stops the command after the run, whose receipt is kept, and the run isn't repeated (ADR-0015's #485 and #486 amendments):
  - `no_response`: a verifier call has no priced response. It was sent, and then either it was lost or its response couldn't be priced. The provider may have billed it, and it is in no amount here, so look at the provider's own usage page before you start again. The report's `unpriced` has the number of such calls. The run's `outcome` can be any other one, since another ending can hide this one there. A call is counted just before it is sent, so one that failed before it left this machine stops the command too;
  - `unplanned_call`: a priced response of a role, a mode or a model that the plan doesn't name;
  - `unexpected`: the run's own document gives another cost than the responses that the command counted.

  A run that raised an error in place of an outcome has no receipt. It is in the report's `unfinished`, with its priced calls. A Ctrl-C can cut a call short as well. The command then ends with `interrupted` and exit 130, and `unpriced` still counts the call, so look at the usage page in that case too. A command that is killed during a call, or whose terminal is closed, leaves no report and so no count, so look there after that as well.
- **The key** is out of the environment while the command runs, but for the moments when a model client is being built, as in `run.py` (*Benchmark run*, above).
- **Nothing resumes.** A command that stopped leaves the app as it is and has no table. Start again with a new `--out`. No run has a time limit, and Ctrl-C ends one that hangs.

**What the figures say, and what they don't:**
- **They cover one app, one model and few cases.** With three cases the intervals are wide, so a difference between two models' tables can be chance.
- **They stay apart.** No figure of `run.py`'s report has a twin in it. A dev baseline's results file takes this report by `--verified` (*Results files*, above), as a table of its own, and none of its other figures or amounts has a twin in it.
- **There is no off-target figure,** because a twin runs under its own cases alone, and no heal accuracy, because nothing heals.
- **The cost is every priced response of the command:** clean runs, repeats and runs that gave no answer included. It has no median and no interval. A try that the provider's SDK retried by itself is priced nowhere, so it isn't in it.
- **Nothing counts verified runs.** One can be made again, and only the report that is handed on shows. Every report says so.

Everything it writes is under `--out`, but for the run records. Each file is JSON with `schema_version: 1`, written once, and dollar amounts are strings. None of them, and nothing printed, holds a URL, error text, a reason, page text or anything that the verifier said. The command line is kept as you type it. Where `run.py`'s report has a field for the same thing, the name and the shape are the same.

| File | Written | Holds |
|---|---|---|
| `plan.json` | Before the first Docker call | `kind`, always `verified`; the app, `split` (`dev`), commit and tree; `cases` and `specs`, each with its `selected` IDs; the hashes of the manifest and of each twin and its script; `models`, the verifier's as resolved; `overlay`, null without one; the price map's version; `money`: `verified_model_usd`, `planned_runs`, `worst_case_usd` and `max_usd`; and `machine` |
| `runs/NNNN.json` | As the run ends, before anything else starts | The receipt, as *Benchmark run*, above, describes it. `switch_seconds` is always null and `proposed` always false |
| `report.json` | At the end, or at a stop | The plan's fields; `runs`, every receipt; `unfinished`, the start mark and `calls` of a run under way at a stop; `pairs`, each with its run numbers and score; `table`; `spent_usd`, what the limit counted; `unpriced`: `calls`, how many verifier calls have no priced response, `run`, the number of the one run that has them (null when there is none), and `note`, a fixed sentence on what that means; `completed`; `stops`; `source_unchanged`; `switched_back_seconds`; `exit`; `commands`; `ended_at`; and `notes`, four fixed sentences on what the table can't say |

`table` is null unless the command exits 0. It has `detected` and `exact_match` over the cases and `false_positives` over the clean runs, each a count and a total with its interval, then `cost_usd`, and `cost_by_run`, each run's number and cost.

Each entry in `stops` has `after_run`, the number of the last run that has a receipt (0 for none), and `why`: `interrupted`, `spend_limit`, `clean_unanswered`, `switch_failed` (a failed image build included), `source_changed`, `no_response`, `unplanned_call` or `unexpected`. The last one also covers evidence that couldn't be written or that the scorer refused.

| Exit | Meaning |
|---|---|
| 0 | Every planned run ended and was scored, the report is written, the source didn't change and the app is back to clean. A miss is a result, so it doesn't change this |
| 2 | Refused before any Docker call. A command whose first line can't be printed, because its stdout is closed, ends so too, but its `--out` has the plan by then |
| 3 | Stopped short, the source changed or couldn't be read at the end, the switch back to the clean app failed, or the report couldn't be written, which leaves no `report.json`. Once the report is written, a last line that can't be printed changes nothing. When the stop is `no_response`, look at the provider's usage page first (*A cost that isn't known*, above) |
| 12 | A test secret can't be used, and nothing in exit 2's list was wrong. Also found before any Docker call |
| 130 | Interrupted, up to the moment when the command has read the source for the last time and starts on its report. It wins over 3. A Ctrl-C after that moment is too late: the report keeps its table and its `exit`. When `unpriced.calls` isn't 0, look at the provider's usage page first, as above |

## Benchmark v1

Benchmark v1 is this benchmark as it was frozen: the cases, their split, their specs and their checks, with what the tool answered on them. **It isn't published yet.** #399 holds what is left, the tag `bench-v1` and the GitHub release of the same name. [ADR-0036](../ADRs/0036-pypi-distributions-and-benchmark-release.md)'s amendment on `bench-v1` has the choices and what was turned down.

**Three commits matter.**

| Commit | Where it is recorded | Can a run of the test split start there? |
|---|---|---|
| The freeze commit | TESTING.md §5 | No. It has no content hash file |
| The runs' commit | `commit` in the test split's results file | Yes, as an app's first run |
| The commit with the results, on `main` | The release's text | Only as one more run, with a `--rerun-reason` |

**The tag `bench-v1` names the runs' commit.** There, a published command is an app's first run, typed as it stands, on the code that made the numbers. At the commit with the results it would be one more run, with one more option, on code that may have changed since. The tagged commit's own tree can't have the test split's results file, which is named after that commit, so the release holds it with the other files.

**So the runs have to be made at a commit of `main`.** Pushing the tag publishes the runs' commit with everything before it, and a commit that never landed on `main` may hold what no review and no secret scan has seen. `make` refuses such a commit, but by then the one run is spent. So check it before the first start. This has to print `on main`:

```bash
git fetch origin
git merge-base --is-ancestor HEAD origin/main && echo "on main"
```

**Making the release, and checking it:**

```bash
uv run python bench/harness/bench_release.py make bench/results/<test name>.json [bench/results/<file> ...] --freeze <full commit> --out .scratch/<new dir> [--root DIR]
uv run python bench/harness/bench_release.py check .scratch/<dir> [--root DIR]
```

- **`make` writes a new folder** and prints its path. `release.md` is the release's text: the three commits, the version and the hashes that were frozen, each file with its sha256, every start of the test split, each app's commands with the machine they ran on, and how to run them again. It repeats no figure. `files/` has each file byte for byte as Git has it.
- **The files** are the five frozen ones at the runs' commit (`manifest.v1.json`, `roster.v1.json`, the split hash of each, and the content hash), and the results files that you name, at `HEAD`. Name the test split's JSON first. After it, name any dev results files and `bench/results/comparison-<sha>.md`, in any order. The Markdown beside each JSON comes along without being named, and a file named twice is in the release once.
- **It reads nothing from the disk or a clock,** so commit the files first. The same commits and files always give the same bytes. It starts no Docker, no browser and no model, and the one program that it runs is `git`.

**What `make` refuses.** Exit 2, with nothing written, and a message that names a file by its place or its number, a key or an option, and never what was typed or held. In this order:
1. a place of another shape than `bench/results/<name>.json`, with a name that `results.py write` gives, or `bench/results/comparison-<sha>.md`. The message has only its number among the files;
2. a first file whose name isn't a test split's without an overlay, or a later one whose name says `test`;
3. a `--freeze` that isn't a full commit ID, or that isn't a commit Git has;
4. an `--out` that exists;
5. a file that Git doesn't have at `HEAD`, the Markdown beside a JSON included;
6. one that isn't a results file, whose name isn't the one that its contents give, or that has a run whose `source_unchanged` is false;
7. a test split's file with a `commit` that Git doesn't have, that doesn't come after `--freeze` in the history, or that isn't in the history of the commit with the results;
8. a frozen file that Git doesn't have at that commit, a hash file that doesn't hold exactly one sha256, or two split hash files that differ;
9. a test split's file whose `freeze`, `manifest.version` or `manifest.hash` isn't what the frozen files give;
10. a test split's file with a start record that isn't one, a command that isn't one line of printable characters or isn't as `run.py` or `flake.py` records one, a machine whose system, architecture or Chromium version isn't text, or an app's name or a machine with an `@name`, which GitHub would make a mention of.

An option that the command doesn't have is exit 2 too, in `argparse`'s own words, which repeat it.

**What `check` compares.** It takes the files' places, the commit that they were read at and the freeze commit from `release.md`, makes the release again from Git, and prints one line for each difference. In the text, `\r\n` counts as `\n`, and newlines at the end don't count, since GitHub can change both. Any other difference counts.

| Exit | Meaning |
|---|---|
| 0 | `release.md` and every file are what Git gives. It says so in one line |
| 1 | Something differs: a file in `files/` that is missing, that isn't what Git has or that doesn't belong there, or `release.md` |
| 2 | It can't compare: there is no `release.md`, the text doesn't say what it was made from, or `make` would refuse that, as in a clone without the commits |

**Checking the published release.** In an ordinary clone, check out the commit that the results files were read at, which the release's text names, since a later version of the command may word the text differently. Then type the commands of step 5 below. With `shasum` alone, save the lines of the release's text that start with a sha256 as `hashes.txt`, in a folder with the release's files, and type `shasum -a 256 -c hashes.txt` there. That shows that the files are the ones the text names, and not that Git has them.

**Running it again.** Clone the tag alone:

```bash
git clone --single-branch --branch bench-v1 https://github.com/norbertesekiel47/agentic-qa-platform.git
cd agentic-qa-platform
uv sync --locked
uv run playwright install --with-deps --only-shell chromium
```

- **In such a clone** each app starts as a first run, so the published commands need no option more. The release's text says what else you need and what it costs. `RecipeTests` in `harness/test_bench_release.py` tries this clone line, and the next two cases, on the guard.
- **An ordinary clone is refused** at the tag, because its `main` holds the records of our runs: `it has a start record that HEAD doesn't, so merge it first`. Don't merge. Make the clone above.
- **After `git fetch --tags`** the clone above is refused in the same way, once a later tag holds those records. A plain `git fetch` is fine.
- **A source archive won't do,** because the commands read the commit from Git.
- **Only `run.py --split test` has this check.** The dev, flake and verified commands run in any clone.

**When v1 is spent.** The v1 test set is spent once its results influence a design decision (TESTING.md §5, ADR-0015). The next release then needs a new test set, v2.

**What `check` can't see:**
- where the tag points. Step 3 below prints that;
- whether `--freeze` named the freeze commit. `make` takes any commit before the runs' commit, and `check` takes the one that the text names. Step 2 below compares that one's content hash with the text's;
- a results file that was edited by hand before it was committed. `results.py write` judged it against the reports once, and nothing does so again;
- whether the Markdown beside a JSON is that JSON's. `results.py table` writes it again from the JSON, and `git diff` then shows whether it changed.

### Publishing it

The maintainer's steps, for after #397. Nothing in this repository pushes the tag or makes the release on its own.

1. Wait until `main` has the start records, the test split's JSON and Markdown, and every other file to publish. Then make the release and check it. Take `<freeze commit>` from TESTING.md §5's line *The freeze commit* in that checkout. It isn't the commit that the toggle runs were made from. The first command has to print nothing:
   ```bash
   git status --porcelain
   git fetch origin
   git switch --detach origin/main
   uv sync --locked
   uv run python bench/harness/bench_release.py make bench/results/<test name>.json [bench/results/<file> ...] --freeze <freeze commit> --out .scratch/bench-v1
   uv run python bench/harness/bench_release.py check .scratch/bench-v1
   ```
2. Read `.scratch/bench-v1/release.md`. It has the commit for the next step. Then check the freeze commit that it names, since `make` and `check` take any earlier one. The second command has to print the text's hash of *Test cases, their specs and their checks*:
   ```bash
   git worktree add --detach .scratch/bench-v1-freeze <freeze commit>
   uv run python bench/harness/freeze.py --root .scratch/bench-v1-freeze
   git worktree remove .scratch/bench-v1-freeze
   ```
3. Push the tag. The last command has to print the runs' commit:
   ```bash
   git tag bench-v1 <runs' commit>
   git push origin refs/tags/bench-v1
   git ls-remote origin refs/tags/bench-v1
   ```
4. Publish:
   ```bash
   gh release create bench-v1 --verify-tag --title "Benchmark v1" --notes-file .scratch/bench-v1/release.md .scratch/bench-v1/files/*
   ```
5. Check what was published:
   ```bash
   gh release download bench-v1 --dir .scratch/bench-v1-published/files
   gh release view bench-v1 --json body --jq .body > .scratch/bench-v1-published/release.md
   uv run python bench/harness/bench_release.py check .scratch/bench-v1-published
   ```
6. Look at it as a stranger would. The second command has to print the runs' commit, and the third only tags:
   ```bash
   git clone --single-branch --branch bench-v1 https://github.com/norbertesekiel47/agentic-qa-platform.git .scratch/bench-v1-clone
   git -C .scratch/bench-v1-clone rev-parse HEAD
   git -C .scratch/bench-v1-clone for-each-ref --format='%(refname)'
   ```
7. Change this section's sentence that says it isn't published, in a pull request that closes #399.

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
