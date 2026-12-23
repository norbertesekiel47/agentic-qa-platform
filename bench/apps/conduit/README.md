# Conduit (benchmark app 1)

The RealWorld "Conduit" app (a Medium.com clone), vendored as the first benchmark app (ADR-0020). It is third-party code: `policy_guard.py` and fallow skip this directory, and gitleaks still scans it (ADR-0021).

## Run

```bash
cd bench/apps/conduit
docker compose up --build --wait     # first build takes a few minutes; later starts take seconds
open http://127.0.0.1:4100           # bound to loopback only
docker compose restart backend       # reset to the seeded state (about 2 s)
curl -X POST 'http://127.0.0.1:4100/test-api/reset?fixture=seed'   # the same reset in place (a few ms)
docker compose down
```

**Benchmark flags (ADR-0022).** Each planted change sits behind an opaque flag ID. Switch cases from the repository root with the harness, which recreates both containers with `BENCH_FLAGS` set (reseeding the database) and checks that both tiers got exactly that flag set:

```bash
uv run python bench/harness/flags.py set conduit-bug-001   # one case on
uv run python bench/harness/flags.py clean conduit         # the clean app
uv run python bench/harness/flags.py show conduit          # which case is on
```

`flags.py` doesn't rebuild images, so run `docker compose build` here after changing app code (`toggle.py` builds them itself). A plain `docker compose up` takes `BENCH_FLAGS` from your shell; unset means the clean app.

The whole app is served from one origin: nginx serves the Angular build and proxies `/api` and `/test-api` to the backend. No request leaves the Compose network.

## Test-only endpoints (`/test-api/*`)

Ours, for spec `reset` hooks and `probes` (DATA_MODEL.md §6, ADR-0022). They sit outside upstream's `/api`, and flags are never exposed over HTTP.

| Endpoint | Returns |
|---|---|
| `POST /test-api/reset?fixture=seed` | `204` after restoring the fixture's pristine database in place (flags untouched). An unknown fixture returns `404`. Resets run one at a time; a request in flight during a reset may fail, so reset between attempts |
| `GET /test-api/articles/count?author=<username>` | `{"count": n}`: that user's articles (`0` for an unknown user). No `author` returns `400` |
| `GET /test-api/comments/count?article=<slug>` | `{"count": n}`: that article's comments (`0` for an unknown slug). No `article` returns `400` |

Probes are narrow and read-only: add one per question, in the same change as the spec that needs it.

## Specs (`qa/`)

The benchmark specs (DATA_MODEL.md §6): the five pilots, `login`, `read-article`, `post-comment`, `favorite-article` and `publish-article`, M3's account flows, `register`, `update-settings` and `follow-author`, M3's feed and article flows, `page-through-articles`, `retag-article` and `delete-article`, and M3's comment and sign-in error flows, `delete-comment` and `failed-sign-in`. `login-model`, `update-settings-model` and `failed-sign-in-model` are twins: each is its spec with the look judged by a model (`visual: model`), so only `aqa replay --mode verified` runs them. `qa/REVIEW.md` is their dry compile-rules review (ADR-0023). Specs are system-under-test input, so neither they nor the review mention any case or planted change; ground truth lives only in `bench/manifest.v1.json`.

## Seeded data

`seed/seed.ts` runs once, when the backend image is built. It writes a pristine SQLite database (`/app/fixtures/seed.db`, the `seed` fixture), and every backend start copies that database into a `tmpfs`, so a restart is a full reset. Slugs, timestamps (January 2026, UTC) and insertion order are all fixed, so ids and rendered dates never change between runs.

| Account | Email | Notes |
|---|---|---|
| `jake` | `jake@conduit.test` | 5 articles; followed by anna and reader |
| `anna` | `anna@conduit.test` | 5 articles |
| `reader` | `reader@conduit.test` | 2 articles; follows jake; 2 favorites |

- All three accounts share the password `conduit-bench-password`. It is a **public benchmark fixture** for a local app, not a secret; specs receive it as the `TEST_PASSWORD` secret so it never reaches model input.
- The data: 12 articles (two pages of 10 in the global feed), 8 tags (one article is untagged), 4 comments, 4 favorites and 2 follows.
- Content created *during* a run gets upstream's random slug suffix and a real timestamp. Specs must not assert on either.

## Provenance

| Path | Upstream | Commit | License |
|---|---|---|---|
| `frontend/` | [realworld-apps/angular-realworld-example-app](https://github.com/realworld-apps/angular-realworld-example-app) | `dd99ed2` | MIT (`frontend/LICENSE`) |
| `frontend/realworld/` | [realworld-apps/realworld](https://github.com/realworld-apps/realworld) (subset: `assets/theme`, `assets/media/*.svg`, `specs/e2e`) | `ffbd690` | MIT |
| `backend/` | [realworld-apps/nitro-prisma-zod-realworld-example-app](https://github.com/realworld-apps/nitro-prisma-zod-realworld-example-app) | `c8c6685` | MIT (`backend/LICENSE`) |
| `backend/realworld/` | realworld-apps/realworld (subset: `specs/api`) | `450bbc5` | MIT |
| `frontend/src/vendor/fonts/` | Google Fonts: Lora, Source Sans Pro, Titillium Web (`latin` and `latin-ext` subsets, woff2) | fetched 2026-09-28 | OFL-1.1 (`licenses/`) |
| `frontend/src/vendor/ionicons/` | npm `ionicons@2.0.1` (tarball integrity verified against the registry; byte-identical to the CDN copy the app used to load) | 2.0.1 | MIT |

The two apps pin different `realworld` commits, so each carries only the subset it uses. Each tree is a `git archive` export of tracked files.

**Left out of the upstream trees:**
- `.github/`: upstream CI, which never runs from a subdirectory.
- `.gitmodules` and `.husky/`: repository plumbing.
- The frontend's `CLAUDE.md`: Claude Code loads nested `CLAUDE.md` files, so upstream's agent instructions would enter our sessions.
- Non-SVG media: the build copies only `*.svg`.
- The realworld repo's docs and CI.

## Changes to upstream files

1. **`frontend/src/app/core/interceptors/api.interceptor.ts`**: API requests go to the same origin (`/api`) instead of the public demo API `https://api.realworld.show`.
2. **`frontend/src/index.html`**: the Ionicons and Google Fonts stylesheets load from `vendor/` instead of `code.ionicframework.com` and `fonts.googleapis.com`. This also removes the build's own network fetch: Angular inlines Google Fonts at build time.
3. **`frontend/angular.json`**: one asset entry copies `src/vendor/` into the build.
4. **`backend/Makefile`**: upstream's `run` and `test-*` targets hard-code a random 44-character `JWT_SECRET`. It is replaced with `${JWT_SECRET:-conduit-bench-jwt-fixture}`, so a live-looking key is never republished here. The Compose setup does not use these targets.
5. **`backend/server/utils/prisma.ts`**: `closePrisma()` is added (and the client variable may now be `undefined`), so `/test-api/reset` can close the client before restoring the database file (ADR-0022).
6. **`frontend/src/app/features/article/pages/article/article.component.html`**: a plain `div.comment-list` groups only the repeated comment components, including an empty list, so the read-article fixture binds the comment list independently of the signed-out prompt; it adds no text, CSS rule, route, flag or data change (ADR-0023).
7. **`frontend/src/app/features/profile/pages/profile/profile.component.html`**: a plain `div.user-picture` holds the picture alone, so a check of how the picture looks has an element that keeps its size, whatever the picture's own size, and leaves out the username, the bio and the button beside it. It changes no pixel, and adds no text, CSS rule, route, flag or data change (ADR-0022's 2026-12-23 amendment).

## Our additions inside the upstream trees

New files only (ADR-0022); planted changes will add flag checks to upstream files and are listed per case in the manifest.

- **`backend/server/utils/bench-flags.ts`** (+ `bench-flags.test.ts`): `benchFlag(id)`, read once from `BENCH_FLAGS` at start. Nitro auto-imports it into routes.
- **`backend/server/routes/test-api/`**: the test-only endpoints above.
- **`frontend/src/app/bench/flags.ts`**: `benchFlag(id)`, read from the `<script id="app-flags" type="application/json">` element that the frontend container writes into `index.html` at start.

Everything else is ours and sits outside the upstream trees: `seed/`, `docker/` (including `bench-flags.sh`, which validates `BENCH_FLAGS` in both images, and `frontend-flags.sh`, which renders `index.html`), `compose.yaml`, `.dockerignore` and this README.

## Verification (2026-09-28)

- **Build and start:** `docker compose up --build --wait` reaches healthy on both services.
- **Through the single origin:** the SPA and deep links, the self-hosted fonts and icons, the 12 seeded articles, fixture login, and the tags all work.
- **Reset:** a write followed by `restart backend` returns byte-identical article data.
- **In-place reset (2026-09-28):** 20 rounds of writes (create and delete an article, comment, favorite, follow, edit a profile, register a user), each followed by `POST /test-api/reset?fixture=seed`, restored a fingerprint of 21 state entries (every article, comment list, tag, profile, and one user's feed and settings) to its pristine value every time. Median reset: 2 ms.
- **Flags (2026-09-28):** `flags.py selftest conduit --cycles 10` made 20 verified switches (median 2.67 s). A switch after creating an article returned jake's article count from 6 to 5. An invalid `BENCH_FLAGS` (uppercase, an empty item, `*`, `;`) stops the backend and the frontend from starting, and `bun test server/utils/bench-flags.test.ts` passes.
- **In Chromium** (Playwright 1.63 in a container on the Compose network), visiting `/`, an article, a profile and `/login`:
  - 131 requests, **all to the app's own origin**, with no failed requests and no console errors
  - Ionicons, Lora and Source Sans Pro loaded
  - The theme never uses Titillium Web, so its files are never requested.

### Upstream test suites against the vendored copy

| Suite | Result |
|---|---|
| Backend API spec suite (Hurl 7.1.0; upstream's backend CI gate) | **13/13 files, 154/154 requests pass**, except that **`pagination.hurl` is flaky upstream**. Over 30 full runs each, it failed 8 times at `24d0009` (before `/test-api` existed) and 8 times with `/test-api`, including an interleaved A/B of 20 runs each; no other file ever failed. Its two articles are created back to back, often in the same millisecond, and upstream lists articles by `createdAt desc` with no tiebreak; every failure had equal timestamps (LAB_NOTES.md) |
| Backend unit tests (`bun test`) | 13/13 pass (upstream's 11 plus our 2 for `bench-flags.ts`) |
| Frontend unit tests (Vitest) | **Broken upstream.** `src/test-setup.ts` imports `zone.js`, which `package.json` never declares. The pristine upstream clone fails the same way, and upstream CI doesn't run these tests. |
| Frontend E2E suite (Playwright 1.60; upstream's frontend CI gate) | **111/139 pass; 28 fail**, and none of the 28 is a bug in the app. Three sealed runs on fresh seed data, no retries (2026-12-23, `677cc0c7`, the command below): two ended so, and the third ended 112/27, because one of the 28 is a race. The next section explains each failure |

### The E2E failures, explained (2026-12-23, #18)

All runs used the clean app at `677cc0c7` on fresh seed data, in the sealed setup of *Run upstream's suites yourself* below, while the Mac's load average was between 20 and 340. Each run is that section's command with the change and the arguments shown here. F and G are short tests of ours that reset the data before each try and follow the steps given in the flow lists. "Longer timeouts" means 90 s per test, 20 s per check and action, and 40 s per navigation.

| Run | Changed from upstream | Arguments | Result |
|---|---|---|---|
| A | Nothing | none (the whole suite), three runs | 111 pass, 28 fail, twice with the same 28; then 112 and 27, with "should filter articles by tag" passing |
| B | Longer timeouts only | each of the six files with failures, alone | The same 27 fail at the same lines; the 28th, "should filter articles by tag", passes |
| C | Both mock files' `API_BASE` is `http://frontend/api` | `error-handling.spec.ts user-fetch-errors.spec.ts`, then again with `--repeat-each=3` | 39 of 45, then 110 of 135 |
| C2 | C, and `reader`'s real token replaces the tests' made-up ones | the same, `--repeat-each=3` | 135 of 135 |
| D | `johndoe` is `anna` | `social.spec.ts` | 6 of 6 |
| E1 | The signed-out visitor's request for the article gets a 404 | `comments.spec.ts -g "require login" --repeat-each=3` | 3 of 3 |
| E2 | Nothing: the test runs with none before it | `/navigation.spec.ts -g "display popular tags"` | 1 of 1 |
| E3 | Generated usernames start with `member`, not `testuser` | `articles.spec.ts /navigation.spec.ts -g "Articles should\|filter articles by tag"` | 11 of 11 (10 of 11 unchanged) |
| E4 | The health check asks `http://frontend/api/tags` | `health.spec.ts` | 4 of 4 |
| F | Our own test of `failed-sign-in` and `follow-author`, with no mock | `--repeat-each=5` | 10 of 10 |
| G | Our own test of six errors the real API returns, with no mock | once, then `--repeat-each=3` | 24 of 24 |

**The causes:**

1. **The mocks name the demo API's address.** *Build or setup difference.* `error-handling.spec.ts` (line 8) and `user-fetch-errors.spec.ts` (line 9) mock `https://api.realworld.show/api/…`, and our build calls its own origin (change 1 above). In A, no mock fired in any of the two files' 45 tests, and the real API answered. In "should handle 400 on registration…", `POST /api/users` returned 201, the app went to the home page and `.error-messages` never appeared. In C's first run the mocks fired, and all 16 `error-handling` failures passed.
2. **The API refuses the tests' made-up tokens.** *Build or setup difference*, hidden behind cause 1. These tests put a made-up token in the browser and mock some requests, but leave others, such as `/api/articles` and `/api/tags`, to the real API. Ours answers a bad token with 401 (`token is invalid`) even on those public endpoints. The app signs out on any 401 outside `/api/user`, as `error.interceptor.ts` says it should, so "Connecting" goes away and `getToken` returns `null`. In C, the five `user-fetch-errors` failures still failed (19 of 20 tries), and nine of the `error-handling` tests failed in some repeats, depending on which answer came first. In C2 every test passed. We never asked how the demo API answers a bad token.
3. **`johndoe` isn't in our seed.** *Build or setup difference.* `social.spec.ts` expects the demo API's user. `GET /api/profiles/johndoe` returned 404, so the Follow button and the profile's `h4` never appeared. With `anna` (D) they do.
4. **A signed-out visitor sees two sign-in links.** *Build or setup difference.* The check allows one `a[href="/login"]`, and found the header's and the one under the article ("strict mode violation … resolved to 2 elements"). Upstream's tests say the demo API hides one visitor's articles from another, so there the second link would never appear. With the article's requests answered 404 (E1), the unchanged check passes. The app does what the test's title asks: with the check limited to the link under the article, it also passes 3 of 3, and there is no comment form.
5. **Popular Tags shows ten tags.** *Build or setup difference.* The seed has eight and the test adds two, `popular` and `trending`, but on our one shared database earlier tests' tags take those places. `GET /api/tags` returned ten others, so the `popular` pill never appeared. Alone on fresh data (E2) the test passes.
6. **The tag `test` is also in the username `testuser…`.** *Harness artefact.* When its own tag isn't in Popular Tags, "should filter articles by tag" clicks the first tag, which is `test` after the whole suite's earlier files. `.nav-link:has-text("test")` then finds both the tag's tab and the user's own profile link. Other usernames (E3) make it pass. The check is a race. With `test` kept first (40 articles that all carry it and nine other tags), `/navigation.spec.ts -g "filter articles by tag" --repeat-each=20` failed 19 times. That one pass had looked 8 ms after the click, and the pass in A's third run 5 ms after, before the new page was drawn.

**Every failing test in A's first run:**

| File | Test | Class | Cause |
|---|---|---|---|
| `error-handling.spec.ts` | should handle 400 on registration with validation errors | Build or setup difference | 1 |
| `error-handling.spec.ts` | should handle 400 on article creation | Build or setup difference | 1 |
| `error-handling.spec.ts` | should handle 401 when submitting settings form | Build or setup difference | 1, 2 |
| `error-handling.spec.ts` | should handle 401 when posting a comment | Build or setup difference | 1 |
| `error-handling.spec.ts` | should handle 403 when updating article | Build or setup difference | 1, 2 |
| `error-handling.spec.ts` | should handle 403 when deleting another users comment | Build or setup difference | 1, 2 |
| `error-handling.spec.ts` | should handle 403 when following user you are blocked by | Build or setup difference | 1 |
| `error-handling.spec.ts` | should handle 500 when submitting settings | Build or setup difference | 1, 2 |
| `error-handling.spec.ts` | should show error message on settings form when network fails | Build or setup difference | 1, 2 |
| `error-handling.spec.ts` | should show error message on login form when network fails | Build or setup difference | 1 |
| `error-handling.spec.ts` | should show error message on register form when network fails | Build or setup difference | 1 |
| `error-handling.spec.ts` | should show error message on create article form when network fails | Build or setup difference | 1, 2 |
| `error-handling.spec.ts` | should show error message on update article form when network fails | Build or setup difference | 1, 2 |
| `error-handling.spec.ts` | should show error message when adding comment fails due to network | Build or setup difference | 1, 2 |
| `error-handling.spec.ts` | should handle network error when favoriting article | Build or setup difference | 1 |
| `error-handling.spec.ts` | should handle network error when following user | Build or setup difference | 1, 2 |
| `user-fetch-errors.spec.ts` | should handle 500 Internal Server Error on /api/user | Build or setup difference | 1, 2 |
| `user-fetch-errors.spec.ts` | should allow browsing app in unavailable mode and persist token across reloads | Build or setup difference | 1, 2 |
| `user-fetch-errors.spec.ts` | should handle network timeout on /api/user | Build or setup difference | 1, 2 |
| `user-fetch-errors.spec.ts` | should handle network failure on /api/user | Build or setup difference | 1, 2 |
| `user-fetch-errors.spec.ts` | should handle malformed JSON on /api/user | Build or setup difference | 1, 2 |
| `social.spec.ts` | should follow and unfollow a user | Build or setup difference | 3 |
| `social.spec.ts` | should view other user profile | Build or setup difference | 3 |
| `social.spec.ts` | should display followed users articles in feed | Build or setup difference | 3 |
| `comments.spec.ts` | should require login to post comment | Build or setup difference | 4 |
| `navigation.spec.ts` | should display popular tags | Build or setup difference | 5 |
| `navigation.spec.ts` | should filter articles by tag | Harness artefact | 6 |

**Listed apart, the 28th:** `health.spec.ts`, "API should be accessible", fails because of the seal. It always asks `https://api.realworld.show/api/tags`, whatever `API_BASE` says. Asked for our own API instead (E4), it passes. No failure in A came from the Mac's load alone.

**What changed since September's 113 and 26:** the health check, which the seal now blocks, and "should filter articles by tag", the race of cause 6. Nothing in the app's tag code has changed since, so September's run most likely won that race, as A's third run did. The other 26 have September's counts in each file: `error-handling` 16, `user-fetch-errors` 5, `social` 3, `comments` 1, `navigation` 1.

**Passes that proved nothing:** 24 tests in the two mock files (15 and 9) passed in A although their mocks never fired. In C they passed with their mocks firing, except "should redirect from /settings on 401": Chromium closed while starting, before the test began, and the test then passed 3 of 3.

**Withdrawn:** September's note that the 400-on-registration test passes outside the suite, with its mock firing. On this build that mock can't fire. Run twice with no reset (`error-handling.spec.ts -g "400 on registration" --repeat-each=2`), the unchanged test fails and then passes: the first try registers the user, so the second gets the real API's 409 with two errors.

### Flows specs may cover, and flows to avoid

**A wrong password (#383's `failed-sign-in`):** yes, in the unchanged app a wrong-password sign-in shows its error, "credentials invalid", and `POST /api/users/login` answers 401.
- Seen 5 of 5 times in F: `reader` signs in, logs out, then signs in with a wrong password.
- The page stays at `/login`, keeps the email in its field, and the header still offers "Sign in" and "Sign up".
- The console logs one error, "Failed to load resource: the server responded with a status of 401 (Unauthorized)", so the spec must turn `console_errors` off.
- The right password then signs in and lands on `/`.

**Following an author (#381's `follow-author`):** yes, it is safe for `reader` to follow `anna` from an article's header and find her articles in Your Feed.
- Seen 5 of 5 times in F, from "Flaky tests are bugs". `POST /api/profiles/anna/follow` answers 200, with no console error.
- Your Feed goes from jake's five articles to ten on one page, jake's five and anna's five, and keeps them after a reload.
- The article has two "Follow anna" buttons, in the header and under the text, and both change to "Unfollow anna". Reset between attempts, or she is already followed.

**May cover.** Each was seen working with no mock:

| Flow | Seen in |
|---|---|
| Register, sign in, log out, stay signed in after a reload; the editor sends a signed-out visitor away | A, `auth.spec.ts` |
| Sign in with an unknown email: "credentials invalid", 401 | G, 4 of 4 |
| Publish, edit, delete, favorite and unfavorite an article; only its author can edit or delete it | A, `articles.spec.ts` |
| Publish with no title: "title can't be blank", 422 | G, 4 of 4 |
| Post a comment, delete your own, find it after a reload | A, `comments.spec.ts` |
| Read a signed-out article's "Sign in or sign up" prompt; name the link under the article, since the header has one too | Cause 4's second check, 3 of 3 |
| Follow and unfollow an author, view another user's profile, open Your Feed | D and F |
| Global Feed, tag pages and pagination, by click and by URL | A, `url-navigation.spec.ts` |
| Change the bio or the image in Settings. The suite never changes the username; the `update-settings` spec does | A, `settings.spec.ts` |
| Popular Tags with **at most two new tags** | E2, and below |

Popular Tags shows ten tags and the seed has eight, so one or two new tags appear and nothing drops out. The third is where it stops being predictable: the query orders by use alone, with no tiebreak. In 10 of 10 rounds (`POST /api/articles` with one new tag at a time, then `GET /api/tags`, reset before each round) the newest tag was the one left out, but nothing guarantees that.

**Avoid.** These are upstream bugs, seen in the unchanged app 4 of 4 times in G, except the Settings case, which was read from the code. None of them causes a failure above:

| Flow | What a user sees |
|---|---|
| Sign up with a taken email or username, or change to a taken one in Settings | Both errors, "email has already been taken" and "username has already been taken", even when only one is. The API's 409 names both (`prisma-errors.ts` falls back to every field). G only signed up: in the code, saving Settings (`user/index.put.ts`) uses the same handler, and the page shows its errors in the same list |
| Open an article or a profile that doesn't exist | A page with only the header and footer, no message. The API answers 404 with a reason, and the page passes it to its error list in a shape the list can't read |

Also avoid Popular Tags after a third new tag, as above.

**Out of a spec's reach, not broken:** server errors (5xx), dropped connections, malformed answers, and 403s such as a blocked follow happen here only through mocks, which specs don't have. With mocks and a real token (C2) the app handles all of them as upstream's tests ask.

### Run upstream's suites yourself

`API_BASE` alone doesn't keep the E2E suite off the public demo API: it moves the helpers' requests, but the health check has the address written in, and without `API_BASE` the helpers would create users and articles there. So the tests run on a Docker network with no way out. Start the stack, and work on a *copy* of the tests, so `node_modules` never lands in the repository:

```bash
# API spec suite: point Hurl at the backend on the Compose network
docker run --rm --network conduit-bench_default -v "$PWD/backend/realworld/specs/api:/specs" -w /specs \
  --entrypoint sh ghcr.io/orange-opensource/hurl:7.1.0 \
  -c 'hurl --test --jobs 1 --variable host=http://backend:3000 --variable uid=bench$(date +%s) hurl/*.hurl'
```

The E2E block runs on the default `conduit-bench` stack. If that stack is already up, the block resets its data, and the clean-up takes it down. It unsets the variables that would choose another stack or a planted case, for the rest of that shell.

```bash
# E2E suite, sealed. From this directory.
unset CONDUIT_BENCH_PROJECT CONDUIT_BENCH_PORT COMPOSE_PROJECT_NAME BENCH_FLAGS    # the default stack, the clean app
docker compose up --build --wait
docker compose restart backend && docker compose up --wait    # fresh seed data

suite=$(mktemp -d)
image=mcr.microsoft.com/playwright:v1.60.0-noble
mkdir -p "$suite/realworld/specs"
cp -R frontend/realworld/specs/e2e "$suite/realworld/specs/"
cat > "$suite/sealed.config.ts" <<'EOF'
import { defineConfig } from '@playwright/test';
import { baseConfig } from './realworld/specs/e2e/playwright.base';

// Upstream's settings, our stack, no dev server, and a trace that records every request.
export default defineConfig({
  ...baseConfig,
  testDir: './realworld/specs/e2e',
  use: { ...baseConfig.use, baseURL: 'http://frontend', trace: 'on' },
});
EOF

# 1. Install, while this container still has a network.
docker run --rm -v "$suite:/suite" -w /suite "$image" npm install --no-audit --no-fund @playwright/test@1.60.0

# 2. The seal: an internal network that holds only the app's frontend and the tests.
docker network create --internal conduit-e2e
docker network connect --alias frontend conduit-e2e conduit-bench-frontend-1

# 3. Check the seal with a neutral host, and run the suite only if it holds (about 11 minutes).
docker run --rm --network conduit-e2e "$image" node -e '
  fetch("https://registry.npmjs.org").then(
    () => { console.error("NOT SEALED"); process.exit(1); },
    e => console.log("sealed:", e.cause.code))' &&
docker run --rm --network conduit-e2e -v "$suite:/suite" -w /suite -e CI=1 -e API_BASE=http://frontend/api "$image" \
  npx playwright test -c sealed.config.ts --retries=0 --reporter=json > "$suite/report.json"
jq .stats "$suite/report.json"                                # expected: passed; unexpected: failed

# 4. Clean up.
docker network disconnect conduit-e2e conduit-bench-frontend-1
docker network rm conduit-e2e
rm -rf "$suite"
docker compose down
```

- **What the seal check showed on 2026-12-23.** From a container on Docker's default network, `https://registry.npmjs.org` answered 200 in Node and in Chromium. From the sealed one, Node got `EAI_AGAIN` and Chromium `net::ERR_NAME_NOT_RESOLVED`, while `http://frontend` answered 200 in both. `docker network inspect` showed `"Internal": true`, and the test container had no other network and no default route.
- **Attempts on `api.realworld.show`.** The traces of every run hold one per run of the unchanged health check, `GET /api/tags` from Node, and each failed with `getaddrinfo EAI_AGAIN api.realworld.show`. The browser made none. It did try to load the tests' picture addresses on `api.realworld.io`, `example.com` and `x.com`, and each ended in `net::ERR_NAME_NOT_RESOLVED`.
- **Telling load from a real failure.** Upstream's timeouts are 5 s per check, so a busy machine can add failures. Run the file alone with the longer timeouts above: a test that then passes failed from load, unless it is "should filter articles by tag", which passes alone because its own tag is then in Popular Tags.
- **Counts.** Use the JSON reporter. The line reporter writes cursor-control codes that hide its summary lines from a plain `grep`.

## Updating upstream

Re-export each tree at the new commit with the same exclusions, then re-apply the changes listed above and restore our additions and planted changes. After that:
- Re-run the seed, the checks above, and `gitleaks dir .`.
- An upstream change that moves a reviewed finding makes CI fail until its `.gitleaksignore` entry is re-reviewed (ADR-0021).
