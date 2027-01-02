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
- **A figure that nobody measured says "not measured" and why.** It is never null, zero or left out. That holds for flake, replay time and the strict replay cost until #454, for the verified table until #393, and for a rate, a count or a median with nothing under it.
- **No option replaces a results JSON.** A mistake in the Markdown is mended by making it again from the JSON.

The command refuses a report that was edited: a receipt that its digest doesn't match, or scores that aren't what its receipts give. That finds a mistake or a careless edit. A digest covers one receipt, and neither the report around it nor the run that it came from. Someone who computes the digests again gets past it.

**Acceptance.** The factory's orchestrator accepted both readings on 2026-12-23, before the first results file, under the maintainer's permission of that day (*Similar rules in the rest of M3*, in the #373 amendment above). The other choices come from #374's spec. The maintainer is told of the readings and has reviewed none of this.

**Consequences.** #454 fills the places for flake, replay time and the strict replay cost, from the reports that #375's command writes, and #393 the one for the verified table. Neither changes `schema_version`. *Cost impact:* none.

## Amendment (2026-12-24): how flake, replay time and the $0 strict cost are measured (#375)

`bench/harness/flake.py` replays an app's specs on the clean app, strictly and repeatedly, and `bench/harness/flake_report.py` computes that app's flake, replay times and strict replay cost from the plan and the receipts alone. bench/README.md's *Flake and replay time* has its refusals, order, files and exit codes. D3 settles what a flake and a broken spec are, and that the time is measured on the designated specs. Nine points stay open, and each can change a published number. Rules 6 and 7 say what a word means, and no other meaning was weighed for them.

**The rules**

1. **A replay that ends with no answer is a replay that didn't pass,** and is never made again: `no_sandbox`, `reset_unsafe`, `unreachable`, `record_error` and `egress_blocked` count as `inconclusive` does.
   - Turned down: repeating it once, as the #259 amendment does for a scored run. A retry hides what is being measured.
   - Turned down: leaving it out of the totals, which shrinks them in our favour.
2. **A run that was interrupted or stopped gives no figure.** The replay that was under way counts neither way, nothing resumes, and a new run starts from zero.
   - Turned down: counting that replay as not passed. A Ctrl-C isn't the tool's failure.
   - Turned down: computing on the replays that finished. A run could be stopped at a good moment.
3. **The flake pass runs in rounds:** every spec once, 20 times over, after one switch to the clean app.
   - Turned down: each spec 20 times in a row, which is simpler. A two-minute fault could then fail one spec's whole series, and that spec would be called broken and leave both totals.
4. **A full run is exactly 20 replays of every spec of the app that isn't a twin.** Any other `--repeat`, or a `--spec`, needs `--diagnostic`, and a diagnostic report has no figure.
   - Turned down: "at least 20", #375's words. More replays tighten the pooled bound, so the operator would choose the bound.
5. **The published time is the replay as the tool reports it:** `strict_replay`'s own, which `run.json` keeps as `duration_seconds` and `aqa replay` prints, so a reader can check it against their own line. It leaves out starting Python, admitting the spec, starting and stopping Playwright's driver, and writing the run's two documents. The reset hook is in it.
   - This is the more lenient reading. So each receipt and the report also keep the wider time that the harness sees, from before the driver starts until it has stopped, and the docs and every report say what the published one leaves out.
   - Turned down: the whole `aqa` process, timed from outside. It is what a person waits for, but it needs a second mechanism, and the watch of rule 9 can't see into a child process.
   - Turned down: publishing the wider time. It still isn't the whole process.
6. **Cold is the spec's first replay after the stack was recreated clean,** in a new driver and a new browser. It isn't a cold machine: the disk cache and Docker may be warm, and no command can empty them without root. Compose's health checks, the switch's own check and the reset hook have also called the app by then.
7. **Back to back is the same spec replayed again at once,** with the stack left running and only the reset hook in between.
8. **Five cold and five back-to-back samples of each designated spec,** with the median and the slowest of each kind. Only a replay that passed gives a time. A failed sample is counted and shown, and never replaced. A designated spec whose script has fewer than 10 steps is marked. There is no single number across specs, and no interval.
   - Turned down: one sample, 20 samples, a mean, or the slowest spec as one headline. The number 5 is a free choice.
9. **`$0` rests on a watch,** over every replay of a completed run. In the command's process, building a `ModelRouter`, an `AnthropicClient`, a `ChatAnthropic` or any client of the Anthropic SDK is refused and counted. (Until #470, of the SDK's own only `Anthropic` and `AsyncAnthropic` were.) A count above 0 stops the run, whatever became of the error, and the report then states no cost.
   - Turned down: adding up the runs' cost lines, which would also give 0 for a call that nobody recorded.
   - Turned down: looking for the `anthropic` module among those that were imported. The runner imports it for an error type.

**No split and no start record.** A split is a set of cases, and this command switches none on, so there is nothing for D2's run-once guard to count. Some specs are targeted by test cases alone, and replaying them clean shows none of a planted change: a full dev run already replays every spec on the clean app. The command does use the guard's tree check (`starts.read_source`), so that it can run at the frozen commit while the test runs' untracked start records are in the tree.

**What isn't checked.**
- **Nothing counts flake runs.** One can be made again, and only the report that is handed on shows. Every report says so. A start record for them would need a change to `starts.py`.
- **`starts.admit` isn't called.** That held until #470, whose amendment, below, has `flake.py` call it. It refuses code from another checkout and an absolute path in the published command. #449, not merged when this was written, had it ask as well that the script that was started was `run.py`, which would have been false here. The command has no `--root`, so what was left was `aqa_runner` and `aqa_core` from another environment, a copied harness module, and an absolute path. `run.py --split dev` had the same gaps, and still has them. #454 was to give `starts.admit` the script's name and call it here.

**Further choices**

- **The timing pass goes in rounds over the specs too.** Rule 8 gives the samples and not their order. A short fault then can't take all five samples of one spec, which is rule 3's reason.
- **A full run needs exactly the roster's specs.** An app with half its specs written would otherwise give a figure that reads as its share of the 30.
- **The watch refuses a client and doesn't only count it.** A client that was only counted could still make a paid call before the run stops.
- **An error in place of an outcome stops the run,** as in `run.py`. Rule 1 covers a replay that ends with an outcome. An error means that the harness doesn't know what happened.
- **A failed cold sample keeps its back-to-back partner.** The second replay then finds a colder app, which should make it slower and not faster.
- **An interrupt after the last replay gives no figure either.** Rule 2 says so, and a report then either has figures or doesn't.
- **A diagnostic run still takes five timing samples** of each designated spec it selects. `--spec` can leave those specs out.
- **The app is left clean but used.** It never had a flag on, so there is no switch back.

**Acceptance.** The factory's orchestrator accepted the nine rules on 2026-12-23, before any flake run, under the maintainer's permission of that day (*Similar rules in the rest of M3*, in the #373 amendment above). The further choices come from #375's spec, which it accepted the same day. The rules and the choices are listed to the maintainer, who hasn't reviewed them.

**Consequences.** #454 reads each app's report into the results file, over both apps' specs together, and until then the file says "not measured" for all three. #392 and #397 make the measured runs once #390 and #391 have committed the scripts. No number here is a measurement. *Cost impact:* none: the command makes no model call and needs no provider key.

## Amendment (2026-12-24): how a run that was stopped and resumed counts (#430)

`run.py --resume` goes on with a run that stopped, and makes only the runs that have no receipt. Until now a Ctrl-C, a closed terminal or the spending limit cost every run that had finished. bench/README.md, *Resuming a stopped run*, has the checks and the limits. This amendment has the rules that decide how such a run counts. ADR-0022's #430 amendment has rule D, on the test split's guard.

**The rules**

- **A. A run that was under way when its command stopped gave no answer,** whatever its own record holds. Its pair gets the one repeat of the #259 amendment, and both runs are listed. The number of stops has no limit, and each one is published.
  - It is neutral but for one lenient case: a run that had answered just before the kill is made again. The repeat is the only second chance that a pair ever gets.
  - Turned down: not counting it as a run, which would give a new try for every Ctrl-C.
  - Turned down: reading the answer from its record. Since #428, a run that ends as the interrupt lands is no result, because it may have ended because of it.
- **B. A repeat that was under way at a stop was the pair's last run.** A row under a case is then a miss, and a pair with no row is unanswered and listed apart. On the clean app the run can't complete or be resumed, and needs a fresh start. This can only lower our figures.
  - Turned down: a third run after two interrupts, which brings back the free tries.
- **C. What such a run spent counts in the total and towards `--max-usd`, and not in the median cost of a heal.**
  - The amount isn't the cost of a whole attempt, so it can't be compared with one.
  - Leaving it out can raise the median or lower it. The results file gives the number of such runs and what each spent (`stopped_runs`), so a reader can work out the other reading.
  - Reading 3 of the #374 amendment counts as a heal "any run with at least one priced model response, whatever the run ended as, repeats and clean-app runs included". It now has this one exception.
  - Turned down: counting it, which reading 3's words could be taken to ask.
- **E. A run that stopped on evidence that the scorer refused can't be resumed.** The fault is ours and its fix is a new commit, so the way on is a new run. On the test split that is a second run with a reason.
  - Turned down: making that run again, which pays twice and may repeat a run that had answered.
  - Turned down: counting it as a miss, which the #428 amendment turned down too.
- **F. After a stop because the source changed, a test run can't be resumed.** `results.py` refuses such a report on the test split, so finishing the run would only spend money. A dev run can go on. Its `source_unchanged` stays false, and the results file says in words that the source changed.
  - A command can stop for another reason and find the change in its last read of the source. That counts as the same stop.
  - Turned down: clearing the flag at the resume. The runs made before the change was noticed can't be tied to the commit.

**What else this decides**

- **`--max-usd` is the limit for the whole run,** over every command. What earlier commands spent counts: each receipt's calls and, for a run that was cut short, the `costs.jsonl` in its run record.
- **A receipt that a power cut tore is refused,** and never read as a run under way, which could make an answered run a second time. A torn `costs.jsonl` is refused too, since counting part of it would let the run spend past its limit.
- **The run cut short gets an ordinary receipt,** with the outcome `stopped_while_running`, and the resumed command writes it. A killed command can't write one, and one way for every stop is less to test. It isn't one of the tool's endings, so the scorer never reads it from a run.
- **What can be equal.** A resumed run equals one that never stopped in its plan, its earlier receipts and its order and, with a scripted healer, in its scores. A pair that needed its repeat anyway can differ. Money, times, later run numbers and a real model's answers aren't equal.

**Acceptance.** The factory's orchestrator accepted the rules on 2026-12-24, before any paid run. A, B and C say how a figure is counted, and come under the maintainer's permission of 2026-12-23 for such rules (*Similar rules in the rest of M3*, in the #373 amendment above). D, E and F are choices about the command, which the orchestrator accepted under the maintainer's general go-ahead of 2026-12-22 to finish M3. ADR-0024's #371 amendment quotes that go-ahead. The maintainer is told of the rules and hasn't reviewed them.

**Consequences.** `results.py` takes a completed report with stops, lists each run cut short, and refuses a report whose commands, stops, receipts and total don't add up. `schema_version` stays 1. Flake runs still don't resume (the #375 amendment's rule 2). *Cost impact:* none for this change, whose tests call no provider.

## Amendment (2026-12-24): how flake reports enter the results file (#454)

`results.py write --flake DIR`, given once for each app, reads the reports of `flake.py` beside the split runs' and fills in flake, the replay times and the strict replay cost. bench/README.md, *Results files*, has the keys and every refusal. One rule decides what a published figure covers, and the rest are choices about how.

**The rule: no flake report, or exactly one for each app that the file holds.** The three figures then cover the same apps as every other total in the file. A dev file with one app still says at its top that the other is missing.
- Turned down: a figure over whichever apps have a report. It would read as the 30-spec figure.

**The other choices**

- **The file's date and name stay the split runs',** even when a flake run ended on a later day. `write` never replaces or adds to a file, so the flake reports have to be given at the one `write`, and the refusal of a name that exists says so.
  - Turned down: the latest end of any run, flake runs included. The same split runs could then have two files, one with flake figures and one without.
- **Every figure is computed again from the plans and the receipts, and none is copied.** Flake is one call of `metrics.flake` over every app's specs together. A report whose own `figures` differ is refused.
  - Turned down: copying each app's `figures`. A count edited there would be published, and two apps' rates don't add up to one with its interval.
- **What is refused.** A flake report has to say that it is a full run that completed, of the same source as the app's split run. That catches an accident, such as the folder of an earlier commit, and a careless edit. It doesn't prove that nobody edited the report by hand (*What isn't seen*, below).
  - `flake_report.figures` now refuses by itself a `repeat` or a `timing_samples` other than a full run's, rounds that aren't each there once and in order, a `clients_built` that isn't the integer 0, and a time that is negative or not finite. Until now it only counted the receipts of each kind and spec, so a copy of a good receipt could stand in for a failed one.
  - `specs` and `ten_step_specs` have to be exactly the roster's for the app. Without the first, a diagnostic of one spec, with `diagnostic` edited to false, gives a figure over 20 replays. Without the second, a designated spec that never passed could be left out of the times.
  - `hashes` has to equal the split run's, besides `commit` and `tree`. A compiled script edited under `skip-worktree` leaves those two as they were, and only its hash tells. Turned down: comparing the commit and the tree alone.
- **What isn't seen.** Nothing here proves that a report wasn't edited by hand. bench/README.md, *Results files*, lists the false reports that were tried on this code and got past.
  - A digest covers one receipt, and neither the report around it nor the run that it came from. So every field outside the receipts is the report's own word, those that the refusals read included: `commit`, `tree`, `hashes`, `diagnostic`, `completed`, `stops`, `source_unchanged`, `exit` and `clients_built`, as well as `steps`, `machine`, `commands` and `ended_at`.
  - Several of those false reports need no digest computed again. One is of an earlier commit, with the split run's `commit`, `tree` and `hashes` copied in, and its `figures` don't even change. Another has a failed replay's receipt replaced by one of the same kind, spec and round from another flake run, with `figures` to match.
  - Someone who does compute the digests and `figures` again can write any ending that a replay can have, and any time that isn't negative.
  - No start record holds a flake report. On the test split, one holds a split run's `commit`, `tree` and `hashes`, since its hash is of the whole plan but for the spending limit.
  - Nobody counts how often a flake run was made, and the Markdown says so.
  - Turned down: checking `steps` against the checkout's compiled scripts, which would tie `write` to those as well.
- **Without flake reports the reason is `No flake report was given`,** in all three places, and it cites no ticket. It is printed in every such file, long after a ticket is closed.
  - Turned down: the old words with a new number. That the figures "aren't measured yet" stops being true once this lands.
- **A time that no sample gave says "not measured" and why,** and so does a rate when no spec ever passed. The #374 amendment says that a figure in the results file is never null, and `flake_report.figures` has null for such a time.
  - Turned down: null, or the time of a sample that didn't pass.

**What moved.** The #375 amendment gives #454 one more task: to let `starts.admit` take the started script's name, and to call it in `flake.py`. #470 has that now, with the other points about how `flake.py` itself runs. Both tickets land before #392 and #397 make the measured runs.

**Acceptance.** The factory's orchestrator accepted the rule on 2026-12-24, before any flake run, under the maintainer's permission of 2026-12-23 (*Similar rules in the rest of M3*, in the #373 amendment above). It accepted the other choices under the maintainer's general go-ahead of 2026-12-22 to finish M3, which ADR-0024's #371 amendment quotes. The maintainer is told of them and hasn't reviewed them.

**Consequences.** `schema_version` stays 1. A file written without flake reports differs from an earlier one in the three reasons alone, and one written with them also has `flake_runs`, each flake run's command, machine and end. No number here is a measurement, since no flake run has been made. *Cost impact:* none: `write` starts nothing and calls no model.

## Amendment (2026-12-24): a bound on `--max-usd`, and the provider key as a test secret (#457)

#428's security review found sharp edges in how `run.py` takes its limit and its key. Two choices settle them. ADR-0022's #457 amendment has those about the test split's guard.

**Who chose:** the factory, on 2026-12-24. Its spec writer proposed both choices, its orchestrator accepted them, and its builder wrote the messages. The maintainer hasn't reviewed them.

1. **`--max-usd` is refused above 1,000 USD,** with exit 2 like any other bad amount, and with `--resume` too. Any finite amount used to pass, so `1e1000000` ended in a traceback and `1e5000` printed thousands of digits.
   - The bound catches a slip in the typing, such as a lost decimal point. It is no permission to spend. The maintainer's cap for all of M3's paid calls is still 50 USD (ADR-0024's #371 amendment).
   - It is far above any planned run. The largest worst case in the #428 amendment's table is 183.60 USD, and twice that if every run were repeated.
   - Turned down: no bound, which leaves the slip in.
   - Turned down: a bound tied to the run's worst case. That would be a spending policy, and the #428 amendment's choice 1 turned one down.
2. **A test secret that holds the provider key's value is refused,** with exit 12, on both splits and with `--resume`. `aqa run` refuses a test secret whose value is in a variable outside `AQA_SECRET_*`. This command takes the key out of the environment first (the #428 amendment's choice 3), so that check no longer saw it. Docker, git and Playwright's driver do inherit the test secrets, and would have got the key with them.
   - The command compares the two itself, by the rule that the check uses (`Redactor.spells`), once the runs are admitted and before `--out` or a start record exists. The key doesn't go back into the environment for it, and the message shows neither value.
   - A test secret that is longer than the key and contains it isn't refused, as before.

The key is now also taken out of the environment when an interrupt lands just after it was set for a model client.

**Consequences.** No planned run changes, and neither does a file in `--out`. *Cost impact:* none.

## Amendment (2026-12-24): what a flake run refuses, and when an interrupt is too late (#470)

`flake.py` checked less before it started than the test split's guard does, and a Ctrl-C or a model client in its last moments could be lost. bench/README.md, *Flake and replay time*, has the refusals, the exit codes and the steps of a full run. This amendment has the choices behind them. Every flake run is meant, with `--diagnostic` or without.

**What it refuses**

1. **Code that isn't this checkout's, and an absolute path in the command,** before it reads anything of the checkout. `starts.admit` takes the name of the script that was started, and judges that script as it judges any other code. `run.py`'s refusals keep their words. `flake.py` has no `--root`, so its message says "isn't this checkout's" where the guard's says "isn't that of `--root`".
   - The absence of `--root` among the paths picks those words. Turned down: an argument for them, which `run.py` could be given by mistake.
2. **What a clean `git status` can hide:** a file marked `skip-worktree` or `assume-unchanged`, and an `--out` in place of a path that Git tracks. The guard and `flake.py` share the function (`starts.nothing_hidden`). The guard also has it ask that the two hash files are committed. A flake run reads no split, so it asks for neither.
   - It looks once, at the start, as the guard does. A file that is hidden later isn't seen, and neither are installed packages. The README says so.

**What the watch covers**

3. **Every client of the Anthropic SDK,** through the two base classes that they all inherit from, `SyncAPIClient` and `AsyncAPIClient`. In `anthropic` 1.9.0, `AnthropicBedrock`, `AnthropicVertex` and their async forms inherit from those two and not from `Anthropic`, so nothing counted them.
   - `Anthropic` and `AsyncAnthropic` stay on the list beside them. They are public names, and a constructor of theirs that fails before it reaches the base class still counts, as before. One client counts once, because the first constructor it reaches raises.
   - The two base classes are in a private module. The import has no fallback. When an upgrade takes a name away, every `flake.py` command ends in an `ImportError` before it reads its arguments. When the names stay and the clients no longer inherit from them, only two tests in `test_flake.py` find it.
   - A client whose own constructor fails before it reaches the base class isn't counted, unless it is `Anthropic` or `AsyncAnthropic`. `AnthropicBedrock` without a region is one. No client exists then.
   - Turned down: the two base classes in place of `Anthropic` and `AsyncAnthropic`. That would count less than before, and rest the clients that we do use on a private module alone.

**How it ends**

4. **An interrupt is too late once the command has stopped listening to Ctrl-C.** It does that after it has read the source for the last time and noted the time, and just before it looks for an interrupt (`signal.signal(SIGINT, SIG_IGN)`). Then it writes the report and sets its exit code, and only then does it listen again.
   - Until now, one that landed after the last read gave exit 0 and figures. Inside `asyncio.run` the first Ctrl-C only asks the task to cancel, and `Run.finish` awaits nothing, so it never noticed.
   - Before that moment, a Ctrl-C has asked the task to cancel, which the look sees, or has raised `KeyboardInterrupt` with nothing written. Python runs a handler that is still waiting before it changes the handler. After it, the signal is dropped, and one that lands within that one call but after Python's own look is dropped too. So no Ctrl-C can come between the look, the report and the exit code, or make the report's `exit` and the command's differ, until the event loop has closed. One that lands later, as the command returns, gives exit 130 beside a finished report that says 0. A last line that can't be printed can make them differ too: the shell then sees 120 (#491).
   - It listens again because the event loop can still hang as it closes, and a Ctrl-C has to end that.
   - Turned down: a temporary file and a rename. That makes the file whole. It doesn't answer whether there was a Ctrl-C, and one between the look and the rename still gives figures and exit 0.
   - Turned down: the look alone, which has the same gap.
   - Turned down: `signal.pthread_sigmask`. It holds for the calling thread alone, and another thread can take the signal.
   - Turned down: writing first and correcting afterwards. For a while there is then a report with figures, and a kill leaves it.
5. **A model client that is asked for during that last read is a stop.** The run didn't complete, and `client_built` is added to `stops`, after what is there. So a `clients_built` above 0 always has its reason beside it, in a run that had stopped for something else too. An interrupt still decides the exit code.
6. **A report that can't be finished leaves no file.** Its keys are sorted, so half of one can hold the figures. It is written as `run.py` writes its files (`run._kept`), and forced to disk. The plan and the receipts are written as before: forcing every receipt to disk would add time between two replays and protect nothing, since a flake run never resumes.

**One helper for the driver**

7. **`run.own_driver()`** gives each replay of either command a Playwright driver of its own, where each had its own copy of the same lines. It takes no argument, and each command still writes out its own call of `strict_replay`. So the helper can't change what either passes, and #485's verifier needs no change to it.
   - Turned down: a function that passes options on, and a module of its own for ten lines.

**Two refusals that #454's reviews offered are turned down**

- **Run IDs that don't go up.** They would stop only a swapped receipt whose digest was left alone. The README already says that nothing proves that a report wasn't edited by hand.
- **A median that overflows.** It takes two samples near 1.7e308 seconds, which no replay gives. Only a report that was edited by hand, with its digests computed again, gets there.

**Acceptance.** The factory chose all of this on 2026-12-24: its intake and its spec writer proposed it, and its orchestrator accepted it. The maintainer's general go-ahead of 2026-12-22 to finish M3, which ADR-0024's #371 amendment quotes, covers the work. The maintainer hasn't reviewed these choices.

**Consequences.** A diagnostic run needs a checkout with nothing hidden too. `run.py`'s own last moments have the gap of choice 4, and its dev split still takes a hidden change. #491 has both. *Cost impact:* none.

## Amendment (2026-12-25): how the twins are run in verified mode and counted (#485)

D3, in the 2026-12-10 amendment on scoring above, gives a twin's row to a verified table with a cost of its own. This says which runs that table counts, what its cost is, and when there is none. `bench/harness/verified.py` makes the runs and `verified_report.py` the table; bench/README.md, *The twins, in verified mode*, has the refusals, the files and the exit codes.

**#485 has the command and its report, and #486 the results file's part.** Where the 2026-12-23 amendment on results files (#374) gives the verified table to #393, read both. Until #486, a results file says that the checks a model makes aren't measured yet, and `results.py write` takes no report of this command.

**The six counting rules**

1. **The table counts each twin once on the clean app and once under each of its roster cases,** and under no other case. ADR-0022's 2026-12-23 amendment (#381) gives a twin entries under its roster cases alone, and the strict figures already score every other case in the spec that the twin copies. So there is no off-target figure, and the report says so.
   - The command refuses to start unless the manifest and the roster agree on the twins, each of their cases is a dev bug, and each of their rows is `expectation_violated`. It reads the test split's cases for this check, and runs none.
   - Turned down: every twin under every dev case. That is 45 runs for each model in place of 6, most of them with no row to score.
2. **The #259 rules hold as they are written.** A run that gave no answer is repeated once, and the repeat is scored. Two of them are a miss under a case, and stop the command on the clean app. `inconclusive` is an answer: a miss under a case, and no finding on the clean app. With one set of rules, the strict and the verified figures can be read side by side.
   - Turned down: the best of several runs for each pair. Whoever runs it would then choose the result.
3. **A verifier call that got no response is the exception.** It stops the command (`no_response`, exit 3), and the run isn't repeated. The provider may bill such a call and nothing prices it, so a table made after one would state a cost that leaves it out.
   - It is read from the verifier's own stop, and not from the run's outcome. A more decisive ending, such as `non_resumable` or `egress_blocked`, hides it there, and `non_resumable` even counts as an answer.
   - A response that was priced and whose cost line couldn't be written to disk is no such case. Its cost is known and counted, so the rules of point 2 hold.
   - Turned down: going on, with the run's whole budget counted towards the limit and the cost shown as not measured. A miss that comes from a provider's outage would then sit in a comparison of models.
   - Turned down: estimating what the call cost, or counting it as 0.
4. **The table's cost is the exact sum of every priced verifier response of the command:** clean runs, repeats and runs that gave no answer included. Each run's cost is listed beside it. It is never added to another mode's. It has no median and no interval, since D4 asks for the table's cost alone and six runs carry no interval.
   - A priced response of another role, another mode, or a model that the plan doesn't name stops the command (`unplanned_call`). A run whose own document gives another cost than the responses that the command counted stops it too (`unexpected`).
   - What the provider's SDK retries by itself is priced nowhere (`aqa_runner.anthropic_client`), so the cost doesn't have it, and the report says so. Not done here: switching those retries off. The run would then use another client than `aqa replay` does.
5. **Only a full run that exits 0 has a table:** every planned run ended and was scored, the source didn't change, and the app is back to clean. A run that stopped or was interrupted has none and never resumes. Nothing counts verified runs, so one can be made again, and every report says so.
   - Turned down: `--resume`. Six runs don't need it, and a table that can be stopped and gone on with is one more thing to choose the moment of.
   - A stopped report still says what was spent (`spent_usd`), because whoever starts again needs it. It isn't called the cost.
6. **There are three configurations, one change each, and each is run once** (D4): the committed verifier's model, and the overlays `verifier-haiku` and `verifier-opus` (ADR-0007's 2026-12-25 amendment). So few cases give wide intervals, and every report says that a difference between two such tables can be chance.

**The limit.** `--max-usd` is required and is this command's alone. No run starts, a repeat included, unless every priced response so far plus one whole `verified_model_usd` fits in it. It is checked before a case is switched on too. The worst case, the planned runs times that budget, is printed and recorded, and refuses nothing. For Conduit that is 6 × 0.30 = 1.80 USD. The last moments of a run are `flake.py`'s (point 4 of the #470 amendment above), so no Ctrl-C can leave a table beside another exit code.

**Acceptance.** The factory's orchestrator accepted the rules on 2026-12-24 under the maintainer's permission of 2026-12-23 for rules on how a benchmark figure is counted. The maintainer is told of them and hasn't reviewed them.

**Consequences.** No twin has a compiled script until #391, so the command is refused until then. The committed manifest and roster are held to the twin rule by a test, so a change that breaks it fails in CI and not at the first paid run. *Cost impact:* none for this change, whose tests call no provider. #394 runs the command.

## Amendment (2026-12-25): every verifier call is priced or stops the run, and a results file takes verified reports (#486)

The reviews of #485 and #393 left three things to settle before a paid verified or overlay run is recorded. `verified.py` could lose a paid call without a word, a results file had no place for its report, and `results.py write` believed what a report said of its overlay and its models. bench/README.md has the options, the keys and the refusals (*Results files*; *The twins, in verified mode*). This amendment has the choices behind them.

**The comparison table is #509's.** Where the #393 and #485 amendments of ADR-0007, or the #485 amendment above, name #486 for the table that compares the configurations, read #509. Where they or the #374 amendment say that something waits "until #486", or that the checks a model makes aren't measured yet, read this amendment.

**What counts, and how**

1. **Any verifier call that was sent and has no priced response stops the command** (`no_response`, exit 3), however its run ended: with an answer, without one, with an error, or with a document that the scorer refuses. The run isn't repeated and there is no table. This widens rule 3 of the #485 amendment, which covers only a call that the verifier itself saw fail.
   - The verifier doesn't see each one fail. `strict_replay` turns an `OSError`, such as a reset connection, into `record_error`. So the run counted as one without an answer, it was repeated, and the command ended with exit 0 and a table whose cost left the call out. A response without usage counts stopped the command as `unexpected`, with no word on billing.
   - The harness counts each call just before it sends it, around the client that the verifier is given, and compares that with the responses that were priced. A refusal and its fallback are two calls and two priced responses. A call that failed before it left the machine counts too. That errs towards stopping, and never towards a table with a cost missing.
   - One reason covers a call that was lost and a response that can't be priced. The harness can't always tell them apart, and whoever runs it does the same thing after both: look at the provider's usage page. Turned down: a reason for each.
   - Every report says how many such calls there were, in which run, and that the provider may have billed them. An interrupted command says so too, and an interrupt still decides the exit code.
   - What the provider's SDK retries by itself is still seen by nobody.
2. **Only a dev baseline's results file takes verified reports.** A heal's overlay changes nothing in a verified replay, so the same table in seven files would read as seven measurements. The test split has no case of a twin. Turned down: an ablation's file with them.
3. **A file has none, or at most one for each app and verifier's model:** the committed one, `verifier-haiku` and `verifier-opus`. Not all three are needed, and nothing is pooled over apps or models. An app with a verified report needs a split run in the file, as with a flake report. Turned down: all three or none, which would hold back a finished run for one that stopped.
4. **A verified report is of the split run's source:** its `commit`, `tree` and manifest hash are the split run's. Its figures, its pairs and its cost are computed again from its receipts and compared with its own, and none is copied.
5. **The verified cost stays apart from strict's.** It is added to no other amount. A verified table needs no flake report, and strict's cost then says "not measured". It is never an amount other than 0 USD beside one: `write` and `table` both refuse such a file.

**What `write` believes**

6. **An overlay is read from Git, at the report's commit,** for a split run's report and a verified one. Its name has to be one of the eight, and its values and its hash those of the committed file. Only that sees a file that Git was told not to show, and it also refuses a name typed over another overlay's values. `write` now runs `git` to read, and refuses the commit of such a report when the repository doesn't have it. A baseline's report reads nothing from Git. Turned down: the working tree's file, which can be the hidden one.
   - Each priced call in a receipt also has to be one that the report's `models` make: the mode, a role that is there, that role's provider, and that role's own model. A call by the role's fallback passes only right after a refusal by the role's own model in the same receipt, which is the only way that the router makes one. The digests cover the calls. So a report whose model for a role was edited is refused once a run called that role, even when the edit names the real model as the fallback.
     - What still passes: an edited model of a role that no run called, an edited fallback that no run called, an edited `effort`, which no call holds, and any edit whose digests were computed again to match.
   - `starts.record_of` refuses a verified run's plan. So none can get a start record of the test split, or find one.
7. **A results file whose name would have another shape is refused** when its Markdown is made. The Markdown prints the name in a code span, where nothing can be escaped. Only the shape is checked, so a file stays readable if an overlay is ever renamed. Turned down: escaping it.

The spec settled the names: `--verified`, the keys of `verified`, `unpriced`, and the sentence `No verified report was given`.

**What it can't see** is in bench/README.md, *Results files*. Nothing there proves that a report wasn't edited by hand.

**Acceptance.** The factory's orchestrator accepted these choices on 2026-12-25: 1 to 5 under the maintainer's permission of 2026-12-23 for rules on how a benchmark figure is counted, and the rest under the general go-ahead of 2026-12-22 for M3. The maintainer is told of them and hasn't reviewed them. The same go-ahead covers #485's spending limit and its refusals, which the #485 amendment above doesn't say: the factory chose them, and the maintainer hasn't reviewed them.

**Consequences.** No results file is committed yet, so `schema_version` stays 1 and no reader has to know an older `verified` key. A file written without a verified report differs from an earlier one in the reason alone. `run.py`'s heals don't have the count of point 1, and bench/README.md already says what that leaves open. *Cost impact:* none. No model call is added, and the tests call no provider.

## Amendment (2026-12-25): one Markdown document compares the dev baseline with its ablations (#509)

D4, in ADR-0007's 2026-12-10 amendment, has each configuration run once, and each has a results file of its own. `bench/harness/comparison.py` puts the dev baseline and its ablations into one Markdown document, as two tables with the same rows: what each overlay sets and the seven figures, and below them the perception, the models and the file of each. It prints what the committed files hold and works out nothing. bench/README.md, *The comparison table*, has the command and every refusal.

**The five counting rules**

1. **One commit, not a range.** Every file has the baseline's `commit`, in full, and none has a run whose source changed. One commit fixes the tool, the harness, the price list, the specs, the scripts and the overlays, so a row differs from the baseline by its overlay alone.
   - What it rests on: on the dev split, `commit`, `tree`, `source_unchanged` and the hashes of the specs and the scripts are the report's own word. `write` asks Git only for an overlay's file at an ablation's commit.
   - Turned down: a range that is checked for changes to the files that a run reads. It needs a list of those files, which would be a rule of its own.
   - Turned down: any commits, each shown in its row. A difference could then come from the code, and nothing would say so.
   - What it costs: when the tool changes after a baseline's runs, the ablations need a baseline of their own commit. That is one more paid run of the dev split, and the verified runs again if the table is to show them.
2. **A row's cost is the median model cost of a repair attempt, with its interval,** as `figures.total.median_heal_cost` holds it. The #374 and #430 amendments say which runs it counts.
   - Turned down: what the runs spent in all. That grows with every stop and repeat, and no file holds one amount for all of its apps, so the table would have to add them up.
3. **A row has the file's totals over its apps:** the seven figures of `figures.total`, and nothing by app or by category. Flake, the replay times and the strict replay cost aren't in it, because no overlay can change a strict replay.
   - Turned down: a row for each app too. The table would be three times as long, and each file's own Markdown has those figures.
4. **The same cases, specs, scripts and apps in every file:** the same `manifest`, the same `apps`, and for each app the same `hashes`. Totals over other apps or other scripts aren't one comparison.
   - Turned down: a table for each app, from `by_app`. It would allow an ablation that was run on one app alone.
5. **One file for each configuration, and exactly one baseline,** which is the file without an overlay. Not every configuration has to be there.
   - Turned down: taking the newer of two files, or pooling them. Whoever makes the table could then choose the result by running again.

**The verified tables stand apart,** below the rows: one line for each table in the baseline's `verified` key, with its own cost, which is added to nothing. That follows the #485 and #486 amendments and needs no new rule.

**Two tables and not one.** #509 asks for a row with all of it. That is 12 columns, of which the figures alone fit a page, so the perception, the models and the file stand in a second table with the same rows in the same order. Turned down: one table that has to be scrolled.

**Committed means as Git has the file at `HEAD`.** So a table can't cite a file that was never committed.
- Turned down: reading the disk.
- Turned down: printing `HEAD`'s ID. The commit that adds the table changes it, and a rebase merge replaces it, so the command in the table could never make the same table again.

**A string has to be one.** `results_table.escaped` escapes a string's characters. Given a JSON list or an object, it returns the strings inside as they are. So the command refuses a file that holds either where it prints a string by itself. `write` can't give such a file, so it takes an edit by hand. #509 changes nothing in `results_table.py`, and #524 has what that leaves open:
- `results.py table` prints most strings of a file as they are, and a list's strings too.
- GitHub makes a link of a bare address, such as `https://…`, though it was escaped. That holds for `comparison.py` too.
- Both commands write through a symbolic link that has the output's name.

**What `write` believes, beside point 6 of the #486 amendment.** A split run's `models` has to name exactly the roles that its `perception` calls (`overlays.ROLES`). Before, a `hybrid` report whose `perception` and `overlay` were edited to `tree-only` or `vision-only` was written under that name, even with a call that such a run can't make, and a row of the table would have had the wrong name.
- What still passes, beside the #486 amendment's list: a dev report under another `perception`, once `models` was edited to have exactly its roles and `overlay` to match, unless a run called a role that `models` then lacks. It works both ways:
  - A `hybrid` report passes as `tree-only` or `vision-only` only when no run called the role that was deleted.
  - A `tree-only` or `vision-only` report passes as a `hybrid` configuration whatever its runs called, since only a role was added: as the baseline, or as an ablation that changes the added role's model. Its *Command* line in the results file still names the real overlay, and the comparison doesn't print that line.

**Acceptance.** The factory's orchestrator accepted the five rules on 2026-12-25, under the maintainer's permission of 2026-12-23 for rules on how a benchmark figure is counted. The other choices come from #509's spec and its builder, under the general go-ahead of 2026-12-22 for M3. The maintainer is told of the rules and hasn't reviewed any of this.

**Consequences.** All of #394's runs are made at one commit and on the same apps, the baseline included. The results file and its `schema_version` don't change. *Cost impact:* none. The command and its tests call no provider.

## Amendment (2026-12-30): fourteen specs and one config row corrected before the freeze (#544)

`aqa explore` first asks the model for a coverage plan: which checks establish each expectation. For some expectations of the benchmark's own specs, the plan had no check, or one that `REVIEW.md` doesn't accept, or one that explore refuses. One missing script keeps an app's full run refused. So 11 of Medusa's 17 specs and 3 of Conduit's 16 were reworded, and one `subjects` row was removed. Each expectation still claims the same thing, and no case, split, family, verdict or index changed.

**What was wrong**

- **`guest-checkout` 2 and `declined-card` 2.** The plan's request names a probe without its query, so the model couldn't see that `orders_count` counts one guest's orders. It gave no check for the first, and `probe_equals_baseline` for the second, where the count has to be 0. The probe is now `guest_orders_count`.
- **`manage-addresses` 1.** "No longer shows an address in Copenhagen" says that a text is gone from something that stays. The model said that no check can show it, or took `not_visible`, which `REVIEW.md` refuses because the address's card stays. The expectation now names the pattern.
- **`manage-addresses` 0 and 2.** They had the addresses with commas that the page doesn't have. They now quote the page's text.
- **`checkout-address` 0 and 1.** No check's text named its column, and the subject is the whole summary, so the checks would also pass with the two addresses swapped. Each now quotes the page's text and says that the column's label is part of it.
- **`order-history` 1 and 2.** One of four plans for 1 had a pattern that doesn't find the page's "2x", so 1 now quotes the page's text, and names the table. For 2 the plans named the status's text, and the row's subject is the line that shows it.
- **`switch-region` 0 and `product-details` 0.** The page adds `?v_id=…` to its address. The plan for the first ended its pattern before that, so it could never pass. The second had the same claim and a right plan. Both now say "with any query or none".
- **`browse-category` 3 and `product-details` 5.** The plans named the heading and the photo, where the rows' subjects are the block and the frame around them. For `browse-category` that gave one element two contracts, and explore refused the plan.
- **`filter-products` 1.** "The list no longer shows …" was planned as `text_in_target` "Medusa Shorts" in 2 of 3 plans, which is the opposite of the claim, so such an explore fails on the clean page. The expectation now says that the three product cards aren't visible any more.
- **`checkout-shipping` 0.** One of four plans added `visible_unoccluded` on the whole payment section, which nobody has measured. The expectation now names the page's address and nothing else.
- **`checkout-shipping` 1.** "Express Shipping" alone is also in the open step, as a choice. The text now has its label, "Method", which only the closed step shows.
- **`update-cart` 0.** "€6.00" alone doesn't say that it is a discount.
- **`follow-author` 0, `page-through-articles` 0 and `retag-article` 0.** The plans read a tab's or a page number's text, and never the address, which is what says which feed is shown. Each now gives the address.
- **`page-through-articles` 1.** One of four plans looked for both titles as plain texts. The second title starts with the first, so one article would pass for both, and `REVIEW.md` refuses that. The expectation now says that the first title isn't followed by a 2.
- **Conduit's `subjects` row for `update-settings-model` 4.** A model judges that expectation, and a `model_verify` check never satisfies a row (ADR-0024's #256 and #370 amendments), so no script could be admitted. The row is gone, and `bench/harness/test_subject_rows.py` keeps such a row out of either app's config.

**What was tried.** `aqa explore --plan-only <spec>`, on copies of the clean specs, with the code of `eaf6c8b7`: 147 plans, 2.492442 USD. The last 55 were made after the final check below: eight of `page-through-articles`, 35 more of the specs that had only one or two, and 12 of the new texts of `checkout-shipping` and `filter-products`. The table has the plans that each text was chosen by.

| Expectation | As it was | The text that was taken | Tried and not taken |
|---|---|---|---|
| `guest-checkout` 2 | 0 of 5 right | 2 of 2 | "The order is saved once, so guest@medusa.test now has exactly 1 order", with the new name: 2 of 2 |
| `declined-card` 2 | 0 of 5 | 2 of 2 | "No order is saved, so guest@medusa.test has exactly 0 orders", with the new name: 2 of 2 |
| `manage-addresses` 1 | 0 of 4 | 2 of 2 | Two wordings without the pattern: 2 of 5 |
| `manage-addresses` 0 and 2 | Commas that the page doesn't have | 1 of 1 | None |
| `checkout-address` 0 and 1 | 0 of 4 | Not tried before the final check | The quoted text without "with the column's label in front": 3 of 3 here, and 0 of 1 in the final check |
| `order-history` 1 | 3 of 4 | 2 of 2 | "The order lists the Medusa Sweatshirt as …": 3 of 3, two of them naming the line item and not the table |
| `order-history` 2 | 0 of 7 named the line | 2 of 2 | None |
| `switch-region` 0 | 0 of 1 | 2 of 2 | None |
| `product-details` 0 | 1 of 1 | 1 of 1 | None |
| `product-details` 5 | 0 of 1 named the frame | 1 of 1 | None |
| `browse-category` 3 | 0 of 1 | 2 of 2 | None |
| `checkout-shipping` 0 | 3 of 4, one of the right ones from the final check | 4 of 4 | None |
| `checkout-shipping` 1 | 0 of 1 | 2 of 2 | None |
| `filter-products` 1 | 1 of 3; a fourth answer didn't parse | 4 of 4 | "In the list, none of these three product cards is visible any more, …": 4 of 4 |
| `update-cart` 0 | 0 of 1 | 2 of 2 | None |
| `follow-author` 0, `page-through-articles` 0, `retag-article` 0 | 0 of 1 each | 2 of 2 each | None |
| `page-through-articles` 1 | 3 of 4, the odd one from the final check | 4 of 4 | "… and the one whose title matches the pattern How to train your dragon(?! 2)": 4 of 4 |

**The final check** planned the committed files, and also ran the checks that explore makes before its first action and `--plan-only` leaves out (`contracts_by_meaning` and `unsupported_features`). It made 27 plans for 0.603682 USD. With 25 of the plans above, whose spec has the same hash as the committed one, each final text has at least two right plans. A plan is right here when its checks of the reworded rows are. That says nothing of its other rows: the tests that come with #390 and #391 hold each script to every row.

| Specs | Right plans of the final text |
|---|---|
| `manage-addresses` | 4 of 5 |
| `declined-card` | 2 of 3 |
| `guest-checkout`, `checkout-address` | 3 of 3 each |
| `switch-region`, `product-details`, `browse-category`, `update-cart`, `order-history`, `follow-author`, `retag-article` | 3 of 3 each, one of them from the final check (two for `product-details`) |
| `page-through-articles`, `checkout-shipping`, `filter-products` | 4 of 4 each, all made after the final check |
| `update-settings-model`, whose text didn't change | 1 of 1 |

- **The fifth plan of `manage-addresses`** has the right pattern for expectation 1 in a `text_visible` check on the whole page, which names no element. The row's contract needs one. With the two earlier plans of the same sentence, 6 of 7 were right.
- **The third plan of `declined-card`** has `probe_equals_baseline` again, in spite of the probe's name.
- **Explore refuses both of these plans before its first action,** so no wrong script can come of them. Each costs one more plan.
- **The first text of `checkout-address`** got one plan without the labels. Explore would have kept it, so that text was replaced. The test that comes with #391 refuses a script without the label, so such a script can't be committed once that test is there.
- **`page-through-articles`** had its new text for expectation 0 in the final check, and its old one for 1. Its plan was right for 0 and wrong for 1. The check had judged the reworded row alone. The builder of #390, who tried no wording, found the fault, and expectation 1 was reworded after that.
- **`checkout-shipping` 0 and `filter-products` 1** were found last, when the orchestrator planned the specs that had only one or two plans again. The final check had one plan of `checkout-shipping`, with its old text for 0, and none of `filter-products`.
- **Two answers for `product-details` didn't count and were asked again,** one of the 147 and one of the 27. The size check's target said "the product's …", and the runner's search for the size "S" found the "s" after the apostrophe. That is the runner's mistake, not the wording's.

The rule for keeping a text was the orchestrator's: at least two right plans, and every odd one counted here. It was first five of five and three of three, and was changed after the fifth plan of `manage-addresses`. The pull request has the commits and a table of every plan.

**What the wordings can have been shaped by.** They follow the checks that `REVIEW.md` had before, and for `checkout-shipping` 1 the page's text in its evidence. All plans were made from clean specs, with no app, browser or flag. But nobody was blind to the planted changes, and each of the 14 specs has a case of the test split:

- *The factory's orchestrator*, who tried and chose the wordings, had seen what every test case on all 14 specs changes. Its session printed their one-line ideas between 2026-12-22 and 2026-12-24, when it approved the case ideas and made the maintainer's review page. The session was summarized many times after that, so how much was still in view on 2026-12-30 isn't known. On that day it read again the summaries of cases on `manage-addresses`, `checkout-address`, `order-history`, `follow-author`, `page-through-articles`, `retag-article` and `failed-sign-in-model`, and which expectation each case of `filter-products` names.
- *The builder of #391*, who proposed the texts of `switch-region`, `product-details`, `browse-category`, `checkout-shipping` 1 and `update-cart` and the final ones of `order-history`, had read storefront files for its tests about a quarter of an hour before. Comments there name 11 planted changes and say what each does. Seven are on specs that are reworded here: medusa-bug-011, medusa-bug-012 and medusa-benign-004 on `update-cart`, medusa-bug-026 on `order-history`, medusa-bug-016 on `checkout-address`, medusa-benign-009 on `manage-addresses`, and medusa-benign-006 on the four checkout specs. The builder reported only the one on `search-products`, which isn't reworded for that reason.
- *The builder of #544*, who wrote the final text of `checkout-address`, had read what `bench/README.md` says of 15 planted bugs, among them bugs on `declined-card`, `guest-checkout`, `order-history`, `product-details`, `browse-category`, `switch-region` and `page-through-articles`, and none on `checkout-address`, `filter-products` or `checkout-shipping`. After the text of `manage-addresses` was fixed, the same builder read the address book's component for the page's text, and saw a comment that names medusa-benign-009 and says what it changes.

#544 first asked to record that no planted change was looked at, which isn't true. The specs' first texts weren't written blind either: the pull requests that planted the cases also added these specs and their `REVIEW.md`.

**Why before the freeze.** After it, each of these files needs new toggle runs and the maintainer's approval.

**The maintainer.** Their answer on #389, "I read it, freeze" (2026-12-29), came before this change and doesn't cover it. They were told on 2026-12-30 that the wordings change, and haven't reviewed them.

**Turned down**

- Correcting the texts after the freeze.
- Changing the plan's prompt, or sending the probe's query with it. Both are the runner's, and need a ticket of their own.
- A loader that refuses a `subjects` row of an expectation that a model judges. That is runtime code.

**Consequences.** The content hash over the test split changes. The counts, the split and its hashes don't. `manage-addresses` 1 names a pattern, so its result says nothing about how the tool plans such a claim in plain words. *Cost impact:* 3.096124 USD for the plans above, once. No model call is added.

## Amendment (2026-12-30): the verified table counts only what the model's own check said (#546)

**What was wrong.** The scorer read how a run ended and which expectations had a failed check, and never which kind of check failed. A twin's `visual: model` expectation can have a `contrast_min` check beside its `model_verify` check.
- Under a bug, when the contrast check failed and the model said `pass`, the verified table said that the model caught the bug, with an exact match.
- On the clean app, any failed check at all was a false alarm of the model.

**This amends rule 2 of the #485 amendment,** "The #259 rules hold as they are written". For a run whose script has a `model_verify` check, the four rules below come on top of them. The rest of the #259 rules hold, rule 3 among them: how the run ended decides first, and `non_resumable` is a miss. A run without such a check, which is every run of `run.py`, scores exactly as before.

**The rules**

1. **Only the model's own check counts.** A check's own verdict in `replay.json` decides. What the model itself reported is in the record too, and decides nothing.
   - *Detected:* the run ended `expectation_violated`, and the `model_verify` check of an expectation that the row names did too.
   - *Exact match:* beside that, the named expectations are the only ones that failed, every check has a verdict other than `inconclusive`, every step's page settled and no invariant failed. An expectation that the model checks failed only when the model's check did. Another expectation failed when any check of it did.
   - *A false alarm on the clean app:* the run ended `expectation_violated`, and a `model_verify` check did too.
2. **Another check that failed counts nowhere,** and the run's row in the results file says that one did. It gives no detection and no false alarm. It still rules out an exact match when it is an invariant, or is on an expectation that no model checks, since an exact match says that nothing else failed.
3. **No verdict is a miss under a bug, and no false alarm on the clean app.** The table says how many scored runs that was, as two plain counts: `no_verdict`, of the runs under a bug, and `no_verdict_clean`, of those of the clean app. The model gave no verdict when the run gave no answer, or when its check ended `inconclusive` or has no verdict. Under a bug, only a check of an expectation that the row names is asked. A run that was detected, or that is a false alarm, isn't counted.
4. **A twin's row names `visual: model` expectations and nothing else.** One that names an invariant, or another expectation, is refused by its case and its twin, before any paid call. No committed row does.

**Which way the figures move.** Against the old rule, detection and exact match can only fall for the committed twins, each of which has one `visual: model` expectation. False alarms can only fall too, and that is kinder to the tool. So the table says in how many clean runs the model gave no verdict, and each run's row says whether another check failed. A twin's own deterministic false alarm on the clean app is in no figure.

**Turned down**
- *Refusing a second check beside the model's when the plan is made.* ADR-0024's #370 amendment, decision 4, neither requires nor refuses one, and such a check is useful outside the benchmark.
- *Stopping the replay before the model is asked, once another check failed.* The run would then say nothing about the model, which is what the table is for. It would also change what a verified replay does for everyone.
- *Reading the verifier's own report.* A check's verdict is what the product tells its user, and it can be `inconclusive` where the report says that the expectation was violated.
- *Leaving the runs without a verdict out of the totals.* A model that often gives no verdict would then look better than one that answers.
- *Scoring a twin's row that names an invariant or another expectation.* No model checks those, so a detection there says nothing about the model.

**Acceptance.** This is the factory's choice; the maintainer is told of it and hasn't reviewed it. It comes under the maintainer's permission of 2026-12-23 for rules on how a benchmark figure is counted. The page of rules that the maintainer read for #389 says of verified figures only that they are counted in a separate table, so it didn't cover this rule.

**Consequences.** Each receipt gains `model_checks`, which is always empty in `run.py`'s. The results file has it too, with `others_failed`, for each verified run. No strict figure changes. No results file is committed yet, so `schema_version` stays 1. *Cost impact:* none. No model call is added, and the tests call no provider.

## Amendment (2027-01-01): a flaky spec's own count, and the machine's hardware (#549)

A results file named each flaky or broken spec and didn't say how often it failed. It named the operating system and not the hardware that the times were measured on. Both stayed in reports below `.scratch/`, and the test split is meant to be run once, so neither could have been added afterwards.

**What is recorded**

1. **Each spec in `flaky` and `broken` has its own count:** `replays`, `passed`, and `outcomes` in round order. They come from the flake pass's receipts, whose digests are checked, and not from the timing samples.
2. **`machine` has the hardware:** `processor`, the model's name; `logical_processors`, how many the operating system has configured, whether they are online or not; and `memory_gib`, rounded to whole GiB. A value that can't be read is null, and the Markdown says `not read`. Reading never raises, so it can't refuse a run.
3. **How it is read.** The two numbers come from `os.sysconf`, the processors as `SC_NPROCESSORS_CONF`. The name comes from `sysctlbyname` on macOS, and from the first `model name` line of `/proc/cpuinfo` on Linux, which an ARM computer's file doesn't have. No process is started, and nothing that identifies the computer or its owner is kept. An ARM computer's file can have a serial number: its line is passed over while the name is looked for.
4. **Every read has to give the same value.** `machine` is part of the plan, and a resumed run must match its plan. A value that moved between two reads on one computer would strand a run that was paid for. So the memory is rounded, and nothing that changes during a run is recorded, such as load or free disk. Another value on resume, a null included, is another run.

**Turned down**
- *What Docker gives the apps.* On a Mac they run in a virtual machine with its own limits, so the host's hardware isn't the whole story. Reading it takes a Docker call before the plan is written, and every command promises to make none before then. #392's runbook notes it by hand.
- *The raw samples behind the medians.* They stay in the kept reports, and nothing that is published needs them.
- *Exact memory.* It can differ after a restart, and it marks a computer more closely.
- *The processors that are online* (`SC_NPROCESSORS_ONLN`). Apple's `sys/sysctl.h` says of the processors available now that their number can change with the power management mode. Nobody checked that `sysconf` answers from there. If it does, a Mac that changed its mode between a stop and a resume would end a run that was paid for.
- *Physical cores.* Each system needs a read of its own for them, and the logical ones are what the runs are scheduled on.
- *The host's model.* It says nothing about speed that the processor's name doesn't, and it narrows down whose computer it is.
- *`os.cpu_count()` and `platform.processor()`.* The first follows the variable `PYTHON_CPU_COUNT`. The second starts a process, and says only `arm` on a Mac.

**Acceptance.** This is the factory's choice. The maintainer hasn't reviewed it.

**Consequences.** No figure, interval or rate changes. A report from before this change is refused, since its `machine` lacks the three keys. No results file is committed yet, so `schema_version` stays 1. *Cost impact:* none. No model call is added.
