"""What a benchmark run writes and prints about itself: its money figures, plan,
commands, start marks, receipts, report and exit code (#428, bench/README.md,
*Benchmark run*).

It is pure: it starts nothing and reads no clock and no variable. A document
holds outcomes, counts, IDs, hashes and prices. None holds a URL, error text, a
reason, page text, or more of a heal proposal than whether there was one, because
each field is copied by name and none of those is named."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, datetime
from decimal import MAX_PREC, Decimal, localcontext
from typing import Any, Final, Literal, NamedTuple

import overlays
from aqa_core.config import ModelRoleName, ProjectConfig
from aqa_core.model_costs import CostRecord
from aqa_core.model_roles import ResolvedRole, resolve_roles
from aqa_core.price_map import plain, vendored
from aqa_core.spec import canonical_hash
from machine import Machine
from manifest import DRIFT
from metrics import BenignPair, BugPair, CleanRun, UnscoredPair
from pilot import Source
from run_inputs import Selection
from scoring import FinishedRun, Scores

type Json = dict[str, object]
# Why the command stopped before every planned run had ended and been scored. A
# command that ended with no report, as after a kill, is `no_report` (#430).
type Why = Literal[
    "interrupted",
    "spend_limit",
    "clean_unanswered",
    "switch_failed",
    "source_changed",
    "unexpected",
    "no_report",
]
type Record = BugPair | BenignPair | UnscoredPair | CleanRun
SCHEMA_VERSION: Final = 1
_KINDS: Final[Mapping[type[Record], str]] = {
    BugPair: "bug",
    BenignPair: "benign",
    UnscoredPair: "unscored",
    CleanRun: "clean",
}


def total(amounts: Iterable[Decimal]) -> Decimal:
    """The exact sum: 28 digits, the default, could round one under a limit."""
    with localcontext(prec=MAX_PREC):
        return sum(amounts, Decimal(0))


def budget_of(config: ProjectConfig) -> Decimal:
    """What one run may spend, read as `strict_replay` reads it."""
    return Decimal(str(config.budgets.heal_model_usd))


@dataclass(frozen=True)
class Money:
    """What the planned runs could spend, against the limit that stops them.

    - `each`: one run's budget, `heal_model_usd`. A run can pass it by one call's
      responses.
    - `limit`: `--max-usd`.
    - `worst_case`, `expected_limit`: printed and recorded, and refuse nothing.
    """

    each: Decimal
    planned_runs: int
    expected_heals: int
    limit: Decimal

    @property
    def worst_case(self) -> Decimal:
        """Every planned run spending its budget. Repeats aren't counted."""
        return total([self.each] * self.planned_runs)

    @property
    def expected_limit(self) -> Decimal:
        """Only the runs that should heal spending their budgets."""
        return total([self.each] * self.expected_heals)

    def fits(self, spent: Decimal) -> bool:
        """Whether one more run, spending its whole budget, stays in the limit."""
        return total([spent, self.each]) <= self.limit


def money_for(selection: Selection, limit: Decimal) -> Money:
    heals = [
        row
        for case in selection.cases
        for row in case.expected
        if row.verdict == DRIFT and row.spec in selection.specs
    ]
    return Money(
        each=budget_of(selection.project.config),
        planned_runs=len(selection.specs) * (1 + len(selection.cases)),
        expected_heals=len(heals),
        limit=limit,
    )


def usd(amount: Decimal) -> str:
    """`amount` as `costs.jsonl` writes one."""
    return str(plain(amount))


def models(config: ProjectConfig) -> Json:
    """The model of each role `config`'s healer may call, as a run record's
    `run.json` names them."""
    return routed(config, overlays.ROLES[config.heal.perception])


def routed(config: ProjectConfig, called: Iterable[ModelRoleName]) -> Json:
    """The model of each role in `called`, as `config` resolves it."""
    roles = resolve_roles(config, vendored())
    return {role: _resolved(roles[role]) for role in called}


def _resolved(role: ResolvedRole) -> Json:
    return {
        "provider": role.model.provider,
        "model": role.model.name,
        "effort": role.effort,
        "fallback": None if role.fallback is None else role.fallback.name,
    }


def stamp(when: datetime) -> str:
    """`when` in UTC, to the second."""
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Setting(NamedTuple):
    """What a run is made on, beside its source and its inputs.

    - `freeze`: what the two committed hash files hold (`freeze.committed`).
    - `rerun_reason`: why an app's test split runs again, None on every other run.
    """

    machine: Machine
    freeze: Mapping[str, str | None]
    rerun_reason: str | None


def plan_document(
    selection: Selection,
    source: Source,
    money: Money,
    hashes: Mapping[str, str],
    setting: Setting,
) -> Json:
    """What the command is about to run. A resumed run must match all of it but
    `max_usd` (#430), so nothing in it is read from a clock."""
    config, overlay = selection.project.config, selection.overlay
    return {
        "schema_version": SCHEMA_VERSION,
        "app": selection.app,
        "split": selection.split,
        "commit": source.commit,
        "tree": source.tree,
        "partial": selection.partial,
        "cases": {
            "selected": [case.id for case in selection.cases],
            "omitted": list(selection.omitted_cases),
        },
        "specs": {
            "selected": list(selection.specs),
            "omitted": list(selection.omitted_specs),
            "model_checked": list(selection.model_checked),
        },
        "hashes": dict(hashes),
        "models": models(config),
        "overlay": None if overlay is None else overlay._asdict(),
        "perception": config.heal.perception,
        "price_map": vendored().version,
        "money": {
            "heal_model_usd": usd(money.each),
            "planned_runs": money.planned_runs,
            "worst_case_usd": usd(money.worst_case),
            "expected_limit_usd": usd(money.expected_limit),
            "max_usd": usd(money.limit),
        },
        "machine": setting.machine._asdict(),
        "freeze": dict(setting.freeze),
        "rerun_reason": setting.rerun_reason,
    }


def plan_hash(plan: dict[str, Any]) -> str:
    """The canonical hash of all that a resumed run must match."""
    money = {k: v for k, v in plan["money"].items() if k != "max_usd"}
    return canonical_hash(plan | {"money": money})


class Start(NamedTuple):
    """One run, as it starts: its number, counted from 1 over the whole command;
    its case, None on the clean app; its spec; and 2 when it is a repeat."""

    number: int
    case: str | None
    spec: str
    attempt: int


def mark(start: Start, run_id: str | None) -> Json:
    """`start`, with the ID that leads to the run's own record, None when the
    record couldn't be made."""
    return {"schema_version": SCHEMA_VERSION, **start._asdict(), "run_id": run_id}


def command(number: int, typed: str, stop: Json | None) -> Json:
    """One command of a run, counted from 1: its line, quoted for a shell, and the
    stop it resumes from, None for the first."""
    return {
        "schema_version": SCHEMA_VERSION,
        "number": number,
        "command": typed,
        "stop": stop,
    }


def costs(calls: Iterable[CostRecord]) -> list[Json]:
    """Each priced response, as its line in `costs.jsonl`."""
    return [call.model_dump(mode="json") for call in calls]


def receipt(
    marked: Json,
    finished: FinishedRun | None,
    calls: Iterable[CostRecord],
    *,
    seconds: float | None,
    switch_seconds: float | None = None,
    repeats: Json | None = None,
) -> Json:
    """One ended run: its start mark, every field of what it showed, its time
    and its costs. `finished` is None, and every field of it null, when the
    scorer refused the run's evidence. `model_checks` is always empty for a run of
    `run.py`, which no model checks. `seconds` is None when a stop cut the run
    short. `repeats` is the receipt of the run it repeats. `digest` is the hash
    of all the rest, so a changed receipt can be told."""
    shown: Json = {each.name: None for each in fields(FinishedRun)}
    if finished is not None:
        shown = {name: _listed(value) for name, value in asdict(finished).items()}
    document: Json = {
        **marked,
        **shown,
        "seconds": seconds,
        "calls": costs(calls),
        "repeats": None
        if repeats is None
        else {"number": repeats["number"], "outcome": repeats["outcome"]},
        "switch_seconds": switch_seconds,
    }
    return document | {"digest": canonical_hash(document)}


def _listed(value: Any) -> object:
    """`value` as JSON holds it: a set as a list in order, and a tuple as a list."""
    if isinstance(value, frozenset):
        return sorted(value)
    return list(value) if isinstance(value, tuple) else value


def scored(record: Record | None) -> Json:
    """A pair's score: its kind, and its record's booleans. None is a pair that
    gave no answer and has no row to miss."""
    if record is None:
        return {"kind": "unanswered"}
    flags = {k: v for k, v in asdict(record).items() if isinstance(v, bool)}
    return {"kind": _KINDS[type(record)], **flags}


def pair(
    case: str | None, spec: str, runs: Sequence[int], record: Record | None
) -> Json:
    """One pair that ended, by the numbers of its runs."""
    return {"case": case, "spec": spec, "runs": list(runs), "score": scored(record)}


def model_checked(case: str, spec: str) -> Json:
    """A row of a switched case on a twin, which never runs."""
    return {"case": case, "spec": spec, "runs": [], "score": {"kind": "model_checked"}}


def scores(found: Scores) -> Json:
    """`found`'s records. Each repeated pair becomes its case and spec IDs, since
    `runs` holds its runs."""
    repeated = [[each.case_id, each.spec_id] for each in found.repeated]
    return asdict(replace(found, repeated=())) | {"repeated": repeated}


@dataclass
class Progress:
    """What has happened since the plan.

    - `unfinished`: the start mark and the costs of the run under way when the
      command stopped.
    - `spent`: every priced response, that run's included.
    - `completed`: every planned run ended and was scored.
    - `switched_back`: how long the switch back to the clean app took, None when
      there was none or it failed.
    - `commands`: each command line that ran part of it, quoted for a shell.
    - `ended_at`: when the last of them ended (`stamp`), None until it does.
    """

    receipts: list[Json] = field(default_factory=list)
    unfinished: Json | None = None
    pairs: list[Json] = field(default_factory=list)
    scores: Json | None = None
    spent: Decimal = Decimal(0)
    stops: list[Json] = field(default_factory=list)
    completed: bool = False
    interrupted: bool = False
    source_unchanged: bool = False
    switched_back: float | None = None
    commands: list[str] = field(default_factory=list)
    ended_at: str | None = None

    def stop(self, why: Why) -> None:
        """Note why the last of `commands` ends here. It has one stop, its first,
        and none once completed: an interrupt then changes the exit code alone."""
        self.interrupted = self.interrupted or why == "interrupted"
        if not self.completed and len(self.stops) < len(self.commands):
            self.stops.append({"after_run": len(self.receipts), "why": why})


def exit_code(progress: Progress) -> int:
    """0 completed on an unchanged source with the app back to clean, 3
    otherwise, and 130 interrupted, which wins (bench/README.md). A miss is a
    result, so no score is read here."""
    if progress.interrupted:
        return 130
    clean = progress.switched_back is not None
    return 0 if progress.completed and progress.source_unchanged and clean else 3


def report_document(plan: Json, progress: Progress) -> Json:
    """The plan, then all that happened."""
    return plan | _ending(progress)


def plan_of(report: Json) -> Json:
    """The plan that `report` holds."""
    ending = _ending(Progress())
    return {name: value for name, value in report.items() if name not in ending}


def _ending(progress: Progress) -> Json:
    return {
        "runs": progress.receipts,
        "unfinished": progress.unfinished,
        "pairs": progress.pairs,
        "scores": progress.scores,
        "spent_usd": usd(progress.spent),
        "completed": progress.completed,
        "stops": progress.stops,
        "source_unchanged": progress.source_unchanged,
        "switched_back_seconds": progress.switched_back,
        "exit": exit_code(progress),
        "commands": progress.commands,
        "ended_at": progress.ended_at,
    }
