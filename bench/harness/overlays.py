"""An overlay: one ablation configuration, laid over an app's project config in memory
for one dev run (#393; ADR-0007's amendment on overlays, bench/README.md, *Overlays*).
Six change a heal, for `run.py`, and two the verifier's model, for `verified.py` (#485).

Each is a committed file, a piece of `qa/config.yaml` that sets nothing outside `KEYS`.
Its name is judged before it becomes a path, so no path that was typed is ever read. A
refusal is a ValueError that names a file or a key, never what was typed or held."""

from collections.abc import Iterable, Mapping
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Final, NamedTuple, TypedDict, cast, get_args

from aqa_core import strict_yaml
from aqa_core.config import ModelRole, ModelRoleName, Perception, ProjectConfig
from aqa_core.model_roles import DEFAULT_MODEL, RoleError, resolve_roles
from aqa_core.price_map import vendored
from aqa_core.schema import AtLeastOne, NonEmpty
from aqa_core.unlinked import Unread, read_below
from pydantic import TypeAdapter
from scoring import Mode

NAMES: Final = (
    "healer-haiku",
    "healer-opus",
    "tree-only",
    "verifier-haiku",
    "verifier-opus",
    "vision-fallback-haiku",
    "vision-fallback-opus",
    "vision-only",
)
# The roles a healer may call, by how it sees the page (`Healing.roles`).
ROLES: Final[Mapping[Perception, tuple[ModelRoleName, ...]]] = {
    "tree_only": ("healer",),
    "vision_only": ("vision_fallback",),
    "hybrid": ("healer", "vision_fallback"),
}

# All that an overlay may set: the config's own dotted keys, and the config's own types.
# `Values` is what one for a heal may, and `VerifierValues` one for a verified run.
_Heals = TypedDict(
    "_Heals",
    {
        "heal.perception": Perception,
        "roles.healer.model": NonEmpty,
        "roles.vision_fallback.model": NonEmpty,
    },
    total=False,
)
_Verifies = TypedDict("_Verifies", {"roles.verifier.model": NonEmpty}, total=False)


class _Listed(_Heals, _Verifies, total=False):
    """Every key of the closed list."""


type Values = Annotated[_Heals, AtLeastOne]
type VerifierValues = Annotated[_Verifies, AtLeastOne]
type _Every = Annotated[_Listed, AtLeastOne]
KEYS: Final = tuple(_Listed.__annotations__)
_SHAPE: Final = TypeAdapter[_Every](_Every)
_KEY_AT: Final = {tuple(key.split(".")): key for key in KEYS}


class Overlay(NamedTuple):
    """`hash` is of the file's bytes, the same ones that `values` was read from."""

    name: str
    values: _Every
    hash: str


def place(name: str) -> str:
    """The file of the overlay `name`, below the repository's root."""
    return f"bench/overlays/{name}.yaml"


def read(root: Path, name: str) -> Overlay:
    """The overlay `name`, its file read once and through no link."""
    if name not in NAMES:
        raise ValueError(f"--overlay: not one of {', '.join(NAMES)}")
    raw = read_below(root.resolve(), place(name))
    if raw is Unread.ABSENT or raw is Unread.BROKEN:
        raise ValueError(f"{place(name)}: can't be read as a plain file")
    return parsed(name, raw)


def parsed(name: str, raw: bytes) -> Overlay:
    """The overlay that `raw`, the bytes of the file of `name`, spells."""
    try:
        leaves = _leaves(strict_yaml.parse(raw.decode()))
        values = _SHAPE.validate_python(
            {_KEY_AT[path]: value for path, value in leaves.items()}
        )
    except (ValueError, LookupError):
        values = None
    # Raised outside the handler, so the error that quotes the file isn't kept.
    if values is None:
        raise ValueError(
            f"{place(name)}: not an overlay: it sets one or more of "
            f"{', '.join(KEYS[:-1])} and {KEYS[-1]}, each to a value the config takes, "
            "and nothing else"
        )
    return Overlay(name, values, f"sha256:{sha256(raw).hexdigest()}")


def _leaves(found: object, path: tuple[str, ...] = ()) -> dict[tuple[str, ...], object]:
    """Each value in `found` that no key leads further from, by the keys to it."""
    if not isinstance(found, dict) or not found:
        return {path: found}
    leaves: dict[tuple[str, ...], object] = {}
    for key, value in found.items():
        leaves |= _leaves(value, (*path, key))
    return leaves


def laid(
    config: ProjectConfig, overlay: Overlay, split: str, mode: Mode = "run"
) -> ProjectConfig:
    """`config` with the values of `overlay` in place of its own, and nothing else
    changed. Only the dev split takes one, and each of its values has to count in a run
    of `mode`."""
    at = place(overlay.name)
    if split != "dev":
        raise ValueError(f"{at}: only for the dev split")
    values = cast(Mapping[str, str], overlay.values)
    roles = dict(config.roles)
    for role in get_args(ModelRoleName):
        if (model := values.get(_model_key(role))) is not None:
            own = roles.get(role, ModelRole())
            roles[role] = own.model_copy(update={"model": model})
    perception = values.get("heal.perception", config.heal.perception)
    heal = config.heal.model_copy(update={"perception": perception})
    effective = config.model_copy(update={"roles": roles, "heal": heal})
    unusable = _unusable(effective)
    before = _set_by(config, get_args(ModelRoleName))
    if mode == "run":
        called = set(_set_by(effective, ROLES[effective.heal.perception]))
        uncalled = "no heal calls this role under the run's heal.perception"
    else:
        called = {_model_key("verifier")}
        uncalled = "a verified replay calls the verifier alone, so this changes nothing"
    for wrong, what in (
        (unusable, "not a model that this role can use"),
        (
            {key for key, value in values.items() if value == before[key]},
            "the app's config has this already, so it changes nothing",
        ),
        (values.keys() - called, uncalled),
    ):
        for key in values:
            if key in wrong:
                raise ValueError(f"{at}: {key}: {what}")
    return effective


def held(perception: str, models: Mapping[str, str]) -> dict[str, str]:
    """The value of each key in a run that saw the page by `perception` and could call
    `models`, one for each role."""
    named = {_model_key(role): model for role, model in models.items()}
    return {"heal.perception": perception, **named}


def _model_key(role: str) -> str:
    return f"roles.{role}.model"


def _set_by(config: ProjectConfig, roles: Iterable[ModelRoleName]) -> dict[str, str]:
    """The value that `config` gives each key, as far as `roles` go: a role that it
    doesn't set has the default model."""
    models: dict[str, str] = {
        role: config.roles.get(role, ModelRole()).model or DEFAULT_MODEL
        for role in roles
    }
    return held(config.heal.perception, models)


def _unusable(config: ProjectConfig) -> set[str]:
    """The keys that `resolve_roles` refuses."""
    try:
        resolve_roles(config, vendored())
    except RoleError as error:
        return {key for key, _ in error.problems}
    return set()
