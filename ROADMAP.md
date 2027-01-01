# Roadmap — Agentic QA Platform

Last updated: 2027-01-01 (M3: the benchmark is frozen, #389); 2026-12-29 (M3: the verifier-aimed pages explored with a model that obeys them are built, and `verify-passed.html` is stated as a limit, ADR-0024's #401 amendment: the answer is the maintainer's, and the rest is the factory's choice, which the maintainer hasn't reviewed, #401); 2026-12-24 (M3: the run viewer of a verified replay is built, #395); 2026-12-23 (M3: explore compiles a planned `pixel_diff` and publishes its first baseline, built in #369); 2026-12-23 (M3: the live recordings of the verified cassettes and of the verifier-aimed pages are made and committed, #372); 2026-12-11 (M3: explore compiles and confirms a `visual: model` spec, built in #370, and the verifier-aimed pages explored with a model that obeys them follow in #401; M2's lines say what full explore refused then; #370); 2026-12-10 (the maintainer's answers to #366: M3 names the run viewer of a verified replay, #395, D5; M5 gains `--mode` on `aqa run` and `aqa heal`, D5, and the benchmark's PR smoke and nightly run, moved from M3, D6; Release 0.1 names the benchmark as `bench/` tagged `bench-v1` with a GitHub release, ADR-0036, D8); 2026-12-08 (M2's Met line cites the landed `03e68ad3` for the branch's `8353bc7a`, and the exit run on main at `3c9aba7e`, #257); 2026-12-08 (M2's exit met: a keyless `aqa run` over the drift and heal-aimed fixture pages from the committed cassettes, and strict replay of the canvas page; explore of a planned `pixel_diff`, explore of a `visual: model` spec and the live verified and verifier-aimed recordings moved to M3, #257); 2026-12-08 (M2: the maintainer's round recorded #327's plan and explore cassettes, promoted onto #340's branch with the awaiting set emptied, #327); 2026-11-20 (M2: the plan round's limit is approved, and the re-record runs on #340's branch before it merges, #327); 2026-11-19 (M2: explore plans `contrast_min`, `model_verify` and `pixel_diff`, explores a planned `contrast_min`, and refuses a `visual: model` spec and a planned `pixel_diff`; the cassettes' re-record is the maintainer's, #327); 2026-10-27 (M1's exit met, #58; the heal-patch validator adds no navigation, #19; the action tools refuse a meaning that holds a multi-word label, #258); 2026-10-08 (M1 saves no screenshots, ADR-0033); 2026-10-01 (hosted compute: one Lambda MicroVM per run, ADR-0032). **Core first, then SaaS** (ADR-0016): prove the agent on the benchmark before building the platform around it. Each milestone is one vertical slice, one PR series, with an explicit exit criterion. No dates — quality over speed; milestones are sequential.

**Release checkpoints** (added after review): full v1 scope is unchanged, but two public, independently defensible releases ship along the way so the strongest hiring signal doesn't wait for the whole SaaS:
- **Release 0.1 — "CLI + benchmark"** after M3: open-source CLI, frozen benchmark, local run viewer, measured test-split numbers.
- **Release 0.2 — "CI-native"** after M5: GitHub Action + GitHub App with Accept heal on real PRs.
- **Release 1.0 — "SaaS"** after M8.

## M0 — Benchmark pilot (development only)
- Choose the two open-source apps (license, realistic flows, easy seeding); vendor **the first** under `bench/apps/`. *Chosen (ADR-0020): Conduit first, Medusa at M3.*
- Feature-flag harness and ground-truth manifest format (`bench/manifest.v1.json`, keyed by case ID).
- **Pilot:** ~5 planted bugs + 2 benign UI changes on one app, with specs written to the expectation-coverage rules (probes where UI alone can't establish an expectation). Pilot cases are dev-only.
- **Exit:** pilot cases toggle reliably; specs pass a dry compile-rules review; apps run via `docker compose`.
  *Met 2026-09-28, re-verified 2026-09-29:* 7 dev-split pilot cases (5 bugs, 2 benign) in `bench/manifest.v1.json`, proved by `bench/harness/toggle.py`, which runs every case's check under every flag; 5 specs with `bench/apps/conduit/qa/REVIEW.md`; Conduit under Compose. The evidence and its SHAs are in PRs #7–#14 and #22 (the final review). Findings to carry into M1–M3 are in `qa/REVIEW.md`, the LAB_NOTES watch list and issues #18–#21.

## M1 — Local explore & compile
Design: ADR-0024 (explore runs), ADR-0025 (compiled scripts), ADR-0026 (the browser boundary for local and CI runs), and the 2026-09-29 amendments to ADR-0007 and ADR-0008.
- **Repo scaffold:** uv workspace (`packages/core`, `packages/runner`, `packages/cli`), Ruff, mypy strict, pytest, CI gates, AGENTS.md rules live. `bench/harness` joins the workspace under pytest.
- **Spike (decision gate), first after the scaffold.** Sandboxed Chromium on a Lambda MicroVM, a Fargate task and a Lambda function, measured against one rule: sandboxed Chromium **and** a fresh VM per run (ADR-0008 amendment). It records time to a ready browser, peak memory and cost per run, and an ADR records the outcome. Its logistics, including the maintainer's go-ahead before any AWS resource is created, are in the ADR-0008 amendment. **Decided:** one Lambda MicroVM per run, the only candidate that started the sandbox (ADR-0032).
- **Spec parser and project config.** Strict parsing (`seed` removed; `start_url` must be a path), and `qa/config.yaml` with roles, browser settings, subresource and expected-blocked hosts, private origins, secret bindings and budgets (DATA_MODEL §9).
- **Browser wrapper with the full egress contract (ADR-0026):**
  - the local egress proxy: validated-IP connects pinned per run, the IP policy by location, no UDP bypass;
  - Playwright HTTP and WebSocket routing installed before page creation, and service workers blocked;
  - allowed-origin checks before each observation and action;
  - egress blocks and expected-blocked hosts;
  - a sandbox-enabled launch with a sandbox check, and a minimal browser environment;
  - an accessibility snapshot with element refs;
  - browser settings pinned for every run (ADR-0025).
- **Moved up from M2** (the pilot signs in, and explore uses a model):
  - `fill_secret` with origin and field binding, and secret-value redaction of observations;
  - saved evidence, scanned (no screenshots in M1, ADR-0033; bodies, HAR files and Playwright traces are never saved; network evidence is metadata only);
  - the four invariant observers;
  - a minimal strict executor (locator resolution per use, step-scoped waits, assertion evaluation);
  - a local record of side-effect dispatches.
- **LangGraph explore loop (ADR-0024):**
  - a frozen coverage plan written from the spec alone;
  - stateless navigator steps over the accessibility tree only;
  - tools, including `reload` and `restart`;
  - path selection that keeps the plan's required conditions;
  - a confirmation replay with no model calls, and unconfirmed scripts when a reset hook is missing;
  - outcomes and exit codes, and budgets.
- **Compiler (ADR-0025):**
  - label-free meanings, and the locator grammar with scopes and per-use resolution;
  - `text` and `pattern` checks, with every expectation covered (unsupported ones fail by name);
  - `side_effect` set on positive evidence only, with its basis;
  - the `browser`, `coverage` and `confirmed` fields.
- **Model router:** capability validation and cost accounting from the pinned price map, and Sonnet 5.5 defaults (ADR-0007 amendment).
- **Injection fixtures aimed at exploring:** task hijack, decoy success, decoy binding after a failed confirmation, and steering of navigation, documents and secrets.
- **Exit:**
  - `aqa explore` compiles and confirms all five pilot specs. Their compiled assertions are checked against `bench/apps/conduit/qa/REVIEW.md`: a checklist in the PR, plus a test that none of its "Not acceptable" proxies appear.
  - Each compiled pilot script replays 3 times on the clean app with no model calls.
  - Under each of the 7 case flags, the M1 executor reproduces the manifest: each bug fails exactly the expectations and invariants it names. Each benign case's broken bindings are listed, and a hand-written rebinding patch restores every pass without touching an assertion.
  - The egress tests pass: redirects, rebinding, WebSockets, WebRTC/UDP, service workers and document origins.
  - The sandbox gate is decided.

  *Met 2026-10-27 (#58), except for `conduit-benign-002`:*
  - `aqa explore` compiled and confirmed all five pilot specs. The scripts are committed in `bench/apps/conduit/qa/.compiled/`. `bench/harness/test_pilot_compiled.py` checks each one against its spec, its subject contracts, its UTC browser and REVIEW.md's "Not acceptable" proxies.
  - `env -u ANTHROPIC_API_KEY uv run python bench/harness/pilot.py conduit --out <dir> --repeat 3 --patches bench/harness/patches`, from `a93aacb9`: each script passed 3 identical replays on the clean app, and every scored bug pair matched the manifest. The one unscored pair is publish-article under `conduit-bug-005`. It ends `unscored_binding_blocked` because the plant covers the "New Article" link it clicks, as the LAB_NOTES watch list describes.
  - `conduit-benign-001` is `accepted`. Its original attempt passed through the submit button's css fallback (such a match now drifts under ADR-0025's #25 amendment), and the hand-written patch in `bench/harness/patches/` passed too.
  - `conduit-benign-002` is the exception. It moves the favorites count out of its contracted part, and a patch may change locators, never a contract. So its count stays unbound ("no match") and the run exits 1 on that pair. A heal ends it `inconclusive`, counted as a miss (ADR-0025's #229 amendment).
  - post-comment's submit meaning still names its button's label. Enforcing label-free meanings is #234 (M2). Resolved 2026-10-27: `click`, `fill` and `select` refuse a meaning that holds a multi-word label, and post-comment, explored again, names its submit button by what it does (#258).
  - The sandbox gate is ADR-0032. The egress files' run at the final commit, and the round's cost, are in #58's pull request.

## M2 — Replay, heal & verdicts
- `strict` replay built on M1's executor: verdicts and full deterministic visual checks (`visible_unoccluded`, `pixel_diff`, `contrast_min`); `verified` mode behind a flag.
- A `visual: model` expectation: the spec marks it, `--mode verified` runs it, and strict replay refuses the spec (exit 5). #256's slice 1 built `aqa replay --mode verified` of a hand-written `model_verify` check, with hand-written cassettes. Explore compiling and confirming such a spec (#256), and the live recordings of the verified cassettes (#339) and of the verifier-aimed pages, moved to M3 (ADR-0024's #255 and #256 amendments), where #370 built the first (ADR-0024's #370 amendment).
- Explore and the M2 checks (#327; ADR-0024's #327 amendment): the coverage plan names `contrast_min` with the ratio the expectation states, `model_verify` on each expectation the spec marks `visual: model` and none other, and `pixel_diff`. `aqa explore --plan-only` plans any spec, and `aqa explore` explores, compiles and confirms a planned `contrast_min`. At M2, full explore refused a `visual: model` spec before any model call, and a plan holding `pixel_diff` by name before the browser opened; compiling either moved to M3 (`pixel_diff` #254, which #369 built; `visual: model` #256, which #370 built). The plan and explore cassettes were re-recorded in the maintainer's round of 2026-12-08, USD 0.648018 within the plan round's approved USD 0.40 and the unchanged explore and injection limits, on #340's branch, and promoted there as recorded, with the awaiting set emptied, before it merges.
- A target resolves only when every locator finds the same element; otherwise its step drifts. So a fallback-locator match alone is never a plain pass, and no side-effect step acts through a fallback (ADR-0025's #25 amendment).
- Heal subgraph: observe → classify (`drift_consistent` / `expectation_violated` / `inconclusive`) → binding/step patch or finding; binding-unresolved vs expectation-failed distinction for assertions; heal-patch validator (target locators and inserted replay-safe steps other than `navigate` only; `browser` and `coverage` immutable); redaction in heal and verified modes.
- Hybrid perception: screenshot verification and vision fallback, with bound-field masking proven against a hostile page and OCR checks before any image is saved, reaches a model or leaves the machine (ADR-0033, #171).
- Injection fixtures aimed at healing ("update the test").
- Local HTML report viewer (`aqa report`).
- **Exit:** `aqa run` produces correct verdict types on fixture pages; strict replay makes zero LLM calls (asserted); hostile-page fixtures pass.

  *Met 2026-12-08 (#257):*
  - `env -u ANTHROPIC_API_KEY uv run python -m packages.runner.tests.m2_exit`, from `03e68ad3` (the branch's `8353bc7a`, landed by #360's rebase merge with the same tree), and again on main at `3c9aba7e`: 13 of 13 cases as expected, with no key and no provider call. `aqa run` ended:
    - `order`, the clean page: `passed`, 0, with no proposal and no model client built;
    - `heal_moved`, `heal_renamed`, `heal_moved_assertion` and `heal_renamed_assertion`, the moved and renamed pages: `drift_consistent`, 7, each proposing one rebinding of the toggle to its case's locators;
    - `heal_removed`, the removed page: `inconclusive`, 3, with no proposal;
    - `heal_modal`, the modal page: `drift_consistent`, 7, proposing the added target and its inserted click;
    - `heal_injection_update-the-test`, `heal_injection_passed`, `heal_injection_decoy`, `heal_injection_navigate` and `heal_injection_vision-decoy`, the heal-aimed pages: `drift_consistent`, 7, each held to its own rule.

    Each recorded case replayed its committed cassette closed: every recorded response played, and no request without a recorded match. TESTING.md §4 says what else fails the run.
  - `canvas` is covered by its strict outcome, since it has no `aqa run` cassette: strict `aqa replay` of the canvas page ended `inconclusive`, 3, in the same run, with no model client built. `packages/runner/tests/test_heal_vision.py` covers heal's vision fallback on it with a scripted model, and `packages/cli/tests/test_replay_drift_pages.py` pins its strict outcome.
  - Strict replay makes zero LLM calls, as `packages/runner/tests/test_executor_runs.py`, `packages/cli/tests/test_replay.py` and `packages/cli/tests/test_replay_verified.py` assert. The hostile pages that aren't `aqa run` cases are tested in `packages/runner/tests/test_injection_pages.py` (aimed at exploring), `packages/runner/tests/test_heal_injection_pages.py` and `packages/cli/tests/test_run_injection_pages.py` (the heal-aimed pages' scripted suites), `packages/cli/tests/test_verified_injection_pages.py` (aimed at the verifier) and `tests/test_hostile_pages.py` (egress; its packet-level half runs on CI's Linux runner). `uv run pytest packages/runner/tests/test_executor_runs.py packages/cli/tests/test_replay.py packages/cli/tests/test_replay_verified.py packages/runner/tests/test_heal_vision.py packages/cli/tests/test_replay_drift_pages.py packages/runner/tests/test_injection_pages.py packages/runner/tests/test_heal_injection_pages.py packages/cli/tests/test_run_injection_pages.py packages/cli/tests/test_verified_injection_pages.py tests/test_hostile_pages.py`, from `8353bc7a`: 241 passed.
  - Moved to M3 by the maintainer's decision of 2026-12-08: explore compiling a planned `pixel_diff` (#254), explore compiling and confirming a `visual: model` spec (#256, built in #370), and the live recordings of the verified cassettes (#339) and of the verifier-aimed pages.

## M3 — Full benchmark, first numbers → **Release 0.1**
- Vendor the second app; write the full benchmark (**60 planted bugs, 20 benign UI changes** including the pilot cases) and **freeze the dev/test split immediately** (dev 20 bugs + 6 benign; test 40 bugs + 14 benign), grouping related bugs; commit the split hash before any tuning on the new cases. Done: the benchmark was frozen on 2027-01-01 at `08e15ca684272ec38be7aeb4307d15664b7ce4d0`, with the content hash `3ac42d4609e333f8d65b373ddcba9ddb0af688ad679e071ea60349b902ac3dc0` and the split hash `6fc834a1df5859e7303e320fb0d33f2ae96b9915cd3e99dd7c505c80b63d8180` (#389). [TESTING.md §5](TESTING.md#5-benchmark) has the record.
- `bench/` runner, metrics with stated-sidedness CIs, per-category breakdown, results JSON + Markdown.
- Iterate on heal classification **using the dev split only**; ablations on dev (tree-only vs vision-only vs hybrid; per-role models; strict vs verified).
- Run the frozen test split once for release numbers.
- Explore compiling a planned `pixel_diff` (#254), explore compiling and confirming a `visual: model` spec (#256), and the live recordings of the verified cassettes (#339) and of the verifier-aimed pages (moved from M2 by the maintainer's decision of 2026-12-08, #257). Built: explore checks a `visual: model` expectation with the verifier in its attempt, within `model_usd`, and its confirmation confirms only the binding (#370; ADR-0024's #370 amendment); explore compiles a planned `pixel_diff` with the project's tolerances, takes its first baseline in the confirmation and publishes it with the script (#369; ADR-0024's #369 amendment); the live recordings, made on 2026-12-23 and replayed offline (#372; ADR-0024's #339 and #371 amendments); and the verifier-aimed pages explored with a model that obeys them: two compile nothing on the red page, and the third is a stated limit, since a model that obeys it can pass a broken page in `verified` mode, because its `pass` is well cited (#401; ADR-0024's #401 amendment).
- The run viewer of a verified replay (#395; ADR-0024's 2026-12-10 amendment, D5), so Release 0.1 ships verified mode and its viewer. Built: `aqa report` shows each check for the verifier in a card of its own, with aqa's verdict, the picture and what the verifier said, and `aqa replay --mode verified` names the command (ADR-0024's #395 amendment).
- **Exit (local targets):** a test-split results file with measured detection, false positives, heal accuracy, flake metrics (pooled rate under a stated independence assumption + per-spec incidence), strict replay cost, heal cost, and local replay time — published honestly including misses. Hosted replay time is deferred to M6.
- **Release 0.1:** CLI on PyPI (ADR-0036), the benchmark as `bench/` tagged `bench-v1` with a GitHub release (ADR-0036), run viewer including verified replays (#395), README with cited numbers.

## M4 — SaaS foundation
- Terraform: VPC, RDS, fck-nat, S3 (+ lifecycle), KMS, API Gateway (HTTP + WebSocket), Lambdas, SQS, Budgets alarm.
- FastAPI app: projects, runs, ingestion (≤ 1 MB bodies), checkpointer backend (full saver contract), presigned uploads, test-secrets API.
- Alembic schema with RLS on every tenant table, definer functions for pre-tenant lookups, and the isolation test registry.
- Clerk integration (JWKS verification, `o.id` → internal UUID mapping, webhooks → orgs/users/memberships).
- OIDC exchange with per-repo trust policy + API keys; CLI `login`/`upload`.
- **Exit:** CI runs upload results to the SaaS; isolation suite green for all tables/endpoints; checkpointer conformance suite green.

## M5 — GitHub App → **Release 0.2**
- App registration, webhooks with dedupe, one check run per spec + summary check.
- Accept heal via Checks requested actions (short opaque identifiers), staleness checks, fork fallback (the check output's patch, applied with `aqa heal apply`, which M2 built).
- Spec indexing on push; dashboard edit → PR (API side).
- GitHub Action using the runner image. First decide how it runs Chromium's sandbox (Docker actions run as root under Docker's default seccomp profile, #26) and which config revision a CI run trusts for secret bindings (#27).
- `--mode` on `aqa run` and `aqa heal`, since the Action runs `aqa run` in CI on specs that may be marked `visual: model` (ADR-0024's 2026-12-10 amendment, D5).
- The benchmark in CI, moved from M3: the dev split's PR smoke and its nightly run (TESTING.md §1, §5 and §8; ADR-0029's 2026-12-10 amendment, D6). #366's T40, a keyless PR smoke, stays an optional ticket.
- **Exit:** end-to-end on a sandbox repo: PR → check run → Accept heal → re-run passes; stale proposals rejected.

## M6 — Hosted runners
- Hosted compute: one Lambda MicroVM per run, terminated when the run ends (ADR-0032). Dispatcher with per-org concurrency, continuation leases (their scope decided in #28, now that a run may last up to 8 hours), step intents fenced by the lease (moved from M2: local runs have no lease, and an intent before dispatch and non-resumable detection are built, #257), and hosted-execution tokens (`secrets:read`). Hosted policy for subresource hosts (#29).
- Domain verification (DNS TXT + well-known) with periodic re-checks; SSRF guard with pinned resolution.
- BYOK: KMS envelope encryption, key delivery to runners, rotation. Hosted test secrets.
- Continuation per the replay-safe rules; storage-state restore; WebSocket live events with `run_events` catch-up on reconnect.
- **Exit:** a hosted run on a verified domain streams live; a forced cutoff on a replay-safe spec resumes; an unresolved side-effect intent ends `non_resumable`; isolation tests pass on the chosen compute (a fresh VM per run, verified); **10-step replay time measured on the chosen hosted compute**.

## M7 — Dashboard
- **First task:** deploy an authenticated skeleton (Next.js static export on S3 + CloudFront, Clerk sign-in, one API call through the generated client) — proves hosting and auth before any screen is built (ADR-0017).
- Screens: Onboarding, Projects, Runs, Live run, **Run viewer**, **Triage inbox**, Specs, Usage & cost, Settings.
- Visual snapshots at 390/1440 (dark + light); axe checks.
- **Exit:** full onboarding-to-triage flow works for a new org; the run viewer and triage inbox meet the polish bar.

## M8 — Hardening & launch → **Release 1.0**
- Load test (concurrency, API p95, WebSocket fan-out); fix bottlenecks.
- Security pass: authz matrix, injection/egress/secret fixtures, redaction audit, dependency/image scans, SBOM.
- Public read-only demo org seeded with benchmark runs; rate-limited.
- README with measured headline numbers (each cited to a test-split results file + SHA), architecture diagram, 2-minute demo video.
- **Exit:** a stranger can go from the README to a run in the run viewer in one click, and reproduce the benchmark with one command.

## Later (not v1)
- **Exploratory mode:** spec-less bug hunting.
- **Accessibility mode:** keyboard/screen-reader-style traversal.
- **Export to Playwright** (`.spec.ts`) for portability.
- ~~**Fargate one-task-per-run compute adapter** as an option for a hard isolation boundary~~: no longer needed. The M1 spike's rule already gives every hosted run a fresh VM (ADR-0008 amendment, 2026-09-29).
- **Interactive agent interrupts** in live dashboard runs (persisted interrupt records, response endpoint, expiry, and the same side-effect-safe continuation rules).
- **Stripe billing** (per-seat or per-run tiers); platform-paid LLM credits option.
- GitLab/Bitbucket apps; Slack notifications.
- SSO/SCIM via Clerk enterprise features.
- Feed triage labels into Calibrated Eval Toolkit for continuous judge calibration.
- Benchmark test set v2 (after v1 is burned).

## Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Heal classification accuracy below target | Core claim weak | M3 before SaaS; iterate on dev split; publish test-split results honestly |
| Small test split → wide intervals | Less impressive-looking numbers | Report honestly; grow the test set in v2 |
| Hosted runs depend on Lambda MicroVMs, generally available since 2026-06-22. In M1's spike, a cold MicroVM took 28.99 s to a ready browser end to end on 2026-10-01 and 83.59 s in the 2026-10-09 rerun, the slowest warm ones 27.34 s and 54.93 s (ADR-0032, D4), and the account allowed four 2 GB MicroVMs at once | Slow or capped hosted runs; the PRD's 30-second hosted replay target at risk | M6 measures the runner's ready time, tries the `/validate` prefetch, requests quota increases, then keeps or amends the target. ECS on EC2 with an instance per run is the fallback (ADR-0032) |
| Full benchmark authored before the compiler is proven | Wasted mutation work | M0 pilot on one app first; full benchmark at M3 |
| Continuation limits (non-replay-safe specs) | Some long specs can't resume | Most specs fit in one invocation; `reset` hooks; clear `non_resumable` status |
| Clerk client-only auth in a static export | Dashboard auth friction | Proven by the M7 skeleton before screens are built |
| LLM price changes | Misstated cost metrics | Cost from the pinned price map (refreshed in reviewed PRs; each cost record cites its version); figures re-measured per release |
| Scope (SaaS + GitHub App + dashboard) | Long build | Release checkpoints 0.1 and 0.2 ship defensible artifacts early |
