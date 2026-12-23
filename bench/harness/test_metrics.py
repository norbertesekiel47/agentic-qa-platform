"""Tests for metrics.py: each figure of TESTING.md §5 and its interval (ADR-0015).

Every reference value is a literal whose comment names a published source or
shows the arithmetic. None of them came from the module.

Run: uv run python -m unittest discover -s bench/harness
"""

from __future__ import annotations

import unittest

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

    def test_a_bug_matched_in_every_pair_but_detected_in_none_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "conduit-bug-001"):
            bug("conduit-bug-001", HEALED_ROW, HEALED_ROW)
        # One such pair beside a miss is a case like any other.
        bug("conduit-bug-001", HEALED_ROW, MISSED)

    def test_a_spec_with_no_replays_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "sign-in"):
            metrics.SpecReplays(app="conduit", spec_id="sign-in", passed=())


if __name__ == "__main__":
    unittest.main()
