"""What a flake run writes about itself: its plan, receipts, figures, report and exit
code (#375; ADR-0015's #375 amendment, bench/README.md, *Flake and replay time*).

It is pure: it starts nothing and reads no clock and no variable. A document holds
outcomes, times, counts, IDs and hashes. None holds a URL, error text, a reason or
page text, because each field is copied by name and none of those is named."""

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Final, Literal, NamedTuple

import metrics
import run_report
from aqa_core.spec import canonical_hash
from aqa_runner.strict_replay import Replayed
from machine import Machine
from metrics import SpecReplays
from pilot import Source
from roster import TEN_STEPS
from run_inputs import Selection
from run_report import Json

SCHEMA_VERSION: Final = 1
# How often a full run replays each spec, and how many cold and how many
# back-to-back times each designated spec gets (ADR-0015's #375 amendment).
FULL_REPEAT: Final = 20
TIMING_SAMPLES: Final = 5
# In every report, whatever it holds.
NOTES: Final = (
    (
        "Nothing counts flake runs, so this one may have been made again after an "
        "earlier one, and only the report that is handed on shows."
    ),
    (
        "seconds leaves out starting Python, admitting the spec, the start and stop of "
        "Playwright's driver, and writing run.json and replay.json. The reset hook is "
        "in it. wall_seconds adds the driver and those two files, and still isn't the "
        "whole aqa process."
    ),
)

# The first replay on a stack just recreated, the same spec replayed again at once, or
# one of the flake pass.
type Kind = Literal["cold", "back_to_back", "flake"]
TIMED: Final[tuple[Kind, ...]] = ("cold", "back_to_back")
# Why the command stopped. Of `run_report.Why`, a flake run has only `interrupted`,
# `switch_failed`, `source_changed` and `unexpected`.
type Why = run_report.Why | Literal["client_built"]
type Receipts = Sequence[Mapping[str, Any]]


class Size(NamedTuple):
    """How much a command replays: the rounds of its flake pass, whether it is a
    diagnostic, which gives no figure, and each designated spec it times, with the
    number of steps in that spec's script."""

    repeat: int
    diagnostic: bool
    ten_steps: Mapping[str, int]


def plan_document(
    selection: Selection,
    source: Source,
    size: Size,
    hashes: Mapping[str, str],
    machine: Machine,
) -> Json:
    """What the command is about to replay. A selection's split and its cases stay
    out, since no case is switched on."""
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "flake",
        "app": selection.app,
        "commit": source.commit,
        "tree": source.tree,
        "diagnostic": size.diagnostic,
        "repeat": size.repeat,
        "timing_samples": TIMING_SAMPLES,
        "specs": {
            "selected": list(selection.specs),
            "omitted": list(selection.omitted_specs),
            "model_checked": list(selection.model_checked),
        },
        "ten_step_specs": [
            {"spec": spec, "steps": steps} for spec, steps in size.ten_steps.items()
        ],
        "hashes": dict(hashes),
        "machine": machine._asdict(),
    }


class Start(NamedTuple):
    """One replay as it starts: its number, counted from 1 over the whole command, and
    its round, from 1 within its pass."""

    number: int
    kind: Kind
    round: int
    spec: str


def receipt(
    start: Start, replayed: Replayed, wall_seconds: float, clients_built: int
) -> Json:
    """One ended replay. `wall_seconds` is its time with its driver's start and stop,
    and `clients_built` the model clients that it asked for. `digest` is the hash of
    all the rest. It covers this one receipt, and neither the report around it nor the
    run that it came from."""
    document: Json = {
        "schema_version": SCHEMA_VERSION,
        **start._asdict(),
        "run_id": None if replayed.record is None else replayed.record.name,
        "outcome": replayed.outcome,
        "seconds": replayed.seconds,
        "wall_seconds": wall_seconds,
        "clients_built": clients_built,
    }
    return document | {"digest": canonical_hash(document)}


def figures(plan: Mapping[str, Any], receipts: Receipts) -> Json:
    """One app's flake, replay times and strict replay cost, from its plan and its
    receipts alone. Anything less than a full run isn't a measurement, so a
    ValueError, which names a field and no value, unless
    - the plan isn't a diagnostic's, and its `repeat` and `timing_samples` are
      FULL_REPEAT and TIMING_SAMPLES;
    - the receipts are those of each planned round, once and in order for each kind
      and spec, and no other;
    - each `clients_built` is the integer 0, and each time is finite and not negative.
    It can't tell that the plan has all of the app's specs, that a receipt's digest is
    its own, or that the plan and the receipts are all of one run."""
    _refuse_partial(plan, receipts)
    return {
        "flake": _flake(spec_replays(plan, receipts)),
        "replay_time": [_timed(each, receipts) for each in plan["ten_step_specs"]],
        # Every receipt's count is 0: this is what the watch saw, not a sum of costs.
        "strict_replay_cost": {
            "usd": "0",
            "clients_built": 0,
            "replays": len(receipts),
        },
    }


def _refuse_partial(plan: Mapping[str, Any], receipts: Receipts) -> None:
    """The refusals of `figures`."""
    timed = [each["spec"] for each in plan["ten_step_specs"]]
    planned = {("flake", spec): FULL_REPEAT for spec in plan["specs"]["selected"]}
    planned |= {(kind, spec): TIMING_SAMPLES for kind in TIMED for spec in timed}
    # Counting the receipts would let a copy of a good one stand in for a failed one.
    rounds: dict[tuple[str, str], list[int]] = {}
    for each in receipts:
        rounds.setdefault((each["kind"], each["spec"]), []).append(each["round"])
    every = {key: list(range(1, last + 1)) for key, last in planned.items()}
    # `false` and 0.0 equal 0 as well.
    clients = [each["clients_built"] for each in receipts]
    counted = all(type(count) is int and count == 0 for count in clients)
    seconds, wall_seconds = (
        all(0 <= each[name] < math.inf for each in receipts)
        for name in ("seconds", "wall_seconds")
    )
    for right, what in (
        (not plan["diagnostic"], "diagnostic: true, so not every replay of a full run"),
        (plan["repeat"] == FULL_REPEAT, "repeat: not a full run's"),
        (plan["timing_samples"] == TIMING_SAMPLES, "timing_samples: not a full run's"),
        (
            rounds == every,
            "runs: not every replay of a full run, each round once and in order",
        ),
        (
            counted,
            "runs: clients_built: not the 0 that a replay without a model client has",
        ),
        (seconds, "runs: seconds: negative or not finite in a receipt"),
        (wall_seconds, "runs: wall_seconds: negative or not finite in a receipt"),
    ):
        if not right:
            raise ValueError(what)


def _passed(replay: Mapping[str, Any]) -> bool:
    """Any other ending is a replay that didn't pass, one that gave no answer too."""
    return bool(replay["outcome"] == "passed")


def _of(receipts: Receipts, kind: Kind, spec: str) -> Receipts:
    return [each for each in receipts if (each["kind"], each["spec"]) == (kind, spec)]


def spec_replays(plan: Mapping[str, Any], receipts: Receipts) -> list[SpecReplays]:
    """What `metrics.flake` takes of the flake pass: each selected spec's replays."""
    return [
        SpecReplays(
            plan["app"], spec, tuple(map(_passed, _of(receipts, "flake", spec)))
        )
        for spec in plan["specs"]["selected"]
    ]


def _flake(specs: Sequence[SpecReplays]) -> Json:
    """What `metrics.flake` gives for the flake pass, and `flaky`, the specs that both
    passed and didn't."""
    flaky = [each.spec_id for each in specs if len(set(each.passed)) == 2]
    return asdict(metrics.flake(specs)) | {"flaky": flaky}


def _timed(designated: Mapping[str, Any], receipts: Receipts) -> Json:
    spec, steps = designated["spec"], designated["steps"]
    return {
        "spec": spec,
        "steps": steps,
        "ten_steps": steps >= TEN_STEPS,
        **{kind: _samples(_of(receipts, kind, spec)) for kind in TIMED},
    }


def _samples(receipts: Receipts) -> Json:
    """One spec's samples of one kind, with the times of those that passed."""
    passed = [each for each in receipts if _passed(each)]
    return {
        "samples": len(receipts),
        "passed": len(passed),
        "outcomes": [each["outcome"] for each in receipts],
        "seconds": _spread([each["seconds"] for each in passed]),
        "wall_seconds": _spread([each["wall_seconds"] for each in passed]),
    }


def _spread(seconds: Sequence[float]) -> Json | None:
    if not seconds:
        return None
    return {"median": statistics.median(seconds), "slowest": max(seconds)}


@dataclass
class Progress:
    """What has happened since the plan.

    - `unfinished`: the replay under way, None between two.
    - `clients_built`: how many model clients anything asked for, over the whole run.
    - `completed`: every planned replay ended, and nothing asked for a client.
    - `commands`: the command line, quoted for a shell.
    - `ended_at`: when the run ended (`run_report.stamp`), None until it does.
    """

    receipts: list[Json] = field(default_factory=list)
    unfinished: Start | None = None
    clients_built: int = 0
    stops: list[Json] = field(default_factory=list)
    completed: bool = False
    interrupted: bool = False
    source_unchanged: bool = False
    commands: list[str] = field(default_factory=list)
    ended_at: str | None = None

    def stop(self, why: Why) -> None:
        """Note why the command ends here. Once completed nothing was stopped short,
        so an interrupt then changes the exit code, and leaves no figure."""
        self.interrupted = self.interrupted or why == "interrupted"
        if not self.completed:
            self.stops.append({"after_run": len(self.receipts), "why": why})


def exit_code(progress: Progress) -> int:
    """0 completed on an unchanged source with no model client, 3 otherwise, and 130
    interrupted, which wins. A flaky or a broken spec is a result, so none is read."""
    if progress.interrupted:
        return 130
    measured = progress.completed and progress.source_unchanged
    return 0 if measured and not progress.clients_built else 3


def report_document(plan: Json, progress: Progress) -> Json:
    """The plan, then all that happened. Only a full run that exits 0 has figures."""
    code, unfinished = exit_code(progress), progress.unfinished
    measured = code == 0 and not plan["diagnostic"]
    return plan | {
        "runs": progress.receipts,
        "unfinished": None if unfinished is None else unfinished._asdict(),
        "clients_built": progress.clients_built,
        "figures": figures(plan, progress.receipts) if measured else None,
        "completed": progress.completed,
        "stops": progress.stops,
        "source_unchanged": progress.source_unchanged,
        "exit": code,
        "commands": progress.commands,
        "ended_at": progress.ended_at,
        "notes": list(NOTES),
    }
