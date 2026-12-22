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
