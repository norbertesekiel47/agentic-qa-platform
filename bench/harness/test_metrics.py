"""Tests for metrics.py: each figure of TESTING.md §5 and its interval (ADR-0015).

Every reference value is a literal whose comment names a published source or
shows the arithmetic. None of them came from the module.

Run: uv run python -m unittest discover -s bench/harness
"""

from __future__ import annotations

import unittest
from decimal import Decimal

import metrics

# What one scored pair of a bug case showed: detected, invariants_only, exact_match.
CAUGHT = (True, False, True)
CAUGHT_WITH_EXTRAS = (True, False, False)
INVARIANT_ALONE = (True, True, True)
MISSED = (False, False, False)
# The bug's `drift_consistent` row, matched by a healed pass.
HEALED_ROW = (False, False, True)


def bug(
    case_id: str,
    *pairs: tuple[bool, bool, bool],
    app: str = "conduit",
    category: str = "functional",
) -> metrics.BugCase:
    """A bug case whose pairs are on spec-0, spec-1 and so on."""
    return metrics.BugCase(
        case_id=case_id,
        app=app,
        category=category,
        pairs=tuple(
            metrics.BugPair(
                spec_id=f"spec-{number}",
                detected=detected,
                invariants_only=invariants_only,
                exact_match=exact_match,
            )
            for number, (detected, invariants_only, exact_match) in enumerate(pairs)
        ),
    )


def benign(case_id: str, *healed: bool, app: str = "conduit") -> metrics.BenignCase:
    """A benign case whose pairs are on spec-0, spec-1 and so on."""
    return metrics.BenignCase(
        case_id=case_id,
        app=app,
        pairs=tuple(
            metrics.BenignPair(spec_id=f"spec-{number}", healed=each)
            for number, each in enumerate(healed)
        ),
    )


def number(value: float | None) -> float:
    """A point or a bound that has to be there."""
    if value is None:
        raise AssertionError("no number")
    return value


class RecordsTest(unittest.TestCase):
    def test_a_caller_builds_each_record_by_its_field_names(self) -> None:
        case = bug("conduit-bug-001", CAUGHT, HEALED_ROW)
        self.assertEqual((case.app, case.category), ("conduit", "functional"))
        self.assertEqual([pair.spec_id for pair in case.pairs], ["spec-0", "spec-1"])
        change = benign("conduit-benign-001", True, False)
        self.assertEqual([pair.healed for pair in change.pairs], [True, False])
        unscored = metrics.UnscoredPair(
            case_id="conduit-bug-001", app="conduit", spec_id="sign-in", finding=True
        )
        self.assertTrue(unscored.finding)
        run = metrics.CleanRun(app="conduit", spec_id="sign-in", finding=False)
        self.assertFalse(run.finding)
        replays = metrics.SpecReplays(
            app="conduit", spec_id="sign-in", passed=(True, False)
        )
        self.assertEqual(replays.passed, (True, False))

    def test_an_invariant_only_pair_that_isnt_detected_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "sign-in"):
            metrics.BugPair(
                spec_id="sign-in",
                detected=False,
                invariants_only=True,
                exact_match=False,
            )

    def test_a_case_with_no_pairs_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, r"conduit-bug-001.*no scored pair"):
            bug("conduit-bug-001")
        with self.assertRaisesRegex(ValueError, r"conduit-benign-001.*no scored pair"):
            benign("conduit-benign-001")

    def test_a_case_with_the_same_spec_twice_is_refused(self) -> None:
        pair = metrics.BugPair("sign-in", True, False, True)
        with self.assertRaisesRegex(ValueError, r"conduit-bug-001.*sign-in"):
            metrics.BugCase("conduit-bug-001", "conduit", "functional", (pair, pair))
        healed = metrics.BenignPair("sign-in", True)
        with self.assertRaisesRegex(ValueError, r"conduit-benign-001.*sign-in"):
            metrics.BenignCase("conduit-benign-001", "conduit", (healed, healed))
        # Two results that disagree about one spec are a repeat too.
        missed = metrics.BugPair("sign-in", False, False, False)
        with self.assertRaisesRegex(ValueError, r"conduit-bug-001.*sign-in"):
            metrics.BugCase("conduit-bug-001", "conduit", "functional", (pair, missed))
        plain = metrics.BenignPair("sign-in", False)
        with self.assertRaisesRegex(ValueError, r"conduit-benign-001.*sign-in"):
            metrics.BenignCase("conduit-benign-001", "conduit", (healed, plain))

    def test_a_bug_matched_in_every_pair_but_detected_in_none_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "conduit-bug-001"):
            bug("conduit-bug-001", HEALED_ROW, HEALED_ROW)
        # One such pair beside a miss is a case like any other.
        bug("conduit-bug-001", HEALED_ROW, MISSED)

    def test_a_spec_with_no_replays_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "sign-in"):
            metrics.SpecReplays(app="conduit", spec_id="sign-in", passed=())


class WilsonTest(unittest.TestCase):
    def test_the_bounds_match_the_references(self) -> None:
        # The bounds are the two q for which (p - q)^2 * n / (q * (1 - q)) is z^2.
        # 3.841459 is the published 95% chi-square value for 1 degree of freedom.
        # A bound rounded to 6 places gives it back to 3 or 4.
        references = [
            # NCSS manual, chapter 510, "One Proportion", Example 1: 0.452446 and
            # 0.6438546.
            (55, 100, 0.452446, 0.643855),
            # (0.85 - 0.709277)^2 * 40 / (0.709277 * 0.290723) = 3.84146
            # (0.929388 - 0.85)^2 * 40 / (0.929388 * 0.070612) = 3.8414
            (34, 40, 0.709277, 0.929388),
            # (13/14 - 0.685313)^2 * 14 / (0.685313 * 0.314687) = 3.84146
            # (0.987278 - 13/14)^2 * 14 / (0.987278 * 0.012722) = 3.8416
            (13, 14, 0.685313, 0.987278),
            # q^2 * 20 / (q * (1 - q)) = z^2, so q = 3.841459 / 23.841459
            (0, 20, 0.0, 0.161125),
            # The mirror image: 20 / 23.841459
            (20, 20, 0.838875, 1.0),
        ]
        for count, total, lower, upper in references:
            with self.subTest(count=count, total=total):
                rate = metrics.wilson(count, total)
                self.assertAlmostEqual(number(rate.lower), lower, places=6)
                self.assertAlmostEqual(number(rate.upper), upper, places=6)

    def test_none_counted_has_a_lower_bound_of_exactly_zero(self) -> None:
        # In floats, the textbook formula gives -3.6e-17, -2.2e-17 and 1.2e-17.
        for total in (7, 14, 30):
            with self.subTest(total=total):
                self.assertEqual(metrics.wilson(0, total).lower, 0.0)

    def test_all_counted_has_an_upper_bound_of_exactly_one(self) -> None:
        # In floats, the textbook formula falls just short of 1.
        for total in (4, 9, 40):
            with self.subTest(total=total):
                self.assertEqual(metrics.wilson(total, total).upper, 1.0)

    def test_the_rate_says_what_it_is(self) -> None:
        rate = metrics.wilson(34, 40)
        self.assertEqual((rate.count, rate.total, rate.point), (34, 40, 0.85))
        self.assertEqual(
            (rate.method, rate.sidedness, rate.level),
            ("Wilson score", "two-sided", "95%"),
        )
        self.assertIsNone(rate.assumption)

    def test_a_total_of_zero_gives_no_numbers_and_keeps_the_words(self) -> None:
        rate = metrics.wilson(0, 0)
        self.assertEqual((rate.count, rate.total), (0, 0))
        self.assertEqual((rate.point, rate.lower, rate.upper), (None, None, None))
        self.assertEqual(
            (rate.method, rate.sidedness, rate.level),
            ("Wilson score", "two-sided", "95%"),
        )

    def test_a_count_outside_its_total_is_refused(self) -> None:
        for count, total in ((-1, 20), (21, 20), (1, 0)):
            with (
                self.subTest(count=count, total=total),
                self.assertRaisesRegex(ValueError, f"{count} of {total}"),
            ):
                metrics.wilson(count, total)


class ExactUpperTest(unittest.TestCase):
    def test_the_bound_matches_the_references(self) -> None:
        # The bound is the U for which P(X <= count) is 0.05.
        references = [
            # (1 - U)^n = 0.05, so U = 1 - 0.05^(1/n). TESTING.md §5 says 0.50% for
            # 0/600 and 9.5% for 0/30, and ADR-0015 says 13.9% for 0/20.
            (0, 600, 0.004980, 6),
            (0, 30, 0.095034, 6),
            (0, 20, 0.139108, 6),
            # NIST/SEMATECH e-Handbook of Statistical Methods, §7.2.4.1: 0.401029 is
            # the upper end of a two-sided 90% interval, which is this bound.
            (4, 20, 0.40103, 5),
            # Fleiss, Levin and Paik (2003), pages 22-23, as cited in the PASS manual,
            # chapter 115, Example 2: 23/25 has the one-sided lower bound
            # 0.92 - 0.15104, so 2/25 has the upper bound 0.08 + 0.15104.
            (2, 25, 0.23104, 5),
            # (1 - U)^30 + 30 * U * (1 - U)^29 = (1 - U)^29 * (1 + 29 * U)
            # = 0.0094175 * 5.309284 = 0.0500
            (1, 30, 0.148596, 6),
            # P(X <= n - 1) = 1 - U^n, so U = 0.95^(1/2000). The binomial
            # coefficients on the way are too big for a float from a total of 1,030.
            (1999, 2000, 0.999974, 6),
        ]
        for count, total, upper, places in references:
            with self.subTest(count=count, total=total):
                rate = metrics.exact_upper(count, total)
                self.assertAlmostEqual(number(rate.upper), upper, places=places)

    def test_all_counted_has_an_upper_bound_of_exactly_one(self) -> None:
        self.assertEqual(metrics.exact_upper(20, 20).upper, 1.0)

    def test_the_rate_says_what_it_is(self) -> None:
        rate = metrics.exact_upper(4, 20)
        self.assertEqual((rate.count, rate.total, rate.point), (4, 20, 0.2))
        self.assertIsNone(rate.lower)
        self.assertEqual(
            (rate.method, rate.sidedness, rate.level),
            ("exact (Clopper-Pearson)", "one-sided upper", "95%"),
        )
        self.assertIsNone(rate.assumption)

    def test_a_total_of_zero_gives_no_numbers_and_keeps_the_words(self) -> None:
        rate = metrics.exact_upper(0, 0)
        self.assertEqual((rate.count, rate.total), (0, 0))
        self.assertEqual((rate.point, rate.lower, rate.upper), (None, None, None))
        self.assertEqual(
            (rate.method, rate.sidedness, rate.level),
            ("exact (Clopper-Pearson)", "one-sided upper", "95%"),
        )

    def test_a_count_outside_its_total_is_refused(self) -> None:
        for count, total in ((-1, 20), (21, 20), (1, 0)):
            with (
                self.subTest(count=count, total=total),
                self.assertRaisesRegex(ValueError, f"{count} of {total}"),
            ):
                metrics.exact_upper(count, total)


class PercentileBoundsTest(unittest.TestCase):
    def test_the_bounds_are_the_kth_from_each_end(self) -> None:
        # On the whole numbers 1 to B, a value is its own rank. k = (B + 1) // 40:
        # 10,001 / 40 = 250.025, 80 / 40 = 2, 79 / 40 = 1.975 and 40 / 40 = 1.
        for size, lower, upper in (
            (10_000, 250, 9_751),
            (79, 2, 78),
            (78, 1, 78),
            (39, 1, 39),
        ):
            with self.subTest(medians=size):
                # Given from the largest down, since resamples come in no order.
                medians = [Decimal(rank) for rank in range(size, 0, -1)]
                self.assertEqual(
                    metrics.percentile_bounds(medians), (Decimal(lower), Decimal(upper))
                )

    def test_too_few_medians_are_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "38 medians"):
            metrics.percentile_bounds([Decimal(rank) for rank in range(1, 39)])


class MedianCostTest(unittest.TestCase):
    # Ten heals, in USD. Nothing was measured: the numbers only have to differ.
    HEALS = (
        Decimal("0.0091"),
        Decimal("0.0113"),
        Decimal("0.0127"),
        Decimal("0.0142"),
        Decimal("0.0158"),
        Decimal("0.0179"),
        Decimal("0.0214"),
        Decimal("0.0263"),
        Decimal("0.0337"),
        Decimal("0.0482"),
    )

    def test_a_seeded_sample_has_the_pinned_bounds(self) -> None:
        # Two scripts, in Python and in Perl, computed these before the module
        # existed, in whole micro-dollars. To redo one draw: the output of
        # `printf '2:0:0' | shasum -a 256`, read as a number, modulo 10, is 7. Seed
        # 2's first resample draws 7, 0, 5, 2, 5, 3, 9, 8, 5 and 8.
        # The median is (0.0158 + 0.0179) / 2, and 0.0300 is (0.0263 + 0.0337) / 2.
        for seed, lower, upper in ((2, "0.0127", "0.0300"), (1, "0.0127", "0.0337")):
            with self.subTest(seed=seed):
                cost = metrics.median_cost(self.HEALS, seed=seed, resamples=79)
                self.assertEqual(cost.median, Decimal("0.01685"))
                self.assertEqual(cost.lower, Decimal(lower))
                self.assertEqual(cost.upper, Decimal(upper))
                self.assertFalse(cost.degenerate)
                self.assertEqual((cost.heals, cost.resamples), (10, 79))

    def test_seven_costs_have_the_bounds_the_binomial_gives(self) -> None:
        # A resample's median is the smallest cost when 4 or more of its 7 draws
        # are: P(binomial(7, 1/7) >= 4) = 0.01015, about 102 medians of 10,000. It
        # is at or below the second when 4 or more are: P(binomial(7, 2/7) >= 4) =
        # 0.10827, about 1,083. The 250th lies between, so the lower bound is the
        # second cost whatever the seed, and by symmetry the upper is the sixth.
        sevenths = [Decimal(cents) / 100 for cents in range(1, 8)]
        cost = metrics.median_cost(sevenths, seed=373)
        self.assertEqual(cost.median, Decimal("0.04"))
        self.assertEqual((cost.lower, cost.upper), (Decimal("0.02"), Decimal("0.06")))
        # The seed and the default are recorded with the bounds they gave.
        self.assertEqual((cost.seed, cost.resamples), (373, 10_000))

    def test_the_order_of_the_costs_changes_nothing(self) -> None:
        shuffled = self.HEALS[5:] + self.HEALS[4::-1]
        self.assertEqual(
            metrics.median_cost(shuffled, seed=2, resamples=79),
            metrics.median_cost(self.HEALS, seed=2, resamples=79),
        )

    def test_costs_longer_than_28_digits_stay_exact(self) -> None:
        # 34 decimals, where Decimal's default context keeps 28 digits and would
        # give 1. The median lies halfway between the two, so it takes one more.
        low = Decimal("1.0000000000000000000000000000000001")
        high = Decimal("1.0000000000000000000000000000000002")
        # Of 39 resamples, the lowest median is `low` when any draws it twice, which
        # all but 0.75^39 = 0.00001 of the seeds do. So it goes for `high`.
        cost = metrics.median_cost([high, low], seed=373, resamples=39)
        self.assertEqual(cost.median, Decimal("1.00000000000000000000000000000000015"))
        self.assertEqual((cost.lower, cost.upper), (low, high))

    def test_costs_with_no_variation_give_the_median_alone(self) -> None:
        for costs, median in (
            (["0", "0", "0"], "0"),
            (["0.02", "0.02"], "0.02"),
            (["0.02"], "0.02"),
        ):
            with self.subTest(costs=costs):
                cost = metrics.median_cost([Decimal(each) for each in costs], seed=7)
                self.assertTrue(cost.degenerate)
                self.assertEqual(cost.median, Decimal(median))
                self.assertEqual((cost.lower, cost.upper), (None, None))
                self.assertEqual((cost.heals, cost.seed), (len(costs), 7))
                self.assertEqual(cost.resamples, 10_000)

    def test_a_varied_sample_may_still_have_equal_bounds(self) -> None:
        # Most costs tie, so nearly every resample's median is the tied one: 8 of 15
        # draws or more would have to be the odd cost, P(binomial(15, 1/15) >= 8) =
        # 1.6e-6. The bounds are reported as they are, since the sample did vary.
        costs = [Decimal("0.02")] * 14 + [Decimal("0.09")]
        cost = metrics.median_cost(costs, seed=373, resamples=79)
        self.assertFalse(cost.degenerate)
        self.assertEqual((cost.lower, cost.upper), (Decimal("0.02"), Decimal("0.02")))

    def test_the_result_says_what_its_interval_is(self) -> None:
        for costs in (self.HEALS, self.HEALS[:1]):
            with self.subTest(heals=len(costs)):
                cost = metrics.median_cost(costs, seed=1, resamples=39)
                self.assertEqual(
                    (cost.method, cost.sidedness, cost.level),
                    ("percentile bootstrap of the median", "two-sided", "95%"),
                )

    def test_no_costs_are_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "no heal costs"):
            metrics.median_cost([], seed=1)

    def test_a_cost_that_isnt_an_amount_is_refused(self) -> None:
        for bad in ("-0.01", "NaN", "sNaN", "Infinity"):
            with (
                self.subTest(cost=bad),
                self.assertRaisesRegex(ValueError, f"heal cost of {bad}"),
            ):
                metrics.median_cost([Decimal("0.01"), Decimal(bad)], seed=1)


class DetectionTest(unittest.TestCase):
    CASES = (
        # Detected in one pair among misses, so not exact.
        bug("conduit-bug-001", MISSED, CAUGHT, MISSED),
        # Detected, but the failures weren't exactly the named ones.
        bug("conduit-bug-002", CAUGHT_WITH_EXTRAS),
        # Detected, with its `drift_consistent` row healed: exact in every pair.
        bug("conduit-bug-003", CAUGHT, HEALED_ROW),
        # Missed, though its `drift_consistent` row matched.
        bug("conduit-bug-004", MISSED, HEALED_ROW),
        # Detected by an invariant in one spec and an expectation in the other.
        bug("conduit-bug-005", INVARIANT_ALONE, CAUGHT),
        # Detected by an invariant alone, and missed in another spec.
        bug("conduit-bug-006", INVARIANT_ALONE, MISSED),
        # Missed outright.
        bug("conduit-bug-007", MISSED),
    )

    def test_a_bug_is_detected_by_any_pair(self) -> None:
        # 001, 002, 003, 005 and 006.
        rate = metrics.detection(self.CASES).detected
        self.assertEqual((rate.count, rate.total), (5, 7))
        self.assertEqual(rate, metrics.wilson(5, 7))

    def test_a_bug_is_exact_when_every_pair_is(self) -> None:
        # 003 and 005.
        rate = metrics.detection(self.CASES).exact
        self.assertEqual((rate.count, rate.total), (2, 7))
        self.assertEqual(rate, metrics.wilson(2, 7))

    def test_a_detection_rests_on_invariants_when_every_detected_pair_does(
        self,
    ) -> None:
        # 006 alone, of the five detected.
        self.assertEqual(
            metrics.detection(self.CASES).invariants_only, metrics.Count(1, 5)
        )

    def test_no_cases_give_totals_of_zero(self) -> None:
        nothing = metrics.detection([])
        self.assertEqual((nothing.detected.total, nothing.detected.point), (0, None))
        self.assertEqual((nothing.exact.total, nothing.exact.point), (0, None))
        self.assertEqual(nothing.invariants_only, metrics.Count(0, 0))

    def test_a_case_given_twice_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, r"case given twice.*conduit-bug-007"):
            metrics.detection([*self.CASES, bug("conduit-bug-007", CAUGHT)])


class DetectionByCategoryTest(unittest.TestCase):
    CASES = (
        bug("conduit-bug-001", CAUGHT, category="functional"),
        bug("conduit-bug-002", MISSED, category="functional"),
        bug("conduit-bug-003", INVARIANT_ALONE, category="js_error"),
    )

    def test_each_category_has_its_own_figures_in_the_order_given(self) -> None:
        figures = metrics.detection_by_category(
            self.CASES, ["js_error", "visual", "functional"]
        )
        self.assertEqual(list(figures), ["js_error", "visual", "functional"])
        self.assertEqual(figures["js_error"].detected, metrics.wilson(1, 1))
        self.assertEqual(figures["js_error"].invariants_only, metrics.Count(1, 1))
        self.assertEqual(figures["functional"].detected, metrics.wilson(1, 2))
        self.assertEqual(figures["functional"].invariants_only, metrics.Count(0, 1))

    def test_a_category_with_no_case_has_a_total_of_zero(self) -> None:
        figures = metrics.detection_by_category(
            self.CASES, ["functional", "js_error", "visual"]
        )
        self.assertEqual(figures["visual"].detected, metrics.wilson(0, 0))
        self.assertEqual(figures["visual"].exact, metrics.wilson(0, 0))

    def test_a_category_that_isnt_listed_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, r"conduit-bug-003.*js_error"):
            metrics.detection_by_category(self.CASES, ["functional"])

    def test_a_case_given_twice_is_refused_across_categories(self) -> None:
        twice = [*self.CASES, bug("conduit-bug-001", CAUGHT, category="js_error")]
        with self.assertRaisesRegex(ValueError, r"case given twice.*conduit-bug-001"):
            metrics.detection_by_category(twice, ["functional", "js_error"])


class HealAccuracyTest(unittest.TestCase):
    CASES = (
        benign("conduit-benign-001", True),
        benign("conduit-benign-002", True, True),
        # One pair that didn't heal makes the whole change a miss.
        benign("conduit-benign-003", True, False),
    )

    def test_a_change_counts_when_every_pair_healed(self) -> None:
        rate = metrics.heal_accuracy(self.CASES)
        self.assertEqual((rate.count, rate.total), (2, 3))
        self.assertEqual(rate, metrics.wilson(2, 3))

    def test_no_cases_give_a_total_of_zero(self) -> None:
        self.assertEqual(metrics.heal_accuracy([]), metrics.wilson(0, 0))

    def test_a_case_given_twice_is_refused(self) -> None:
        with self.assertRaisesRegex(
            ValueError, r"case given twice.*conduit-benign-001"
        ):
            metrics.heal_accuracy([*self.CASES, benign("conduit-benign-001", False)])


class FalsePositivesTest(unittest.TestCase):
    def test_each_run_with_a_finding_counts(self) -> None:
        runs = [
            metrics.CleanRun("conduit", "sign-in", finding=False),
            # The same spec again, with a finding twice: each run is its own unit.
            metrics.CleanRun("conduit", "sign-in", finding=True),
            metrics.CleanRun("conduit", "sign-in", finding=True),
            metrics.CleanRun("conduit", "read-article", finding=False),
            metrics.CleanRun("medusa", "sign-in", finding=False),
        ]
        rate = metrics.false_positives(runs)
        self.assertEqual((rate.count, rate.total), (2, 5))
        self.assertEqual(rate, metrics.wilson(2, 5))

    def test_no_runs_give_a_total_of_zero(self) -> None:
        self.assertEqual(metrics.false_positives([]), metrics.wilson(0, 0))


class OffTargetTest(unittest.TestCase):
    PAIRS = (
        metrics.UnscoredPair("conduit-bug-001", "conduit", "sign-in", finding=True),
        metrics.UnscoredPair("conduit-bug-001", "conduit", "sign-up", finding=False),
        metrics.UnscoredPair("conduit-bug-002", "conduit", "sign-in", finding=False),
    )

    def test_findings_are_counted_with_no_interval(self) -> None:
        self.assertEqual(metrics.off_target(self.PAIRS), metrics.Count(1, 3))

    def test_no_pairs_give_a_total_of_zero(self) -> None:
        self.assertEqual(metrics.off_target([]), metrics.Count(0, 0))

    def test_a_pair_given_twice_is_refused(self) -> None:
        again = metrics.UnscoredPair("conduit-bug-001", "conduit", "sign-in", False)
        with self.assertRaisesRegex(
            ValueError, r"pair given twice.*conduit-bug-001.*sign-in"
        ):
            metrics.off_target([*self.PAIRS, again])


class FlakeTest(unittest.TestCase):
    STEADY = metrics.SpecReplays("conduit", "read-article", (True, True, True, True))
    FLAKY = metrics.SpecReplays("conduit", "sign-in", (True, False, True, False))
    BROKEN = metrics.SpecReplays("conduit", "sign-up", (False, False, False, False))

    def test_a_flaky_spec_counts_its_failed_replays_and_itself(self) -> None:
        flake = metrics.flake([self.STEADY, self.FLAKY])
        self.assertEqual((flake.pooled.count, flake.pooled.total), (2, 8))
        self.assertEqual((flake.incidence.count, flake.incidence.total), (1, 2))
        self.assertEqual(flake.broken, ())

    def test_a_broken_spec_leaves_both_totals_and_is_listed(self) -> None:
        flake = metrics.flake([self.STEADY, self.BROKEN, self.FLAKY])
        self.assertEqual((flake.pooled.count, flake.pooled.total), (2, 8))
        self.assertEqual((flake.incidence.count, flake.incidence.total), (1, 2))
        self.assertEqual(flake.broken, (self.BROKEN,))

    def test_only_broken_specs_leave_totals_of_zero(self) -> None:
        # Sorted by app, then by spec ID.
        medusa = metrics.SpecReplays("medusa", "add-to-cart", (False,) * 4)
        earlier = metrics.SpecReplays("conduit", "follow-author", (False,) * 4)
        flake = metrics.flake([medusa, self.BROKEN, earlier])
        self.assertEqual((flake.pooled.total, flake.pooled.upper), (0, None))
        self.assertEqual((flake.incidence.total, flake.incidence.upper), (0, None))
        self.assertEqual(flake.broken, (earlier, self.BROKEN, medusa))

    def test_no_specs_give_totals_of_zero(self) -> None:
        flake = metrics.flake([])
        self.assertEqual((flake.pooled.total, flake.incidence.total), (0, 0))
        self.assertEqual(flake.broken, ())

    def test_both_rates_have_the_exact_bound_and_only_one_assumes(self) -> None:
        # TESTING.md §5: 0/600 has the bound 0.50%, and 0/30 has 9.5%.
        specs = [
            metrics.SpecReplays("conduit", f"spec-{number}", (True,) * 20)
            for number in range(30)
        ]
        flake = metrics.flake(specs)
        self.assertEqual((flake.pooled.count, flake.pooled.total), (0, 600))
        self.assertAlmostEqual(number(flake.pooled.upper), 0.004980, places=6)
        self.assertEqual((flake.incidence.count, flake.incidence.total), (0, 30))
        self.assertAlmostEqual(number(flake.incidence.upper), 0.095034, places=6)
        for rate in (flake.pooled, flake.incidence):
            self.assertEqual(
                (rate.method, rate.sidedness, rate.level),
                ("exact (Clopper-Pearson)", "one-sided upper", "95%"),
            )
        self.assertEqual(
            flake.pooled.assumption, "replays are conditionally independent"
        )
        self.assertIsNone(flake.incidence.assumption)

    def test_a_spec_given_twice_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, r"spec given twice.*conduit.*sign-in"):
            metrics.flake([self.STEADY, self.FLAKY, self.FLAKY])
        # A broken spec would be listed twice.
        with self.assertRaisesRegex(ValueError, r"spec given twice.*conduit.*sign-up"):
            metrics.flake([self.STEADY, self.BROKEN, self.BROKEN])
        # Two apps may each have a spec with the same ID.
        other = metrics.SpecReplays("medusa", "sign-in", (True, True, True, True))
        self.assertEqual(metrics.flake([self.FLAKY, other]).incidence.total, 2)

    def test_specs_with_different_numbers_of_replays_are_refused(self) -> None:
        short = metrics.SpecReplays("conduit", "sign-up", (True, True, True))
        with self.assertRaisesRegex(ValueError, r"sign-up.*3 replays.*4"):
            metrics.flake([self.STEADY, self.FLAKY, short])
        # Too few replays to call a spec broken.
        broken = metrics.SpecReplays("conduit", "sign-up", (False,))
        with self.assertRaisesRegex(ValueError, r"sign-up.*1 replays.*4"):
            metrics.flake([self.STEADY, self.FLAKY, broken])


class ByAppTest(unittest.TestCase):
    """Every figure for each app, from records given in no order."""

    BUGS = (
        bug("medusa-bug-001", CAUGHT, app="medusa"),
        bug("conduit-bug-001", CAUGHT, app="conduit"),
        bug("medusa-bug-002", MISSED, app="medusa", category="visual"),
    )

    def test_detection_per_app_with_the_apps_sorted(self) -> None:
        figures = metrics.by_app(self.BUGS, metrics.detection)
        self.assertEqual(list(figures), ["conduit", "medusa"])
        self.assertEqual(figures["conduit"].detected, metrics.wilson(1, 1))
        self.assertEqual(figures["medusa"].detected, metrics.wilson(1, 2))

    def test_detection_per_app_and_category(self) -> None:
        figures = metrics.by_app(
            self.BUGS,
            lambda cases: metrics.detection_by_category(
                cases, ["functional", "visual"]
            ),
        )
        self.assertEqual(figures["conduit"]["visual"].detected, metrics.wilson(0, 0))
        self.assertEqual(figures["medusa"]["visual"].detected, metrics.wilson(0, 1))
        self.assertEqual(figures["medusa"]["functional"].detected, metrics.wilson(1, 1))

    def test_heal_accuracy_per_app(self) -> None:
        changes = [
            benign("medusa-benign-001", False, app="medusa"),
            benign("conduit-benign-001", True, app="conduit"),
        ]
        self.assertEqual(
            metrics.by_app(changes, metrics.heal_accuracy),
            {"conduit": metrics.wilson(1, 1), "medusa": metrics.wilson(0, 1)},
        )

    def test_false_positives_per_app(self) -> None:
        runs = [
            metrics.CleanRun("medusa", "checkout", finding=False),
            metrics.CleanRun("conduit", "sign-in", finding=True),
            metrics.CleanRun("medusa", "checkout", finding=False),
        ]
        self.assertEqual(
            metrics.by_app(runs, metrics.false_positives),
            {"conduit": metrics.wilson(1, 1), "medusa": metrics.wilson(0, 2)},
        )

    def test_off_target_findings_per_app(self) -> None:
        pairs = [
            metrics.UnscoredPair("medusa-bug-001", "medusa", "checkout", finding=True),
            metrics.UnscoredPair(
                "conduit-bug-001", "conduit", "sign-in", finding=False
            ),
        ]
        self.assertEqual(
            metrics.by_app(pairs, metrics.off_target),
            {"conduit": metrics.Count(0, 1), "medusa": metrics.Count(1, 1)},
        )

    def test_flake_per_app(self) -> None:
        broken = metrics.SpecReplays("medusa", "checkout", (False, False))
        flaky = metrics.SpecReplays("conduit", "sign-in", (True, False))
        figures = metrics.by_app([broken, flaky], metrics.flake)
        self.assertEqual(list(figures), ["conduit", "medusa"])
        self.assertEqual(figures["conduit"].incidence, metrics.exact_upper(1, 1))
        self.assertEqual(figures["conduit"].broken, ())
        self.assertEqual(figures["medusa"].incidence, metrics.exact_upper(0, 0))
        self.assertEqual(figures["medusa"].broken, (broken,))

    def test_no_records_give_no_apps(self) -> None:
        self.assertEqual(metrics.by_app([], metrics.false_positives), {})


if __name__ == "__main__":
    unittest.main()
