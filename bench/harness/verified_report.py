"""What a verified run of an app's twins writes about itself: its money, plan, table and
report, and why its spending stops it (#485; ADR-0015's #485 amendment, bench/README.md,
*The twins, in verified mode*).

It is pure: it starts nothing and reads no clock and no variable. A document holds
outcomes, times, counts, IDs, hashes and prices. None holds a URL, error text, a reason,
page text or anything that the verifier said, because each field is copied by name and
none of those is named."""

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from decimal import MAX_PREC, Decimal, localcontext
from typing import Any, Final, Literal, NamedTuple

import metrics
import run_report
from aqa_core.model_costs import CostRecord
from aqa_core.price_map import vendored
from aqa_runner.replay_result import Stop
from machine import Machine
from manifest import Case
from metrics import Count
from pilot import Source
from run_inputs import Selection
from run_report import Json, Money, total, usd
from scoring import PairRuns, Scores, no_verdict

SCHEMA_VERSION: Final = 1
# In every report, whatever it holds.
NOTES: Final = (
    (
        "Nothing counts verified runs, so this one may have been made again after an "
        "earlier one, and only the report that is handed on shows."
    ),
    (
        "So few cases give wide intervals: a difference between two such tables can be "
        "chance."
    ),
    (
        "There is no off-target figure, because a twin runs under its own cases alone "
        "and never under another case."
    ),
    (
        "Every amount covers priced responses alone. A try that the provider's SDK "
        "retried by itself is priced nowhere, so it isn't in any."
    ),
)

# In every report, beside how many such calls there were.
UNPRICED: Final = (
    "A call counted here was sent to the verifier's model and has no priced response. "
    "The provider may have billed it, and it is in no amount here."
)

# Why the command stopped. Two of them only a verified run has: a verifier call has no
# priced response, whether it was lost or its response can't be priced, so nobody knows
# what it may cost (#486); and a response of a role, a mode or a model that the plan
# doesn't name.
type Why = run_report.Why | Literal["no_response", "unplanned_call"]


def exact(amount: Decimal) -> str:
    """`amount` in all of its digits, as a replay's document writes one. `usd` alone
    keeps 28 of them."""
    with localcontext(prec=MAX_PREC):
        return usd(amount)


def money_for(selection: Selection, limit: Decimal) -> Money:
    """Each spec of `selection` once on the clean app, and once for each row of a case.
    A verified replay heals nothing, so no run is expected to."""
    budget = selection.project.config.budgets.verified_model_usd
    rows = sum(len(case.expected) for case in selection.cases)
    return Money(
        # As `strict_replay` reads it.
        each=Decimal(str(budget)),
        planned_runs=len(selection.specs) + rows,
        expected_heals=0,
        limit=limit,
    )


def plan_document(
    selection: Selection,
    source: Source,
    money: Money,
    hashes: Mapping[str, str],
    machine: Machine,
) -> Json:
    """What the command is about to run."""
    overlay = selection.overlay
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "verified",
        "app": selection.app,
        "split": selection.split,
        "commit": source.commit,
        "tree": source.tree,
        "cases": {"selected": [case.id for case in selection.cases]},
        "specs": {"selected": list(selection.specs)},
        "hashes": dict(hashes),
        "models": run_report.routed(selection.project.config, ("verifier",)),
        "overlay": None if overlay is None else overlay._asdict(),
        "price_map": vendored().version,
        "money": {
            "verified_model_usd": usd(money.each),
            "planned_runs": money.planned_runs,
            "worst_case_usd": usd(money.worst_case),
            "max_usd": usd(money.limit),
        },
        "machine": machine._asdict(),
    }


class Unpriced(NamedTuple):
    """How many verifier calls have no priced response, and the number of the one run
    that they are of: the command stops after the first run that has any."""

    calls: int = 0
    run: int | None = None


def lost(unpriced: int, stops: Sequence[Stop]) -> bool:
    """Whether a verifier call of a run has no priced response, as the count of them or
    the verifier's own `stops` say. The verifier doesn't see each such call fail."""
    return unpriced > 0 or any(stop.outcome == "no_response" for stop in stops)


def spend_fault(
    plan: Mapping[str, Any],
    calls: Sequence[CostRecord],
    stops: Sequence[Stop],
    stated: object,
    unpriced: int,
) -> Why | None:
    """Why the command can't go on after a run, None when it can. `calls` are the run's
    priced responses, `stops` its verifier's own, `stated` what its document says that
    it cost, and `unpriced` how many of the calls it sent have no priced response.

    `no_response` comes first: a verifier call has no priced response (`lost`), and only
    that says that the provider may bill what nobody priced. The run's outcome isn't
    asked, since another ending can hide it. A cost line that isn't on disk is no fault:
    its response is in `calls`."""
    if lost(unpriced, stops):
        return "no_response"
    verifier = plan["models"]["verifier"]
    named = (verifier["model"], verifier["fallback"])
    for call in calls:
        whose = (call.role, call.mode, call.provider)
        if whose != ("verifier", "verified", verifier["provider"]):
            return "unplanned_call"
        if call.model not in named:
            return "unplanned_call"
    if stated != exact(total(call.cost_usd for call in calls)):
        return "unexpected"
    return None


def without_verdict(
    cases: Sequence[Case], pairs: Sequence[PairRuns]
) -> tuple[Count, Count]:
    """How many scored runs of `pairs` the model gave no verdict in: of those under one
    of `cases`, all bugs, and of those of the clean app."""
    given = {case.id: case for case in cases}
    under = [
        no_verdict(given[pair.case_id], pair)
        for pair in pairs
        if pair.case_id is not None
    ]
    clean = [no_verdict(None, pair) for pair in pairs if pair.case_id is None]
    return Count(sum(under), len(under)), Count(sum(clean), len(clean))


def table(
    found: Scores,
    cases: Sequence[Case],
    pairs: Sequence[PairRuns],
    receipts: Sequence[Mapping[str, Any]],
) -> Json:
    """One model's figures over a full run: what it caught of `cases`, its findings on
    the clean app, how many runs it gave no verdict in, and what every priced response
    cost, those of a repeat and of a run that gave no answer included. `found` is what
    `pairs` score."""
    caught = metrics.detection(found.bugs)
    under, clean = without_verdict(cases, pairs)
    costs = {
        each["number"]: total(Decimal(call["cost_usd"]) for call in each["calls"])
        for each in receipts
    }
    return {
        "detected": asdict(caught.detected),
        "exact_match": asdict(caught.exact),
        "false_positives": asdict(metrics.false_positives(found.clean)),
        "no_verdict": asdict(under),
        "no_verdict_clean": asdict(clean),
        "cost_usd": exact(total(costs.values())),
        "cost_by_run": [
            {"number": number, "cost_usd": exact(cost)}
            for number, cost in costs.items()
        ],
    }


@dataclass
class Progress(run_report.Progress):
    """What has happened since the plan. `table` is a full run's, once every planned run
    has ended and been scored. `unpriced` counts the run under way too. `scores` stays
    None."""

    table: Json | None = None
    unpriced: Unpriced = field(default_factory=Unpriced)

    def stop(self, why: Why) -> None:
        """Note why the command ends here: its first reason, and none once completed."""
        self.interrupted = self.interrupted or why == "interrupted"
        if not self.completed and not self.stops:
            self.stops.append({"after_run": len(self.receipts), "why": why})


def report_document(plan: Json, progress: Progress) -> Json:
    """The plan, then all that happened. Only a run that exits 0 has a table: from any
    other, its figures would read as a measurement and its cost as the whole."""
    report = run_report.report_document(plan, progress)
    del report["scores"]
    measured = run_report.exit_code(progress) == 0
    return report | {
        "spent_usd": exact(progress.spent),
        "unpriced": progress.unpriced._asdict() | {"note": UNPRICED},
        "table": progress.table if measured else None,
        "notes": list(NOTES),
    }
