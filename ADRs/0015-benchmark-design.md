# ADR-0015: Benchmark on real open-source apps with planted bugs and benign changes

- Status: Accepted
- Date: 2026-09-27

## Context
The README's numbers, résumé bullets, and interview stories all come from the benchmark. It must withstand the critique "you wrote the apps and the bugs, so of course it catches them," and it must make heal-classification accuracy measurable.

## Options
1. Custom demo apps with toggled bugs — fast, full control; vulnerable to the rigged-demo critique.
2. **Two established open-source apps + curated planted bugs + benign changes**, published as an open benchmark.
3. Automated mutation testing — cheap volume; most mutants are invisible or trivial in a UI.

## Decision
Option 2: 40–60 hand-written, flag-toggled bugs across six categories (functional, visual/layout, backend 5xx, JS error, broken flow, data display) and 15–20 benign intentional changes (moved/restyled/relabeled elements, reordered navigation). The benign set is what makes heal accuracy — and wrongly flagging intentional changes — measurable.

## Consequences
- M0 must select apps with compatible licenses and seedable data.
- Ground-truth manifests are versioned and reviewed; results cite commit SHA and model config.
- The benchmark becomes the Calibrated Eval Toolkit's first agentic dataset.
- Honest reporting: per-category results with confidence intervals, misses included.

## Amendment — 2026-09-27 (external design review)

- **Counts fixed:** 60 planted bugs and 20 benign UI changes.
- **Frozen splits before any tuning:** dev (20 bugs + 6 benign) for building and PR smoke tests; **test (40 bugs + 14 benign)** for release numbers only — never run in CI, never used for tuning. Related bugs share a split. Once test results influence a design decision, the test set is burned and a v2 test set is written for the next release.
- **Wording:** "benign intentional changes" are defined operationally as UI changes under which every `expect` assertion still holds; the heal metric measures `drift_consistent` classification on this set, not author intent.
- **Statistical conventions:** every interval states method and sidedness. The flake metric uses 30 specs × 20 repeats = 600 replays with a one-sided exact 95% upper bound (20 repeats of one spec could only bound flakiness at ~13.9%).
- **Pilot first (verification review):** M0 builds a development-only pilot (one app, ~5 bugs, 2 benign changes) to validate the compiler and heal contracts before the full benchmark is authored; the full 60 + 20 set is written and its split frozen at the start of M3, before any tuning on it. Pilot cases join the dev split.
- **Flake statistics corrected:** replays of one spec aren't independent, so the pooled replay rate is reported with its independence assumption stated, alongside per-spec flake incidence with a one-sided exact bound over 30 specs (the assumption-free claim).

## Amendment (2026-12-10): the new cases divide 25 + 8 to Conduit and 35 + 12 to Medusa (#366, D1)

The pilot left 73 cases to write, 55 bugs and 18 benign changes. This settles how they divide between the two apps, and so how many specs each app gets. It shapes the roster (#378), the planting batches (#381–#388) and Medusa's stack (#379, #380). Every count below is an allocation, not a result.

- **Options** (#366):
  - (a) Even: each app ends with 30 bugs and 10 benign changes.
  - (b) Conduit ends with 25 bugs and 8 benign changes, 20 and 6 of them new, and Medusa with 35 and 12.
  - (c) Conduit-heavy, if the spike shows Medusa is costly to plant in.
- **Constraints on any option** (#366):
  - at least 30 specs in all, since the flake metric is 30 specs × 20 replays (the 2026-09-27 amendment);
  - at least one spec per app with 10 or more steps, for the replay-time target;
  - 10 bugs per category across both apps.
- **Chosen: (b)** (the maintainer, 2026-12-10, #366). Conduit ends with 25 bugs + 8 benign changes, 20 + 6 of them new, and Medusa with 35 + 12. That makes 13 Conduit specs, 8 of them new, and 17 Medusa specs.
- **Why** (#366): Conduit is about 6k lines (ADR-0020's evidence), and its error flows wait on #18. Medusa's cart, checkout and payment flows suit `broken_flow` and `backend_5xx`.
- **Consequences:**
  - #378 has committed the roster with this allocation (`bench/roster.v1.json`), and #381–#388 plant to it, on Medusa's stack from #379 and #380. Medusa is ADR-0020's app 2, which #367's spike has confirmed (ADR-0020's 2026-12-11 amendment).
  - The split counts are unchanged: dev 20 + 6 and test 40 + 14 (the 2026-09-27 amendment). How each case's split is drawn is D2 (ADR-0022's 2026-12-10 amendment).
  - The dev split's PR-smoke use, which the 2026-09-27 amendment gives it, waits for M5 (D6; ADR-0029's 2026-12-10 amendment).

## Amendment (2026-12-10): the scoring definitions and the median heal cost's interval (#366, D3)

This settles what each metric counts and how the median heal cost's interval is computed. It shapes runner scoring (#259), the metrics (#373), the results files (#374) and flake and replay time (#375). None of them is built yet; TESTING.md §5 carries the definitions.

- **Detection, per bug case.**
  - Options (#366): (a) every scored entry matches exactly, the pilot's rule; (b) at least one entry ends `expectation_violated` with at least one of its named expectations or invariants failed; (c) any non-pass.
  - Chosen (the maintainer, 2026-12-10, #366): (b) is the headline rate, and (a), the exact-match rate, is reported beside it. (c) is not chosen.
- **False positive.**
  - Options (#366): (a) a finding on a clean-app `aqa run`, per spec run; (b) also findings on specs that a case's manifest omits.
  - Chosen: (a) is the headline, and (b) is reported separately as "off-target findings".
- **Heal accuracy, per benign case.** #366 states one definition, accepted as stated: every entry is `drift_consistent` with a healed pass. A plain pass and `inconclusive` are misses (#259; ADR-0025's #229 amendment).
- **Flake.** #366 states one definition, accepted as stated: a clean replay that doesn't pass, in a spec where another of its 20 replays passed. A spec that fails all 20 is a broken script, reported apart.
- **10-step time.**
  - Options (#366): (a) the designated specs of 10 or more steps, timed cold and back to back; (b) the per-step mean × 10.
  - Chosen: (a). D1 asks for at least one such spec per app, and #378's roster names them.
- **The median heal cost's interval.** TESTING §5 said only "bootstrap CI", where the 2026-09-27 amendment requires every interval to state its method and sidedness. Chosen, as #366 recommends: a percentile bootstrap, two-sided 95%, with 10,000 resamples and the seed recorded.
- **Why.** The maintainer accepted every recommendation of D3. #366 gives reasons only for the interval (TESTING §5's unstated method) and for heal accuracy (#259; ADR-0025's #229 amendment, under which a benign change that moves a contracted subject ends `inconclusive`, a miss).
- **Consequences.** #259 scores each pair by these rules, #373 computes the rates and their intervals, #374 writes them to the results files with the bootstrap's seed, and #375 measures flake, with broken scripts apart, and the 10-step time.

## Amendment (2026-12-23): how the metrics read what D3 leaves open (#373)

`bench/harness/metrics.py` computes every rate, count and interval of TESTING.md §5 by the 2026-12-10 amendment's definitions (D3). D3 leaves four points open, and each can change a published number. The example numbers below are arithmetic, not results.

- **Heal costs with no variation get no bounds.** When there is one heal, or every cost is equal (all zero included), the median is reported alone and marked degenerate. Flake never gets a bootstrap, only its two exact bounds.
  - Turned down: a zero-width interval, which claims a certainty the data doesn't have.
  - Costs that do vary can still give two equal bounds, when most of them tie: fourteen heals at one cost and a fifteenth at another, for example. Those bounds are reported as they are, and not marked degenerate. They mean that at least 95% of the resampled medians were that one value. They don't mean that every heal costs the same, or that the true median is certain.
- **A spec that never passes leaves both flake totals, and is listed by app and spec ID.** With one such spec of 30, the totals are 580 replays and 29 specs, so with no flakes the bounds are 0.52% and 9.8%, not 0.50% and 9.5%.
  - Turned down: keeping it in the totals, which could print 0/600 while a spec never passed.
- **A case with no scored pair is refused,** so no number is computed until the input is fixed.
  - Turned down: dropping the case, which turns 34/40 = 85.0% into 34/39 = 87.2%. Also turned down: letting "every pair matches" be true of no pairs, which would count the case as a hit.
- **The bootstrap's percentile rule and its draws.** For B resampled medians, k is (B + 1) / 40 rounded down, and the bounds are the k-th smallest and the k-th largest. For 10,000 that is the 250th from each end, so each tail drops 249. Each bound is a cost from the sample or the exact midpoint of two. Fewer than 39 medians are refused. Draw d of resample r, both counted from 0, takes the sorted cost whose index is the SHA-256 of `<seed>:<r>:<d>` modulo the number of costs. The bounds therefore depend on neither the costs' order nor the Python release.
  - Turned down for the ranks: 250 and 9,750, which drop 249 and 250; and interpolation, which can print a value no resample had.
  - Turned down for the draws: `random.Random(seed)`, which needs a waiver of the lint rule S311.
- **Acceptance.** The maintainer accepted five rules as written on 2026-12-23: the four above, and the reporting of equal bounds as they are. The question was "Counting rules (#373): do you accept the five rules as written, and may I accept similar rules myself for the rest of M3, listing each one for you?" The reply, to that and two other questions, was "Yes to all of these three please". They saw these summaries of the rules, not this amendment's text:
  - A spec that never passes is left out of the flakiness figures and listed by name.
  - If every repair costs the same, or there is only one, the median is printed without a range.
  - A bug or harmless change with no result stops the calculation.
  - A median's range comes from 10,000 repeatable random redraws, dropping the 249 lowest and 249 highest.
  - If costs vary but the range still has zero width, it is printed as it is.
- **Similar rules in the rest of M3.** The same reply lets the factory orchestrator accept similar counting rules for the rest of M3, each listed to the maintainer. That covers how a figure is counted where D1 to D11 (#366) leave it open, and nothing else.
- **Consequences.** #259 fills the module's records, #374 passes it every case of the split and prints what it returns, and #375 hands it the replays. The module can't see a case it is never given, so a missing case is #374's to catch.

## Amendment (2026-12-23): how a finished run scores (#259)

`bench/harness/scoring.py` takes the document and the step journal of a finished `aqa run` (`replay.json` and `steps.jsonl`, DATA_MODEL.md §7), judges the run against its manifest row by the 2026-12-10 amendment's definitions (D3), and fills the records that `metrics.py` computes from. D3 leaves three rules open, and those rules leave three readings. Each of the six can change a published number.

**The rules**

1. **Which runs are scored.** `passed`, `drift_consistent`, `inconclusive`, `expectation_violated` and `non_resumable` are the tool's answer, and a run that gave an answer is never repeated. A run that ends one of the six ways in the table below gave none. It is repeated once, the repeat is the run that is scored, and both are reported. If the repeat gives no answer either, a planted case's row, a bug's or a benign change's, is a miss, and on the clean app no figure is computed until the cause is found.
   - Why only one repeat: unlimited repeats would let someone rerun until the result looked good.
   - Why a miss, when these endings can look like the machine's fault: a planted change can cause five of the six, directly or indirectly, so leaving the row out could hide what the change did. The sixth, `no_sandbox`, gets no exception. The miss can only lower our figures.
2. **An exact match needs the rest of the run too:** every step completed, and every other check passed. Detection doesn't.
   - Turned down: matching on the named items alone. A run that never settled a check can't show that only the named ones failed.
   - The pilot asks for this as well, and also that every step's page settled: `idle`, not `timeout`, which is a page still busy after 10 s. That condition is carried over, on a bug's `drift_consistent` rows as on its `expectation_violated` ones, since the pilot asks for it before it looks at a row's verdict. It isn't one of the six choices: D3 defines the exact-match rate as "every scored entry matches exactly, the pilot's rule". Detection and heal accuracy, which D3 defines without it, don't need it. The run document doesn't say how settling ended, so the scorer reads it from each step's completion line in the journal, a healed or inserted step's too. It keeps the answer apart from whether the run was complete, so a report can say which condition failed.
3. **`non_resumable` is a miss,** even when a named check or invariant failed in that run. The score follows the outcome the run ended with, which the runner has already picked by precedence, never its verdicts alone.
   - Turned down: reading the verdicts, which would count a detection in a run that `aqa run` didn't end `expectation_violated`.

**Can a planted change cause each of the six endings?** This is what the runner's code says:

| Ending | Can a planted change cause it? | How |
|---|---|---|
| `egress_blocked` | Yes | The changed page requests a host that isn't allowed (`routing.install_routes`, `EgressProxy.egress_blocks`). The document then has no verdicts |
| `unreachable` | Yes | The changed server refuses a connection or breaks a response off (`EgressGate._open`, `egress_peers`). An HTTP 500 is an answer, so it doesn't count. The proxy's own listener failing is the machine's fault |
| `reset_unsafe` | Yes | The changed backend answers the reset hook with something other than 2xx, too late, or not at all (`reset.reset`) |
| `no_response` | Only indirectly | The change causes a drift, and the healer's call then gets no response. That is usually the provider's failure, but `ProviderError` is every `anthropic.APIError`, so a request refused for a page that is too long counts too |
| `record_error` | Only indirectly | Usually the disk. Page text in a repair or in `replay.json` can also spell a bound secret, which the record refuses (`Handing._refused`, `require_clean`) |
| `no_sandbox` | No | Chromium's launch and session setup fail before the first navigation (`browser_session.launched_browser`, `prepared_session`), or the caller didn't register the selector engine |

**The readings**

- **A pair with no row whose two runs both gave no answer leaves the off-target total,** and is listed apart, with both runs. This matches #373's rule for a spec that never passes.
  - Turned down: counting it as no finding. That claims something nobody saw, and slightly lowers the off-target rate in our favour.
- **A healed step doesn't prevent an exact match.** This is the more lenient of the two readings: a run that heals a step and then finds the bug counts as exact if exactly the named checks failed and every step's page settled. Rule 2 asks that every step completed, and a healed step did.
  - Turned down: treating the healed step as trouble, because its verdict reads `inconclusive` when the run didn't pass.
- **Each spec has one scored run on the clean app.** `metrics.false_positives` takes any number of runs per spec, but extra passing runs would lower the rate.

**Acceptance.** The factory orchestrator accepted the three rules and the three readings on 2026-12-23, before any run of M3's benchmark, under the maintainer's permission of that day (*Similar rules in the rest of M3*, in the #373 amendment above). The maintainer is told of them and hasn't reviewed them.

**Consequences.** #428 makes the runs and the one repeat, and keeps both runs in its receipts. It hands the scorer each run's document with that run's own journal: a journal's lines don't name their run, so the scorer refuses another run's only when the two disagree on which steps completed. #374 reports the repeated pairs and the unanswered ones beside the figures. The scorer refuses a bug whose `expectation_violated` rows are all model-checked, whatever its runs showed, as it refuses a case with no scored row: no scored run could detect the bug, yet it would count in the detection total. The scorer can't see a clean run, or a run of a spec that a case's entry omits, that it is never given, so running every spec is #428's job.

## Amendment (2026-12-23): the command that runs and scores an app's dev split (#428)

`bench/harness/run.py` switches an app's dev cases on one at a time, runs each spec through `aqa run`'s path, and scores the runs by the #259 amendment's rules. bench/README.md's *Benchmark run* has its refusals, its files and its exit codes. Five choices need their reasons:

1. **`--max-usd` is required, and it is checked before each run, never against the worst case.** A run starts, a repeat included, only when the money spent so far plus one whole `heal_model_usd` fits in the limit. The spend is the exact sum of every priced response, from runs that gave no answer too.
   - Turned down: refusing a command whose worst case is above its limit. The worst case has every planned run spend its whole budget, though most runs never call a model. At 0.30 USD a run, every full run of the drawn cases comes out above the 50 USD that the maintainer allowed for all of M3's paid calls on 2026-12-22 (ADR-0024), so none could run within it:

     | App and split | Planned runs | Worst case | Expected limit |
     |---|---|---|---|
     | Conduit, dev | 13 × 15 = 195 | 58.50 USD | 0.90 USD |
     | Medusa, dev | 17 × 13 = 221 | 66.30 USD | 1.50 USD |
     | Conduit, test | 13 × 20 = 260 | 78.00 USD | 1.50 USD |
     | Medusa, test | 17 × 36 = 612 | 183.60 USD | 4.50 USD |

     Planned runs are the roster's specs × (1 + the split's cases). The expected limit has only the benign cases' target specs spend their budget. Both are arithmetic on `bench/roster.v1.json`, not measurements. The command prints and records both, and refuses nothing for either.
   - What the limit doesn't hold: a run checks its budget after each response, so the total can pass `--max-usd` by one call's responses. A call that got no response isn't priced, so if the provider bills it, the command can't see it.
2. **Exit 0 means that the measurement completed, not that the tool did well.** Every planned run ended and was scored, the report is written, the source didn't change and the app is back to clean.
   - Turned down: exit 1 for a miss, as the pilot has. The pilot is an acceptance test with one right answer. The benchmark measures a rate, a miss is part of it, and a failing exit would invite a rerun until the result looked good.
3. **The provider key leaves the environment while the command runs.** It is put back only while a model client is being built. Building doesn't await, so no process can start meanwhile and inherit it.
   - Turned down: filtering it out in each call that starts a process. Docker, git and Playwright's driver each start in their own place, and a new call could forget.
4. **The one repeat may repeat side effects, only after the reset hook succeeds.** The #259 amendment asks for one repeat of a run that gave no answer. The repeat is a whole new `aqa run`, which runs the reset hook before its first step and ends `reset_unsafe` when the hook fails. AGENTS.md §6 asks the same of a new attempt. The command refuses at the start a spec that has a side-effect step and no reset hook.
5. **A run whose evidence the scorer refuses stops the command, and keeps its receipt.** The receipt has the run's ID, time and cost, and null for everything the scorer would have read, so the money still counts and nothing is claimed about the run.
   - Turned down: going on without the run, or counting it as a miss. Either would put a fault of ours into a figure about the tool.

**Acceptance.** The factory's orchestrator chose the money rule (1) and the exit codes (2) on 2026-12-23. The maintainer hasn't reviewed them. The other three follow from #428's spec and from the rules they cite, and the maintainer hasn't reviewed them either.

**Consequences.** #374 adds the test split and its guard, and writes the results files from the receipts. #430 resumes a stopped run from the plan, the start marks and the receipts, which bench/README.md says it can rely on. *Cost impact:* none for this change, whose tests call no provider. Each run of the command can spend up to its `--max-usd` and one call's responses.

## Amendment (2026-12-23): what a results file counts, says and refuses (#374)

`bench/harness/results.py` turns the reports of finished runs into one JSON file and a Markdown table made from it alone. It scores the receipts again with `scoring.py` and takes every figure and interval from `metrics.py`. bench/README.md's *Results files* has the JSON's keys and every refusal. Two readings of what D3 leaves open can change a published number:

- **A heal, for the median cost, is any run with at least one priced model response** (reading 3), whatever the run ended as, repeats and clean-app runs included. It costs the exact sum of its responses.
  - Turned down: counting only the repairs that worked. That would hide what the failed ones cost.
- **The bootstrap's seed is the constant 374** (reading 4), the number of this issue. No option changes it, and the file holds it.
  - Turned down: a seed that the operator picks, since one could be picked for the interval it gives.

Four more choices come from #374's spec:

- **The date in the file's name is the UTC date on which the last of its runs ended.** The same reports then always give the same name, and a second `write` is refused instead of making a second file.
  - Turned down: today's date.
- **A test-split file must hold every app that has test cases.** A total without one of them could be quoted as the whole.
  - A dev file can lack an app. It names it at the top, and in `apps.missing`.
- **A figure that nobody measured says "not measured" and why.** It is never null, zero or left out. That holds for flake, replay time and the strict replay cost until #375, for the verified table until #393, and for a rate, a count or a median with nothing under it.
- **No option replaces a results JSON.** A mistake in the Markdown is mended by making it again from the JSON.

The command refuses a report that was edited: a receipt that its digest doesn't match, or scores that aren't what its receipts give. That finds a mistake or a careless edit. Someone who computes the digests again gets past it.

**Acceptance.** The factory's orchestrator accepted both readings on 2026-12-23, before the first results file, under the maintainer's permission of that day (*Similar rules in the rest of M3*, in the #373 amendment above). The other choices come from #374's spec. The maintainer is told of the readings and has reviewed none of this.

**Consequences.** #375 fills the places for flake, replay time and the strict replay cost, and #393 the one for the verified table. Neither changes `schema_version`. *Cost impact:* none.
