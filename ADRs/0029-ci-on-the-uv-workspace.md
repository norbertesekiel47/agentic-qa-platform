# ADR-0029: CI on the uv workspace: jobs, installs, the mypy split and the dependency audit

- Status: Accepted
- Date: 2026-09-29

## Context
#60 moves CI onto the workspace, so it runs TESTING.md §8's gates at CONSTRAINTS.md's thresholds. Until now, CI pip-installed Ruff, mypy and Playwright, and checked only `.claude/hooks` and `bench/harness` (ADR-0019, ADR-0028). Four things constrain the design:
- **The Actions allowlist.** The repository allows only GitHub-owned actions plus `fallow-rs/fallow`, and requires SHA pinning (ADR-0019). `astral-sh/setup-uv` isn't on the list.
- **The mypy leak.** One mypy run names the flat script folders through `mypy_path`, so package code can import `manifest` or `policy_guard` and pass. That code then fails for users with `ModuleNotFoundError` (ADR-0027).
- **Severity.** The audit must fail on high or critical advisories only (TESTING.md §8, SECURITY.md §11). Measured on 2026-09-29:
  - `uv audit` (uv 0.11.15, a preview command) reads `uv.lock`, but its JSON has no severity.
  - pip-audit reports no severity either.
  - GitHub's dependency graph doesn't list `uv.lock` among its supported files, so `actions/dependency-review-action` can't see our dependencies.
  - osv-scanner v2.6.0 reads `uv.lock`, and gives each advisory group a CVSS `max_severity`. On a probe lock pinning `requests==2.19.1` and `jinja2==3.1.4`, it scored the groups from 4.4 to 8.9.
- **Stale lockfiles.** An advisory can be published against a lockfile no pull request touches.

## Options
- **Installing uv:** (1) the release tarball, checked against a pinned sha256, as the `secrets` job installs gitleaks; (2) `pip install --require-hashes uv==…`; (3) `astral-sh/setup-uv`, added to the allowlist.
- **Dependency audit:** (1) osv-scanner, with our script judging its JSON by score; (2) `uv audit` plus our own script that looks up each advisory's severity at OSV; (3) `uv audit`, failing on any severity.
- **Jobs:** (1) all the Python gates in `guardrails`; (2) a new `python` job for the workspace gates and a `dependency-audit` job, with `guardrails` keeping the guard tests and the scan.
- **mypy:** (1) one run, as today; (2) two runs: the packages and `tests` with only the `src` folders as bases, then the scripts by file.

## Decision
- **uv from its release tarball** (the maintainer's choice), version 0.11.15, sha256-checked, as gitleaks is. There's no settings change, and one more third-party action would widen the supply chain. setup-python (GitHub-owned) supplies Python 3.14. `UV_PYTHON_DOWNLOADS=never` makes uv use it, or fail if it doesn't match `.python-version`, rather than download another interpreter.
- **`uv sync --locked`, then `uv run` for each gate.** `--locked` fails when `uv.lock` doesn't match the pyproject files, so every gate runs on the locked versions.
- **osv-scanner v2.6.0** (the maintainer's choice), a sha256-checked release binary, run by `.github/scripts/audit-lockfile.sh`.
  - **What fails:** any advisory group with a CVSS score of 7.0 or more, where CVSS v3's "High" band starts. A group with no score fails too, until someone reviews it. Every finding is printed with its score.
  - **Failing closed:** a scanner error fails the audit, and so does JSON the filter can't read, even on a clean exit, and so does an exit 1 with no rows.
  - **Why a script:** `tests/test_constraints.py` can run it against a fake scanner. The tests pin each rule above, and read the 7.0 from CONSTRAINTS.md.
  - **Waivers:** a reviewed advisory goes in `osv-scanner.toml` at the repository root, which osv-scanner reads next to `uv.lock`. osv-scanner itself also accepts waivers with no end date, and `[[PackageOverrides]]` that cover every package. So a test holds the file to CONSTRAINTS.md's rule:
    - only `[[IgnoredVulns]]` entries, each with just an `id`, a `reason` and an `ignoreUntil`. osv-scanner's TOML decoder matches keys case-insensitively, so an extra `ID` could override the checked one;
    - an `ignoreUntil` from today to an Exception's longest expiry. osv-scanner reads a zero date as "never expires";
    - a row in CONSTRAINTS.md's Exceptions table with the advisory's ID and `Dependency audit` as its rule.
  - **Why not the others:** option 2 would build on uv's preview JSON, which "may change without warning", and add a network lookup of our own. Option 3 would block on moderate and low advisories, a stricter bar than the one CONSTRAINTS.md sets.
- **Jobs** (the approved plan's layout):
  - `guardrails` keeps the guard tests and the policy scan. The tests run on a bare interpreter, as Claude Code runs the guard, and they still report when `uv sync` fails.
  - A new `python` job runs Ruff, both mypy runs and `pytest --cov`, in parallel with `guardrails`. pytest collects:
    - the packages;
    - `bench/harness`, whose CI step moves from unittest to pytest;
    - the guard's tests;
    - `tests/`, which holds #59's threshold checks.
  - A new `dependency-audit` job runs osv-scanner. The audit gets its own job because its result can change with no change to the code. Its name keeps it apart from `fallow`'s `fallow audit`.
  - `secrets` and `fallow` are unchanged.
- **The mypy split** (the maintainer's ticket comment):
  - `[tool.mypy]` checks `packages` and `tests`, with only the three `src` folders on `mypy_path`. A test proves that a module importing `manifest` or `policy_guard` fails with `import-not-found`.
  - The scripts run as `mypy --strict --no-explicit-package-bases .claude/hooks bench/harness`, which names each file as a top-level module. Without that flag the same command finds 16 errors, at `9f1a1db`.
  - pytest's `pythonpath = ["bench/harness"]` stays: mypy checks package tests too, so a leaked import fails there first.
- **Weekly runs** (the maintainer's call): a `schedule:` trigger runs the workflow every Monday at 06:17 UTC, so a new advisory against an unchanged `uv.lock` still fails a run. Every job but `fallow`, which runs on pull requests only, runs then.
- **The guard sees all of CI** (the maintainer's call):
  - policy_guard counted a workflow line as gate config only if it named a tool (`ruff`, `pytest`, …). So the audit's threshold, its exit, `--locked`, a trigger or a whole job could change without an ask.
  - Now every workflow line but comments and the top-level `name:` is gate config, and so is every file in `.github/scripts/`.

## Consequences
- **"New" means "not waived".** The ticket's "new high or critical findings" is read as advisories not yet waived. `dependency-audit` is a required check, so an advisory published against a dependency nobody touched turns every open pull request red, docs-only ones included. The way out is a bump, or a waiver (with the maintainer's approval) plus its Exceptions row.
- **Required checks:** `main` requires `guardrails`, `python`, `dependency-audit`, `secrets` and `fallow`. Only a repository admin can add a job there.
- **Bumps:**
  - a uv or osv-scanner bump edits the version and the sha256 in `ci.yml`, and TECH_STACK.md, together. uv's `required-version` in `pyproject.toml` still holds it to 0.11.x;
  - a new Python minor version also edits setup-python's `python-version` in `ci.yml` (ADR-0027's list); otherwise the `python` job fails to find an interpreter.
- **Runner labels:** a `CI_RUNNER` label must be Linux x64, because the jobs download linux x64 builds. The audit script uses `jq`, which GitHub's Ubuntu images include; check it on a Blacksmith image before switching. The tests need `jq` too, as macOS 15 and later ship it.
- **What the audit sees:** osv-scanner reads OSV's database, which includes GitHub's advisories and PyPI's. It doesn't catch a malicious package with no advisory yet (SECURITY.md §11).
- **Weekly failures:** GitHub notifies whoever last changed the cron line. GitHub also turns off scheduled workflows in a public repository after 60 days without activity.
- **Every CI edit asks** in Claude Code, except a comment or a plain rename of the workflow.
- **Cost:** on GitHub-hosted runners, public repositories run free. On Blacksmith, the `python` and `dependency-audit` jobs' minutes would be paid (ADR-0019).
- **Not yet in CI:**
  - the dashboard's gates and its dependency audit, at M7;
  - the benchmark smoke, at M3 with the `bench/` runner;
  - the browser tests' own steps, with #35 (TESTING.md §8).

## Amendment (2026-10-01): the audit also reads the checks image's lock

#71 audits `bench/harness/checks-requirements.txt`, the hash-locked set that `checks.Dockerfile` installs (ADR-0023), under the same rule as `uv.lock`: an advisory group scoring 7.0 or more, or none, fails. osv-scanner 2.6.0 reads the file by its name with `--lockfile`, finds the file's four pins and resolves nothing further, and scores its groups in the same JSON as for `uv.lock`. A probe file pinning `requests==2.19.1` and `jinja2==3.1.4` gave 8 groups scored 5.3 to 8.8, which the script's filter reads unchanged. Measured on 2026-10-01 at f468903 (the lockfiles are the same at 1232501), with `osv-scanner scan source --lockfile <file> --format json` (osv-scanner 2.6.0 from its container image), on the probe file, on `checks-requirements.txt` (4 packages, no findings) and, for the `--config` and two-lockfile claims, on copies with and without a nested `osv-scanner.toml`, an empty file and a missing config file.
- **One scan per lockfile.** `audit-lockfile.sh` takes `<osv-scanner> <lockfile>...`, scans each file on its own, lists every finding with its lockfile, and judges every lockfile before failing on advisories. A scanner error or an unreadable report stops it at once, as before. Given two lockfiles in one scan, osv-scanner passes over one that parses to nothing and exits 0; given that file alone, it exits 128 ("No package sources found"). A single scan would let an emptied lock pass the audit. Two CI steps would have hidden the second file's findings behind the first's failure. A call with no lockfile fails.
- **Waivers: the root file, through `--config`.** Options: (1) allow `bench/harness/osv-scanner.toml`, and extend the waiver test and the guard to it; (2) pass the root `osv-scanner.toml` with `--config` for every scan. Chose 2. osv-scanner reads a waiver file beside a scanned lockfile (measured), so under 1 each new lockfile would open a waiver file that the test doesn't read. With `--config` it reads only that file, and ignores one beside the lockfile (measured). The waiver test and the guard already cover the root file, and 1 would have touched the guard's tests. The cost is that `--config` to a missing file exits 127, so the root `osv-scanner.toml` now exists, with no waiver, and `test_the_repo_waivers_follow_the_rule` fails if it goes. A waiver's ID applies to every audited lockfile; its Exceptions row's path says where it was found. This replaces "which osv-scanner reads next to `uv.lock`" in the Waivers bullet above.
- **Consequence.** An advisory against a pin in the checks lock turns every pull request red, the weekly run too, as for `uv.lock`. The way out is a bump or a waiver. For greenlet, pyee and typing-extensions, a bump is the Dockerfile's `uv pip compile` command with `--upgrade-package <name>`: without it uv keeps the pins the output file already has (measured on uv 0.11.15: an existing `pyee==13.0.0` stayed, and moved with the flag). playwright is pinned by `checks-requirements.in` to the base image's tag, so an advisory against it needs the `.in` pin, the image's tag and digest, and TECH_STACK.md moved together. Still unaudited: `checks-requirements.in` (the lock covers what it lists) and the base image, which the digest pins (image scanning is M8's, SECURITY.md §11).
- **litellm.** The `constraint-dependencies` ban doesn't reach this second, hash-locked install path, so `tests/test_lockfile.py` fails when `checks-requirements.txt` lists litellm (ADR-0027's amendment of this date covers `uv.lock`).

## Amendment (2026-10-01): a uv bump also edits Renovate's constraint

ADR-0031 adds `constraints.uv` to `.github/renovate.json` and lists everything a uv bump edits, which now includes it.

## Amendment (2026-10-23): the tests run in shards

The `python` job took 42.5 minutes at `da41055` (run 39913532874), 42 of them in `uv run pytest --cov`.

- **Shards:** a `tests` matrix job runs the suite in six shards. The root `conftest.py`'s `--shard K/N` gives each shard whole test files, longest first, each to the shard with the fewest seconds so far, by `.github/shard-durations.json`; a file the table doesn't list weighs its median. Every shard collects the whole suite, so the split sees what one run would.
- **Coverage:** each shard runs `pytest --cov --cov-report= --cov-fail-under=0` and uploads its `.coverage` with a record of what it collected and ran. A shard measures part of the suite, so pytest-cov's floor check is off there, as it is for any partial run. `pyproject.toml`'s `[tool.coverage.*]` settings don't change.
- **`python` stays the required check, and keeps the floor:** it needs `tests` and always runs, since a skipped required check passes. It downloads the shards' files only when every shard passed. `.github/scripts/check_shards.py` then fails unless the records cover shards 1 to N once each, agree on the collection, and ran each collected test exactly once. So a failed, cancelled or skipped shard fails `python`. Then `coverage combine` and `coverage report` apply `fail_under` to the combined data, and `coverage json` prints the total to the hundredth. Ruff and both mypy runs stay in `python`; the scripts run also checks `.github/scripts` and `conftest.py`.
- **Consequences:**
  - `actions/upload-artifact` and `actions/download-artifact` join the actions CI uses; both are GitHub-owned.
  - Each shard repeats the setup, about 35 seconds. That's free on GitHub-hosted runners and paid on Blacksmith (ADR-0019).
  - When the shards drift apart, rewrite the table from a main run's records with `check_shards.py --durations`.

## Amendment (2026-12-10): the benchmark's PR smoke and nightly run move to M5 (#366, D6)

TESTING.md §1 and §8 list a benchmark PR smoke and a nightly dev-split run, and this ADR's "Not yet in CI" list puts the benchmark smoke at M3. This settles when either reaches CI. Neither exists today, and no workflow changes here.

- **Options** (#366):
  - (a) A keyless PR smoke: Conduit dev cases in Docker on CI with heal cassettes. It needs a small paid recording, a new required job and workflow approval.
  - (b) Defer both to M5, and amend TESTING.md §1 and §8.
  - (c) Also a nightly live run on a budget-capped key in CI secrets.
- **Chosen: (b)** (the maintainer, 2026-12-10, #366): both the PR smoke and the nightly run move to M5. (a) stays an optional ticket, #366's T40, which has no issue yet.
- **Why** (#366): two apps' Docker builds in CI plus cassettes is a large job for a check the test suite mostly covers already, and a nightly live run needs a CI provider secret the project doesn't hold yet.
- **Consequences:**
  - It supersedes, without editing them: this ADR's "Not yet in CI: … the benchmark smoke, at M3 with the `bench/` runner", which is now M5; and ADR-0015's 2026-09-27 amendment's "for building and PR smoke tests", in so far as the dev split's PR smoke waits for M5.
  - TESTING.md §1, §5 and §8 and ROADMAP's M5 say so.

## Amendment (2026-12-22): orjson is locked out, not waived

- **Context:** four new advisories against orjson turned `dependency-audit` red on every pull request (#404). At `main`'s `0e61a9b7`, `audit-lockfile.sh` with osv-scanner 2.6.0 lists PYSEC-2026-4403 at CVSS 8.2, 4404 at 8.4, 4405 at 6.8 and 4406 at 9.8 against the locked 3.12.0. No fixed release exists: 3.13.0, the latest, is affected too. orjson came in only through langsmith and langgraph-sdk; nothing of ours imports it.
- **Options:** (1) four waivers until 2027-01-10, each with its Exceptions row; (2) the langsmith and langgraph-sdk releases that require `meteorjson`, Trail of Bits' patched fork of orjson, instead.
- **Decision:** 2, the maintainer's choice on 2026-12-22. A waiver would have kept a library with a critical, publicly demonstrated memory-corruption bug in the runner's process. The maintainer delegated the rest to the factory orchestrator, which accepted the fork's three advisories (below).
- **Consequences:**
  - No waiver exists, so `osv-scanner.toml` stays empty.
  - We now depend on a temporary fork. Trail of Bits promises security fixes until 2027-05-31, and guarantees neither support nor a handoff after that ([their post, 2026-12-10](https://blog.trailofbits.com/2026/12/10/unpatched-critical-vulnerabilities-in-orjson/)). TECH_STACK.md §7 says what to check before then.
  - `meteorjson` 3.13.0, its only release on 2026-12-22, has [three published medium advisories](https://github.com/trailofbits/meteorjson/security/advisories) with no score and no fixed release: GHSA-qqhf-38q8-r27p, GHSA-qrww-563p-hxwh and GHSA-42ff-wvjr-wm4m. orjson 3.12.0 has the same bugs. OSV doesn't list the three yet; if it imports one unscored, `dependency-audit` fails until a fixed release is locked (#411).
  - The audit won't raise that date: it can't flag an unmaintained package that has no advisory.

## Amendment (2026-12-23): ten shards, with the screenshot-paths tests in two files (#425)

Pull requests land one at a time, each after a full CI run on the latest `main`, so a run's length sets the pace. Five runs with six shards took from 22m02s (51376781621, `e3e142b4`) to 25m28s (51320365359, `87ad9b35`); the others are 51334542399, 51346302460 and 51349181063. A shard takes whole files, and in those five runs `test_screenshot_paths.py` alone took 732.8 to 849.8 seconds, by their shard records. This supersedes "in six shards" in the 2026-10-23 amendment; the rest of that amendment stands.

- **Decision:** the `tests` matrix has ten shards, and `test_screenshot_paths.py`'s four paths run in two files. The old file keeps the `drifted` and `failed` paths, #328's test, every helper and every assertion. `test_screenshot_paths_heal_and_before.py` runs the `heal` and `before` paths through the old file's `evidence_shows_no_bound_value`. The collected tests are the same once the file name is left out.
- **Options for the count:** the longest shard's minutes of tests, on the table this change commits:

  | Shards | 6 | 8 | 10 | 11 | 12 | 14 | 15 |
  |---|---|---|---|---|---|---|---|
  | Longest shard | 19.1 | 14.3 | 11.4 | 10.4 | 9.5 | 9.4 | 9.4 |

  ```bash
  uv run python -c 'import json; from conftest import split, DURATIONS
  t = json.loads(DURATIONS.read_text())
  for n in (6, 8, 10, 11, 12, 14, 15): print(n, max(round(sum(t[f] for f in s) / 60, 1) for s in split(list(t), n)))'
  ```

- **Why ten:** GitHub runs at most 20 jobs at once for this account (#425). Two runs' ten shards fill those exactly. From 11, two runs have at least 22 shards, so the second run's last ones wait until the first run's shards end, a whole round. `main`'s run after a landing and the next landing's run usually overlap, so that would be the common case. More shards would shorten only a run that is alone.
- **When runs overlap:**
  - A pull request's run starts 15 jobs: the ten shards, `guardrails`, `dependency-audit`, `secrets`, `fallow` and `floor`. A run on `main` starts 13, without the last two.
  - **Two runs** start 28 or 30 jobs. The jobs over 20 wait only for the short ones, of which `guardrails` is the longest, at about two minutes (2m00s in run 51380837842, `7d545769`). Then the 20 shards run together.
  - **Three runs:** the third's shards wait until the first's end, so it takes about two rounds. That is worse than with six shards, when three runs' 18 shards fitted in 20.
- **Options for the split:**
  - (1) Two files, the old one kept: chosen. The assertions stay where they were, so the diff shows that none changed.
  - (2) A file per path, or more. With two files the ten shards are already even, so more files gain nothing, and each repeats the fixture and the test's declaration.
  - (3) Delete the old file, and move the helpers and assertions into a module that isn't a test file. pytest rewrites the assertions of `test_*.py` modules, so a failure there would lose its detail.
  - (4) One file, as before. In each of the five runs above it took longer than a tenth of the suite's seconds (693.7 to 707.4), so it would have set the longest of ten shards. In the run that measured the table it didn't: the two files took 680.4 seconds together, against a tenth of 686.4.
- **The table's source:** run 51380837842 at `7d545769`, #425's pull request's first run, through `check_shards.py --durations`. It is a pull request's run because no run on `main` has the new file yet, and an unlisted file weighs the table's median, 12.45 seconds, while the new file took 351.5. Later refreshes still use a `main` run.
- **Consequences:**
  - Four more shards repeat the setup. That stays free on GitHub-hosted runners and is paid on Blacksmith (ADR-0019).
  - `test_screenshots.py` (564.8 seconds in the new table) is less than a tenth of the table's total, so it stays whole.
