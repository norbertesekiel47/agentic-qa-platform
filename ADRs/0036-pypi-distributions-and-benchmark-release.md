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

## Amendment (2027-01-01): the tag `bench-v1` names the runs' commit, and the release is made and checked by a command (#399)

D8's (a) asks for a tag `bench-v1` and a GitHub release, and says neither which commit the tag names nor how the release is made. The choices below are the factory's. The maintainer hasn't reviewed them, and decides by pushing the tag. None of it costs anything: no paid service, no workflow and no model call.

**Three commits matter,** and no two of them can be one:
- **the freeze commit,** which #389 records in TESTING.md §5. `run.py` refuses the test split there, since it has no content hash file;
- **the runs' commit,** which the test split's results file holds as `commit`. It has to be on `main` before the runs start, since the tag publishes it with its whole history, and `make` refuses one that isn't in the history of the commit with the results;
- **the commit with the results,** on `main`, which holds the start records and `bench/results/`.

**The tag names the runs' commit.** A clone of the tag alone has no ref with a start record, so the guard (ADR-0022) lets a stranger start each app there as a first run, with the command as it was published, on the code that made the numbers. One line compares the tag with the results file. The tagged tree can't have the test split's results file, which is named after that commit, so the release holds it.
- *Turned down:* tagging the commit with the results. There a reproduction is a second run with one more option, a `--rerun-reason`, on code that may have moved since the runs.
- *Turned down:* changing the guard to let an ordinary clone through. It is what keeps the test split to one run for each app, and a clone of the tag alone passes it as it is.
- *Turned down:* an annotated tag. Cloning one prints a warning that the tag isn't a commit, and `git rev-parse bench-v1` prints the tag's own ID.

**An ordinary clone is refused,** because its `main` holds our start records, and so is the tag's clone after `git fetch --tags`, once a later tag holds them. bench/README.md and the release's text say so, and a test tries the README's own clone line, and those two cases, on the guard.

**The release's text is generated and checked.** `bench/harness/bench_release.py make` writes the text and the files from Git alone, so the same commits give the same bytes, and `check` makes both again and names each difference, in the published release too. The whole text is compared and not only its hashes, because a changed command would matter as much as a changed hash. So `check` has to run from the commit that the release was made at, which the text names.
- **No figure is in the text.** The results files in the release have them, each with its interval.
- **Each command gets `uv run python` in front.** A results file holds only what came after it, such as `bench/harness/run.py conduit ...`, which nobody can run as it stands. Nothing else in a command is changed, and no option is taken out of one.
- **What a results file holds can't change the text's structure.** Commands and reasons stand in fences that nothing in them can end, and are refused when they aren't one line of printable characters. So is a command that `run.py` or `flake.py` wouldn't have recorded, since the text says to type it as it stands, and an `@name` in an app's name or a machine, which GitHub makes a mention of even when it is escaped.

**What `check` can't see:** where the tag points, whether the freeze commit is the one that TESTING.md §5 records (it takes the one that the text names), a results file that was edited by hand before it was committed, and whether the Markdown beside a JSON is that JSON's. bench/README.md has a step for the first two.
