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

## Amendment (2027-01-01): how a tag builds and publishes the three distributions (#396)

The three distributions have D7's names, and `.github/workflows/release.yml` publishes them from a pushed `v*` tag. Nothing is on PyPI until #400 cuts Release 0.1. The choices below are the factory's, from #396's spec and the reviews of its pull request. The maintainer's approval of the workflow file and the build script is asked for there. The tag ruleset, the environments and the publishers are theirs to make, and on 2027-01-01 none existed.

- **The tag gives the version, and must agree with the pyproject files.** `vX.Y.Z` releases X.Y.Z, and `vX.Y.ZrcN` is a pre-release of it, for TestPyPI only. `.github/scripts/build_release.py` refuses any other form, and a tag whose X.Y.Z isn't what all three `packages/*/pyproject.toml` say.
  - It writes the tag's version into a temporary copy of the packages and builds that, so the pyproject files stay at X.Y.Z and a rehearsal commits nothing.
  - A rehearsal is a version of its own, `0.1.0rc1`, because an index never takes another file under a name it has had: a rehearsal at `0.1.0` would use up `0.1.0`'s names on TestPyPI, and #400's run would fail there.
  - *Turned down:* bumping the pyproject files to `0.1.0rc1` for a rehearsal, two more commits and re-locks each time.
- **Each package requires its siblings at exactly its own version, written at build time.** The three share internals with no stable API, so mixed versions aren't supported.
  - *Turned down: no version.* `pip install aqa-platform-cli==0.1.0` could then install a later core beside it.
  - *Turned down: a range,* such as `~=0.1.0rc0`. It promises that 0.1.1's core works under 0.1.0's CLI, which nobody tests, and it lets pip install pre-releases.
  - *Turned down: an exact pin in the committed pyproject files.* `tests/test_dependency_updates.py` takes each for a third-party pin that TECH_STACK.md must track, and each bump would edit three more lines.
- **One GitHub environment per package and index:** `testpypi-core`, `testpypi-runner`, `testpypi-cli`, `pypi-core`, `pypi-runner` and `pypi-cli`. PyPI holds a pending publisher unique on its owner, repository, workflow file and environment, without the project's name, so three packages can't share an environment (`PendingGitHubPublisher` in `warehouse/oidc/models/github.py`, read at `pypi/warehouse` 36d7542b on 2027-01-01). It also allows three pending publishers per account (`warehouse/accounts/views.py`), which these use up on each site.
  - *Turned down:* one environment, `pypi`, with each publisher registered after the run before had turned the last one into a project. That takes three runs, with a step by hand between them.
- **GitHub's settings decide who can publish, not the workflow.** PyPI checks neither the branch nor the tag of a run (`ref` is in `__required_unverifiable_claims__` in the same file), so the workflow's own check that the commit is on `main` can be edited away on a branch. These can't (SECURITY.md §11):
  - *A required reviewer on the `pypi-*` environments,* the maintainer, who approves only a run that their own tag push started.
  - *Tags that match `v*` only, on all six environments.* GitHub sets such patterns for branches and for tags separately, so a branch called `v0.1.0` doesn't match. The reviewer sees a ref's name and could take one for the other.
  - *A tag ruleset* on `v*` that restricts creations, updates and deletions to the repository's admin, who is the maintainer. Updates count because moving a tag pushes it again. It closes the tag route, TestPyPI included. PyPI's security model asks for the same protection.
- **Each environment is made before its publisher.** GitHub creates a missing one when a run first names it, and it "will not have any protection rules" ([its docs](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)). A publisher made first would then be open to any pushed branch. `gh api repos/norbertesekiel47/agentic-qa-platform/environments --jq '.environments[] | [.name, (.protection_rules | map(.type))]'` shows which environments exist and the kinds of rule on each.
- **Publishers are made shortly before their first tag.** PyPI deletes a pending one after 30 days (`PENDING_PUBLISHER_EXPIRY_DAYS` in `warehouse/oidc/tasks.py`, at the same commit), and #400 waits for other issues. So the three on pypi.org wait until `v0.1.0` is near, and the maintainer looks that all three are still listed before pushing the tag. The first upload turns a pending publisher into a normal one, which doesn't expire.
- **On the first release, `pypi-cli` is approved last,** once `pypi-core` and `pypi-runner` have both uploaded. A pending publisher doesn't reserve its name, and PyPI drops it when another account creates the project. The workflow's three uploads run side by side, so without this order the CLI could go up requiring a stranger's `aqa-platform-runner`. Only the maintainer's approvals hold the order, not the workflow. After the first release the names are ours.
- **Read in GitHub's documentation on 2027-01-01, and not tried here:** the tag patterns, the rules on tags, and a reviewer choosing which waiting environments to approve ([environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments), [rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets), [reviews](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/review-deployments)). GitHub documents that an environment's name may come from the matrix, and that a job waits for the rules of the environment it names. It shows no example of both together. The rehearsal is the first proof of that for the tag limit, and the first release for the separate approvals.
- **`uv publish`, at the uv that CI pins.** It does trusted publishing itself, on any index that serves `/_/oidc/audience` and `/_/oidc/mint-token` (`crates/uv-publish/src/trusted_publishing/pypi.rs` at 0.11.15). `--trusted-publishing always` makes it fail when GitHub gives no identity.
  - *Turned down:* `pypa/gh-action-pypi-publish`, PyPA's action. The repository's Actions allowlist admits only GitHub's own and fallow (ADR-0029), so it would be refused.
  - A publish job that failed part way is run again as it is: PyPI ignores an identical file (uv's [package guide](https://docs.astral.sh/uv/guides/package/)).
- **No attestations (PEP 740).** `uv publish` uploads them but doesn't make them (the same guide), and making them needs another tool or an action outside the allowlist. The SBOM comes with M8 (ROADMAP.md).
- **What `pip install aqa-platform-cli` doesn't guarantee.** A wheel carries our direct dependencies' exact versions and nothing more. pip chooses the indirect ones afresh, so `uv.lock`'s versions and hashes, and the `litellm<0` ban (ADR-0007), don't reach a user's environment. The browser is a separate download, and a Linux host may block its sandbox (ADR-0026).
  - The script refuses a release whose own requirements name `litellm`, and that is all we claim.
  - *Turned down:* pinning every indirect dependency in the wheels. It would put the whole lock into the packages' metadata, conflict with anything else in the same environment, and keep a security fix out until our next release.
- **The build is tested before the merge, and the publishing isn't.** `tests/test_release.py` runs the build script offline for both kinds of tag and reads the workflow file, in the existing test shards. The workflow's jobs aren't gates and can't be required checks (TESTING.md §8). The first proof of an upload is the rehearsal: `v0.1.0rc1`, which the maintainer pushes after the merge.
