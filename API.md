# API — Agentic QA Platform

Last updated: 2026-12-24 (§7: `aqa report` takes a verified replay's record, whose cost it reads from `verified_cost_usd`, and `replay --mode verified` prints the `run viewer` line, ADR-0024's #395 amendment; the spec's writer and the builder made the choices that day, and the maintainer hasn't reviewed them, #395); 2026-12-23 (§7: `explore` compiles a planned `pixel_diff`, writes its first baseline beside the script and warns of it; exit 5 lists a `pixel_diff` only when its baseline has no place, and exit 3 a path with one that no confirmation may repeat, #369); 2026-12-23 (§7: `explore` warns of each `model_verify` check in a script it publishes or keeps, since only the model judges it, #370); 2026-12-11 (§7: full `explore` explores a `visual: model` spec, its attempt's verifier judging each `model_verify` check within `model_usd`, so exit 5 no longer lists it; the up-to-date check admits a script as verified admission does; #370); 2026-12-08 (§7: exit `12` names the characters a test secret needs 4 bytes besides as Unicode's default-ignorable, private-use and control characters, other than tab, line feed, vertical tab, form feed and carriage return, so the C0 controls and U+007F count, as C1 controls did, #355); 2026-12-02 (`heal apply`: a compiled file `explore` wrote before #351 whose values hold a non-printable character raw counts as any other file, so it is written escaped and the command says its formatting changed, #351); 2026-12-02 (§7: exit `12` also counts C1 control characters, U+0080 to U+009F, among the characters a test secret needs 4 bytes besides, #347); 2026-11-20 (`run`'s budgets: a covered target's turns are `uncover` tree turns, with no vision call, #335); 2026-11-19 (`explore --plan-only` plans any spec, a `visual: model` spec included; `explore`'s exit 5 covers a `visual: model` spec in full explore only, and a plan holding `pixel_diff`, named, #327); 2026-11-16 (`run`'s exit 3 also covers a completed step a repair inserted in a run that didn't pass; its proposal lines print no binding for a target the heal added, and the diff shows each added target and inserted step, #325); 2026-11-15 (`heal.perception: tree_only | vision_only | hybrid` replaces vision fallback's on/off switch, with no alias; `vision_only` heals with the one vision turn and no tree turn, #315); 2026-11-14 (`aqa replay --mode verified`: verified admission, the provider key, the verifier, its line, exit 11 and `aqa report`'s refusal of its record; strict replay, `run`, `heal` and `explore` refuse a `visual: model` spec, #256); 2026-11-14 (`--before-screenshots` on `replay`, `run` and `heal <spec>`, which `heal apply` refuses as a usage error, #314); 2026-11-14 (`run`'s cost and budgets count heal's vision fallback call as one of its turns, #252); 2026-11-13 (`aqa report` writes the run viewer of a replay or run into its record: how the run is found, what is read and refused, its line and its exit codes, and `run.json`'s write failing exits 15; `replay`'s and `run`'s `run viewer: aqa report <run_id>` line, #249); 2026-11-02 (`aqa heal <spec>` is `aqa run` of one spec, and `aqa heal apply`: what it finds, refuses and writes, its exit codes and its line, #247); 2026-11-02 (`aqa run`: a drift healed into a proposal, exit 7 and 11, its budgets per spec and its line, #244); 2026-10-27 (strict `aqa replay`: several specs, `--json` and `--quiet`, its line, and every spec admitted before any run, #239); 2026-10-27 (the M2 decisions: exit 2 is a usage error for every command and pending heal proposals exit 7, drift in `aqa replay` exits 3, and one precedence for `replay` and `run`, #238; `aqa heal apply` takes a proposal's `ah_` id, #243; strict replay refuses a `visual: model` expectation, #255); 2026-10-23 (`aqa explore --confirm-repeat`, and one attempt without a reset hook, #56); 2026-10-18 (a browser session that can't be prepared after its sandbox check exits 10, #204; `aqa explore` explores a spec end to end: `--force`, `--budget`, one output line scanned for bound values, a usage error exits 2, and a browser driver or egress listener that can't start exits 13, #53 P17; explore's compiled script that can't be read or written exits 15, #53 P16b; an interrupted plan call keeps its charges and exits 130, #161; unwritable run records exit 15 before planning, #53 P1; `aqa explore --plan-only`, its run record, and exit codes 3, 5, 10 and 11, #41; an invalid compiled script is a spec error, and so is one the M1 executor can't run, #46; `--url` is an origin, #39; explore exit codes and flags, ADR-0024). REST over HTTPS, JSON, base path `/v1`. The FastAPI app is the source of truth; its generated OpenAPI document produces the dashboard's typed client. This file is the design contract — update it in the same PR as any endpoint change.

## 1. Conventions

- **Errors:** RFC 9457 Problem Details (`application/problem+json`) with a stable `type` URI and `code` (e.g. `domain_not_verified`, `rate_limited`, `org_not_found`, `proposal_stale`).
- **Pagination:** cursor-based — `?limit=50&cursor=<opaque>`; responses include `next_cursor`.
- **Idempotency:** `Idempotency-Key` header required on `POST /runs` and result ingestion; a repeated request returns the original response for 24 h.
- **Rate limits:** per org and per credential; `429` with `Retry-After` and `RateLimit-*` headers.
- **Payload limits:** API Gateway → Lambda synchronous invocations cap request/response payloads at **6 MB**; ingestion endpoints accept ≤ 1 MB bodies (batched), and anything larger goes to S3 via presigned URLs.
- **Versioning:** additive changes within `/v1`; breaking changes → `/v2`.

## 2. Authentication modes

| Caller | Credential | How it resolves to an org |
|---|---|---|
| Dashboard | Clerk session JWT (`Authorization: Bearer`) | Verify via Clerk JWKS (`iss`, `exp`, `azp`); read the active-org claim `o.id` (a Clerk string ID like `org_2abc…`, session token v2); map via `organizations.clerk_org_id` → internal UUID; reject unmapped orgs |
| CLI / non-GitHub CI | Project API key `aqa_live_<prefix>_<secret>` | `auth_api_key(prefix)` definer function → argon2id verify → project → org |
| GitHub Actions | GitHub OIDC token → run token | `POST /v1/auth/oidc/exchange`: verify signature/`iss`/`aud=agentic-qa`/`exp`; match immutable `repository_id` + `repository_owner_id` to a linked repo; enforce the repo's `oidc_policy` (allowed `event_name`; `workflow_ref`/`workflow_sha` for ordinary workflows, `job_workflow_ref` only when a reusable workflow is required; refs); single use per `jti`; record `sha` as `execution_sha` (merge commit for `pull_request`) and the PR head as `head_sha` |
| Runner — CI | Run token (JWT, ≤ 15 min, `run_id`- and `lease_id`-bound, `runner_location=ci`, scope `run:write`) | Embedded org/run claims; cannot access other runs; **cannot** retrieve stored provider keys or test secrets |
| Runner — hosted | Run token issued by the dispatcher (`runner_location=hosted`, scopes `run:write secrets:read`) | Same, plus retrieval of the run's provider key and referenced test secrets; each continuation gets a new token + lease |
| GitHub | Webhook HMAC (`X-Hub-Signature-256`) | Installation → org via `auth_installation` |
| Clerk | Svix-signed webhooks | Clerk org ID → org |

Upload authority (run tokens) never implies authority to create heal commits; heal commits require a human's requested action verified against their repo permission (§5).

## 3. Endpoints

### Auth
| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/oidc/exchange` | GitHub OIDC token → run-scoped token (+ creates run shell) |
| POST | `/auth/cli/device` · `/auth/cli/token` | Device-code login for `aqa login` |

### Projects & repos
| Method | Path | Purpose |
|---|---|---|
| GET/POST | `/projects` | List / create |
| GET/PATCH/DELETE | `/projects/{id}` | Read / update settings (model routing, invariants, retention) / delete |
| GET | `/projects/{id}/repositories` | Linked GitHub repos |
| PATCH | `/repositories/{id}/oidc-policy` | Allowed events, workflows, refs for OIDC exchange |
| POST | `/github/installations/sync` | Refresh repos after App install |

### Specs
| Method | Path | Purpose |
|---|---|---|
| GET | `/projects/{id}/specs?branch=` | Specs indexed from the repo at a branch |
| GET | `/specs/{id}/versions/{version_id}` | Parsed spec + compiled script |
| POST | `/specs/{id}/edit-pr` | Dashboard edit → opens a PR with the modified spec |

### Test secrets (write-only values)
| Method | Path | Purpose |
|---|---|---|
| GET | `/projects/{id}/test-secrets` | Names, allowed origins, field hints, rotation dates (never values) |
| PUT | `/projects/{id}/test-secrets/{name}` | Create/replace `{value, allowed_origins[], allowed_field_hint}` — origins must be verified domains for hosted use |
| DELETE | `/projects/{id}/test-secrets/{name}` | Delete |

### Runs
| Method | Path | Purpose |
|---|---|---|
| POST | `/runs` | Create a hosted run `{spec_version_id \| spec_ids[], target_url, mode: strict\|verified\|explore}` → `202` + run ID |
| GET | `/runs?project_id=&status=&branch=&pr=` | List |
| GET | `/runs/{id}` | Run detail with steps, verdicts, cost |
| POST | `/runs/{id}/cancel` | Cancel |
| GET | `/runs/{id}/artifacts/{artifact_id}` | Short-lived presigned download URL |

### Runner ingestion (run token only)
| Method | Path | Purpose |
|---|---|---|
| GET | `/runner/runs/{id}/bundle` | Spec, compiled script, config, allowed origins, mode |
| GET | `/runner/runs/{id}/provider-key/{role}` | Decrypted BYOK key (hosted runs only; `Cache-Control: no-store`; never logged) |
| GET | `/runner/runs/{id}/secrets/{name}` | Decrypted test secret — **hosted-execution tokens only** (`secrets:read`), only for names referenced by the run's spec; returned with allowed origins/field hint; each retrieval audited |
| POST | `/runner/runs/{id}/steps` | Write step **intent** rows before dispatch and completion updates after (batched, ≤ 1 MB); rejected if the token's `lease_id` is stale |
| POST | `/runner/runs/{id}/artifacts:presign` | Presigned S3 PUT URLs |
| POST | `/runner/runs/{id}/events` | Live events → `run_events` + WebSocket fan-out |
| PUT/GET | `/runner/runs/{id}/storage-state` | Encrypted Playwright storage state at checkpoints (continuation) |
| — | `/runner/runs/{id}/checkpoints/…` | LangGraph saver backend (§4) |
| POST | `/runner/runs/{id}/complete` | Final status, verdicts, findings, heal proposals, LLM usage |

### Triage
| Method | Path | Purpose |
|---|---|---|
| GET | `/triage?type=bug\|heal&status=open` | Inbox |
| POST | `/heal-proposals/{id}/accept` · `/reject` | Accept (commits via GitHub App after staleness check) / reject |
| POST | `/findings/{id}/status` | `resolved` \| `not_a_bug` |
| POST | `/verdicts/{id}/labels` | Human ground-truth label |

### Usage
| Method | Path | Purpose |
|---|---|---|
| GET | `/usage/costs?group_by=project\|role\|model\|mode\|day&from=&to=` | LLM spend (strict replays are always $0; verified-mode spend is its own line) |
| GET | `/usage/summary` | Share of runs with $0 LLM cost, runs, pass rate |

### Settings
| Method | Path | Purpose |
|---|---|---|
| GET/POST/DELETE | `/domains` | Add domain → returns TXT token / well-known file contents; delete |
| POST | `/domains/{id}/verify` | Trigger verification check |
| GET/POST/DELETE | `/provider-keys` | Add (write-only; returns `last4` only) / list / delete |
| POST | `/provider-keys/{id}/rotate` | Replace ciphertext |
| GET/POST/DELETE | `/api-keys` | Create (secret shown once) / list / revoke |
| GET | `/audit-events` | Org audit log |

### Webhooks (inbound)
| Path | Events |
|---|---|
| `/webhooks/github` | `pull_request`, `check_run` (incl. `requested_action`), `installation`, `installation_repositories`, `push` (spec indexing) |
| `/webhooks/clerk` | `organization.*`, `organizationMembership.*` (removal → drop that user's WebSocket connections), `user.*` |

## 4. Checkpointer backend contract

The runner's custom LangGraph saver implements the full `BaseCheckpointSaver` interface — sync **and** async variants (`get_tuple`/`aget_tuple`, `list`/`alist`, `put`/`aput`, `put_writes`/`aput_writes`, `delete_thread`/`adelete_thread`) — over these endpoints:

| Method | Path | Semantics |
|---|---|---|
| GET | `/runner/runs/{id}/checkpoints?thread_id=&checkpoint_ns=&checkpoint_id=` | `get_tuple`: latest (or specific) checkpoint + its pending writes |
| GET | `/runner/runs/{id}/checkpoints:list?thread_id=&before=&limit=&filter=` | `list`, newest first |
| PUT | `/runner/runs/{id}/checkpoints/{checkpoint_id}` | `put`: upsert checkpoint (≤ 1 MB compressed; large values must be artifact references) |
| PUT | `/runner/runs/{id}/checkpoints/{checkpoint_id}/writes/{task_id}` | `put_writes`: idempotent upsert keyed by `(task_id, idx)` |
| DELETE | `/runner/runs/{id}/checkpoints?thread_id=` | `delete_thread` |

All calls are idempotent and safe to retry; the saver retries transient failures with backoff and fails the run (never silently drops a write) after the retry budget.

## 5. Realtime (WebSocket API)

`wss://rt.<domain>/?ticket=<60-second ticket>` — minted by `POST /v1/realtime/ticket` (Clerk-authenticated). API Gateway authorizes only at `$connect`; everything after is authorized in application code.

Client → server: `{"action":"subscribe","run_id":"…","since_seq":42}` (each subscribe is authorized against the user's current membership) · `{"action":"unsubscribe","run_id":"…"}` · `{"action":"ping"}` (heartbeat, < 10 min)

Server → client events (all carry `seq`):
```json
{ "type": "step.started",   "run_id": "…", "seq": 7,  "action": {"kind":"click","target":"Pay"} }
{ "type": "step.finished",  "run_id": "…", "seq": 8,  "outcome": "failed", "screenshot_artifact_id": "…" }
{ "type": "agent.thought",  "run_id": "…", "seq": 9,  "text": "The Pay button moved into the order-summary drawer…" }
{ "type": "verdict",        "run_id": "…", "seq": 10, "verdict": "drift_consistent", "confidence": 0.86 }
{ "type": "run.finished",   "run_id": "…", "seq": 11, "status": "heal_proposed", "llm_cost_usd": 0.031 }
```
Connections live ≤ 2 hours (API Gateway limit); clients reconnect with `since_seq` and receive missed events from `run_events`.

## 6. GitHub App

- **Permissions (least privilege):** Checks: write · Contents: write (heal commits, spec PRs) · Pull requests: write · Metadata: read. No admin, no secrets, no workflows permission.
- **One check run per spec** (`agentic-qa / <spec_id>`), plus a summary check. Output includes the result table, cost, and a link to the run viewer (`details_url`).
- **Heal action:** a spec with a pending proposal gets `conclusion: action_required` and one action: `{label: "Accept heal", description: "Commit the locator update", identifier: "ah_<12 chars>"}` — within GitHub's limits (≤ 3 actions per check run; label and identifier ≤ 20 characters; description ≤ 40).
- **On `requested_action`:** verify signature → verify the clicking user has write permission → load proposal by `action_token` → **staleness check** (the PR's current **head** SHA — not the merge/execution SHA — and the compiled blob SHA must equal the proposal's `base_head_sha` / `base_compiled_blob_sha`; otherwise mark `stale` and request a new run) → commit authored by the App, message `chore(qa): heal <spec_id> (<proposal_id>)`, co-authored-by the accepting user.
- **Fork PRs:** the App can't push; the check output shows the patch and `aqa heal apply <proposal_id>` for the author.

## 7. CLI (`aqa`)

**Installing.** From Release 0.1 (#400), and not before, the CLI is `aqa-platform-cli` on PyPI (ADR-0036). Until then it runs from a checkout (README, *Try it*).

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install aqa-platform-cli
playwright install --with-deps --only-shell chromium
```

- *Promised:* the `aqa` command, on macOS or Linux with Python 3.14 or later, with our direct dependencies at the versions we test.
- *Not promised:* the browser, which the third command downloads; a Linux host that blocks Chromium's sandbox, where `explore`, `replay` and `run` exit 10 (ADR-0026); and our indirect dependencies, which pip chooses afresh at each install. Our lock and our `litellm` ban don't apply to those (SECURITY §11). No release of ours requires `litellm` directly.

```
aqa init                          # scaffold qa/config.yaml + example spec
aqa explore <spec> [--url <url>]  # coverage plan → exploration → confirmation replay → qa/.compiled/<spec id>.json (ADR-0024)
            [--plan-only]         #   write the coverage plan to the run record and stop (no browser)
            [--force]             #   explore again when the compiled script is up to date
            [--budget <name>=<value>]...  # lay a budget over config.yaml's for this run, once per name: attempts, actions_per_attempt, model_usd, minutes, resolve_seconds; without a reset hook, explore makes one attempt whatever attempts says
            [--confirm-repeat]    #   allow one confirmation that repeats side effects when the spec has no reset hook
aqa replay  <spec>... [--url <url>]  # strict replay, no LLM and no heal: each run's verdicts in its replay.json (ADR-0024's #239 amendment)
            [--mode strict|verified]  #   strict, the default, calls no model; verified also has the verifier role judge each model_verify check on the page's masked screenshot (ADR-0024's #256 amendment)
            [--json]              #   print each run's replay.json, in one JSON array, and nothing else
            [--quiet]             #   print only the runs that didn't pass; not with --json
            [--before-screenshots]  # capture the page before each step, and save it as evidence/<seq>/before_screenshot.png when the step fails (ADR-0033's #314 amendment)
aqa run     <spec>... [--url <url>]  # replay with every locator; a drift goes to the healer; a proposal in each run's replay.json, the compiled script unchanged (ADR-0024's #244 amendment)
            [--before-screenshots]  # as for replay
aqa heal    <spec> [--url <url>]  # aqa run of that one spec (ADR-0024's #247 amendment)
            [--before-screenshots]  # as for replay
aqa heal apply <proposal_id>      # write a proposal, by its ah_ id, to the compiled script, committing nothing (ADR-0024's #247 amendment)
aqa report  [<run_id>]            # write the run viewer (local HTML) into the run's record
aqa login                         # device-code auth to the SaaS
aqa upload  <run_dir>             # upload a local run
aqa --version                     # print "aqa <version>" and exit
```

Built so far: `explore`, of a `visual: model` spec too, its `model_verify` checks judged by the verifier in the attempt and confirmed by their binding (#370), and of a planned `pixel_diff`, whose first baseline its confirmation takes (#369), `replay`, with `--mode verified` of a `model_verify` check (#256), `run`, `heal`, `report`, for the records of `replay`, a verified one's included (#395), and of `run` and `heal` (#249), and `--version`. `aqa report` of an explore run comes later, `aqa login` and `aqa upload` come in M4, and `aqa init` has no milestone yet (ROADMAP).

Exit codes:

| Code | Meaning |
|---|---|
| `0` | All passed. For `explore`: compiled, including an unconfirmed script, one with a `model_verify` check and one with a `pixel_diff` check, each of which prints a warning, or a compiled script kept up to date. For `heal apply`: the proposal was written. For `aqa report`: the report was written, whatever the run's outcome |
| `1` | Expectation violated (bug). Never a finding of `explore`: there, an unexpected error, a bug or an `OSError` no owner turned into a code, with Python's traceback and no locals (ADR-0026's #53 P17 amendment) |
| `2` | Usage error, for every command, such as an option it doesn't take; for `explore`, also `--force`, `--budget` or `--confirm-repeat` with `--plan-only`; for `replay`, `--json` with `--quiet` (ADR-0024's #238 amendment); for `heal`, anything but one spec or `apply` and one id, `--url` or `--before-screenshots` with `apply`, or an id that isn't `ah_` and 12 lowercase hex digits (ADR-0024's #247 amendment); for `aqa report`, a run id that isn't a lowercase UUIDv7 in canonical form, checked before any path is built from it (#249) |
| `3` | Inconclusive. For `replay`: a step drifted, since strict replay never heals (ADR-0024's #238 amendment), a check timed out, or a step failed or a check's look raised, so neither verdict holds (ADR-0024's #239 amendment). For `run`: also a drift its heal gave up on, whose repair replay refused or that drifted again after its repair, a heal budget that ran out, and a step on a rebound target in a run that didn't pass (ADR-0024's #244 amendment), and a step a repair inserted that didn't show, as it ran, that it changed nothing, or that completed in a run that didn't pass (ADR-0024's #246 amendment and its slice 2). For `explore`: gave up (attempts or budget exhausted, a failed confirmation with no reset hook for another attempt, a model refusal with no fallback, a coverage plan that didn't parse or was cut off at the output bound, a plan that still can't be used when asked for once more (it doesn't fit its spec, or a check's target holds what the check asserts), a flaky confirmation, a target left with no locator that spells no bound value, or a publication its lock or comparison refused: another process held the lock, the spec or its subject contracts changed during the run, or the compiled file changed since the run read it (ADR-0024's #53 P16a amendment); a path with a `pixel_diff` check that no confirmation may repeat, since it may change the app and there is neither a reset hook nor a `--confirm-repeat` left, each such check named as `aN (expect[i], pixel_diff)`; or a new baseline that couldn't be published, since another file is already at its path or it didn't read back as pinned (ADR-0024's #369 amendment)). For `heal apply`: a stale proposal, whose compiled script's blob SHA no longer matches, or a publication its lock or comparison refused, as for `explore` (ADR-0024's #247 amendment) |
| `4` | Non-resumable run: an action's outcome is unknown after its intent was written, a side effect among them. `explore` lists each in `non_resumable` and its line says `non-resumable` whatever code decides (ADR-0024's #53 P12 amendment) |
| `5` | Spec error: the spec, its compiled script or the project config is invalid, a required setting is missing (a start origin, the provider's key), an expectation has no establishing check, or the compiled script has a step or check M1 can't run (a `press` of more than one key after modifiers or `visible_unoccluded` with `in_viewport: false`), a probe assertion or baseline names a probe the spec doesn't declare or a `fill_secret` step names a secret the spec doesn't reference (ADR-0024 and its #46 amendment; DATA_MODEL §7, "Checked by the loader"). For `explore`, also a `--budget` that names no budget, gives one twice or gives a value `config.yaml` couldn't hold; a compiled script that doesn't load, or that disagrees with the project's subject contracts, unless `--force`; a plan exploring can't keep, such as one holding a baseline probe check, named as `aN (expect[i], probe_equals_baseline): exploring can't compile a probe_equals_baseline check yet` (ADR-0024's #327 amendment), or a `pixel_diff` in a spec whose ID can't name the folder of its baselines: ASCII letters, digits, `.`, `_` or `-`, not starting with `.` (ADR-0024's #369 amendment); and a link where explore writes (ADR-0024's #53 P17 amendment), `.compiled/baselines` and the spec's folder in it included when the plan holds a `pixel_diff`. For `replay` and `run`, also a spec with no compiled script (`no compiled script: explore it first`), a link on the way to it, as for explore, one that doesn't load, or one replay refuses: compiled from another version of the spec, disagreeing with the subject contracts, or with a step or check above (ADR-0024's #239 amendment). For `run`, the provider's key is required, before any browser, whether or not a spec drifts (ADR-0024's #244 amendment). For strict replay, `run` and `heal <spec>`, also a spec with a `visual: model` expectation, naming `expect[<i>]`, before any reset, browser, record or model client: `explore` plans, checks and compiles one, and `replay --mode verified` checks one (ADR-0024's #255, #256, #327 and #370 amendments). In every mode, a `model_verify` assertion of an expectation not marked `visual: model`, naming `assertions[<i>] (<id>)`. For `replay --mode verified`, also a `visual: model` expectation no `model_verify` assertion establishes, and, once every spec is admitted and before any browser, a missing provider key, whether or not a spec has a `model_verify` assertion; and an unknown `--mode` is a usage error (2). For `heal apply`, also no spec root, or one that is a link; a project that doesn't load; a link at `.aqa` or `.aqa/runs`; an id no run record holds; records that differ under one id; a proposal that doesn't match its id or isn't what `aqa run` writes; one naming no spec of the project; a compiled script missing, linked or that doesn't load; and a patch it can't follow, or whose result the loader, the heal-patch validator or replay's admission refuses (ADR-0024's #247 amendment). For `aqa report`, no spec root, or a spec root, `.aqa`, `.aqa/runs` or named run directory that is a link; an id no record holds; a named run with no `replay.json`, an explore run's record or a run that didn't finish, or one whose `replay.json` is a link; no run with a `replay.json` when no id is given; and a `replay.json` that isn't a document aqa writes (#249) |
| `6` | Policy: egress blocked. The page requested a host that is neither an allowed origin, a subresource host nor expected-blocked. No finding; the run record's egress record names the refused host, or counts refused hosts when a test secret is bound (ADR-0026) |
| `7` | Heal proposals pending: for `run`, every verdict passed or is `drift_consistent`, and the run's `replay.json` holds a proposal a person applies (ADR-0024's #238 and #244 amendments) |
| `10` | No sandbox: Chromium's sandbox can't start, or the sandbox check can't prove it (`aqa_runner.sandbox.SandboxUnavailableError.exit_code`, ADR-0026), or Chromium failed after the check as its session was prepared (its context, page, init script or routes; Chromium exiting included), named by Playwright's error class only (ADR-0026's #204 amendment), or, for `explore`, `replay` and `run`, the browser's selector engines weren't registered before its session opened, a runner defect (`aqa_runner.binding.UnregisteredEngineError`, ADR-0024's #53 P15b amendment) |
| `11` | No model response: a model call got none (a provider outage, a timeout, a refused key), or a fallback got none after a billed refusal, whose cost record is kept (#41). For `run`, the run's verdicts are kept (ADR-0024's #244 amendment), and so for `replay --mode verified`, whose later `model_verify` checks call no verifier (ADR-0024's #256 amendment) |
| `12` | Test secrets can't be used: `AQA_SECRET_<NAME>` is unset, empty, whitespace-only, shorter than 4 bytes after JavaScript whitespace trimming, or with under 4 bytes without Unicode's default-ignorable, private-use and control characters, other than tab, line feed, vertical tab, form feed and carriage return, in UTF-8 or Latin-1 (when encodable), for a test secret the spec references, or the environment turns on Playwright logging that would print a value (`DEBUGP`, or `DEBUG` naming `pw:protocol` or `pw:browser`) or holds a bound value in a variable outside `AQA_SECRET_*`, in its name or its value; found before the browser starts (`aqa_runner.bound_secrets.MissingSecretError.exit_code`, `SecretLoggedError.exit_code`, ADR-0026) |
| `13` | For `explore`, `replay` and `run`: an allowed host can't be reached, the start origin included, or the egress proxy's listener stopped accepting the browser's connections after an accept error. Each is an infrastructure event (ADR-0026's #53 P8 amendment). Or the browser driver or the egress listener couldn't start, in fixed words to which the CLI adds no OS error; a driver that fails may print its own diagnostics first (ADR-0026's #53 P17 amendment) |
| `14` | For `explore`, `replay` and `run`: the reset hook failed (it answered other than 2xx, a redirect included, didn't answer within `budgets.resolve_seconds`, or couldn't be reached). For `explore`, also a phase that ended with uncertain traffic. In M1 that includes every phase whose traffic used HTTPS or a WebSocket: the proxy can't see whether a tunnel's requests were answered (ADR-0026's #53 P8 amendment) |
| `15` | The run record could not be created: the spec root is unwritable or its record directory cannot be made. Found before planning or spend, including `explore --plan-only`; the diagnostic includes no raw OS error (#53 P1). For `explore`, also when its compiled script couldn't be read at the start, before planning, or couldn't be written, or a new `pixel_diff` baseline couldn't be; a script installed before a later failure is still reported as published (ADR-0024's #53 P16b amendment). For `replay` and `run`, also when its compiled script couldn't be read, before any run, or when the run record took no more lines or couldn't take `replay.json` (ADR-0024's #239 amendment). For `heal apply`, when the project, its run records or the compiled script couldn't be read, or the script couldn't be written; a script installed before a later failure is still reported as published (ADR-0024's #247 amendment). For `aqa report`, when the run records couldn't be listed, the run's `replay.json` couldn't be read (an `OSError`, text that isn't UTF-8 or JSON, or JSON nested too deep), or the report couldn't be written (#249). For `replay` and `run`, also when the run record couldn't take `run.json` (#249) |
| `10+` | Infrastructure errors, as the rows above say |

**Which code `explore` exits with.** When more than one applies, `6 > 4 > 10 > 14 > 13 > 15 > 11 > 3 > 0` (ADR-0024's #53 P12 amendment). Spec errors (5), test secrets that can't be used (12) and a run record that can't be made (15) end the run before the egress proxy opens. A document that fails to be written after the proxy opened is 15 unless a code before it in that order applies; a compiled script installed before such a failure is still named as published.

**Which code `replay` and `run` exit with.** When more than one applies, per run and across specs, `6 > 4 > 10 > 14 > 13 > 15 > 11 > 1 > 3 > 7 > 0` (ADR-0024's #238 amendment). Spec errors (5) and test secrets that can't be used (12) are found before any run. `replay` admits every spec, in argument order, before any run sends its reset hook and before Playwright's driver starts, and the first problem stops it; strict replay calls no model and never heals, so neither 11 nor 7 applies (ADR-0024's #239 amendment). A verified replay calls the verifier but never heals, so it can end 11, never 7 (ADR-0024's #256 amendment). `run` admits the same way, then needs the provider's key, as `replay --mode verified` does.

**Up to date.** Without `--force`, `explore` keeps the compiled script, with no provider key, model call, test secret, browser or run record, when it loads, was compiled from the spec as it is (`spec_hash`) and from the project's subject contracts as they are (`compiled_by.subject_contracts`), agrees with them (no subject-contract problem), and passes replay's own checks of what M1 can run, under verified admission, so a script with a `model_verify` check of each expectation marked `visual: model` is kept (ADR-0024's #216 and #370 amendments). It prints `up to date <spec id>: <path>`, and again, on stderr, an unconfirmed script's warning and the warning of its `model_verify` checks (*The output line*). A stale script is explored again. One that doesn't load, that disagrees with unchanged subject contracts, or that verified admission refuses, such as one with a multi-key press, a probe the spec doesn't declare or a `model_verify` of an expectation the spec doesn't mark, is a spec error (5) naming each problem until it is corrected or `--force` is passed. Publication compares again under the spec's lock.

**The output line.** `explore` prints one line, `<outcome> <spec id>: <seconds>s, $<cost>`, then the compiled script's path whenever one was published, `run record: <path>` when the exit isn't 0, and `non-resumable` when an action's outcome is unknown, whatever the exit. It goes to stdout on 0, to stderr otherwise. Then, on stderr, an unconfirmed script's warning, each reason indented (one of them warns when a confirmation with no reset hook before it saw a possible side effect, ADR-0024's #54 amendment, one warns of a published script's `model_verify` checks, ADR-0024's #370 amendment, and one of the first baselines published with it, ADR-0024's #369 amendment), and `the egress record is <path>`, or `the egress record couldn't be saved to <path>` when the run couldn't write it. Once a run's test secrets are bound, every line `explore` writes is scanned with them, escaped and scanned again, and a bound value shows as `[SECRET:<name>]`; on exit 0, stdout's text and stderr's are also checked joined, as `2>&1` writes them, and what Playwright's driver prints itself is not the CLI's (ADR-0026's #53 P17 amendment). A text that would still spell one is never written: `<outcome> <spec id>: the rest is withheld, since it would spell a bound value` is, then `non-resumable` on a line of its own when the run is, each line escaped and left out if it spells one, `non-resumable` alone when the two together would, or nothing. The `model_verify` warning names each such check by its ID and its target's meaning, and the expectation it covers: only the model judges them, so a person should look at each; a confirmation replay calls no model and checks only that each one's target can be found; and text on the page can sway the model (#401; SECURITY §4 item 6). It is one of `explore.json`'s `reasons` too, changes neither the outcome nor the exit code, and isn't printed for a script with no `model_verify` check. The baselines' warning is one of the `reasons` in the same way. It gives the path of each `pixel_diff` check's baseline below the spec root, the check's ID and the expectation it covers. It asks a person to look at each before committing it: that it shows what the expectation says, since the confirmation compared it with nothing, and that it shows nothing sensitive, such as personal data, a token or a test secret's value, since explore looks only for the run's test secrets and can miss one (SECURITY §5). It says that earlier baselines stay in the folder until a person deletes them. It is printed each time explore publishes such a script, and not for one kept up to date. When a baseline was put in place and the script then wasn't, the run's reason names each such file: it stays, no script names it, and a person should look at it, or delete it, before committing. When the two streams' texts as they would be written, stdout's then stderr's, would spell one joined, each stream gets that fallback instead, and stderr nothing when the two fallbacks' join would. The exit code stays.

**The `replay` output line.** `replay` prints one line per run as it ends, in argument order: `<outcome> <spec id>: <seconds>s, $0`, then `run record: <path>` when the run didn't pass, and `non-resumable` when a side-effect step's outcome is unknown. It goes to stdout for a run that passed, to stderr otherwise, followed by each reason indented, `an allowed host or the egress proxy couldn't be reached` among them after an infrastructure event, and, after an egress block, `the egress record is <path>`, or `couldn't be saved to <path>` when the record didn't take it. Once the run's `replay.json` is written, its block ends with `  run viewer: aqa report <run_id>`, the command that writes its run viewer, on the run's own stream: a run that passed prints it after its line, and a run whose record couldn't be made or took no `replay.json` prints none (#249). A stop before any run prints its outcome, what it concerns and why, then its reasons, on stderr, and with `--json` stdout gets `[]`. `--json`'s array is checked for every bound value, never scanned as text, whose markers would break it: one that would spell a value prints as `[]`, with `the runs' documents are withheld, since they would spell a bound value` on stderr, and the exit code unchanged. Every line is scanned with every test secret the invocation bound and withheld as `explore`'s is (ADR-0024's #239 amendment). With `--mode verified`, the line labels the cost by its mode, `<outcome> <spec id>: <seconds>s, verified $<cost>`, the sum of the run's verifier cost records, `verified $0` with no call; the `run viewer` line, `--json` and `--quiet` work as in strict mode (ADR-0024's #256 and #395 amendments).

**The `run` output line.** `run` prints one line per run as it ends, in `replay`'s form with what the healer cost, its vision fallback calls included: `<outcome> <spec id>: <seconds>s, $<cost>`, then `run record: <path>` when the run didn't pass, and `non-resumable` when a side-effect step's outcome is unknown, followed by each reason indented, and `replay`'s `run viewer: aqa report <run_id>` line. It goes to stdout for a run that passed, which costs `$0` when nothing drifted, and to stderr otherwise. On `drift_consistent` it adds, indented, after that line, `heal proposal ah_<id>:`, a line `<target> (<meaning>): bound <role> "<name>"` per rebound target, none for a target the heal added, and the proposal as a unified diff of the compiled file, which shows each target the heal added and each step it inserted. Every line is scanned and withheld as `replay`'s is. The role and name are what the page's own ARIA says: a reviewer's evidence is the diff (SECURITY §4). `run` takes `--url` and at least one spec, and no `--json`, `--quiet` or `--budget` yet.

**`run`'s budgets.** `heal_turns` and `heal_model_usd` (DATA_MODEL §9) are per spec run, shared by that run's drifts, so `aqa run a b c` has three of each. A turn is one model call, a refusal's fallback included, and a drift's vision fallback call is one of them, by the project's `heal.perception`: under `hybrid`, the default, once its tree turn found no element; under `vision_only`, at every drift, as its first and only turn; and under `tree_only`, never (DATA_MODEL §9; ADR-0002's #252 and #315 amendments). A covered target's turns, one every locator finds and none can act on, are `uncover` tree turns, with no vision call under any perception, and `vision_only` takes none (ADR-0024's #335 amendment). Spend is checked after each priced response, so a run can spend up to `heal_model_usd` and one call's responses. No minutes budget bounds a run: `heal_turns` × (120 s × 3 tries + four bounded looks) is about 41 minutes at the defaults. A vision turn fits that bound: its screenshot, held to `CAPTURE_SECONDS` and `OCR_SECONDS` (5 s each), stands in for the snapshot look, and it reads the page three times after its call. An interrupted `run` loses the cost line of a call in flight, and writes no `replay.json`.

**`heal`.** `aqa heal <spec>` is `aqa run` of that one spec: the same budgets, provider key, exit codes, document (`mode: "run"`) and line. A spec passing with no drift exits 0 at `$0`, with nothing to heal. A step that failed after dispatch isn't run again, since a side-effect step is never re-executed. A file named `apply` is reached as `./apply` (ADR-0024's #247 amendment).

**`heal apply`.** `aqa heal apply <proposal_id>` writes a proposal a run made to the compiled script, in the working tree, and commits nothing: the person who typed the id reviews `git diff` and commits it. It needs no provider key, test secret, browser or start origin. Its spec root is the first found from the working directory up, at each level `qa/` and then the level itself, holding `config.yaml`; a `qa/` that is a link is refused, since it could lead into another checkout. It reads every `<spec root>/.aqa/runs/*/replay.json`, skipping a linked run or document, and counting one it can't read; records under one id must agree, since two runs on one drift hold one proposal.

A proposal file is untrusted input, so nothing in it is believed because it's there. The id typed must be the id of the file's content, so a file edited under its id is refused and one given a new id isn't found. `compiled` is never a path: the target comes from the spec, and `compiled` must be `.compiled/<spec id>.json`. `pr_head_sha` must be null, since nothing writes one until M5. The compiled script's blob SHA is taken from the bytes read now and compared, and a mismatch is `stale`. The patch takes RFC 6902's `add` and `replace` only, and its result goes through the loader, the heal-patch validator and what replay admits before it binds a secret. The first refusal stops the command, and there is no roll-up.

The write is `explore`'s (DATA_MODEL §7, *Publishing*), so it never leaves part of a file. A file as `explore` writes it is written the same way: only the patched values' lines change, and its diff is the one `run` printed. Any other file, a file `explore` wrote before #351 whose values hold a non-printable character raw among them, keeps every other path's value and key order, with its formatting normalized, and the command says so when that changed it. A byte order mark stays. It prints `applied <id> <spec id>: <path>` on stdout, then each patch path indented, and, for a file whose formatting changed, `the compiled script wasn't in the form aqa writes, so its formatting changed too`. A refusal prints `<outcome> <id>: <why>` on stderr, `stale`, `gave_up`, `spec_error` or `record_error`, with each reason indented, or `<outcome> <spec id>: <why>` for the compiled script itself. A patch's values aren't printed, except where the loader quotes one in a refusal, though a refusal's pointer can name what the file wrote. Every line is escaped (`say`), and none is scanned, since no test secret is bound (ADR-0024's #247 amendment).

**`report`.** `aqa report [<run_id>]` writes the run viewer of a finished `aqa replay`, `aqa run` or `aqa heal` run (UX_SPEC §3.5 and §6), one self-contained HTML file, into that run's record as `report.html`, and prints `report <run_id>: <path>` on stdout. Its spec root is found as `heal apply`'s is. A run id must be a lowercase UUIDv7 in canonical form, as `RunRecord.create` names a record; with none, it reports the newest run, the greatest UUIDv7 under `.aqa/runs` whose `replay.json` is a regular file, skipping a linked run or document. It refuses a spec root, `.aqa`, `.aqa/runs` or named run directory that is a link, a `replay.json` that is a link, an explore run's record (`explore.json`, `plan.json` or `attempt-1/`), a run that didn't finish, and a `replay.json` that isn't a document aqa writes: schema 1, the directory's run id, a `mode` of `strict`, `run` or `verified` (#395), an outcome of `replay`'s, and a list of verdicts. A malformed id is Typer's usage error (2); every other refusal is one fixed line, `<outcome> <run_id>: <why>`, with `report` in place of an id when none was given, on stderr, with no OS error text. No refusal writes anything. It reads only the run's own record: `replay.json`, `run.json`, `steps.jsonl`, `costs.jsonl`, each step's evidence, the repairs and heals its verdicts cite and, in a verified replay's record, the `verified/assertion-<index>/` folder a check's verdict cites, each through no link and type-checked, so a damaged file gives a fixed state, never a stop; it never loads the project or reads a spec, the config or a compiled file, so a record made before #249, which has no `run.json`, shows its goal, expectations, duration, model config, locators and heal diff as "not recorded". The cost is the sum of `costs.jsonl`, except a verified replay's: that is `replay.json`'s `verified_cost_usd`, the figure the run's line gave, and nothing is added up. A missing or null one reads "not recorded", and one that isn't text holding a finite number of 0 or more "couldn't be read" (ADR-0024's #395 amendment). The page is written whole to a new temporary file in the run's directory, forced to disk, then renamed over `report.html`, so a link there is replaced, never followed, a failed write leaves neither file, and running it again replaces the report. It binds no test secret, starts no browser and builds no model client, and opens nothing: the person opens the file. What it prints is escaped and not scanned (#249; ADR-0024's #249 amendment).

**Interrupted while exploring.** Ctrl-C during a full `explore` exits 130, and a cancellation of the calling task propagates as `asyncio.CancelledError`. Nothing is printed. The run record keeps every cost line and turn record already written, and has no `explore.json`: an interrupted explore is never finalized. A browser driver the start returned is stopped.

**Interrupted while planning.** Ctrl-C during `explore --plan-only`'s plan call exits 130, the shell's code for SIGINT, and a cancellation of the calling task propagates as `asyncio.CancelledError`. Neither has a code of its own, and nothing is printed. The run record keeps what the plan call was billed before the interruption (ADR-0024's #161 amendment). A `plan.json` that can't be written never replaces the interruption and is not exit 15: stderr gets one fixed line, `interrupted: the run record could not be written, so what the plan call was billed is not kept`.

The run's start origin is `--url`, or the project config's `base_url` when `--url` is omitted (DATA_MODEL §9). Both must be origins: a `--url` with a path is an error, not cut back to its origin. A spec's `start_url` is only a path (ADR-0026). `<spec>` is a spec file's path, and its spec root is the nearest directory, from the spec's own up, that holds `config.yaml`. `explore`, `replay`, `run` and `heal` read the whole project, so a problem in any spec of it stops the command. With `--plan-only`, the plan, its `plan_hash`, the outcome with its reasons, and the cost record of every model response go to `plan.json` in the run record, `<spec root>/.aqa/runs/<run_id>/`, whose `.aqa/` holds a `.gitignore` of `*`; the one-line summary names it. Test-secret values come from `AQA_SECRET_<NAME>` environment variables, and their bindings from the project config (DATA_MODEL §9). The provider's key comes from `ANTHROPIC_API_KEY` (M1's only provider is Anthropic), and `ANTHROPIC_API_URL` or `ANTHROPIC_BASE_URL` overrides the endpoint.

## 8. GitHub Action

```yaml
on: pull_request
permissions: { id-token: write, contents: read }
steps:
  - uses: <owner>/agentic-qa-action@v1
    with:
      url: ${{ steps.preview.outputs.url }}
      specs: "qa/**/*.spec.md"
      provider-keys: |
        ANTHROPIC_API_KEY=${{ secrets.ANTHROPIC_API_KEY }}
      secrets: |
        TEST_PASSWORD=${{ secrets.TEST_PASSWORD }}
```
Docker-based action (runs the same runner image). No SaaS secret needed — OIDC handles auth. Fork PRs don't receive OIDC tokens; the action then runs locally and reports results in the job log only.

Each `secrets:` entry reaches the runner as `AQA_SECRET_<NAME>`, bound as the project config declares. Two questions are open for M5:
- how the action runs Chromium's sandbox, since Docker actions run as root under Docker's default seccomp profile (#26);
- which config revision a CI run trusts for secret bindings (#27).
