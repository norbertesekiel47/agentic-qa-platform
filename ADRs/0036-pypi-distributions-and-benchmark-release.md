# ADR-0036: PyPI distribution names, trusted publishing and the benchmark's `bench-v1` release

- Status: Accepted
- Date: 2026-12-10

## Context
Release 0.1, after M3, promised "CLI on PyPI, benchmark repo, run viewer, README with cited numbers" (ROADMAP, before this ADR). #366 asks two questions about the first two, D7 and D8, and the maintainer answered both on 2026-12-10.
- **The distributions today.** The workspace's three distributions are `aqa-core`, `aqa-runner` and `aqa-cli` (`packages/*/pyproject.toml`), imported as `aqa_core`, `aqa_runner` and `aqa_cli` (AGENTS.md §3). Nothing publishes them: `.github/workflows/` holds `ci.yml` and `floor.yml` only.
- **Credentials for CI.** ADR-0013 chose GitHub OIDC for the Action's uploads over long-lived keys that can leak, and cites PyPI's trusted publishing as the practice it mirrors. AGENTS.md rule 9 keeps secrets out of code, logs and command-line arguments.
- **The benchmark today.** It lives in this repository's `bench/`, and its harness imports runner internals: `aqa_runner.executor`, `aqa_runner.evaluation`, `aqa_runner.invariants`, `aqa_runner.egress_proxy` and others (`bench/harness/*.py`).

## Options
**D7, the distribution names** (#366):
- (a) Rename the three distributions to `aqa-platform-core`, `aqa-platform-runner` and `aqa-platform-cli`; the import names stay the same.
- (b) One distribution bundling the three import packages.
- (c) Keep `aqa-cli` and `aqa-runner`, and rename only core.

**D7, publishing** (#366): trusted publishing (GitHub OIDC, a release workflow on a tag), or an API token in a secret.

**D8, the benchmark's release** (#366):
- (a) This public repository's `bench/`, tagged `bench-v1`, with a GitHub release holding the manifest, hashes and results.
- (b) A separate repository exported from `bench/` at the tag, its harness pinned to the PyPI release. The harness imports runner internals, so those would become a public surface.

## Decision
The maintainer accepted #366's recommendation for both on 2026-12-10.
- **D7: (a), with trusted publishing.** The distributions are to become `aqa-platform-core`, `aqa-platform-runner` and `aqa-platform-cli`, with the import names kept as `aqa_core`, `aqa_runner` and `aqa_cli`, and to publish through trusted publishing: GitHub OIDC, from a release workflow on a tag. Trusted publishing keeps a long-lived PyPI token out of the repository's secrets, as ADR-0013's OIDC choice keeps stored keys out of the Action and as AGENTS.md rule 9 asks. #366 gives no reason for (a)'s names over (b) or (c) beyond the recommendation.
- **D8: (a) for Release 0.1, and (b) when M8's one-command reproduction needs it.** `bench/` in this repository is to be tagged `bench-v1`, with a GitHub release holding the manifest, hashes and results. (b) would turn `aqa_runner.executor` and the harness's other runner imports into a public surface (#366).

## Consequences
- **#396** renames the three distributions and adds the release workflow. The workflow file is approval-class under the floor (AGENTS.md §5; ADR-0028), and the PyPI and TestPyPI pending publishers are the maintainer's to set. Until #396 lands, the names stay `aqa-core`, `aqa-runner` and `aqa-cli`, and no workflow publishes them.
- **#399** tags `bench-v1` and publishes the GitHub release holding the manifest, hashes and results.
- **#400** cuts Release 0.1. ROADMAP's Release 0.1 names `bench/` tagged `bench-v1`.
- **D8's (b)** waits for M8's one-command reproduction (ROADMAP M8's exit). Until then the harness's runner imports stay internal to this repository.
