"""The benchmark's figures, each with the interval TESTING.md §5 states for it.

The one place a published number is computed. It is pure: scored results go in
as the records below, figures come out, and nothing is read, written or timed.
ADR-0015 has the definitions (its 2026-12-10 amendment, D3) and the readings
that fill their gaps (its #373 amendment).
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from statistics import NormalDist

# The two-sided 95% point of the standard normal.
Z = NormalDist().inv_cdf(0.975)
# What a one-sided 95% bound leaves out.
TAIL = 0.05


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


# The intervals.


@dataclass(frozen=True)
class Rate:
    """A count out of a total, with its interval and the interval's words.

    A total of 0 has no `point`, `lower` or `upper`. A one-sided upper bound has
    no `lower`. `assumption` is what the interval needs to be true, when
    TESTING.md §5 has it stated.
    """

    count: int
    total: int
    point: float | None
    lower: float | None
    upper: float | None
    method: str
    sidedness: str
    level: str
    assumption: str | None


@dataclass(frozen=True)
class Count:
    """A count out of a total that TESTING.md §5 states no interval for."""

    count: int
    total: int


def _point(count: int, total: int) -> float | None:
    if not 0 <= count <= total:
        raise ValueError(f"a count of {count} of {total}")
    return count / total if total else None


def wilson(count: int, total: int) -> Rate:
    """The Wilson score interval, with no continuity correction."""
    point = _point(count, total)
    return Rate(
        count=count,
        total=total,
        point=point,
        lower=_wilson_lower(count, total) if total else None,
        # The bounds mirror each other: what isn't counted has its own lower one.
        upper=1 - _wilson_lower(total - count, total) if total else None,
        method="Wilson score",
        sidedness="two-sided",
        level="95%",
        assumption=None,
    )


def _wilson_lower(count: int, total: int) -> float:
    """The smaller q that solves (p - q)^2 * total = Z^2 * q * (1 - q).

    Its numerator is the count's square, so none counted gives exactly 0, which
    the textbook form's subtraction misses in floats.
    """
    spread = Z * math.sqrt(Z**2 + 4 * count * (total - count) / total)
    return 2 * count**2 / total / (2 * count + Z**2 + spread)


def exact_upper(count: int, total: int) -> Rate:
    """The exact (Clopper-Pearson) upper bound: the U that makes a count this low
    or lower come up 5% of the time."""
    point = _point(count, total)
    return Rate(
        count=count,
        total=total,
        point=point,
        lower=None,
        upper=_exact_upper(count, total) if total else None,
        method="exact (Clopper-Pearson)",
        sidedness="one-sided upper",
        level="95%",
        assumption=None,
    )


def _exact_upper(count: int, total: int) -> float:
    if count == total:
        return 1.0
    low, high = 0.0, 1.0
    # The chance falls as U grows. 60 halvings leave less than a float can tell.
    for _ in range(60):
        middle = (low + high) / 2
        if _at_most(count, total, middle) > TAIL:
            low = middle
        else:
            high = middle
    return high


def _at_most(count: int, total: int, chance: float) -> float:
    """P(X <= count) for X binomial(total, chance). Its terms are summed from
    their logarithms, because the coefficients overflow a float from a total of
    1,030."""
    hit, miss = math.log(chance), math.log1p(-chance)
    ways = math.lgamma(total + 1)
    return math.fsum(
        math.exp(
            ways
            - math.lgamma(k + 1)
            - math.lgamma(total - k + 1)
            + k * hit
            + (total - k) * miss
        )
        for k in range(count + 1)
    )


# The median heal cost.


def percentile_bounds(medians: Sequence[Decimal]) -> tuple[Decimal, Decimal]:
    """The two-sided 95% bounds: the k-th smallest and the k-th largest median,
    where k is a fortieth of one more than there are, rounded down. For 10,000
    that is the 250th from each end, so each tail drops 249."""
    k = (len(medians) + 1) // 40
    if k == 0:
        raise ValueError(f"{len(medians)} medians are too few for 95% bounds")
    ordered = sorted(medians)
    return ordered[k - 1], ordered[-k]
