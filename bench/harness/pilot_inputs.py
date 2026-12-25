"""The selected pilots' inputs, each admitted before any of them is used
(ADR-0023, #51). Manifest answers never enter."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import NamedTuple

from aqa_core.compiled import CompiledScript
from aqa_core.config import ProjectConfig
from aqa_core.project import (
    Project,
    SpecError,
    load_compiled,
    load_project,
    start_origin,
)
from aqa_core.schema import parse_origin
from aqa_core.spec import Spec
from aqa_runner.admission import Mode, admitted
from aqa_runner.bound_secrets import MissingSecretError, SecretLoggedError


class UnusableSecretError(ValueError):
    """`<source>: unusable test secret`: a referenced test secret is unset,
    too short or unencodable, protocol logging is on, or a bound value is in
    another variable (API.md §7's 12)."""


@dataclass(frozen=True)
class PilotInput:
    """One selected pilot, admitted for replay."""

    spec: Spec
    config: ProjectConfig
    script: CompiledScript
    start: str


class _Origins(NamedTuple):
    """The origin a run may reach, and the one its config's base_url must be."""

    start: str
    base: str


def load_pilots(
    qa_root: Path,
    compiled_dir: Path,
    selected_ids: Sequence[str],
    *,
    origin: str,
    base_origin: str | None = None,
) -> tuple[PilotInput, ...]:
    """The pilots that `admit_pilots` admits of the project in `qa_root`. One
    that doesn't load is a ValueError naming `qa_root`, never the problem's
    text."""
    project = _quietly(partial(load_project, qa_root), OSError, SpecError)
    if project is None:
        raise ValueError(f"{qa_root}: invalid pilot input")
    return admit_pilots(
        project, compiled_dir, selected_ids, origin=origin, base_origin=base_origin
    )


def admit_pilots(
    project: Project,
    compiled_dir: Path,
    selected_ids: Sequence[str],
    *,
    origin: str,
    base_origin: str | None = None,
    mode: Mode = "strict",
) -> tuple[PilotInput, ...]:
    """Every selected pilot of `project`, or every pilot by ID when none is
    selected, each from `<compiled_dir>/<id>.json` and admitted to run on
    `origin` alone from a base_url that is `base_origin` (`validate_pilot`),
    under `mode`'s admission.
    The project isn't read again: each pilot has `project`'s own config.
    Unless all are admitted, raises ValueError naming the project's root or
    the script's path and a fixed category, never the problem's text; an
    unusable test secret only once no selected input has another problem, so
    the exit code doesn't depend on their order."""
    ids = tuple(selected_ids) or tuple(sorted(project.specs))
    if not ids or len(set(ids)) < len(ids) or not set(ids) <= project.specs.keys():
        raise ValueError(f"{project.root}: invalid selection")
    root = compiled_dir.resolve()
    origins = _Origins(origin, origin if base_origin is None else base_origin)
    pilots: list[PilotInput] = []
    unusable: UnusableSecretError | None = None
    for spec_id in ids:
        source = compiled_dir / f"{spec_id}.json"
        # Read where the check looked, so a link can't lead outside the root.
        path = source.resolve()
        script = (
            _quietly(partial(load_compiled, path, project.config), OSError, SpecError)
            if path.is_relative_to(root)
            else None
        )
        if script is None:
            raise ValueError(f"{source}: invalid compiled input")
        spec, config = project.specs[spec_id], project.config
        try:
            pilots.append(_validated(spec, config, script, source, origins, mode=mode))
        except UnusableSecretError as error:
            unusable = unusable or error
    if unusable is not None:
        raise unusable
    return tuple(pilots)


def validate_pilot(
    spec: Spec,
    config: ProjectConfig,
    script: CompiledScript,
    *,
    source: Path,
    origin: str,
    base_origin: str | None = None,
) -> PilotInput:
    """`script`, already read strictly, admitted for `spec`: covering each of
    its expectations, reset by a valid hook when a step has side effects, and
    admitted as replay admits it (`aqa_runner.admission.admitted`): compiled
    from the spec as it is now, agreeing with the project's subject
    contracts, runnable by the executor, spelling no bound value where the
    run would use it, and with every test secret the spec references bound
    for this run; values are read to check, never kept. The run starts at
    `origin`, the app's stack, and may reach it alone: base_url must be
    `base_origin`, by default `origin`, compared as origins, and neither the
    spec nor the config may add another.
    Otherwise raises ValueError naming `source` and a fixed category,
    checking the test secrets last (UnusableSecretError, the environment's)."""
    origins = _Origins(origin, origin if base_origin is None else base_origin)
    return _validated(spec, config, script, source, origins, mode="strict")


def _validated(
    spec: Spec,
    config: ProjectConfig,
    script: CompiledScript,
    source: Path,
    origins: _Origins,
    *,
    mode: Mode,
) -> PilotInput:
    """`validate_pilot`, under `mode`'s admission."""
    prepare = partial(_prepare, spec, config, script, origins.start, mode=mode)
    prepared = _quietly(prepare, SpecError)
    if prepared is None or not _covered(spec, script):
        raise ValueError(f"{source}: invalid pilot input")
    base, start, usable = prepared
    if base != parse_origin(origins.base):
        raise ValueError(f"{source}: base_url is not the stack's origin")
    if (
        spec.frontmatter.allowed_origins
        or config.egress.private_origins
        or config.egress.subresource_hosts
    ):
        raise ValueError(f"{source}: declares an origin beyond the stack's")
    if not usable:
        raise UnusableSecretError(f"{source}: unusable test secret")
    return PilotInput(spec, config, script, start)


def _quietly[T](read: Callable[[], T], *errors: type[Exception]) -> T | None:
    """What `read` returns, or None when it raises one of `errors`. The error
    is dropped here, so a refusal raised later carries neither its text nor
    the error itself on `__context__`, where it could hold a secret value."""
    try:
        return read()
    except errors:
        return None


def _prepare(
    spec: Spec,
    config: ProjectConfig,
    script: CompiledScript,
    origin: str,
    *,
    mode: Mode,
) -> tuple[str, str, bool]:
    """The project's base_url, the run's start origin, `origin` as replay's
    `--url` gives it, and whether each test secret the spec references binds
    for that start once replay admits `script` (`_secrets_bind`)."""
    base, start = start_origin(None, config), start_origin(origin, config)
    return base, start, _secrets_bind(spec, config, script, start, mode=mode)


def _secrets_bind(
    spec: Spec, config: ProjectConfig, script: CompiledScript, start: str, *, mode: Mode
) -> bool:
    """Whether each test secret `spec` references binds for a run from
    `start`, once the executor admits `script` as `mode`'s replay does, before
    anything is opened (`aqa_runner.admission.admitted`, #239). Anything else
    it refuses is a SpecError, a binding the run doesn't allow included. A
    value with surrogates fails to encode with a UnicodeEncodeError holding
    it, so the binding's errors are dropped; any other ValueError is a
    defect and propagates."""
    environment = (MissingSecretError, SecretLoggedError, UnicodeEncodeError)
    bound = _quietly(
        partial(admitted, script, spec, config, start, mode=mode), *environment
    )
    return bound is not None


def _covered(spec: Spec, script: CompiledScript) -> bool:
    """Whether `script` names `spec`, lists each expectation once, in order,
    with exactly the assertions that name it, realizes every required
    condition, and declares a reset hook if a step has side effects, since
    the command repeats every script. Replay's admission checks none of
    these (`_secrets_bind`)."""
    frontmatter = spec.frontmatter
    expect = range(len(frontmatter.expect))
    rows = script.coverage.expectations
    listed = [set(row.assertions) for row in rows]
    named = [{a.id for a in script.assertions if a.expect_index == i} for i in expect]
    satisfied = {name for step in script.steps for name in step.satisfies}
    return (
        script.spec_id == frontmatter.id
        and [row.expect_index for row in rows] == list(expect)
        and listed == named
        and {condition.id for condition in script.coverage.requires} <= satisfied
        and (
            frontmatter.preconditions.reset is not None
            or not any(step.side_effect for step in script.steps)
        )
    )
