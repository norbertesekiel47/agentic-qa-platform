# ADR-0028: The quality bar: coverage, complexity, the Ruff rule set and the floor guard

- Status: Accepted
- Date: 2026-09-29

## Context
#59 writes the quality bar down in CONSTRAINTS.md and makes each number fail a local run when it's crossed. ADR-0027 left it the Ruff rule set, pytest's strict mode and every threshold. The maintainer settled the coverage floor, the complexity checker, the rule set and the floor guard in an interview on 2026-09-29, and four more choices while it was built. Measurements:
- **Coverage,** at `4d372fd`: `uv run pytest --cov` measures 94.09%. Removing `toggle_checks.py` from `omit` gives 84.02%. Removing `patch = ["subprocess"]` gives 57.71%, with the guard at 0%, because its tests run it as a subprocess.
- **Complexity,** at `c54d955`: `ruff check --select C901 --config 'lint.mccabe.max-complexity=9' .` finds two functions at 10, `check_file_edit` and `_validate_case`, and none above. `uvx complexipy@8.0.1 packages bench/harness .claude/hooks` finds six functions with a cognitive complexity above 15, the highest at 24.
- **Ruff,** at `c54d955`: `ruff check --select ALL .` gives 754 findings. `ruff check --show-settings` lists 413 rules in Ruff 0.16.9's default set, BLE001 and S110 among them (LAB_NOTES, 2026-09-29).

## Options
- **Coverage tool:** (1) pytest-cov with coverage.py; (2) coverage.py alone: `coverage run -m pytest`, `coverage combine`, `coverage report`; (3) diff-cover, on changed lines.
- **Coverage floor:** (1) hold today's 94%; (2) a round 90%; (3) changed lines only.
- **Test-first modules** (TESTING.md §2): (1) 100% line and branch per module, from the first one; (2) the overall floor only.
- **`toggle_checks.py`:** (1) excluded; (2) measured, which puts the total at 84.02%.
- **A module in a workspace member that no test imports:** (1) counted, with `include_namespace_packages`; (2) coverage's default, which leaves it out of the total.
- **Complexity:** (1) Ruff's `C901` with its Pylint size rules; (2) complexipy's cognitive complexity at 15, fallow's limit for TypeScript; (3) both.
- **`toggle()`'s six arguments:** (1) `max-args = 6`; (2) a parameter object, keeping Ruff's default of 5.
- **Ruff rule set:** (1) a curated, explicit list; (2) `ALL` minus ignores; (3) Ruff's defaults plus more families (`extend-select`).
- **Default rules the curated families leave out:** (1) keep them in the list; (2) drop them.
- **Floor guard:** (1) extend policy_guard's per-call checks now, with a `--diff` mode for CI as a follow-up; (2) per-call checks only; (3) both now.
- **`[tool.uv.sources]`,** where a git or path source for a package overrides a `constraint-dependencies` ban on it: (1) an entry other than a workspace member asks; (2) sources never ask.
- **`contextlib.suppress(Exception)`,** which Ruff's `SIM105` suggests in place of `try`-`except`-`pass` and no Ruff rule flags: (1) policy_guard refuses it; (2) CONSTRAINTS.md names it as a gap.
- **Markdown in `ruff format`:** (1) keep Ruff's default `include`, which formats Python blocks in docs; (2) narrow `include` to Python files.
- **pytest:** (1) `strict` mode, with warnings as errors; (2) pytest's lenient defaults.

## Decision
- **pytest-cov 7.1.0 with coverage 7.16.2; the gate is `uv run pytest --cov`.** One command measures and fails, and pytest-cov combines the subprocess data itself; coverage alone needs three commands. diff-cover needs a base branch, which the local gate doesn't have. `--cov` stays out of `addopts`, so a run of one file isn't held to the whole suite's floor. `patch = ["subprocess"]` measures the guard and the CLI, whose tests run them as subprocesses.
- **Hold 94%, rounded to a whole percent** (`precision = 0`), and raise it by hand. A round 90% would let coverage fall four points unnoticed, and changed-line coverage needs a base branch too.
- **Test-first modules at 100% line and branch,** from the first one. Its ticket adds the per-module command (CONSTRAINTS.md, Planned).
- **`toggle_checks.py` is excluded.** It runs only in the checks image (ADR-0023), where no unit test reaches it.
- **`include_namespace_packages = true`** (the maintainer's call). Workspace members have no `__init__.py` above `src/`, so without the option an untested new module in `packages/` would drop out of the total instead of counting as 0% (LAB_NOTES, 2026-09-29). Today's total is unchanged.
- **Ruff `C901` ≤ 10 and the Pylint size rules:** returns 6, branches 12, arguments 6, positional arguments 5, statements 50. Each limit is set explicitly, so a Ruff upgrade can't move it. All but arguments are Ruff's defaults, and nothing exceeds them today. complexipy would be one more tool with its own config, and its six functions above 15 would each need a refactor or an exception.
- **`max-args = 6`,** today's maximum (`toggle()`). Its `only` became keyword-only, so positional arguments stay at 5. A parameter object for one function adds a concept.
- **A curated, explicit list of families.** `ALL` gives 754 findings and turns on every rule a Ruff upgrade adds; `extend-select` lets an upgrade change the base set. Not selected: D, COM, CPY, EM, TC, INP; ANN, because mypy `strict` covers annotations; FBT, because Typer options are bools; PGH, because policy_guard owns suppression comments and each floor rule has one enforcer. `E501`, `PLR2004`, `TRY003`, `S603` and `S607` are ignored, each with its reason in `pyproject.toml`. Per-file ignores cover unittest-style tests, pytest's plain asserts, scripts that print, a fake that keeps its protocol's signature, and four reviewed false positives.
- **The list keeps Ruff's default rules** that those families leave out (the maintainer's call): the YTT, EXE, INT, FA and PYI families, and PGH005, TC004, TC005, TC007, TC010 and D419. Otherwise 72 rules that ran before would stop: the difference between the enabled rules that `ruff check --show-settings` lists before and after, at `c54d955`. None has a finding today. PGH005 is `invalid-mock-access`, not a suppression rule.
- **policy_guard stays the floor's one enforcer beyond Ruff and mypy,** extended per call now: it refuses an unimplemented stub outside tests and a test disabled in code (`__test__ = False`, `self.skipTest()`). It asks before an edit that leaves fewer assertions or test definitions, before a shell command that may delete, move or rewrite a test file (`git checkout` or `git restore` from another ref included, even chained with a commit), and before any change to CONSTRAINTS.md, `[tool.uv]` or a `[tool.uv.sources]` entry other than a workspace member (the maintainer's call: such a source overrides the litellm ban). mypy's `empty-body` already rejects `...` and `pass` bodies that should return a value, so the stub rule covers only `raise NotImplementedError` and its TypeScript form. A `--diff` mode for CI is a follow-up: CI's `--scan` sees file contents, not a deleted test or a changed config.
- **policy_guard refuses a new `suppress(Exception)` or `suppress(BaseException)`** (the maintainer's call). Ruff's `BLE001`, `S110` and `S112` catch a broad `except` that swallows the error, but `SIM105` then suggests `contextlib.suppress(Exception)`, which no Ruff rule flags, so the linter's own fix would get around the floor. An ADR citation excuses it, as it does the other refused rules.
- **Markdown stays in Ruff's `include`.** No doc has a Python block today, and `ruff format` fixes any that appears.
- **pytest `strict = true` and `filterwarnings = ["error"]`.** Both pass today. Strict mode catches a mistyped marker or config key and an `xfail` test that starts passing, and a warning fails the test that raised it.

## Consequences
- CONSTRAINTS.md owns the numbers and `pyproject.toml` mirrors them. `tests/test_constraints.py` checks each number on both sides of its boundary, and changing either file asks the maintainer.
- A new ignore, per-file ignore or exception changes gate config, so it needs the maintainer's approval.
- CI runs none of this until #60 moves it onto `uv`. Until then CI lints and type-checks `.claude/hooks` and `bench/harness` with these settings, and runs the unittest suites and `--scan`.
- The `--diff` follow-up brings deleted tests, stripped assertions and config changes into CI.
- policy_guard is near its 1000-line limit, so the `--diff` follow-up starts by moving its rule tables into a sibling module.
- An upgrade of Ruff can add rules to its default set that this list doesn't pick up. Compare `ruff check --show-settings` before and after each upgrade (LAB_NOTES, 2026-09-29).

## Amendment (2026-09-29): CI runs the bar

ADR-0029 moves CI onto these commands. Its `python` job runs Ruff, mypy (now in two runs) and `uv run pytest --cov`, so every threshold here fails a pull request. policy_guard also asks before a change to `osv-scanner.toml`, where the dependency audit's waivers live, to `.github/scripts/`, and to any line of a CI workflow but comments and the top-level `name:`.

## Amendment (2026-10-01): the floor in CI, through `policy_guard.py --diff`

#66 is the `--diff` follow-up above. The maintainer settled each choice below when approving its plan.

- **The split.** The guard's rule tables move byte for byte into `.claude/hooks/policy_rules.py`. `policy_guard.py` keeps the checks and the entry points: 669 lines after the move and 886 with `--diff` (`wc -l`), under the 1000-line limit. Ruff's `S104` and `S105` per-file ignores move with the lines that need them.
- **One judgment.** `--diff <base>` judges each file the working tree changes since the merge base of `<base>` and HEAD, untracked files included, with the function that judges an edit in Claude Code. It refuses what an edit would refuse, credentials included, and asks about what an edit would ask about: every gate config the guard knows (each workflow line but comments and an anchor-free top-level `name:`, `.github/scripts/`, `osv-scanner.toml`, `[tool.uv]` and non-workspace sources, and pytest's own `pytest.toml`, `.pytest.toml` and `.pytest.ini`, which pytest 9 reads ahead of `pyproject.toml`), CONSTRAINTS.md, the guard and its settings, and fewer assertions or tests. It exits 0 when clean, 1 on findings and 2 when the diff can't be taken.
- **As git stores files.** A file's two sides are read as git stores them, and compared byte for byte: a symbolic link is the name it points to, never the file behind it. Binaries and lockfiles aren't read. A file dropped from the index but still on disk has changed only if its content has.
- **What it prints.** Each finding names its file and reason. A refused line's example is cut short after every credential the guard recognises in it is, and an approval-class finding shows only its first line: the changed lines are on the pull request, and a credential among them can span several lines (a key's body). So a CI log holds none, not even a removed one.
- **What only `--diff` asks about.**
  - A deleted test file, since deleting a fixtures-only `conftest.py` removes no assertion. A moved test file reads as deleted, as the per-call check asks about `mv`.
  - Any modification or deletion of an existing file that proves the bar, under the root `tests/` (CONSTRAINTS.md's threshold checks, AGENTS.md §4's command checks). The guard's own tests, `.claude/hooks/test_*.py`, prove it too; any change there, new files included, asks as a change to the guard. Options: (1) any change, additions included, as #60's review suggested; (2) modifications and deletions only; (3) a named list of files. Chose (2). Flipping an expected outcome, such as a `passes` value in the dependency audit's parametrize table, weakens the bar and keeps every assertion. Adding a test can't lower the floor, and other M1 tickets add files under `tests/`, so asking about each new test would make the approval routine. Per call, an edit there still asks only when it drops an assertion or a test. Revisit this when M4's isolation tests and fixture pages land under `tests/`: each change to them will need the label.
  - A gate config file that the change adds or deletes, or that `--diff` can't read, whatever its content: pytest, coverage and Ruff read an empty `pytest.toml`, `.coveragerc` or `ruff.toml` ahead of `pyproject.toml`'s settings.
  - A symbolic link added, removed or changed, outside the exempt directories. Otherwise a gate file turned into a link to a copy under another name looks unchanged, and a later edit to the copy goes unseen.
  - The deleted-test and bar asks speak only when the shared judgment said nothing about the file, so a file gets one reason, not two. A link's ask always shows.
- **How CI approves.** Options: (1) an environment variable the guard reads, `AQA_FLOOR_CHANGE_APPROVED=true`; (2) an `--approved` flag, with two steps behind `if:`. Chose (1): one step, whose command is AGENTS.md §4's line, as `tests/test_agents_commands.py` requires. Approval never excuses a refused finding.
- **What the label approves** (this amendment owns the rule; the other docs point here). Options: (a) the pull request, pushes after the label included; (b) the head it was applied to. Chose (b), with `AQA_FLOOR_CHANGE_APPROVED: ${{ github.event.action != 'synchronize' && contains(github.event.pull_request.labels.*.name, 'floor-change-approved') }}`. On a new push the job ignores the label, so approval-class findings fail again until the maintainer removes and re-adds it. Gap: after a push, any other label event, such as adding or removing another label or reopening the pull request, brings the approval back without a re-review.
- **Where the job lives.** Options: (A) a job in `ci.yml`, whose `pull_request` trigger would gain `labeled` and `unlabeled`, so each label change re-runs all five jobs and cancels the runs in flight; (B) a workflow of its own. Chose (B), `.github/workflows/floor.yml`. A label change has to start a run of its own, which reads the labels as they are then, and only this job needs one.
- **Base.** `refs/remotes/origin/main`, as in AGENTS.md §4: in full, because a tag named `origin/main` would win over the short name. A stacked pull request into another branch also sees its parent's changes, so it asks about more, not less.
- **Known gap: a pull request judges itself.** On `pull_request`, the job runs the pull request's own copy of the guard and of `floor.yml`. A pull request that weakens either is judged by the weakened copy, so the change still asks only if that copy says so. Judging with the base's copy needs `pull_request_target`, which runs in the base's privileged context, and isn't adopted. The maintainer's review of each change to the guard or a workflow stays the control: the guard is a guardrail, not a security boundary.
  - Compiled code counts. `floor.yml` sets `PYTHONPYCACHEPREFIX` to the runner's temporary directory, so a committed `__pycache__` can't stand in for `policy_rules.py`'s source in the floor job, and a compiled file under `.claude/hooks/` asks as a change to the guard. A compiled extension module beside it (`policy_rules.*.so`) would run before any check: review binary files there as guard changes.
  - A link the maintainer has already approved hides later changes to the file behind it.
  - Inherited from the per-call check: a gate section rewritten so `gate_lines` misreads it (a quoted TOML header, a U+2028 inside a comment) and a new `conftest.py` that deselects tests both pass.

Consequences:
- `main` requires `floor` too (ADR-0019 amendment, 2026-10-01). Only a repository admin can add it.
- The label is the maintainer's: agents never apply it, nor set `AQA_FLOOR_CHANGE_APPROVED` (AGENTS.md §5). Agents run `gh` with the maintainer's token, so only that rule stops one from applying it.
- On a branch that moves the floor, AGENTS.md §4's `--diff` line exits 1, listing only approval-class findings, until the maintainer approves; the agent reports them. CONSTRAINTS.md's Planned row for the floor in CI is done.

## Amendment (2026-10-02): `--diff`'s git plumbing in its own module

#68 moves `--diff`'s reading of git, and the asks only `--diff` raises, into `.claude/hooks/policy_diff.py`, byte for byte, before the guard's path patterns are rebuilt: what changed since the merge base, how each side is read, and what a whole-file view adds to an edit's judgment. `is_exempt` and `binary_or_lockfile` move into `policy_rules.py`, beside the tables they read. Options: (1) move the plumbing only, keeping `diff_verdicts` and `diff_cli` in the guard; (2) move `diff_cli` too; (3) split the checks into a module of their own. Chose (1). Under (2), the guard dispatches to `diff_cli` and `diff_cli` calls back into the guard's judgment, an import cycle. A function-level import would break it, and Ruff's `PLC0415` refuses one. A module-level `import policy_diff` would work, but the guard, run as a script, would then load twice (as `__main__` and as `policy_guard`), and turning it into a from-import later would break it. (3) moves about 450 lines for no new behaviour. The modules import one way, `policy_rules` ← `policy_diff` ← `policy_guard`, and the guard drops from 886 to 767 lines (`wc -l`). `policy_diff.py` is imported as `policy_rules.py` is, so the compiled-code note above covers it too: `floor.yml`'s `PYTHONPYCACHEPREFIX` applies to it, and a `policy_diff.*.so` beside it would run before any check (Python's import system tries an extension module before the source).

## Amendment (2026-10-02): one definition per kind of watched file

#68 builds each of the guard's path/shell pairs from one definition. Each pair encoded the same file names twice, once for an edit's path and once for a shell command, and the two had drifted: #59 added `CONSTRAINTS.md` to both by hand, the shell missed pytest's `pytest.toml` and `.pytest.toml` that #66 added for edits, and a test name in an edit could hold any character while one in a shell command could hold only `[\w.-]`. The maintainer settled each choice below when approving its plan.

- **One definition, two builders.** Options: (1) a `NameShapes` definition per kind of watched file (the guard's own files, test files, whole-file gate configs, section gate configs, package manifests, workflows), from which `path_pattern()` builds the edit check and `shell_pattern()` the shell check; (2) keep the hand-written pairs and add a test that they agree on sample names. Chose (1): a name added once is caught by both, which `test_a_name_added_to_a_definition_is_caught_by_an_edit_and_a_shell_command` proves on a copy of the guard. A drift test only covers the samples it lists.
- **How a name is read, on both sides.** A name may run on past its shape (`pyproject.toml5`, `test_a.pyc`, `a.test.ts.snap`), since a tool may read such a variant, unless it ends as a `.bak` backup, which none reads. A directory is named exactly, so `.claude/hooks-old` isn't `.claude/hooks`. The guard's files count in any `.claude` directory.
- **What only the shell needs.** A name also ends at whitespace, a quote or a shell operator. A `{name}` part takes any other character, so `test_*.py` and `{test_a,test_b}.py` are caught, and whatever comes before a shape's leading `{name}` belongs to the name, so that shape's literal (`_test.py`) matches anywhere. A literal name starts where no word, `.` or `-` character runs into it, so `x.ruff.toml` isn't `ruff.toml`, or after what the shell takes off the front of a word: an attached short option (`curl -o.claude/settings.json`, `cp -t.claude/hooks`) or a variable, which may be empty (`$D.ruff.toml`). Segments may sit behind several slashes (`.github//scripts/`), and the check also reads each word with its quotes dropped and its `.` and `..` steps taken, so `'.claude/hooks-old'/../hooks` is `.claude/hooks` and `te''st_a.py` is `test_a.py`. A directory stands for every file under it, since one command moves or deletes it whole. A bare `test` that starts a word is the shell's `test` command, not a directory.
- **Where the pairs disagreed, which side moved.** The maintainer's rule: the shell stops asking only about a near-miss that is provably inert (a `.bak` backup, a directory other than the one named, a name another runs into), and where it is unclear whether a tool reads a name, the edit check widens to match the shell, never the reverse. So the edit check now covers every file under `.github/scripts/` (a workflow can run a nested script, where only top-level files counted), a `.claude` directory anywhere, and names that run on past their shape, `package.json5` among them (pnpm reads it as a manifest, pnpm.io/package_json; its `package.yaml`, which neither check watches, is left for the dashboard's milestone). The narrowings also cover `.claude/hooks.bak`, `my.claude/hooks` and `x.pyproject.toml`, the same kinds of near-miss as the maintainer's examples. A tool can be pointed at a name another runs into (`ruff --config x.ruff.toml`), but only from a file the guard already watches, so the pointer asks. tsconfig variants are the exception: both checks take a prefix (`base.tsconfig.json`), as they already took a suffix (`tsconfig.base.json`), since a tsconfig's `extends` reads either.
- **New gate configs.** Renovate's config, in all 13 file names it looks for, since it reads the first one it finds and a new root `renovate.json` would shadow `.github/renovate.json` (docs.renovatebot.com/configuration-options/, read 2026-10-02); ADR-0031 names its settings as controls. `.gitleaksignore`, since an entry there passes the secret scan; ADR-0021's reviewed entries for `bench/apps/` now ask too.
- **Linear time.** The shell patterns see the agent's whole command. A `{name}` part is bounded to 255 characters, a file name's limit, and a shape that opens with one drops it in the shell (LAB_NOTES, 2026-10-02). `test_long_commands_are_checked_quickly` holds each to half the hook's 10 s timeout on 100,000-character commands.
- **Found in review, and fixed here.** With names that run on, a workflow named `package.json.yml` matched the package-manifest shape, which `gate_lines` tried first, so it had no gate lines and its change asked nothing; `gate_lines` now tries workflows before section and package files. The first start rule missed a name after an attached short option or a variable, and the narrowings let `..` steps, with or without quotes beside them, rebuild a watched path; each of those asked before #68, and each asks again.
- **Kept, and stated in the guard's docstring.** In the shell, a directory's name stands for files the edit check doesn't count (a fixture under `tests/`, a README in `.github/workflows/`). A glob in a name's fixed part (`pyproj*.toml`), a `cd` before a bare name, a space in a name, a name built by parameter expansion (`${f%.bak}`), a command substitution holding a space in place of a segment, and a bare `test` directory that starts a word go unseen. Case-variant paths: the next amendment.

## Amendment (2026-10-03): watched paths in any letter case

#70. macOS's filesystem ignores letter case, so a path typed in another case reaches the same file, but every watched-path pattern was case-sensitive. At `c075307` an edit to `constraints.md`, `.claude/Hooks/policy_guard.py` or `.GitHub/Scripts/audit-lockfile.sh` got no ask, while the correctly cased path asked (LAB_NOTES, 2026-10-03). The maintainer settled each choice below when approving the plan.

- **How.** Options: (a) match every watched-path pattern case-insensitively; (b) resolve each edited path to its on-disk name before the checks. Chose (a): `path_pattern()`, `shell_pattern()` and `BAR_TESTS` build an `AnyCase` check, which searches the text's full case folding (`str.casefold()`) under `re.IGNORECASE`, so the edit check, the shell check and `--diff` all match in any case, and a name added to a definition does too. (b) sees nothing for a new file: on macOS, pytest takes a new `Pytest.toml` as its config file, and Ruff reads a new `Ruff.toml`, with no file on disk to resolve either to. It covers no shell command, and its call (`fcntl.F_GETPATH`) exists only on macOS, where CI's mypy and coverage, which run on Linux, can't see it.
- **Full case folding, not `IGNORECASE` alone.** macOS folds a ligature into two letters (`ﬆ` as `st`, `ﬁ` as `fi`), and pytest took a new `pyteﬆ.toml` as its config file, while `IGNORECASE` maps one letter to one. Folding also covers the Kelvin sign (`k`) and `ſ` (`s`). It doesn't match `İ`, which macOS doesn't fold either; `ı` still matches `i` under `IGNORECASE`, which only asks more.
- **What stays as typed.** The check widens what the guard watches. The narrowings in a name's shape (a `.bak` backup, the shell's `test` command) match in any case with it, since a `.BAK` backup is as inert as a `.bak` one; what the guard skips beyond them stays as typed, by #68's rule: narrow only what is provably inert.
  - The exempt directories. Options: as typed, or in any case. Chose as typed: on Linux, `Bench/Apps/` and a committed `.Scratch/` are directories of their own, which CI's scan checks. So a case-variant path into `.scratch/`, `bench/apps/` or `.claude/hooks/` gets the content checks, and `.claude/Hooks/test_a.py` with a quoted `# type: ignore` is refused where `.claude/hooks/test_a.py` asks.
  - A test file's exemption from the source rules. pytest matches test names case-sensitively, on Linux and macOS alike, so it never collects `Test_a.py`. Options: a name that is a test's only in another case gets both rule sets, or the test rules alone, which would drop its stub check. Chose both: it keeps the source rules' stub check and takes the test rules' retry check.
- **What it changes in CI.** `floor` judges with the same checks, so it also asks about case-variant names that a pull request adds, changes or deletes (`Pytest.toml`, `Tests/CONFTEST.py`), which a macOS checkout reads as the files they spell. No file tracked at `c075307` changes kind, so `--scan` and `--diff` on that tree are unchanged.
- **Found in review, and fixed here.** The edit check placed a path in the project with `relative_to`, which compares case-sensitively, so a path that spells the project's own directory in another case (`/Users/…/developer/…`) fell outside it, and every check passed. The project's part of the path is now compared case-folded, component by component, with no disk access; on Linux that can only ask more. The ligatures above came from the same review.
- **Linear time.** Folding adds one pass over the text, and `IGNORECASE` costs `re` its literal-prefix scan for cased letters. Folding can triple a name (`ΐ` folds to three code points), so a `{name}` part in the shell is bounded to 765 characters, three times a file name's 255; the shell patterns stay linear: each doubling of an adversarial command doubles the search. `test_long_commands_are_checked_quickly` gains three upper-case runs.

## Amendment (2026-10-04): command predicates without repeated suffix searches (#86, PRs A and B)

Repeated command words made the shell write, mutation, installer and noqa predicates search the same suffix again. The approved choice is a pure command-predicate module, `policy_commands.py`, rather than a command-length cap or a shell parser. A cap would discard existing matches; shell parsing would change how the guard treats malformed and embedded commands.

Trigger, option and separator cursors advance only forward. Each fixed pattern visits the command once. An option's initial whitespace can consume a newline, so the separator at that position remains eligible. Git global options use a reverse table over non-whitespace tokens. Each token records whether a mutating subcommand follows it through valid options, including options that consume the next token as their value. The table preserves punctuation inside those values and Python's Unicode word boundaries. Work and retained token state are linear in command length.

The guard keeps its existing decisions and credential-before-message-mask ordering. The new `test_policy_linear.py` exercises the actual hook and bounds each changed predicate at 0.5 seconds for 100,000 trigger repetitions, with a five-second child deadline. Existing guard tests and assertions are unchanged. PR A did not alter message masking, path matching, edit or scan predicates; later #86 slices cover those separately.

**PR B (2026-10-04): message masking.** For a commit or `gh` prose command, one regex blanked quoted strings and dropped heredoc bodies, keeping the rest of each heredoc's opening line. Its heredoc branch searched every later line for a closing line from each opener, and an unquoted delimiter's `(\w+)` backed off one character at a time, rescanning each time, so repeated openers or one long delimiter made masking quadratic. `policy_commands.mask_messages` replaces the regex with the same output. The quote and escape alternatives stay the regex's own, in the same order. A failing quote scan can't restart inside its own span, so they stay linear. Each heredoc opener is judged where the regex would try it. One that doesn't close resumes the scan a character later, as the regex did. The lines that can close a heredoc, one `\w+` word between spaces and tabs, are indexed once by word. Openers arrive in order, so each word's next usable line and the opening line's newline only move forward. A quoted delimiter must close with its whole word. An unquoted one keeps the regex's back-off: if its whole word has no later closing line, its longest prefix that has one closes it. Only an indexed word can close, so the delimiter is cut at each indexed length up to its own, longest first. Past eight such lengths, a trie of the indexed words, built on that first need, finds them instead; eight cuts cost about one walk. Opener words are disjoint spans of the command, so the cuts and walks, like the index and the trie, are linear in its length. CRLF closing lines, here-strings and every other malformed case mask as before, and credential inspection still runs first. `test_policy_linear.py` pins 63 literal outputs and 13 hook decisions taken from the old regex, and bounds 16 long shapes at 0.5 seconds for 100,000 repetitions. The first version walked the trie for every back-off, and CI's runners timed 100,000 distinct back-offs at 0.51 and 0.54 seconds against that bound; LAB_NOTES has the measurements. Repeated back-offs past eight lengths still walk the trie at about the first version's cost per back-off, and no test bounds that shape.

**PR C (2026-10-09): path, edit and scan patterns.** The approved continuation keeps the existing match classifications, captures and counters, with no input cap or shell parser. Empty definitions are rejected at construction. File shapes admit only literal separators, escaped dots, optional literal characters, the enumerated current fixed groups/classes, terminal word boundary and at most one `{name}` per segment except the exact two-name tsconfig shape; other forms raise ValueError. File shapes run once at their final path segments; the two-wildcard tsconfig shape commits its first literal. Directory shapes use literal slash-separated segments (ASCII letters, digits, underscore, hyphen, escaped dot, and an optional final ASCII character after at least one required character); other directory regex forms raise `ValueError`. Each alternative retains its own markers and the minimum eligible tail makes tuple order irrelevant. They accept only the three current `under` grammars and inspect the final allowed tail at EOF and before one terminal LF, preserving CR and internal LF behavior. Folded checks retain full case folding and `IGNORECASE`; the typed test check retains raw spelling and flags zero. File backups remain excluded only at the existing endpoints; directory backups remain watched.

The shell builder factors ordinary starts and keeps leading-name literals unrestricted. Its test-file branch commits the rightmost eligible `test_` in a dollar word, then stops the bounded wildcard at the next complete name start; that later start cannot cross the required `.py` suffix, and therefore retains an old match's endpoint and backup decision. It emits that branch once even when a definition is supplied twice. The 765-character wildcard and 255-character backup continuation remain measured after folding. Sandbox prefixes, nested placeholders, variable names, section headers, assertion counters and the composed scan prefilter avoid repeated suffix work. Appended tests keep the 0.5-second elapsed assertions. Each measurement and the Write-and-scan fixture runs in its own five-second child, which binds before the fixture hooks' ten-second timeouts. Each of the two 3.1-million-character mixed Bash decisions runs in its own child bounded by the hook's configured ten-second timeout (`.claude/settings.json`), since one such decision can exceed five seconds on Linux at 0.45 CPU. Most of that time is the guard's existing per-line content rules and path resolution, and #185 tracks deciding it within five seconds. Every prior test body remains unchanged.

## Amendment (2026-11-10): the maintainer's merge approves the floor's moves, with no label

Under the 2026-10-01 amendment, every pull request that moved the floor failed `floor` until the maintainer applied the `floor-change-approved` label, and again after each push. The maintainer decided to retire the label. Options: (1) keep it; (2) the merge approves, and `floor` lists approval-class findings without failing; (3) remove the `floor` job. Chose (2).

- **What `--diff` does.** It exits 1 on a refused finding only. An approval-class finding is listed under `for the maintainer's review before merge` and doesn't fail the job. `AQA_FLOOR_CHANGE_APPROVED` is gone, and the guard ignores it.
- **What runs it.** `floor.yml` runs on `opened`, `synchronize` and `reopened`. With no label to read, `labeled` and `unlabeled` go. `floor` stays a required check, for its refusals.
- **What approves.** The maintainer's review and merge. An agent reports the listed findings in the pull request's description, and never merges a pull request whose `floor` job lists any unless the maintainer has approved those changes in so many words (AGENTS.md §5). Agents run `gh` with the maintainer's token, so that rule is the only thing that stops an agent's merge.

Consequences:
- This supersedes the 2026-10-01 amendment's "How CI approves" and "What the label approves", and its consequences about the label and `--diff`'s exit 1. The rest of that amendment stands, the gap of a pull request that judges itself included.
- A pull request that moves the floor is green in CI. The job's log and the pull request's description are where the maintainer sees what it moves.
- The maintainer deleted the GitHub label on 2026-11-10, before this landed. Until it lands, main's `floor.yml` still reads the label, so a pull request into main that moves the floor fails `floor` with no label to approve it. This change's own pull request runs its own `floor.yml`, which reads none.

## Amendment (2026-12-08): the linear-time tests check growth, not a fixed bound (#356)

On 2026-12-02, three factory gates on branches that didn't touch `.claude/` failed in `test_policy_linear.py` alone, at load averages of 19 to 30 on the 12-core Mac: 0.64 s in `test_each_changed_predicate_finishes_on_long_adversarial_input`, 0.52 s and 0.59 s in a builder run, and 0.71 s in `test_each_pattern_family_finishes_on_long_adversarial_input`, each against the 0.5-second bound (LAB_NOTES 2026-12-02). The bound read `time.perf_counter()`, wall-clock time, so it measured the machine's load and speed as well as the guard. The tests exist to catch super-linear matching, which the hook's 10-second timeout would turn into a fail-open.

Options: (a) time each case at two lengths and bound how its time grows; (b) time a reference operation in the same child and bound the case against it; (c) keep the 0.5-second bound, or raise it. Chose (a). A ratio between two lengths doesn't depend on the machine's speed, its load or coverage tracing, and it measures the growth exponent directly. (b) would need a constant for each case, since the Python-loop predicates and the C regex searches differ widely in cost per character, and it still compares costs, not growth. (c) trips again under the next load or on a slower runner (LAB_NOTES 2026-10-06), and a bound loose enough for every machine catches little that the child deadline doesn't.

- **The check.** One helper, `growth()` in `test_policy_linear.py`, times every case the six 0.5-second assertions timed. Each sample is one child that runs the case at 25,000 repetitions and then at 100,000 (`LENGTHS`), with the same input at 100,000 as before, and times each call with `time.process_time()`. Pattern lookup and construction stay outside the timed calls. A case fails when its least time at 100,000 is more than `GROWTH_LIMIT`, 8, times its least time at 25,000. 8 is (100,000 / 25,000) ** 1.5, midway on a log scale between linear growth (4 times) and quadratic growth (16 times), so a case fails when its time grows faster than about n ** 1.5.
- **CPU time, not wall-clock time.** Load mostly adds time spent waiting for a core, which wall-clock time counts and CPU time doesn't. The child deadlines still bound wall-clock time. CPU time isn't cycles, though: a call that runs on one of Apple Silicon's efficiency cores takes more CPU time than on a performance core, so a sample split between them skews the ratio. The minimum over samples, and a margin of 2 on each side of `GROWTH_LIMIT`, absorb that; #356's pull request has the measurements under load.
- **The noise floor.** A case whose least time at 100,000 is under `NOISE_FLOOR`, 5 ms of CPU time, passes without the ratio. It exists for the sub-millisecond cases, where a ratio of two readings is mostly noise. No quadratic can finish 100,000 repetitions, at least 100,000 characters, in 5 ms.
- **Sampling.** Each length keeps its least time over at most `SAMPLES`, 3, samples. Load only adds time, so the least is the least disturbed reading, and sampling stops once the case passes, since another sample can only lower a minimum. A quadratic fails every sample. A child that exits non-zero fails the test with its stderr, and one that passes its deadline raises `subprocess.TimeoutExpired`. Neither is caught, and neither is sampled again.
- **Deadlines and results.** Each child still runs a case once at 100,000 repetitions under the same 5-second deadline, after its run at 25,000, which takes the one-time costs (first calls, caches, coverage's first-line recording). The whole-hook children keep their 10 seconds and the Write-and-scan fixture its 5. Every case, input, `subTest` and expected result stays, and the result at 100,000 is asserted on every sample.
- **The proof, kept as a test.** `test_growth_check_rejects_a_planted_quadratic_and_accepts_a_linear_one` runs the same check, through the same timing code, on two planted searches of `"a" * n` at 5,000 and 20,000. The check rejects `re.compile("a*b").search`, which tries every start and scans on to the end, about n * n / 2 steps, and accepts the same search run on 5,000-character windows, which grows like the length. The test also asserts that the quadratic's least time at 20,000 is at least five times the floor, and the windowed search's above it, so the ratio judges both, not the floor.

Consequences:
- The tests no longer catch a linear but slow implementation below the child deadline, as the 0.5-second bound did on 2026-10-06 (LAB_NOTES). The 5-second child deadline, 10 seconds for the whole-hook cases, is now the only absolute limit, and past its 10-second timeout the hook fails open.
- Growth slower than about n ** 1.5 passes, n log n included.
- This supersedes the #86 amendment's 0.5-second statements: PR A's "bounds each changed predicate at 0.5 seconds", PR B's "bounds 16 long shapes at 0.5 seconds" and PR C's "Appended tests keep the 0.5-second elapsed assertions". That text is left as it was.

The maintainer's answers (2026-12-08):
1. **The floor is approved.** `factory/bin/job approve-floor` recorded the approval of `policy_guard --diff`'s finding for `.claude/hooks/test_policy_linear.py`. It holds only while the branch's change to that file stays exactly as approved.
2. **This amendment is accepted, with no CPU-time ceiling.** The review suggested a loose ceiling at 100,000 repetitions, such as about 2 seconds of CPU time. It isn't added. A guard pattern that is slow but still linear stays caught only at the child deadline, as the consequences above say.
3. **The efficiency-core evidence is accepted as it stands.** The one passing `taskpolicy -b` run came before the load window. The run inside the window was starved and stopped. The run after it timed out at the unchanged 5- and 10-second whole-hook deadlines, in tests this change doesn't touch. #356's pull request has all three.

## Amendment (2026-12-10): mutation testing, and when it and the per-module coverage gate are due (#366, D9)

This ADR's Decision holds the test-first modules at 100% line and branch "from the first one", and CONSTRAINTS.md's Planned table dates that per-module gate and mutation testing ("Chosen then") "M3, before the first benchmark numbers". This settles mutation testing for #377, and when each is due. Neither exists today: no mutation job or per-module gate runs.

- **Tool** (#366): mutmut or cosmic-ray. Neither is verified on Python 3.14 yet. Chosen (the maintainer, 2026-12-10, #366): mutmut if it runs on Python 3.14, and cosmic-ray otherwise. #377 checks first.
- **Scope** (#366): TESTING.md §2's modules plus #259's scoring and #373's metrics. Accepted as recommended.
- **Threshold** (#366): the first measured score, held as a floor. Accepted as recommended; no score is stated before #377 measures one.
- **Where it runs.**
  - Options (#366): a weekly CI job and a local command, or local only.
  - Chosen: both, a weekly CI job and a local command.
- **When.**
  - Options (#366): "before the first benchmark numbers" means before #392's dev numbers, or before #397's test-split numbers.
  - Chosen: mutation testing is due before #397, and the 100%-per-module coverage gate (#376) lands before #392.
- **Why** (#366): the per-module gate is cheap, so it comes before #392. #366 gives no further reason for the other choices.
- **CONSTRAINTS.md's Planned rows, read under D9.** "M3, before the first benchmark numbers" means before #392's dev numbers for the row "Coverage of each test-first module", and before #397's test-split numbers for the row "Mutation testing".
- **Consequences:**
  - CONSTRAINTS.md is unchanged here. #376 and #377 change it, each a gate-config change that needs the maintainer's approval of the floor's move.
  - #377 adds the weekly job and the local command, and TESTING.md §8's row for mutation testing.

## Amendment (2026-12-23): the linear-time tests limit CPU time, not wall-clock time (#414)

The #356 amendment moved `test_policy_linear.py`'s growth check to CPU time and left each child's deadline on the wall clock. On 2026-12-22 those deadlines failed factory gates on branches that didn't touch `.claude/`. At load averages of 40 to 60 on the 12-core Mac, two mixed Bash decisions ran out of their 10 seconds having used 3.5 and 3.8 s of CPU, and at 458 four children ran out of their 5 (LAB_NOTES 2026-12-22). A wall-clock deadline also counts the time a child waits for a core. The maintainer approved changing every one of the file's wall-clock limits to CPU time, with the same numbers (#414, 2026-12-23).

Five limits change unit, and no number moves:

| Limit | Applies to |
|---|---|
| 5 s | Every `LinearCommandTests` child: growth samples, whole-hook decisions and masking |
| 5 s | Every `LinearPatternTests` child by default: growth samples and contract children |
| 5 s | The Write-and-scan fixture, together with the five hooks it runs |
| 10 s | Each of the two mixed long Bash decisions |
| 10 s | Each hook the fixture runs: its four Writes and its `--scan` |

Options for reading a child's CPU time: (a) `os.wait4` on the child's own pid; (b) `RLIMIT_CPU` as the limit; (c) `getrusage(RUSAGE_CHILDREN)` before and after. Chose (a). It returns one child's user and system time, with that of every process the child waited for, and no other child of the test process can change it. (b) counts each process alone, so the fixture's 5 seconds would measure a script that does almost nothing itself. (c) counts anything else reaped in between, and `subprocess` reaps abandoned children whenever it starts a new one.

- **The limit.** One helper, `run_limited()`, runs every child, the fixture's hooks included. A child that uses more CPU time than its number fails with an `AssertionError` that gives the seconds used and the limit, so a slow guard and a hang read differently.
- **What ends a runaway.** `os.wait4` reports only once the child has ended, so an endless matcher would spin until the stop below. Each child therefore starts under a soft `ulimit -t`, one second past its limit, and the kernel ends it there. That isn't a sixth limit: whatever reaches it is already over its own. It is soft because a hard limit is inherited, and the fixture's hooks couldn't then raise theirs to 11 seconds.
- **The wall-clock stop.** `HANG_STOP`, 300 s, is the only wall-clock limit left in the file, and only ends a hang: the helper kills the child and raises `subprocess.TimeoutExpired`, as a deadline did. At a load of 458 on 12 cores a process gets about 1/38 of a core, so 3.8 s of CPU takes about 145 s, and 300 s is about twice that. It kills the child and not the child's own children, as the old deadlines did.
- **Not the ceiling declined on 2026-12-08.** That was a new and tighter bound, such as about 2 seconds of CPU time, on one timed call at 100,000 repetitions, below the child deadline. It still isn't added. This is the deadline that answer kept, in another unit, and it is no stricter: only one thread of each child does any work (the fixture's also holds `run_limited()`'s sleeping timer), and they run their own children in turn, so one that ended within 5 s of wall-clock time had used at most 5 s of CPU.
- **The proof.** #414's pull request plants a fault under each limit in a scratch copy: one that burns CPU past the number fails, and one that only waits past it passes. It ran on macOS. CI's Linux `guardrails` job runs the tests with no fault planted, so that Linux counts a child's own children is read from its source (`wait_task_zombie` in `kernel/exit.c` asks for `RUSAGE_BOTH`), not measured.

Consequences:
- A guard that waits without using CPU (on a slow subprocess, I/O or a lock) for longer than its old limit now passes, until the 300-second stop.
- A pass no longer shows that a decision fits the hook's timeout in `.claude/settings.json`, 10 s of wall-clock time, on a busy machine. It shows only that the decision costs at most 10 s of CPU time. On a timeout the hook fails open, and the tool call goes ahead unchecked. On 2026-12-22 the two mixed decisions passed 10 s of wall-clock time having used 3.5 and 3.8 s of CPU, so a real hook that slow would have timed out. That risk is unchanged, and these tests no longer report it.
- A process that the guard starts, doesn't wait for, and leaves holding its output past the old limit used to fail and now passes, and the 300-second stop doesn't notice it either. The old deadline covered reading the output until everything holding it had closed it, and `run_limited()` returns once the child itself ends. Nothing in the guard does that today: its only subprocesses are `git` calls that it waits for. `test_policy_paths.py`'s `test_long_commands_are_checked_quickly` still holds 11 long Bash decisions to 5 s of wall-clock time.
- This supersedes five statements above, whose text is left as it was. In the #356 amendment: "The child deadlines still bound wall-clock time"; the "Sampling" bullet's "one that passes its deadline raises `subprocess.TimeoutExpired`", since a child over its limit now raises `AssertionError` and only the 300-second stop raises `TimeoutExpired`; the "Deadlines and results" bullet's deadlines; and the first consequence, where "the only absolute limit" is now one of CPU time. In the #86 amendment: PR C's account of the five-second children and the ten-second ones.

## Amendment (2026-12-24): the per-module coverage gate and mutation testing land after the first benchmark numbers, and E-001 is renewed (#423)

The maintainer moved #376 (100% coverage of each test-first module) and #377 (mutation testing) to after the first benchmark numbers. On 2026-12-23 they were asked three questions in one message. The first was:

> **Speed-ups:** do you want GitHub's tests as the gate, 6 jobs at once, only the review that asked repeated after a documents-only fix, and #376 and #377 moved to after the first numbers?

They answered all three with "Yes to all of these three please".

- **Options:** keep the 2026-12-10 amendment's order, or move both gates. Chosen: move both.
- **The new order.** Both gates land after #398, which puts the test-split numbers in the README, and before the release (#400).
- **Why.** The question offers the move as a speed-up. No other reason is recorded.
- **What is given up.** The first numbers are published with the benchmark's scoring and metrics code not yet held at 100% per module, and with no mutation score.
- **CONSTRAINTS.md.** Three lines change, and the maintainer approved each on 2026-12-24, having been shown the old and the new wording:

  | Line | Old | New | The answer they chose |
  |---|---|---|---|
  | Planned, both rows | M3, before the first benchmark numbers | M3, after the first benchmark numbers (#398) and before the release (#400) | "Approve both lines (Recommended)" |
  | Exceptions, E-001: reason | vcrpy 8.3.0 ships no `py.typed` | vcrpy ships no `py.typed` (8.3.0, checked again at 10.0.0 on 2026-12-24) | "Approve the renewal (Recommended)" |
  | Exceptions, E-001: expiry | 2026-12-29 | 2027-03-24 | The same answer |

  ADR-0007's 2026-12-24 amendment records the renewal and its check. No threshold changes.
- **What this supersedes.** Four statements of the 2026-12-10 amendment, whose text is left as it was: the Planned table's date, as its first paragraph quotes it; the order chosen under "When", "mutation testing is due before #397, and the 100%-per-module coverage gate (#376) lands before #392"; the reason under "Why", "the per-module gate is cheap, so it comes before #392"; and the bullet "CONSTRAINTS.md's Planned rows, read under D9". Its tool, scope, threshold and where the job runs stand.

## Amendment (2026-12-24): the linear-time tests read each child's thread clock (#447)

`test_policy_linear.py`'s growth check failed in CI ten times in three days, three of them on `main` (#447). Each time a case that grows 4 times read about 1 ms at 25,000 repetitions and 8 ms at 100,000, against the limit of 8.

- **The cause is a side effect of #414's `ulimit -t`.** Linux answers `time.process_time()` for a process with a CPU limit from a running total, which it brings up to date about once per scheduler tick. Without a limit it adds up the threads' exact times (`cpu_clock_sample_group` in `kernel/time/posix-cpu-timers.c`, v7.0). So a call of about 2 ms can read as one tick and one of about 8 ms as eight, and rounding decides the ratio.
- **Where it was measured.** On 2026-12-24 a child read each clock in a loop for 0.3 s. These are the median steps between readings that differ:

  | Clock | Limit | CI's runner (Linux 7.0.0-1024-azure, x86_64, `CONFIG_HZ=1000`) | A container on a Mac (Linux 7.0.14, arm64) | macOS 27.2 |
  |---|---|---|---|---|
  | `time.process_time()` | none | 1.1 µs | 0.37 µs | 1 µs |
  | `time.process_time()` | `ulimit -S -t 6` | **1,000 µs** | **1,000 µs** | 1 µs |
  | `time.thread_time()` | none | 1.1 µs | 0.37 µs | 0.21 µs |
  | `time.thread_time()` | `ulimit -S -t 6` | 1.1 µs | 0.37 µs | 0.25 µs |

- **Options.** (a) Read `time.thread_time()` in place of `time.process_time()`, twice. (b) Keep the clock, repeat each call until it has used 50 ms and take the mean. (c) Repeat each call a fixed number of times. (d) Lengthen the inputs. The counts are wrong verdicts from the file's own `growth()` on real children in the container, where the longer call takes about 8 ms of CPU time, or 20 ms for the growth of 9.2x. The time is for the five timed tests there:

  | Option | Lines | Time | `variable`, lengthened to CI's 8 ms: failed | Growth of 5.5x: failed | Growth of 9.2x: passed |
  |---|---|---|---|---|---|
  | As it was | | 9.8 s | 12 of 2,000 | 38 of 100 | 32 of 100 |
  | **(a) The thread's clock** | +4 −2 | 9.8 s | 0 of 2,000 | 0 of 100 | 0 of 100 |
  | (b) A span of 50 ms | +12 −6 | 17.6 s | 0 of 2,000 | 0 of 100 | 0 of 100 |

- **Chosen: (a).** It removes the cause and not only its effect, since the limit makes only the process's clock coarse. It adds no time to CI's test jobs, and it changes the fewest lines of a protected file. (b) would hold on a coarse clock too, for about 8 s more. (c) and (d) take at least 34 s for the same tests, and (d) moves `LENGTHS`. The factory's orchestrator chose (a) on 2026-12-24, and the maintainer hadn't reviewed the choice when this was written. #447's pull request has the commands, the commits and the output.
- **What doesn't move:** `GROWTH_LIMIT`, `LENGTHS`, `NOISE_FLOOR`, `SAMPLES`, every CPU limit, `run_limited()` and its `ulimit`, and every case and expected result.

Consequences:
- **The check now rests on Linux's per-thread clock staying exact under a CPU limit,** as it was on CI's runner on that day. No test watches for that. If a later kernel or runner makes it coarse too, linear cases fail again with readings of whole ticks, some super-linear growth passes, and (b) is the way out.
- `time.thread_time()` counts only the thread that reads it, and every timed call does its work in that thread. Work moved to another thread or process would escape the growth check, though not the child's CPU limit, which counts both.
- This supersedes one statement of the #356 amendment, whose text is left as it was: "The check" bullet's "times each call with `time.process_time()`".

## Amendment (2027-01-01): each test-first module is held at 100%, by a script that holds the map (#376)

This ADR's Decision holds the test-first modules at 100% line and branch, and until now nothing did: CONSTRAINTS.md's Planned table promised a gate, and TESTING.md §2 names most of the modules as concepts, not files. `.github/scripts/check_test_first.py` maps §2's entries to files and fails when a line or branch of a held one never ran. CI's `python` job runs it on the coverage data it already combines, so no test runs twice.

- **Where the map lives.**
  - Options: (a) the script that checks it; (b) a table in CONSTRAINTS.md; (c) the `--include` list of a long command.
  - Chosen: (a). The `floor` job lists any change under `.github/scripts/`, so dropping a module is seen with no change to the guard. A tuple can also carry each module's test files, which #377's mutation testing needs, and #377 imports the same list. (b) would need a parser for prose, and (c) has no room for the entries or the tests.
- **The command.**
  - Options: (a) the script; (b) `coverage report --include=… --fail-under=100`, which the Planned row named.
  - Chosen: (a). Coverage does hold 100 exactly: 99.9% fails. But it skips an `--include` path that matches nothing and still passes (both checked with coverage 7.16.2), so a renamed module would leave the gate unseen. The script fails on a held path that is missing or has no data. It names every line and branch that never ran, and it counts them instead of a percentage, so nothing is rounded.
- **What is measured.** A file is held whole, because coverage is per file. Linux's data decides, since it is what CI has. The gaps were read from the "Coverage floor" step of 27 green CI runs, 51788415923 to 52871058393. None of the runs that tested the same version of a file disagree. At `882df7f9` (run 52866776362), 26 of the map's 41 files had no gap and 15 had one.
- **What closed the gaps.** Tests alone, for 12 of the 15: no code, coverage pragma, `omit` entry or exclusion changed. So 38 files are held from the start.
- **What waits.** `settling.py`, `locators.py` and `run_record.py`, all in `packages/runner/src/aqa_runner/`. Each has a branch that no test can honestly reach without a small change to code the benchmark measures: a re-raise that no exception gets to, a `match` that gives None for a kind of locator that doesn't exist, and a loop that ends only at its `break`. The script marks them `waits`, CONSTRAINTS.md's Planned table names them, and #550 closes them.
- **What the map leaves out,** under the overall floor alone:
  - `browser_session.py` calls the secret and document checks, but is mostly other things. Their rules are in `secret_fields.py` and `document_origins.py`.
  - `repairs.py`, `heal.py`, `healer.py` and `heal_proposal.py` are a heal's turns. §2 names only the verdict and the validator.
  - `loopback_server.py` is the sockets under the egress proxy. `sandbox.py` isn't in §2, and it has lines that only macOS runs.
  - §2's entries with no code yet: lease fencing, RLS policies and `set_config` context, token/OIDC/webhook verification, domain verification, API-key hashing and runner startup hygiene. Each joins the map with its code.
- **Who chose.** The factory made these choices on 2027-01-01, and the maintainer hadn't reviewed them when this was written. The change moves the floor, so it lands only with the maintainer's approval, in the order that the 2026-12-24 amendment gives: after #398 and before #400.

Consequences:
- A pull request that adds a line or branch to a held file without a test that runs it fails `python`, whatever the overall total is.
- A branch that only some runs reach would fail pull requests that didn't touch it. Such a branch gets a test that always reaches it, or its module waits with an issue. Running the job again isn't the fix.
- Coverage shows that a line ran, not that a test would notice it change. #377 measures that, over the same map.
- This supersedes the command in the Decision's "Its ticket adds the per-module command (CONSTRAINTS.md, Planned)", and the 2026-12-10 amendment's "Neither exists today", as far as it is about the per-module gate. Both texts are left as they were.

## Amendment (2027-01-01): mutation testing by mutmut, through a script that stages each module (#377)

The 2026-12-10 amendment (D9) chose the tool's order, the scope, the threshold and where this runs. This settles the rest. `.github/scripts/mutation.py` breaks each module of `check_test_first.py`'s `MODULES` in one small way at a time and runs the module's own test files on each mutant. `.github/workflows/mutation.yml` runs it weekly. No floor is held yet: a full run prints the score and ends red until CONSTRAINTS.md has the first one.

- **The tool: mutmut 3.10.0.** D9 takes it if it runs on Python 3.14, and it does, so cosmic-ray wasn't tried.
  - On a Mac (2027-01-01, `882df7f9`, mutmut's default `fork` mode), its parser read all 155 source files, `except A, B:` included. It judged mutants in a package's module, a harness script and a browser-backed module. All 6 mutants of `strict_replay.py` ended in "segfault", which mutmut says both of a crash and of a kill signal. That run overlapped a memory shortage, and the cause isn't known.
  - On GitHub's Linux runner (run 53203733965 of `mutation.yml`, commit `c5addca7`, Python 3.14.11), each by `uv run python .github/scripts/mutation.py --module PATH --shard K/N`:

    | Module | Shard | Killed | Survived | Seconds | Seconds per mutant |
    |---|---|---|---|---|---|
    | `text.py` | 1/1 | 80 of 101 | 21 | 18.5 | 0.18 |
    | `metrics.py` | 1/1 | 398 of 405 | 7 | 32.5 | 0.08 |
    | `replays.py` | 1/1 | 34 of 46 | 12 | 1,082.7 | 23.5 |
    | `strict_replay.py` | 1/10 | 29 of 38 | 9 | 924.9 | 24.3 |

    None of the 590 mutants crashed, ran out of time, or had no test. An earlier run (53199825516, `380aff3a`) ended each of them the same way but one. That one, in `replays.py`, survived when the map named two test files for the module, and was killed when it named five. With the two, the 46 took 188.3 s.
- **How mutmut gets at the code.**
  - Options: (a) stage each module in a clone of HEAD; (b) run from the repository root; (c) as (b), with a `[tool.mutmut]` table in `pyproject.toml`.
  - Chosen: (a). mutmut names a module by its path from `.` or `src`, so from the root `text.py` would be `packages.core.src.aqa_core.text`, which no test imports, and mutmut stops. That rules out (b) and (c). The `floor` job doesn't list a `[tool.mutmut]` table either, and it does list the script, so every setting is there.
  - The clone's root has links to the packages and to the harness script, so each module is at the path the tests import it by. mutmut runs in a second directory that holds only the module and its config, and writes the mutants into the clone. The checkout isn't touched, and a module or test file that differs from HEAD is refused, so a score belongs to a commit.
- **The process each mutant runs in.**
  - Options: (a) `forkserver`, which forks from a process that has imported the tests and run none; (b) `fork`, mutmut's default, from the one that ran them all; (c) `spawn`, a new process each.
  - Chosen: (a). It gave every mutant above a result, `strict_replay.py`'s included, whose 6 all crashed under `fork` on the Mac. mutmut's documentation warns of (b): a child inherits whatever the test run left in the process, and can hang, which would count as killed. Our tests leave an OCR engine there, built once per process, and its threads don't survive a fork. Whether `fork` crashes on Linux too wasn't tried. (c) inherits nothing and is the slowest, and stays the way out if (a) crashes or hangs on a module not measured yet.
- **Limits.** Four mutants at a time, one per processor of GitHub's runner. A mutant gets three times its tests' own time plus 30 seconds. mutmut's defaults, 15 times and 15 seconds, would hold one hanging mutant of `executor.py` for an hour or more.
- **Which tests judge a module:** its `tests` in `MODULES`, and no others. Of those, mutmut runs the ones that call the mutated function, fastest first, until one fails. A mutant that only another module's tests would notice counts as not killed.
- **How outcomes count.** The score is the killed share of every mutant, in whole numbers.
  - Killed: "killed" and "timeout". A test run that hangs is noticed. Timeouts are printed by name, because a hang of the tool's own would look the same.
  - Not killed: "survived", "no tests", "suspicious" (an ending mutmut can't explain) and "interrupted".
  - No result, which fails the run: "segfault", since a runner out of memory gives it too, and a mutant that wasn't checked.
  - A module also fails the run when it has no mutants, when its tests fail unmutated, or when it has mutmut's `no mutate` comment, which would take a line out of the total unseen.
- **What the score says nothing about.** mutmut changes function bodies only. It leaves out functions with a decorator other than `staticmethod` and `classmethod` (40 of 701 at `882df7f9`, in the 40 modules the map had then), constants and regexes of a module, `Protocol` bodies, annotations, and calls to `len` and `isinstance`. It also doesn't see what a child process calls, so a function that only child processes reach gets "no tests".
- **The split.** 24 shards, 6 at a time. A module's mutants are divided by the last digit of their number. The shards take these tenths in the map's order, each up to an equal share of what the earlier ones left, by the module's lines times its tests' seconds in CI. A cut at fixed points put two tenths of `locator_generation.py` in one shard, which would have run up to the time limit. Nothing is sampled, and no module is left out. `score` fails unless every mutant was judged once, in records of one commit.
- **When a full run starts.**
  - Options: (a) weekly, by hand, and when the label `mutation-score` is added to a pull request that changes the gate's own files; (b) the same, and on each push to such a pull request.
  - Chosen: (a). GitHub applies path limits to a pull request's whole diff, so under (b) each push would start a run of many hours. A push runs `sample` instead: four modules, one of them in part, and no floor.
- **Cost.** A full run hasn't been measured. The sample gives an estimate for the map's 41 modules: 54 to 78 runner-hours a week, 10 to 14 hours from start to end, and up to 4.1 hours for the longest shard, against its limit of 5.5. It counts 14,771 mutants in 40 of the modules at `882df7f9`, and assumes 660 in `results_table.py`, which joined the map later. In the two sample runs a mutant of `replays.py` or `strict_replay.py` took 0.24 to 0.37 of its module's test time, and each shard also runs a module's tests twice before its first mutant. Those hours are free on GitHub's runners for a public repository, and paid if `CI_RUNNER` names Blacksmith (ADR-0019).
- **Who chose.** The factory made these choices on 2027-01-01, and the maintainer hadn't reviewed them when this was written. The gate lands only with the maintainer's approval of the floor, in the order that the 2026-12-24 amendment gives.

Consequences:
- The weekly run is not a required check, so a fall in the score shows up after the merge that caused it, as a failed run.
- A new version of mutmut can make other mutants, and so move the score. Renovate's pull request for it won't show that, and the next weekly run will.
- CI's other jobs install mutmut too: 8 more packages in `uv.lock`.
