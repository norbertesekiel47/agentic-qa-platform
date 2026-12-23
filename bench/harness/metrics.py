"""The benchmark's figures, each with the interval TESTING.md §5 states for it.

The one place a published number is computed. It is pure: scored results go in
as the records below, figures come out, and nothing is read, written or timed.
ADR-0015 has the definitions (its 2026-12-10 amendment, D3) and the readings
that fill their gaps (its #373 amendment).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass


def _refuse_repeats(keys: Iterable[object], what: str) -> None:
    repeated = [key for key, times in Counter(keys).items() if times > 1]
    if repeated:
        raise ValueError(f"{what} given twice: {repeated}")


# The records a caller fills.


@dataclass(frozen=True)
class BugPair:
    """One scored pair of a bug case: a spec run with the bug switched on.

    - `detected`: the run ended `expectation_violated`, and at least one
      expectation or invariant named in this pair's manifest row failed. False
      when only unnamed ones failed, and always false on a bug's
      `drift_consistent` row, which names none.
    - `invariants_only`: `detected`, and every named item that failed is an
      invariant.
    - `exact_match`: the run matches the manifest row in full. For an
      `expectation_violated` row, exactly the named expectations and invariants
      failed. For a `drift_consistent` row, it is a healed pass.
    """

    spec_id: str
    detected: bool
    invariants_only: bool
    exact_match: bool

    def __post_init__(self) -> None:
        if self.invariants_only and not self.detected:
            raise ValueError(f"{self.spec_id}: invariants_only, but not detected")


@dataclass(frozen=True)
class BugCase:
    """A bug and every pair scored for it."""

    case_id: str
    app: str
    category: str
    pairs: tuple[BugPair, ...]

    def __post_init__(self) -> None:
        _refuse_bad_pairs(self.case_id, self.pairs)
        # A bug has at least one `expectation_violated` row, and matching that
        # row exactly detects the bug.
        if all(pair.exact_match and not pair.detected for pair in self.pairs):
            raise ValueError(
                f"{self.case_id}: every pair matches exactly, but none is detected"
            )


@dataclass(frozen=True)
class BenignPair:
    """One scored pair of a benign case: a spec run with the change switched on.

    - `healed`: the run ended `drift_consistent` with a healed pass. A plain
      pass, `inconclusive` and anything else are false.
    """

    spec_id: str
    healed: bool


@dataclass(frozen=True)
class BenignCase:
    """A benign change and every pair scored for it."""

    case_id: str
    app: str
    pairs: tuple[BenignPair, ...]

    def __post_init__(self) -> None:
        _refuse_bad_pairs(self.case_id, self.pairs)


def _refuse_bad_pairs(
    case_id: str, pairs: tuple[BugPair, ...] | tuple[BenignPair, ...]
) -> None:
    # Dropping a case with no pairs would shrink its rate's total unseen, and
    # "every pair matches" is true of no pairs, so it would count as a hit.
    if not pairs:
        raise ValueError(f"{case_id}: no scored pair")
    _refuse_repeats((pair.spec_id for pair in pairs), f"{case_id}: spec")


@dataclass(frozen=True)
class UnscoredPair:
    """A run on a pair that the case's manifest entry omits.

    - `finding`: the run ended `expectation_violated`. One run counts once,
      however many expectations failed.
    """

    case_id: str
    app: str
    spec_id: str
    finding: bool


@dataclass(frozen=True)
class CleanRun:
    """One spec run on the clean app.

    - `finding`: the run ended `expectation_violated`. One run counts once,
      however many expectations failed.
    """

    app: str
    spec_id: str
    finding: bool


@dataclass(frozen=True)
class SpecReplays:
    """One spec's repeated replays on the clean app.

    - `passed`: one entry per replay, true when that replay passed.
    """

    app: str
    spec_id: str
    passed: tuple[bool, ...]

    def __post_init__(self) -> None:
        if not self.passed:
            raise ValueError(f"{self.spec_id}: no replays")
