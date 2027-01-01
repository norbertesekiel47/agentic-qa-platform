# Agentic QA Platform

**Natural-language E2E tests that run as deterministic replays and self-heal on UI drift. CLI, GitHub App, and multi-tenant SaaS.**

> **Status: M0 (benchmark pilot), M1 (local explore and compile) and M2 (replay, heal and verdicts) complete.** [What works today](#what-works-today) lists what you can run now. M1's evidence is in [ROADMAP.md](ROADMAP.md#m1--local-explore--compile), and M2's in [ROADMAP.md](ROADMAP.md#m2--replay-heal--verdicts). This README is the public front page; sections marked *(planned)* will be filled with measured results as milestones land. No number appears here without the command and commit that produced it.

## Why

E2E suites break when the UI changes even though nothing is broken, and "AI testers" that call an LLM on every run are slow, costly, and non-deterministic. This platform uses the model only where judgment is needed:

1. **Explore once** — an agent reads a plain-English spec and drives a real browser.
2. **Compile** — the successful path becomes a deterministic script (robust locators + deterministic assertions, including visual checks like "the Pay button is visible and not covered").
3. **Replay for $0** — strict-mode runs make zero LLM calls.
4. **Heal on drift** — when a step breaks, the agent determines whether the UI merely moved (every expectation still holds → a heal proposal you accept on the PR: new locators, or an inserted replay-safe step) or an expectation is violated (a bug report with evidence). Heals never change what "correct" means.

## What works today

Explore, compile and strict replay run locally, against [Conduit](bench/apps/conduit/README.md), the first benchmark app. `aqa run` heals drift too: the exit run in [ROADMAP.md](ROADMAP.md#m2--replay-heal--verdicts) checks its verdicts on the drift and heal-aimed fixture pages, and heal on the benchmark apps is measured in M3.

![aqa replay passes read-article on the clean app at $0, then catches two planted bugs: a date one day early fails expectation 2, and a TypeError violates the js_exceptions invariant](docs/media/aqa-demo.gif)

*The terminal parts were recorded in real time from `85a48d4e`; the captions and title cards were added afterwards. The commands are under [Try it](#try-it).*

- **`aqa explore <spec>`** turns a plain-English spec into a compiled script. A LangGraph loop writes a coverage plan from the spec alone, before it sees the page. A stateless navigator then drives sandboxed Chromium over the accessibility tree. A replay with no model calls must reproduce the path before the script is marked confirmed; a path with side effects and no reset hook is written unconfirmed and says so, or isn't written at all when it has a `pixel_diff` check. For a check of how an element looks, that replay takes the first baseline image, which you review before you commit it ([ADR-0024](ADRs/0024-explore-runs.md), [ADR-0025](ADRs/0025-compiled-targets-checks-flags.md)). The five pilot scripts it compiled are in [`bench/apps/conduit/qa/.compiled/`](bench/apps/conduit/qa/.compiled/).
- **`aqa replay <spec>`** replays a compiled script in strict mode, with no model call and no heal, and writes a verdict for each step, check and invariant. A step that drifts or fails keeps a masked screenshot of the page as evidence, as a heal's first look does, and with `--before-screenshots` a step that fails keeps the page as it found it too ([ADR-0033](ADRs/0033-m1-saves-no-screenshots.md)).
- **`aqa run <spec>`** replays with every locator. A target that drifted goes to the healer, which calls the model; the rebinding it finds, or for a covered target a click it inserts, is a heal proposal in the run record, and the compiled script is unchanged. `aqa heal <spec>` is `aqa run` of one spec, and `aqa heal apply <proposal_id>` writes a proposal to the compiled script and commits nothing ([ADR-0024](ADRs/0024-explore-runs.md)).
- **`aqa report [<run_id>]`** writes the run viewer of a finished replay or run, one offline HTML file, into its private run record: the goal, the verdict, a step timeline, each step's evidence and the heal diff. For a verified replay it also shows each check for the verifier, a model: aqa's verdict, the picture, and what the verifier said, marked as a model's words ([UX_SPEC §6](UX_SPEC.md#6-local-report-viewer)).
- **Checks only a model can judge.** An expectation marked `visual: model` is judged by a model, from a masked screenshot, in `aqa explore` and in `aqa replay --mode verified`; strict replay refuses such a spec. The limit: a model that obeys text drawn on the page can pass a broken page in `verified` mode, because its `pass` is well cited. So use neither on an app that shows content someone else controls ([SECURITY.md](SECURITY.md) §4).
- **Scored against planted bugs.** The pilot harness replays the compiled scripts on the clean app and under each dev-split planted bug and benign change. It scores every pair against the [manifest](bench/manifest.v1.json): each bug must fail exactly the expectations and invariants it names. The M1 exit run, with its command, its commit and its one exception (`conduit-benign-002`), is in [ROADMAP.md](ROADMAP.md#m1--local-explore--compile).
- **Page content is treated as untrusted.** Chromium's sandbox is always on, an egress proxy confines the browser's traffic, and test secrets are filled by `fill_secret`, bound to an origin and a field, and redacted from what the model sees ([ADR-0026](ADRs/0026-local-ci-browser-boundary.md)). Prompt-injection fixtures (task hijack, decoy success, steering) run against explore.
- **Role-based model routing**, with each call's cost taken from a pinned price map ([ADR-0007](ADRs/0007-model-agnostic-role-routing.md)).

Not built yet: measured benchmark numbers (M3), the GitHub App, hosted runs and the dashboard. Order and scope: [ROADMAP.md](ROADMAP.md).

### Try it

You need uv and Docker. Explore also needs `ANTHROPIC_API_KEY`; replay needs no key.

```bash
uv sync --locked
uv run playwright install --with-deps --only-shell chromium
(cd bench/apps/conduit && docker compose up --build --wait)   # the app, on http://127.0.0.1:4100

# Replay a committed script: no model call, a verdict per step, check and invariant
uv run aqa replay bench/apps/conduit/qa/read-article.spec.md

# Turn on a planted bug and replay again, then go back to the clean app
uv run python bench/harness/flags.py set conduit-bug-001
uv run aqa replay bench/apps/conduit/qa/read-article.spec.md
uv run python bench/harness/flags.py clean conduit

# Score the script against the manifest: three replays on the clean app, then one under each dev-split case
env -u ANTHROPIC_API_KEY uv run python bench/harness/pilot.py conduit --spec read-article --repeat 3 --out .scratch/pilot-1

# Explore the spec again (calls the model; rewrites bench/apps/conduit/qa/.compiled/read-article.json)
uv run aqa explore bench/apps/conduit/qa/read-article.spec.md --force
```

The harness's other commands are in [bench/README.md](bench/README.md).

### Design decisions worth reading

- [ADR-0003](ADRs/0003-explore-compile-heal.md): explore once, compile, replay without a model, heal on drift.
- [ADR-0024](ADRs/0024-explore-runs.md): explore runs: the coverage plan, the stateless navigator and the confirmation replay.
- [ADR-0025](ADRs/0025-compiled-targets-checks-flags.md): compiled scripts: label-free meanings, the locator grammar and checks.
- [ADR-0026](ADRs/0026-local-ci-browser-boundary.md): the browser boundary: sandbox, egress and test secrets.
- [ADR-0007](ADRs/0007-model-agnostic-role-routing.md): role-based model routing and cost accounting.
- [ADR-0015](ADRs/0015-benchmark-design.md): the benchmark: planted bugs and benign changes in real open-source apps.

## Headline results *(planned — frozen test split: 40 planted bugs, 14 benign UI changes)*

| Metric | v1 target | Measured |
|---|---|---|
| Planted-bug detection rate | ≥ 85% | — |
| False-positive rate | ≤ 5% | — |
| Heal classification accuracy (UI drift vs violation) | ≥ 90% | — |
| Flake rate (30 specs × 20 replays) | < 1% of replays observed (reported as pooled rate + per-spec incidence) | — |
| LLM cost per strict replay | $0 | — |
| Median LLM cost per heal | < $0.05 | — |
| 10-step replay (local / hosted) | < 30 s | — |

The targets are PRD §6's, and change there first ([PRD.md](PRD.md#6-release-criteria-v1-targets-measured-on-the-frozen-test-split)).

Results will be reported per bug category with confidence intervals (method and sidedness stated), including misses. Tuning happens only on a separate dev split.

## How it works

```
spec.md ──explore (LLM)──► compiled.json ──strict replay (no LLM)──► pass
                                   │
                                   └─ step drifts ──► heal (LLM) ──► UI moved, expectations hold → [Accept heal] on PR
                                                                  └─► expectation violated → finding + replay evidence
```

- **Hybrid perception:** accessibility tree for precise actions, screenshots for visual verification, vision fallback for canvas/iframes.
- **Specs live in your repo** (`qa/*.spec.md`), versioned with the code they test; heals arrive as PR commits you approve, which change only locators or insert replay-safe steps.
- **Model-agnostic by design:** role-based routing (navigator / verifier / healer / vision fallback), with your own keys. Anthropic is the one provider with an adapter today; OpenRouter, OpenAI, DeepSeek and others come with the adapters [PRD FR-12](PRD.md#4-functional-requirements) plans.
- **Runs anywhere:** the same runner executes in your GitHub Actions (zero stored secrets via OIDC) or on AWS-hosted runners from the dashboard, with a sandboxed browser, per-run isolation, and connection-level egress control (hosted runs navigate and act only on verified domains).

## Architecture

Python (FastAPI, LangGraph, Playwright) · Next.js dashboard (static, on S3 + CloudFront) · AWS (hosted runners outside the VPC, one Lambda MicroVM per run, the compute M1's spike chose ([ADR-0032](ADRs/0032-hosted-compute-lambda-microvms.md)); RDS Postgres with row-level security, S3, SQS, KMS) · Clerk Organizations. Details: [ARCHITECTURE.md](ARCHITECTURE.md).

## Releases *(planned)*

- **0.1 — CLI + benchmark:** open-source CLI, frozen benchmark, local run viewer, measured numbers.
- **0.2 — CI-native:** GitHub Action + GitHub App with Accept heal.
- **1.0 — SaaS:** hosted runs, dashboard, multi-tenant orgs.

Scope and order: [ROADMAP.md](ROADMAP.md).

## Install *(from Release 0.1)*

The CLI goes on PyPI with Release 0.1 ([#400](https://github.com/norbertesekiel47/agentic-qa-platform/issues/400)) and not before. Until then, run it from a checkout, as [Try it](#try-it) does. From 0.1 on:

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install aqa-platform-cli
playwright install --with-deps --only-shell chromium
```

That gives you the `aqa` command on macOS or Linux with Python 3.14 or later, and our direct dependencies at the versions we test. It doesn't promise:

- **the browser**, a separate download, which the third command makes;
- **a Linux host that lets Chromium's sandbox start.** `aqa` never runs a browser without it, and Ubuntu 23.10 and later block it unless told otherwise ([ADR-0026](ADRs/0026-local-ci-browser-boundary.md));
- **our indirect dependencies.** pip chooses those afresh at each install, so our lock and our `litellm` ban don't apply to them. No release of ours requires `litellm` directly ([SECURITY.md](SECURITY.md) §11).

Then write a spec ([DATA_MODEL.md](DATA_MODEL.md) §6) and a `config.yaml` (§9) in your repo's `qa/`, as [Conduit's](bench/apps/conduit/qa/) are written, and:

```bash
aqa explore qa/checkout.spec.md --url http://localhost:3000
aqa replay qa/checkout.spec.md --url http://localhost:3000
aqa run qa/checkout.spec.md --url http://localhost:3000
aqa report
```

`explore` and `run` need `ANTHROPIC_API_KEY`: `explore` calls a model, and `run` calls one when a step drifts. Strict `replay` needs no key.

## Documentation

[Vision](VISION.md) · [PRD](PRD.md) · [Architecture](ARCHITECTURE.md) · [Tech stack](TECH_STACK.md) · [Glossary](CONTEXT.md) · [Constraints](CONSTRAINTS.md) · [Data model](DATA_MODEL.md) · [API](API.md) · [UX spec](UX_SPEC.md) · [Testing & benchmark](TESTING.md) · [Security](SECURITY.md) · [Roadmap](ROADMAP.md) · [Lab notes](LAB_NOTES.md) · [Decisions (ADRs)](ADRs/) · [For coding agents](AGENTS.md)

## Part of a three-project portfolio

- **Agentic QA Platform** — builds agents and generates trajectories *(this repo)*
- **Calibrated Eval Toolkit** — measures agents with human-calibrated judges and bias-corrected confidence intervals
- **MCP Defense Gateway** — blocks MCP attacks, measured on a published attack benchmark

## License

Apache-2.0; see [LICENSE](LICENSE) (ADR-0016).
