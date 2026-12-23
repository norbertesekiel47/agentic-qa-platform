"""How a finished `aqa run` scores against its manifest row (TESTING.md §5).

It is pure: run documents go in, and the records metrics.py computes the figures
from come out. ADR-0015 has the definitions (its 2026-12-10 amendment, D3) and
the rules that fill their gaps (its #259 amendment).

It sees only the runs it is given. It can't tell that a clean run, or a run of a
spec that a case's manifest entry omits, was never passed, so running every spec
is the job of the command that makes the runs (#428).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from aqa_core.compiled import CompiledScript
from aqa_core.spec import InvariantName
from aqa_runner.replay_result import Outcome, Verdict
from manifest import VIOLATED
from pydantic import BaseModel, ConfigDict

# The endings that are the tool's own answer. A run that has one is never repeated.
ANSWERED: frozenset[Outcome] = frozenset(
    {
        "passed",
        "drift_consistent",
        "inconclusive",
        "expectation_violated",
        "non_resumable",
    }
)
# The endings that gave no answer. A run that has one is repeated once.
UNANSWERED: frozenset[Outcome] = frozenset(
    {
        "no_sandbox",
        "reset_unsafe",
        "unreachable",
        "record_error",
        "no_response",
        "egress_blocked",
    }
)


# What the score reads of a run document (DATA_MODEL.md §7), and nothing else.


class _Judged(BaseModel):
    model_config = ConfigDict(strict=True)

    step: int | None = None
    assertion: str | None = None
    invariant: InvariantName | None = None
    verdict: Verdict


class _Document(BaseModel):
    model_config = ConfigDict(strict=True)

    outcome: Outcome
    verdicts: list[_Judged]
    heal_proposal: object


@dataclass(frozen=True)
class FinishedRun:
    """What one `aqa run` of a spec showed. It holds no page text.

    - `outcome`: how the run ended, resolved by the runner's precedence.
    - `failed_expectations`: the index of each expectation a check of which ended
      `expectation_violated`.
    - `violated_invariants`: each invariant that ended `expectation_violated`.
    - `complete`: every check in the script has a verdict, and none is
      `inconclusive`. Checks run only once every step has completed, so every
      step did. A step's own verdict doesn't say so: one that was healed and
      completed reads `inconclusive` when the run then didn't pass.
    - `proposed`: the run has a heal proposal.
    """

    spec_id: str
    outcome: Outcome
    failed_expectations: frozenset[int]
    violated_invariants: frozenset[str]
    complete: bool
    proposed: bool

    @property
    def answered(self) -> bool:
        return self.outcome in ANSWERED


def finished_run(document: Mapping[str, object], script: CompiledScript) -> FinishedRun:
    """What the run whose document this is, a run of `script`, showed."""
    read = _Document.model_validate(dict(document))
    expectations = {check.id: check.expect_index for check in script.assertions}
    checks = [
        (judged.assertion, judged.verdict)
        for judged in read.verdicts
        if judged.assertion is not None
    ]
    return FinishedRun(
        spec_id=script.spec_id,
        outcome=read.outcome,
        failed_expectations=frozenset(
            expectations[check] for check, verdict in checks if verdict == VIOLATED
        ),
        violated_invariants=frozenset(
            judged.invariant
            for judged in read.verdicts
            if judged.invariant is not None and judged.verdict == VIOLATED
        ),
        complete={check for check, _ in checks} == set(expectations)
        and all(verdict != "inconclusive" for _, verdict in checks),
        proposed=read.heal_proposal is not None,
    )
