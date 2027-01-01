"""Which cases and specs a benchmark run takes, and the input each spec's run is
given, all read before anything runs (#428, bench/README.md, *Benchmark run*).

It needs no provider key, spending limit or healer, so strict replays can use it
too (#375). A refusal is a ValueError that names a path or an ID, never what a
file holds."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

import manifest
import overlays
from aqa_core.heal_patch import blob_sha
from aqa_core.project import Project, SpecError, load_project, read_compiled
from aqa_core.spec import Spec, canonical_hash
from aqa_runner.admission import Mode, admitted
from aqa_runner.redaction import Redactor
from aqa_runner.strict_replay import StrictRun
from flags import Stack
from manifest import VIOLATED, Case
from overlays import Overlay
from pilot import _sha256
from pilot_inputs import PilotInput, admit_pilots
from roster import Roster, Twin
from scoring import FinishedRun, PairRuns, score

# The splits a command may run: `test` only behind its guard (starts.py).
type Split = Literal["dev", "test"]


@dataclass(frozen=True)
class Selection:
    """What one command runs of one app and split, each in ID order.

    - `cases`: the cases to switch on, all of the app and of one split.
    - `specs`: the specs to run, all of the app's QA project.
    - `omitted_cases`, `omitted_specs`: what the split and the project hold
      besides, which narrowing left out.
    - `model_checked`: each twin, a spec with a `visual: model` expectation.
      `aqa run` refuses one, so it is in neither list of specs.
    - `partial`: the command was narrowed, whatever it named.
    - `overlay`: what was laid over the app's config, None on a baseline.
      `project.config` has it already.
    """

    app: str
    split: Split
    project: Project
    cases: tuple[Case, ...]
    specs: tuple[str, ...]
    omitted_cases: tuple[str, ...]
    omitted_specs: tuple[str, ...]
    model_checked: tuple[str, ...]
    partial: bool
    overlay: Overlay | None = None


def split_cases(root: Path, app: str, split: Split) -> dict[str, Case]:
    """`app`'s cases in `split`, by ID. No other function picks cases by split."""
    cases = manifest.load(root).cases
    return {
        case_id: case
        for case_id, case in sorted(cases.items())
        if case.app == app and case.split == split
    }


def project_of(root: Path, app: str) -> Project:
    """`app`'s QA project: its config, and each of its specs."""
    qa = root / manifest.APPS / app / "qa"
    try:
        project = load_project(qa)
    except (OSError, SpecError):
        project = None
    # Raised outside the handler, so the error that quotes a file isn't kept.
    if project is None:
        raise ValueError(f"{qa}: a QA project that doesn't load")
    return project


def select(
    root: Path,
    app: str,
    split: Split,
    case_ids: Sequence[str],
    spec_ids: Sequence[str],
    *,
    overlay: str | None = None,
) -> Selection:
    """The cases and specs named, or every one of them when none is, and the
    project with the overlay of that name laid over its config."""
    project, cases = project_of(root, app), split_cases(root, app, split)
    laid = None
    if overlay is not None:
        laid = overlays.read(root, overlay)
        project = replace(project, config=overlays.laid(project.config, laid, split))
    twins = tuple(sorted(n for n, spec in project.specs.items() if _modelled(spec)))
    specs = sorted(project.specs.keys() - set(twins))
    for case_id in case_ids:
        if case_id not in cases:
            raise ValueError(f"{case_id}: not a {split} case of {app}")
    for spec_id in spec_ids:
        if spec_id in twins:
            raise ValueError(
                f"{spec_id}: a model checks this spec (visual: model), so aqa run "
                "refuses it and it is never run here"
            )
        if spec_id not in specs:
            raise ValueError(f"{spec_id}: not a spec of {app}")
    # `admit_pilots` reads no named spec as every spec, the twins included.
    if not specs:
        raise ValueError(f"{app}: no spec that aqa run takes")
    chosen_cases, omitted_cases = _divided(cases, case_ids)
    chosen_specs, omitted_specs = _divided(specs, spec_ids)
    return Selection(
        app=app,
        split=split,
        project=project,
        cases=tuple(cases[case_id] for case_id in chosen_cases),
        specs=chosen_specs,
        omitted_cases=omitted_cases,
        omitted_specs=omitted_specs,
        model_checked=twins,
        partial=bool(case_ids or spec_ids),
        overlay=laid,
    )


def _modelled(spec: Spec) -> tuple[int, ...]:
    """The index of each expectation of `spec` that a model checks."""
    expect = spec.frontmatter.expect
    return tuple(place for place, each in enumerate(expect) if each.visual == "model")


def _divided(
    every: Collection[str], named: Sequence[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """`every` ID, in its order: the `named` ones and the rest, or all and none
    when none is named."""
    chosen = set(named or every)
    return (
        tuple(each for each in every if each in chosen),
        tuple(each for each in every if each not in chosen),
    )


def select_twins(root: Path, app: str, listed: Roster) -> Selection:
    """`app`'s twins, each with the dev cases that `listed` has for it, once they obey the
    twin rule."""
    twins = [twin for twin in listed.twin_specs if twin.app == app]
    if not twins:
        raise ValueError(f"{app}: no twin in the roster")
    # The dev split's cases come from here alone.
    whole = select(root, app, "dev", (), ())
    specs = whole.model_checked
    modelled = {spec: _modelled(whole.project.specs[spec]) for spec in specs}
    refuse_twins(app, twins, modelled, manifest.load(root).cases)
    rows = {
        case.id: tuple(row for row in case.expected if row.spec in specs)
        for case in whole.cases
    }
    return replace(
        whole,
        cases=tuple(
            replace(case, expected=rows[case.id])
            for case in whole.cases
            if rows[case.id]
        ),
        specs=specs,
        model_checked=(),
    )


def refuse_twins(
    app: str,
    twins: Sequence[Twin],
    modelled: Mapping[str, Collection[int]],
    cases: Mapping[str, Case],
) -> None:
    """Refuse `app`'s `twins` unless each is a spec that a model checks and runs under
    its own dev bugs alone, where it finds a violation (ADR-0022's 2026-12-23 amendment)
    of what the model checks and of nothing else (ADR-0015's #546 amendment). `modelled`
    has each spec that a model checks, with the expectations it checks. `cases` is the
    whole manifest, so that a twin under a case of the test split is refused too."""
    names = {twin.id for twin in twins}
    rows = [
        (case, row)
        for case in cases.values()
        for row in case.expected
        if case.app == app and row.spec in names
    ]
    listed = {f"{case_id} with {twin.id}" for twin in twins for case_id in twin.cases}
    found = {f"{case.id} with {row.spec}" for case, row in rows}
    for differ, what in (
        (
            names ^ set(modelled),
            "the roster's twins have to be its visual: model specs, and these differ",
        ),
        (
            listed ^ found,
            "a twin's cases in the manifest have to be the roster's, and these differ",
        ),
        (
            {case.id for case, _ in rows if (case.kind, case.split) != ("bug", "dev")},
            "a twin runs only under a dev bug, and these cases aren't one",
        ),
        (
            {f"{case.id} with {r.spec}" for case, r in rows if r.verdict != VIOLATED},
            "a twin's row has to be expectation_violated, and these aren't",
        ),
        (
            {
                f"{case.id} with {row.spec}"
                for case, row in rows
                # A twin that no model checks is refused above, by its own message.
                if row.invariants or {*row.expect} - {*modelled.get(row.spec, ())}
            },
            (
                "a twin's row has to name visual: model expectations and nothing else, "
                "and these don't"
            ),
        ),
    ):
        if differ:
            raise ValueError(f"{app}: {what}: {', '.join(sorted(differ))}")


def rehearse(selection: Selection) -> None:
    """Refuse cases that `score` would refuse whatever the runs showed, before
    any run costs anything: score a plain pass of every planned pair."""
    states = (None, *(case.id for case in selection.cases))
    pairs = [
        PairRuns(state, (_pass(spec),)) for state in states for spec in selection.specs
    ]
    score(selection.app, selection.cases, pairs, model_checked=selection.model_checked)


def _pass(spec_id: str) -> FinishedRun:
    return FinishedRun(
        spec_id=spec_id,
        outcome="passed",
        failed_expectations=frozenset(),
        violated_invariants=frozenset(),
        complete=True,
        settled=True,
        proposed=False,
    )


def strict_runs(
    selection: Selection, stack: Stack, *, mode: Mode = "strict"
) -> tuple[StrictRun, ...]:
    """The run of each selected spec, admitted as the pilot admits one, on
    `stack`'s origin alone (`admit_pilots`) and under `mode`'s admission. Its config
    is the selection's own, so a plan and its runs can't differ in one (#393)."""
    qa = selection.project.root
    compiled = qa / ".compiled"
    pilots = admit_pilots(
        selection.project,
        compiled,
        selection.specs,
        origin=stack.host_origin,
        base_origin=stack.default_origin,
        mode=mode,
    )
    return tuple(_strict_run(qa, compiled, pilot, mode) for pilot in pilots)


def _strict_run(qa: Path, compiled: Path, pilot: PilotInput, mode: Mode) -> StrictRun:
    """`pilot` with what `admit_pilots` leaves out, the test secrets it binds and
    the blob SHA of its script's bytes."""
    spec, config = pilot.spec, pilot.config
    source = compiled / f"{spec.frontmatter.id}.json"
    script, raw = read_compiled(source, config)
    if script != pilot.script:
        raise ValueError(f"{source}: changed while it was read")
    _, _, bound, _ = admitted(script, spec, config, pilot.start, mode=mode)
    return StrictRun(qa, spec, config, pilot.start, script, bound, blob_sha(raw))


def scan_of(runs: Sequence[StrictRun]) -> Redactor:
    """The scan of every test secret `runs` bind."""
    return Redactor([secret for run in runs for secret in run.bound.values()])


def hashes(root: Path, runs: Sequence[StrictRun]) -> Mapping[str, str]:
    """The hash of the manifest, and of each run's spec and script."""
    found = {"manifest": _sha256(root / manifest.MANIFEST)}
    for run in runs:
        spec_id = run.spec.frontmatter.id
        found[f"spec:{spec_id}"] = run.spec.spec_hash
        script = run.script.model_dump(mode="json")
        found[f"script:{spec_id}"] = canonical_hash(script)
    return found
