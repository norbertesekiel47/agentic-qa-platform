"""Compiling an explored path into a compiled script (DATA_MODEL §7,
"Compilation rules"; ADR-0025's #53 P2 amendment). Pure: no clock, no file,
no browser and no model.

A problem names a check, a step number, a condition or a row, and may quote
plan or spec text; never a step's fields, a bound target's meaning or its
locators, which the attempt and the page chose."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final, Literal

from pydantic import AwareDatetime, TypeAdapter, ValidationError

from aqa_core.compiled import (
    Assertion,
    ByCss,
    CompiledBy,
    CompiledScript,
    Coverage,
    ExpectationCoverage,
    FillSecret,
    HeldValue,
    Locator,
    MadeOn,
    PixelDiff,
    Step,
    Target,
    json_path_steps,
    names_a_baseline_folder,
)
from aqa_core.config import ModelRoleName, PixelDiffTolerances, ProjectConfig
from aqa_core.coverage_plan import (
    CoveragePlan,
    PlannedCheck,
    plan_hash,
    planned_checks,
    uncovered,
)
from aqa_core.project import (
    SpecError,
    contract_problems,
    contracts_fingerprint,
    effective_browser,
    parse_compiled,
    subject_contracts,
)
from aqa_core.schema import Contract, NonEmpty, StrictModel
from aqa_core.spec import Spec

_ASSERTION: Final[TypeAdapter[Assertion]] = TypeAdapter(Assertion)
_STEP: Final[TypeAdapter[Step]] = TypeAdapter(Step)
# Why a step may change the app, one per condition it fails (ADR-0025's #54
# amendment): fixed words, never what the page or the model chose.
_BASIS: Final = "no positive evidence that the step changes nothing"
_BUSY: Final = "settle: the page was still busy when settling's wait ran out"
_WROTE: Final = "network: a write request"
_LATER: Final = "network: a write request came later, which it may have caused"
_TUNNEL: Final = (
    "network: an encrypted or WebSocket connection was open, which the egress "
    "proxy can't read"
)
_DISAGREED: Final = "model: finish didn't list it in changes_nothing"
# The step fields a problem may name: the ones the actions take, and the
# ones compiling owns. Any other key came from the caller and is never shown.
_ACTION_FIELDS: Final = frozenset({"url", "value", "secret", "option", "key", "target"})
_COMPILER_FIELDS: Final = frozenset(
    {"seq", "target", "side_effect", "side_effect_basis", "satisfies"}
)
_NOT_ITS_CONTRACT: Final = "its target's subject contract isn't its meaning's"
_NO_PATH: Final = "reads a probe, but is bound to no JSON path of it"
_LOADER: Final = "the compiled script doesn't pass the loader's checks (DATA_MODEL §7, \"Checked by the loader\")"


class CompileError(Exception):
    """Why an explored path can't compile: each problem, all at once."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = tuple(problems)


@dataclass(frozen=True)
class ProbePath:
    """Where a `probe_equals` check reads its probe's response: a JSON path
    (`aqa_core.compiled.JsonPath`), one of the options exploring offered it.
    ValueError for any other text."""

    json_path: str

    def __post_init__(self) -> None:
        json_path_steps(self.json_path)


# The pin of a `pixel_diff` whose baseline isn't captured yet: no file's.
_UNPINNED: Final = f"sha256:{'0' * 64}"


@dataclass(frozen=True)
class Unpinned:
    """What a `pixel_diff` compiles with before its baseline exists: the
    spec whose folder will hold the file, and the project's tolerances. Its
    `baseline` and `baseline_sha256` are placeholders until
    `pinned_baselines` replaces them."""

    spec_id: str
    tolerances: PixelDiffTolerances


def _baseline(spec_id: str, check_id: str, sha256: str) -> dict[str, str]:
    """A `pixel_diff`'s `baseline` and `baseline_sha256` for the image
    `sha256` pins. The file's name carries the image's hash, so other pixels
    never take an earlier baseline's name (ADR-0024's #369 amendment)."""
    digits = sha256.removeprefix("sha256:")[:12]
    return {
        "baseline": f"{spec_id}/{check_id}-{digits}.png",
        "baseline_sha256": sha256,
    }


def assertion_for(
    check_id: str,
    expect_index: int,
    check: PlannedCheck,
    *,
    target: str | None = None,
    json_path: str | None = None,
    unpinned: Unpinned | None = None,
) -> Assertion:
    """The assertion `check` compiles to, reading the target named `target`
    when its type reads an element, or its probe's value at `json_path` for a
    `probe_equals`. A `visible_unoccluded` check must fit the viewport and
    have a size (DATA_MODEL §7), and a `pixel_diff` needs `unpinned`."""
    fields: dict[str, object] = {
        "id": check_id,
        "expect_index": expect_index,
        **check.model_dump(exclude_none=True, exclude={"target_meaning"}),
    }
    if target is not None:
        fields["target"] = target
    if json_path is not None:
        fields["json_path"] = json_path
    if check.check == "visible_unoccluded":
        fields |= {"min_size_px": (1, 1), "in_viewport": True}
    if check.check == "pixel_diff" and unpinned is not None:
        fields |= _baseline(unpinned.spec_id, check_id, _UNPINNED)
        fields |= unpinned.tolerances.model_dump()
    return _ASSERTION.validate_python(fields)


def unsupported_features(plan: CoveragePlan) -> tuple[str, ...]:
    """A line for each check in `plan` that exploring can't compile yet, a
    baseline probe check (ADR-0024's D35): explore refuses such a plan
    before the browser opens, and never compiles another check instead."""
    return tuple(
        f"{check_id} (expect[{index}], {check.check}): exploring can't compile a {check.check} check yet"
        for check_id, (index, check) in planned_checks(plan).items()
        if check.check == "probe_equals_baseline"
    )


def baseline_problems(plan: CoveragePlan, spec_id: str) -> tuple[str, ...]:
    """Why the `pixel_diff` checks in `plan` can't have a baseline file: the
    spec's ID names its folder, and a `BaselinePath` doesn't take every ID a
    spec may have. None when `plan` has no such check."""
    if names_a_baseline_folder(spec_id) or not any(
        check.check == "pixel_diff" for _, check in planned_checks(plan).values()
    ):
        return ()
    return (
        f"spec {spec_id!r}: its ID names the folder that holds its pixel_diff baselines, so write it with ASCII letters, digits, ., _ or - and not starting with .",
    )


def pinned_baselines(
    script: CompiledScript, digests: Mapping[str, str], made_on: MadeOn
) -> CompiledScript:
    """`script` with each `pixel_diff`'s captured baseline in place of its
    placeholder: the file's path and pin, from the image's sha256 in
    `digests` by assertion ID, and what it was `made_on`. CompileError naming
    each `pixel_diff` that `digests` has no image for."""
    problems: list[str] = []
    assertions: list[Assertion] = []
    for each in script.assertions:
        if not isinstance(each, PixelDiff):
            assertions.append(each)
        elif (sha256 := digests.get(each.id)) is None:
            problems.append(
                f"{each.id} (expect[{each.expect_index}], {each.check}): no baseline was captured for it"
            )
        else:
            pinned = _baseline(script.spec_id, each.id, sha256) | {"made_on": made_on}
            assertions.append(PixelDiff.model_validate(each.model_dump() | pinned))
    if problems:
        raise CompileError(problems)
    return script.model_copy(update={"assertions": tuple(assertions)})


def _contracts(
    plan: CoveragePlan, rows: Mapping[int, Contract]
) -> tuple[dict[str, Contract | None], list[str]]:
    """Each planned target meaning's contract, and why `rows` can't govern the
    plan's meanings."""
    problems: list[str] = []
    contracts: dict[str, Contract | None] = {}
    first: dict[str, int] = {}
    clashed: set[str] = set()
    for planned in plan.expectations:
        index = planned.expect_index
        meanings = [c.target_meaning for c in planned.checks if c.target_meaning]
        if index in rows and not meanings:
            how = (
                f"leaves expectation {index} unsupported"
                if planned.unsupported
                else f"checks expectation {index} with no element"
            )
            problems.append(
                f"subjects expect {index}: the plan {how}, so no target can carry its subject contract"
            )
        for meaning in meanings:
            contract = rows.get(index)
            known = contracts.setdefault(meaning, contract)
            if known != contract and meaning not in clashed:
                clashed.add(meaning)
                problems.append(
                    f'meaning "{meaning}" is planned under different subject contracts, for expect {first[meaning]} and expect {index}: one meaning has one contract or none'
                )
            first.setdefault(meaning, index)
    return contracts, problems


def contracts_by_meaning(
    plan: CoveragePlan, rows: Mapping[int, Contract]
) -> dict[str, Contract | None]:
    """Each target meaning `plan` checks, with its expectation's contract in
    `rows` (`subject_contracts`), or None. An action whose meaning isn't here
    is unlisted. CompileError when a row's expectation is unsupported or
    checked with no element, or a meaning is planned under two contracts,
    listed and unlisted counting as two (ADR-0024's D35)."""
    contracts, problems = _contracts(plan, rows)
    if problems:
        raise CompileError(problems)
    return contracts


@dataclass(frozen=True)
class Observed:
    """What one run of a step showed, from its dispatch until its phase ended
    (ADR-0025's #54 amendment): how its settling ended; whether the egress
    proxy read a write request, any method but GET, HEAD or OPTIONS, in the
    step's own window, the one before it (finding its element), or a later
    one, which the step may have caused;
    and whether a tunnel (https or a WebSocket) was open from its dispatch
    on, through which the proxy can't rule out a write or a message."""

    settled: Literal["idle", "timeout"]
    wrote: bool
    wrote_later: bool
    tunnelled: bool


def side_effect_basis(
    observed: Sequence[Observed | None], *, agreed: bool
) -> str | None:
    """Why a step may change the app, from what each run of it showed and
    whether the model `agreed` it changes nothing; None, `side_effect:
    false`, only when it ran, every run showed positive evidence (None is a
    run that showed none) and the model agreed (ADR-0025)."""
    if not observed or None in observed:
        return _BASIS
    runs = [run for run in observed if run is not None]
    against = (
        (_BUSY, any(run.settled == "timeout" for run in runs)),
        (_WROTE, any(run.wrote for run in runs)),
        (_LATER, any(run.wrote_later for run in runs)),
        (_TUNNEL, any(run.tunnelled for run in runs)),
        (_DISAGREED, not agreed),
    )
    return "; ".join(why for why, holds in against if holds) or None


@dataclass(frozen=True)
class PathStep:
    """An action the attempt dispatched, the target its element got, and what
    each run of it showed, none while unobserved. `fields` are `action` and
    the action's own field (`url`, `value`, `secret`, `option` or `key`; a
    reload and a click have none), never what compiling owns: `seq`,
    `target`, `side_effect`, `side_effect_basis` and `satisfies`
    (DATA_MODEL §7)."""

    fields: Mapping[str, str]
    target: Target | None = None
    observed: tuple[Observed | None, ...] = ()


@dataclass(frozen=True)
class ExploredPath:
    """What one attempt explored: its steps by the number it gave each, the
    numbers `finish` kept, each planned check it bound, by ID, to the target
    or probe JSON path the check reads, or to None when it reads neither,
    each required condition `finish` says a step meets, with that step's
    number, and the numbers `finish` said change nothing."""

    steps: Mapping[int, PathStep]
    kept: Sequence[int]
    bound: Mapping[str, Target | ProbePath | None]
    satisfies: Collection[tuple[str, int]] = ()
    changes_nothing: Collection[int] = ()


class Provenance(StrictModel):
    """Who compiled the script and when: each model role's model the run
    called, the pinned price map's upstream commit, and the time."""

    models: dict[ModelRoleName, NonEmpty]
    price_map: NonEmpty
    at: AwareDatetime


def _carries(target: Target, contracts: Mapping[str, Contract | None]) -> bool:
    """Whether `target` carries exactly its meaning's contract. A meaning no
    planned check reads, such as an action's, has none."""
    return target.contract == contracts.get(target.semantic)


def _named(names: dict[Target, str], target: Target) -> str:
    """`target`'s name, `t1`, `t2`, ... in order of first use. Equal targets
    are one target."""
    return names.setdefault(target, f"t{len(names) + 1}")


def _steps(
    path: ExploredPath,
    taken: Sequence[int],
    contracts: Mapping[str, Contract | None],
    names: dict[Target, str],
    secrets: Collection[str],
    *,
    marks: Mapping[int, tuple[str, ...]],
) -> tuple[list[Step], list[str]]:
    """The kept steps, `taken`, compiled in order, each with the conditions
    it meets (`marks`), and what's wrong with them. A secret the spec
    doesn't bind has no binding at replay (`secrets`)."""
    steps: list[Step] = []
    problems: list[str] = []
    for seq, number in enumerate(taken, start=1):
        step = path.steps[number]
        if step.target is not None and not _carries(step.target, contracts):
            problems.append(f"step {number}: {_NOT_ITS_CONTRACT}")
        agreed = number in path.changes_nothing
        compiled = _step(number, step, seq, names, marks[number], agreed=agreed)
        if isinstance(compiled, str):
            problems.append(compiled)
        elif isinstance(compiled, FillSecret) and compiled.secret not in secrets:
            problems.append(f"step {number}: fills a secret the spec doesn't bind")
        else:
            steps.append(compiled)
    return steps, problems


def _held_renumbered(
    locator: Locator, seqs: Mapping[int, int], dropped: set[int]
) -> Locator:
    """`locator` with each held value in it, its scopes' included, naming its
    fill step by the script's number in `seqs` rather than the attempt's; a
    step `seqs` doesn't number goes in `dropped`."""
    update: dict[str, object] = {}
    if locator.scope is not None:
        scope = _held_renumbered(locator.scope, seqs, dropped)
        if scope is not locator.scope:
            update["scope"] = scope
    if isinstance(locator, ByCss) and (held := locator.holds_value) is not None:
        if held.step in seqs:
            update["holds_value"] = HeldValue(step=seqs[held.step], value=held.value)
        else:
            dropped.add(held.step)
    return locator.model_copy(update=update) if update else locator


def _renumbered(
    path: ExploredPath, taken: Sequence[int]
) -> tuple[ExploredPath, list[str]]:
    """`path` with each held value of a kept step's or a bound check's target
    naming its fill step as the script numbers its steps, `taken` 1, 2, ...
    (ADR-0025's #58 amendment), and a problem for each step such a value
    names that finish doesn't keep."""
    seqs = {number: seq for seq, number in enumerate(taken, start=1)}
    dropped: set[int] = set()

    def renumbered(target: Target) -> Target:
        locators = tuple(
            _held_renumbered(each, seqs, dropped) for each in target.locators
        )
        return target.model_copy(update={"locators": locators})

    steps = {
        number: replace(step, target=renumbered(step.target))
        if number in seqs and step.target is not None
        else step
        for number, step in path.steps.items()
    }
    bound = {
        check_id: renumbered(target) if isinstance(target, Target) else target
        for check_id, target in path.bound.items()
    }
    problems = [
        f"a kept target is found by the value step {number} typed, but finish "
        f"doesn't keep step {number}"
        for number in sorted(dropped)
    ]
    return replace(path, steps=steps, bound=bound), problems


def kept_steps(path: ExploredPath) -> list[int]:
    """The numbers of the steps `finish` kept that the attempt took, each
    once, in the attempt's order: the script's steps 1, 2, ..."""
    return [number for number in sorted(set(path.kept)) if number in path.steps]


def _step(
    number: int,
    step: PathStep,
    seq: int,
    names: dict[Target, str],
    satisfies: tuple[str, ...],
    *,
    agreed: bool,
) -> Step | str:
    """Step `number` of the attempt compiled as step `seq`, meeting the
    conditions `satisfies`, its flag from what was observed and whether the
    model `agreed`, or the problem with it, which names only a known action,
    a listed field or a kind of mistake, never a value: pydantic's messages
    quote their input."""
    if owned := sorted(_COMPILER_FIELDS & step.fields.keys()):
        return f"step {number}: sets {owned[0]}, which compiling owns"
    basis = side_effect_basis(step.observed, agreed=agreed)
    fields: dict[str, object] = {
        **step.fields,
        "seq": seq,
        "side_effect": basis is not None,
        "side_effect_basis": basis,
        "satisfies": satisfies,
    }
    if step.target is not None:
        fields["target"] = _named(names, step.target)
    try:
        return _STEP.validate_python(fields)
    except ValidationError as error:
        first = error.errors(include_input=False)[0]
    return f"step {number}: {_invalid(first['type'], first['loc'])}"


def _invalid(error: str, loc: tuple[int | str, ...]) -> str:
    """What's wrong with a step, from pydantic's first error type and its
    location (the action, then the field), never its message."""
    if not loc:  # no action, or one this format doesn't know
        return "names no action this format knows"
    kind, field = loc[0], loc[1] if len(loc) > 1 else None
    # Compiling's own fields are valid, so any other is the caller's key.
    if field not in _ACTION_FIELDS:
        return f"a {kind} step takes a field it doesn't know"
    if error == "missing":
        return f"a {kind} step needs {field}"
    if error == "extra_forbidden":
        return f"a {kind} step takes no {field}"
    return f"its {field} isn't valid for a {kind} step"


def _conditions(
    plan: CoveragePlan, path: ExploredPath, taken: Sequence[int]
) -> tuple[dict[int, tuple[str, ...]], list[str]]:
    """Each kept step's conditions, in plan order, and what's wrong with what
    `finish` said of them: a condition the plan doesn't require, a step it
    doesn't keep, a step other than the reload that ends the path for a
    reload condition, and a required condition no kept step meets
    (DATA_MODEL §7, `requires`)."""
    kinds = {condition.id: condition.kind for condition in plan.requires}
    said = sorted(set(path.satisfies))
    problems = (
        ["finish names a condition the plan doesn't require"]
        if any(condition not in kinds for condition, _ in said)
        else []
    )
    met: set[tuple[str, int]] = set()
    for condition, number in said:
        if condition not in kinds:
            continue
        if number not in path.kept:
            problems.append(
                f"requires {condition}: finish says step {number} meets it, but doesn't keep step {number}"
            )
        elif number in taken:
            action = path.steps[number].fields.get("action")
            if kinds[condition] == "reload" and action != "reload":
                problems.append(
                    f"requires {condition}: finish says step {number} meets it, but {condition} needs a reload and step {number} isn't one"
                )
            elif kinds[condition] == "reload" and number != taken[-1]:
                problems.append(
                    f"requires {condition}: finish says step {number} meets it, but {condition} needs the reload that ends the path, and step {number} doesn't end it"
                )
            else:
                met.add((condition, number))
    marks = {
        number: tuple(condition for condition in kinds if (condition, number) in met)
        for number in taken
    }
    problems.extend(
        f'requires {condition.id} ("{condition.condition}"): finish keeps no step that meets it'
        for condition in plan.requires
        if not any(condition.id == each for each, _ in met)
    )
    return marks, problems


def _binding_problem(
    check: PlannedCheck,
    target: Target | ProbePath | None,
    contracts: Mapping[str, Contract | None],
) -> str | None:
    """What's wrong with binding `check` to `target`, if anything."""
    if check.check == "probe_equals":
        return None if isinstance(target, ProbePath) else _NO_PATH
    if isinstance(target, ProbePath):
        return "reads no probe, but is bound to a JSON path"
    if check.target_meaning is None:
        return None if target is None else "reads no element, but is bound to one"
    if target is None:
        return "bound to no element, but it reads one"
    if target.semantic != check.target_meaning:
        return f'bound to a target of another meaning than "{check.target_meaning}"'
    return None if _carries(target, contracts) else _NOT_ITS_CONTRACT


def _assertions(
    plan: CoveragePlan,
    path: ExploredPath,
    contracts: Mapping[str, Contract | None],
    names: dict[Target, str],
    has_steps: bool,
    *,
    unpinned: Unpinned | None,
) -> tuple[list[Assertion], list[str]]:
    """Each bound check's assertion, in plan order, and what's wrong with the
    checks. A baseline probe check is `unsupported_features`' to name, and
    with no `unpinned`, why a `pixel_diff` can have no baseline is
    `baseline_problems`'."""
    assertions: list[Assertion] = []
    problems: list[str] = []
    if path.bound.keys() - planned_checks(plan).keys():
        problems.append("the path binds a check ID the plan doesn't have")
    for check_id, (index, check) in planned_checks(plan).items():
        where = f"{check_id} (expect[{index}], {check.check})"
        if check.check == "probe_equals_baseline":
            if not has_steps:
                problems.append(
                    f"{where}: a path with no steps has no step to capture its baseline before"
                )
            continue
        if check_id not in path.bound:
            problems.append(f"{where}: never bound")
            continue
        target = path.bound[check_id]
        if problem := _binding_problem(check, target, contracts):
            problems.append(f"{where}: {problem}")
            continue
        if check.check == "pixel_diff" and unpinned is None:
            continue
        assertions.append(
            assertion_for(
                check_id,
                index,
                check,
                target=_named(names, target) if isinstance(target, Target) else None,
                json_path=target.json_path if isinstance(target, ProbePath) else None,
                unpinned=unpinned,
            )
        )
    return assertions, problems


def _loads(script: CompiledScript, config: ProjectConfig) -> bool:
    """Whether the strict loader reads `script`'s JSON back. Its problems can
    quote a name the model wrote, so the caller reports one fixed line."""
    try:
        parse_compiled(script.model_dump_json(), config, source=Path("compiled.json"))
    except SpecError:
        return False
    return True


def compile_script(
    spec: Spec,
    config: ProjectConfig,
    plan: CoveragePlan,
    path: ExploredPath,
    by: Provenance,
) -> CompiledScript:
    """The unconfirmed script for the steps `finish` kept, in the attempt's
    order, and the bound checks (DATA_MODEL §7), or CompileError naming every
    problem. `plan` must fit `spec` (`coverage_plan.misfits`). A `pixel_diff`
    names a placeholder baseline until `pinned_baselines`."""
    spec_id = spec.frontmatter.id
    unnamed = baseline_problems(plan, spec_id)
    plan_problems = [
        *uncovered(plan, spec.frontmatter),
        *unsupported_features(plan),
        *unnamed,
    ]
    contracts, meaning_problems = _contracts(plan, subject_contracts(config, spec_id))
    kept = sorted(set(path.kept))
    taken = kept_steps(path)
    path, held_problems = _renumbered(path, taken)
    names: dict[Target, str] = {}
    marks, condition_problems = _conditions(plan, path, taken)
    steps, step_problems = _steps(
        path, taken, contracts, names, spec.secret_bindings, marks=marks
    )
    unpinned = None if unnamed else Unpinned(spec_id, config.pixel_diff)
    assertions, check_problems = _assertions(
        plan, path, contracts, names, bool(taken), unpinned=unpinned
    )
    problems = [
        *plan_problems,
        *meaning_problems,
        *(
            f"finish names step {number}, which the attempt never took"
            for number in kept
            if number not in path.steps
        ),
        *step_problems,
        *held_problems,
        *condition_problems,
        *check_problems,
    ]
    if problems:
        raise CompileError(problems) from None
    script = CompiledScript(
        schema_version=1,
        spec_id=spec_id,
        spec_hash=spec.spec_hash,
        compiled_at=by.at,
        compiled_by=CompiledBy(
            mode="explore",
            models=dict(by.models),
            price_map=by.price_map,
            subject_contracts=contracts_fingerprint(config, spec_id),
        ),
        confirmed=False,
        browser=effective_browser(spec, config),
        coverage=Coverage(
            plan_hash=plan_hash(plan),
            expectations=tuple(
                ExpectationCoverage(
                    expect_index=planned.expect_index,
                    subject=planned.subject,
                    claim=planned.claim,
                    assertions=tuple(
                        a.id
                        for a in assertions
                        if a.expect_index == planned.expect_index
                    ),
                )
                for planned in plan.expectations
            ),
            requires=plan.requires,
        ),
        targets={name: target for target, name in names.items()},
        probe_baselines={},
        steps=tuple(steps),
        assertions=tuple(assertions),
    )
    problems = [
        *(() if _loads(script, config) else (_LOADER,)),
        *contract_problems(script, config),
    ]
    if problems:
        raise CompileError(problems) from None
    return script
