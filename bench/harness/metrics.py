"""The benchmark's figures, each with the interval TESTING.md §5 states for it.

The one place a published rate, count or interval is computed. It is pure: scored
results go in as the records below, figures come out, and nothing is read,
written or timed.
ADR-0015 has the definitions (its 2026-12-10 amendment, D3) and the readings
that fill their gaps (its #373 amendment).
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from decimal import MAX_EMAX, MAX_PREC, MIN_EMIN, Context, Decimal
from statistics import NormalDist

# The two-sided 95% point of the standard normal.
Z = NormalDist().inv_cdf(0.975)
# What a one-sided 95% bound leaves out.
TAIL = 0.05
# Decimal's default context rounds a sum to 28 digits; this one never rounds.
EXACT = Context(prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN)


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
      `drift_consistent` row, which names none. In a verified run, an expectation
      that a model checks failed only when the model's own check did, and no
      invariant detects.
    - `invariants_only`: `detected`, and every named item that failed is an
      invariant.
    - `exact_match`: the run matches the manifest row in full. For an
      `expectation_violated` row, exactly the named expectations and invariants
      failed, an expectation that a model checks by the same rule. For a
      `drift_consistent` row, it is a healed pass.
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

    - `finding`: the run ended `expectation_violated`, and in a verified run, a
      check that a model makes did too. One run counts once, however many
      expectations failed.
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


@dataclass(frozen=True)
class MedianCost:
    """The median cost of a heal, in the costs' own unit, and its interval.

    `degenerate` marks a sample with no variation: one heal, or every cost the
    same. It has no bounds, since a zero-width interval would claim a certainty
    the data doesn't have. A sample that does vary can still have two equal
    bounds, when most of its costs tie, and they are reported as they are.
    """

    heals: int
    median: Decimal
    lower: Decimal | None
    upper: Decimal | None
    degenerate: bool
    resamples: int
    seed: int
    method: str
    sidedness: str
    level: str


def median_cost(
    costs: Sequence[Decimal], seed: int, resamples: int = 10_000
) -> MedianCost:
    """The median and its percentile bootstrap bounds, the same for a seed
    whatever the costs' order."""
    if not costs:
        raise ValueError("no heal costs")
    for cost in costs:
        if not cost.is_finite() or cost < 0:
            raise ValueError(f"a heal cost of {cost}")
    ordered = sorted(costs)
    degenerate = ordered[0] == ordered[-1]
    lower, upper = (
        (None, None)
        if degenerate
        else percentile_bounds(
            [_median(_resample(ordered, seed, number)) for number in range(resamples)]
        )
    )
    return MedianCost(
        heals=len(costs),
        median=_median(ordered),
        lower=lower,
        upper=upper,
        degenerate=degenerate,
        resamples=resamples,
        seed=seed,
        method="percentile bootstrap of the median",
        sidedness="two-sided",
        level="95%",
    )


def _resample(ordered: Sequence[Decimal], seed: int, number: int) -> list[Decimal]:
    """As many costs as there are, drawn with replacement by the SHA-256 of
    `<seed>:<resample>:<draw>`, which no Python release changes."""
    size = len(ordered)
    digests = (
        hashlib.sha256(f"{seed}:{number}:{draw}".encode()).hexdigest()
        for draw in range(size)
    )
    return [ordered[int(digest, 16) % size] for digest in digests]


def _median(costs: Sequence[Decimal]) -> Decimal:
    ordered = sorted(costs)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    both = EXACT.add(ordered[middle - 1], ordered[middle])
    return EXACT.multiply(both, Decimal("0.5"))


# The figures.


@dataclass(frozen=True)
class Detection:
    """What the runs caught of a set of bugs.

    - `detected`: bugs detected in any of their pairs, the headline.
    - `exact`: bugs matched exactly in every pair.
    - `invariants_only`: of the detected bugs, those whose every detected pair
      rests on invariants alone.
    """

    detected: Rate
    exact: Rate
    invariants_only: Count


def detection(cases: Sequence[BugCase]) -> Detection:
    _refuse_repeats((case.case_id for case in cases), "case")
    caught = [case for case in cases if any(pair.detected for pair in case.pairs)]
    exact = sum(all(pair.exact_match for pair in case.pairs) for case in cases)
    by_invariants = sum(
        all(pair.invariants_only for pair in case.pairs if pair.detected)
        for case in caught
    )
    return Detection(
        detected=wilson(len(caught), len(cases)),
        exact=wilson(exact, len(cases)),
        invariants_only=Count(by_invariants, len(caught)),
    )


def detection_by_category(
    cases: Sequence[BugCase], categories: Sequence[str]
) -> dict[str, Detection]:
    """Each category's detection, in the order given. A category with no case
    has a total of 0."""
    # Two categories could each hold the case once, which neither would see.
    _refuse_repeats((case.case_id for case in cases), "case")
    for case in cases:
        if case.category not in categories:
            raise ValueError(f"{case.case_id}: category {case.category} isn't listed")
    return {
        category: detection([case for case in cases if case.category == category])
        for category in categories
    }


def heal_accuracy(cases: Sequence[BenignCase]) -> Rate:
    """Benign changes healed in every pair."""
    _refuse_repeats((case.case_id for case in cases), "case")
    healed = sum(all(pair.healed for pair in case.pairs) for case in cases)
    return wilson(healed, len(cases))


def false_positives(runs: Sequence[CleanRun]) -> Rate:
    """Clean-app runs with a finding. A spec may run more than once."""
    return wilson(sum(run.finding for run in runs), len(runs))


def off_target(pairs: Sequence[UnscoredPair]) -> Count:
    """Findings on pairs a case's manifest entry omits."""
    _refuse_repeats(((pair.case_id, pair.spec_id) for pair in pairs), "pair")
    return Count(sum(pair.finding for pair in pairs), len(pairs))


@dataclass(frozen=True)
class Flake:
    """How often a spec that can pass doesn't.

    - `pooled`: failed replays out of all replays.
    - `incidence`: specs with a failed replay out of all specs.
    - `broken`: the specs no replay of which passed, by app and spec ID. Each is
      a broken script, not a flaky one, so neither rate counts it.
    """

    pooled: Rate
    incidence: Rate
    broken: tuple[SpecReplays, ...]


def flake(specs: Sequence[SpecReplays]) -> Flake:
    _refuse_repeats(((spec.app, spec.spec_id) for spec in specs), "spec")
    for spec in specs:
        if len(spec.passed) != len(specs[0].passed):
            raise ValueError(
                f"{spec.app} {spec.spec_id} has {len(spec.passed)} replays, "
                f"where the first spec has {len(specs[0].passed)}"
            )
    working = [spec for spec in specs if any(spec.passed)]
    broken = [spec for spec in specs if not any(spec.passed)]
    pooled = exact_upper(
        sum(spec.passed.count(False) for spec in working),
        sum(len(spec.passed) for spec in working),
    )
    return Flake(
        pooled=replace(pooled, assumption="replays are conditionally independent"),
        incidence=exact_upper(
            sum(not all(spec.passed) for spec in working), len(working)
        ),
        broken=tuple(sorted(broken, key=lambda spec: (spec.app, spec.spec_id))),
    )


def by_app[R: BugCase | BenignCase | UnscoredPair | CleanRun | SpecReplays, F](
    records: Sequence[R], figures: Callable[[Sequence[R]], F]
) -> dict[str, F]:
    """`figures` of each app's records, the apps sorted. An app with no record
    gets no row. `figures` sees one app at a time, so a case given twice under two
    apps is refused only where the total is computed."""
    return {
        app: figures([record for record in records if record.app == app])
        for app in sorted({record.app for record in records})
    }
