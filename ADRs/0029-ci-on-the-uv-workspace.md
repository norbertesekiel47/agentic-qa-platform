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

- **Shards:** a `tests` matrix job runs the suite in six shards (eight since the 2026-12-29 amendment). The root `conftest.py`'s `--shard K/N` gives each shard whole test files, longest first, each to the shard with the fewest seconds so far, by `.github/shard-durations.json`; a file the table doesn't list weighs its median. Every shard collects the whole suite, so the split sees what one run would.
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

## Amendment (2026-12-24): a slow package mirror is skipped (#472)

- **Context:** three test shards lost their run to the 30-minute limit within a day (runs 51614765678, 51624415494 and 51739021515), each after 10 to 16 minutes in *Install Playwright's headless shell*. apt's nearest mirror, `azure.archive.ubuntu.com`, sent the 22.2 MB of packages at a steady 25 to 39 kB/s, while the runners' other downloads were fast. All three ran in Azure's `westcentralus`. apt never moved on: it tries the next mirror on the runner's list, `/etc/apt/apt-mirrors.txt`, when one fails, its timeout counts only silence, and it has no minimum speed.
- **Options:** (1) apt's own timeouts and retries; (2) another mirror; (3) no `--with-deps`, so no apt; (4) stop the install and retry on the same mirror; (5) only a time limit on the step.
- **Decision:** 2, once the nearest mirror has proved slow, with 5 as the bound. The factory orchestrator accepted that on 2026-12-24, and the builder added the read of the lists (below) after a probe. The maintainer said yes to this change on 2026-12-29, as it was described to them; their answer is on #472.
  - A step before the install downloads the largest package the install needs, `fonts-wqy-zenhei`, under a 10-second limit. If that fails, it warns and takes the `priority:1` mirror off the list, so apt uses `archive.ubuntu.com`. It only downloads, so the limit never stops `dpkg`.
  - The install step gets a limit of 3 minutes.
- **Why not the others:** a trickle never trips 1. 3 drops the font packages the tests run with today. 4 stays on the slow mirror, since a new connection to it was no faster. 5 alone still costs a re-run. And `archive.ubuntu.com` for every run would slow most of them: the probes below took 3 to 6 s to get the packages from it, and under 1 s from the nearest mirror.
- **The limits**, from the job logs of 356 installs in 58 runs (2026-12-24 15:27 to 2026-12-25 06:25 UTC):
  - 10 seconds: that package took over 20 s in all nine installs of a minute or more, and at most 9.4 s in the other 347. #472 reports two more slow installs since, runs 51748695132 and 51782394611, both in `westcentralus` too. The package took 266 s and 119 s in them, so the limit would have caught both.
  - 3 minutes: with six shards, an install that takes all of it, after a skipped mirror, still left about 91% of the 308 green shards time to pass. The slowest had 25 s to spare, so no useful limit fit them all. By the 2026-12-29 amendment's figures, every one of eight shards should have time for it.
- **apt's package lists are read before the limit starts** (`apt-cache gencaches`). On a cold disk that alone can take the 10 seconds: a probe on an AWS runner spent all of them on it and dropped a mirror it had never tried (run 51746647517, at 52f99c8a). On AWS's runners the install wins most of that time back: `apt-get update` then needs 2 to 4 s after its last download, against a median of 8.3 s in the 65 older logs. On Azure's it wins back little, so the read adds 1 to 5 s to a normal run.
- **Shown on GitHub's runners**, Azure's and AWS's, by the probes of pull request #502 (runs 51747608719 at 1ea4f88a and 51748205682 at 964c326f). None of them met a slow mirror, so apt's own rate limit, at 25 kB/s, stood in for one.
  - The nearest mirror slowed: the step ended after 10 to 12 s and left no `apt-get` process. The two jobs of run 51747608719 also checked apt's and dpkg's lock files after the skip, and nothing held them; the three of run 51748205682 didn't check. The install then took every Ubuntu package from `https://archive.ubuntu.com`, in 16 to 28 s.
  - Every mirror slowed: the install step failed after 3 minutes with an error that names it, and the job was over in 3 min 34 s.
  - Nothing slowed: the step took 2 to 5 s, and 9 s on one AWS runner, nearly all of it for reading the lists. In #504's own run (51748961718) it took 2 to 5 s in every shard, and 15 to 23 s together with the install. In its next green run (51755975206, at aaf899fb) it took 1 to 10 s, the 10 s on two AWS runners and again nearly all of it for the lists, and at most 34 s together with the install. Before, the install alone took 14 s at the median on Azure's runners.
- **Consequences:**
  - The step needs a runner with `/etc/apt/apt-mirrors.txt`. Without that file, as a `CI_RUNNER` switch may bring, a slow or failed fetch fails the step.
  - A renamed package would trip the step on every run. The warning shows it.
  - A runner image that already has `fonts-wqy-zenhei` makes the step a silent no-op: apt downloads nothing and exits 0, so the mirror goes untested and nothing warns. The step's log then calls the package "already the newest version", and a slow mirror is bounded only by the install's 3 minutes.
  - When the second mirror is slow too, the shard fails after 3 minutes with the step's name, and needs a re-run.
  - The step can go once [actions/runner-images#14823](https://github.com/actions/runner-images/issues/14823), this same case, is fixed.

## Amendment (2026-12-29): eight test shards instead of six (#472)

- **Context:** a shard that reaches the 30-minute limit is stopped, and its run fails. From 2026-12-24 05:42 to 2026-12-25 21:34 UTC that happened to 26 shards, eight of them on `main`, and no log shows a failed test (#472 had counted twelve). A slow package mirror, the amendment above, explains 11 of them. The other 15 had a normal install of 13 to 23 s and ran out of time on their tests. Green runs come close too: in `main`'s run 52339505324, at bb209fcf, one shard took 1,799 s of its 1,800.
- **Options:** (1) stay with six and rewrite the durations table; (2) eight.
- **Decision:** 2. The maintainer said yes to this change on 2026-12-29, as it was described to them; their answer is on #472. It replaces the 2026-12-24 choice on #425 to stay with six. #425's ten shards and its split of `test_screenshot_paths.py` aren't part of it.
- **Why not 1:** the shards are about as even as the table can make them. Rewritten from run 51818878352, it gives a slowest shard of 1,729, 1,573 and 1,651 s in the other three runs below, against 1,724, 1,631 and 1,744 s today.
- **The figures:** the seconds of the slowest shard's tests in four green runs on `main`, and what they come to in eight shards:

  | Run | Commit | Slowest of six | Slowest of eight |
  |---|---|---|---|
  | 51800309879 | b4b8d4ab | 1,724 s | 1,275 s |
  | 51814287027 | 596759e6 | 1,631 s | 1,219 s |
  | 51818878352 | 58dd27c0 | 1,615 s | 1,212 s |
  | 52339505324 | bb209fcf | 1,744 s | 1,286 s |

  - Computed on 2026-12-29 from the runs' shard records (`gh run download RUN --pattern 'shard-*'`): each file's recorded seconds, added up over `conftest.py`'s `split(files, 6)` and `split(files, 8)` with bb209fcf's durations table. The column for six matches what the shards recorded.
  - A job in these runs took 36 to 65 s on top of its tests, a normal install included, and the mirror step adds up to about 10 s. So the slowest of eight should have about 7 minutes to spare, and still finish if its install takes the whole 3 minutes.
  - They are green runs, so the slowest runners aren't among them.
- **The trade:** each run takes two more runners, of the 20 jobs that GitHub runs at once for this account (#425), and repeats the setup twice more.
  - A pull request starts 13 jobs at once instead of 11. With six shards each, three pull requests' shards fit in the 20 (18). With eight, only two pull requests' do (16), so a third waits for some of its runners.
  - The extra setup is free on GitHub-hosted runners and would be paid on Blacksmith (ADR-0019).
- **Nothing else depends on the count.** The job names and `SHARD` read `strategy.job-total`, `check_shards.py` takes the count from the records, and `main` requires `python`, not the shards.
