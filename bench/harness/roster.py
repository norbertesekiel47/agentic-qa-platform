"""The benchmark's case roster, ``bench/roster.v1.json``: every case's ID,
category, family, split and plant idea, fixed before planting (ADR-0022's
2026-12-10 amendment, D2; the counts are ADR-0015's, D1).

People write the rows; ``--assign`` writes the splits, from a draw that only
the seed, the families and the categories decide, and the spec lists that
follow from them. The seed is the randomness of a drand round that the roster
names before the round exists, so nobody can choose it. The check draws again
and compares byte for byte, then holds the manifest's cases to the roster.

Run: uv run python bench/harness/roster.py [--root DIR] [--assign]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal, NamedTuple

import manifest
from aqa_core.schema import ListOf, StrictModel
from manifest import CASE_ID, CATEGORIES, DRIFT, NAME, VIOLATED, _reject_duplicates
from pydantic import Field, StringConstraints, ValidationError

ROSTER = Path("bench/roster.v1.json")
SPLIT_HASH = Path("bench/roster.v1.split.sha256")

BUGS_PER_CATEGORY = 10
# The dev split's cases, the pilot's included; the rest are the test split's.
DEV = {"bug": 20, "benign": 6}
TEN_STEPS = 10
# drand's quicknet chain, whose rounds are public, on a schedule, and unknown to
# anyone before their time: https://docs.drand.love. These are its /info values.
QUICKNET = "52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971"
QUICKNET_GENESIS = 1692803367
QUICKNET_PERIOD = 3
PILOT = "pilot"


class Batch(NamedTuple):
    """What one authoring batch plants and writes (issues #381 to #388)."""

    app: str
    bugs: int
    benign: int
    specs: int


BATCHES = {
    PILOT: Batch("conduit", 5, 2, 5),
    "#381": Batch("conduit", 7, 2, 3),
    "#382": Batch("conduit", 7, 2, 3),
    "#383": Batch("conduit", 6, 2, 2),
    "#384": Batch("medusa", 7, 3, 4),
    "#385": Batch("medusa", 7, 2, 3),
    "#386": Batch("medusa", 7, 2, 4),
    "#387": Batch("medusa", 7, 3, 3),
    "#388": Batch("medusa", 7, 2, 3),
}
APPS = ("conduit", "medusa")
# The pilot is already planted, so the first batch writes its twin specs.
PILOT_TWINS = "#381"

type App = Literal["conduit", "medusa"]
type Split = Literal["dev", "test"]
type Category = Annotated[
    str, StringConstraints(pattern=rf"^(?:{'|'.join(CATEGORIES)})$")
]
type Line = Annotated[str, StringConstraints(pattern=r"^\S(?:[^\n]*\S)?$")]
type Name = Annotated[str, StringConstraints(pattern=rf"^{NAME.pattern}$")]
type Hex = Annotated[str, StringConstraints(pattern=r"^(?:[0-9a-f]{2})+$")]


class Beacon(StrictModel):
    """The drand round whose randomness seeds the draw. `signature` and
    `randomness` are copied from its URL once the round is published."""

    chain_hash: Hex
    round: Annotated[int, Field(gt=0)]
    time: Line
    url: Line
    signature: Hex | None = None
    randomness: Hex | None = None


class Spec(StrictModel):
    batch: str
    planned_steps: Annotated[int, Field(gt=0)]
    flow: Line
    needs: Line | None = None


class Case(StrictModel):
    app: App
    kind: Literal["bug", "benign"]
    category: Category | None = None
    family: Name
    split: Split | None = None
    batch: str
    specs: Annotated[ListOf[Name], Field(min_length=1)]
    idea: Line
    plant: Annotated[ListOf[Line], Field(min_length=1)]
    note: Line | None = None


class Twin(StrictModel):
    """A `visual: model` copy of a spec that dev visual cases target
    (ADR-0007's 2026-12-10 amendment, D4). The 30 specs don't count it."""

    id: Name
    app: App
    twin_of: Name
    cases: ListOf[str]
    batch: str


class Roster(StrictModel):
    """`ten_step_specs`, `mixed_specs`, `twin_specs` and every case's `split`
    are written by `--assign`. A mixed spec carries cases from both splits."""

    schema_version: Literal[1]
    beacon: Beacon
    ten_step_specs: dict[App, ListOf[Name]]
    mixed_specs: dict[App, ListOf[Name]]
    twin_specs: ListOf[Twin]
    specs: dict[App, dict[Name, Spec]]
    cases: dict[str, Case]


class RosterError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("\n".join(errors))
        self.errors = errors


def parse(text: str) -> Roster:
    try:
        data = json.loads(text, object_pairs_hook=_reject_duplicates)
    except json.JSONDecodeError as error:
        raise RosterError([f"{ROSTER} is not valid JSON: {error}"]) from None
    except ValueError as error:
        raise RosterError([f"{ROSTER}: duplicate key '{error}'"]) from None
    try:
        return Roster.model_validate(data)
    except ValidationError as error:
        raise RosterError(
            [
                f"{ROSTER}: {'.'.join(str(part) for part in e['loc'])}: {e['msg']}"
                for e in error.errors()
            ]
        ) from None


def _read(root: Path) -> str:
    path = root / ROSTER
    if not path.is_file():
        raise RosterError([f"missing {ROSTER}"])
    return path.read_text()


# The rows, before any split.


def _beacon_problems(beacon: Beacon) -> list[str]:
    due = datetime.fromtimestamp(
        QUICKNET_GENESIS + (beacon.round - 1) * QUICKNET_PERIOD, UTC
    )
    time = due.strftime("%Y-%m-%dT%H:%M:%SZ")
    url = f"https://api.drand.sh/{QUICKNET}/public/{beacon.round}"
    problems = [
        f"beacon: round {beacon.round}'s {field} is {actual}, not {given}"
        for field, given, actual in (
            ("chain", beacon.chain_hash, QUICKNET),
            ("time", beacon.time, time),
            ("url", beacon.url, url),
        )
        if given != actual
    ]
    # drand derives a round's randomness from its signature this way.
    signature = bytes.fromhex(beacon.signature or "")
    derived = hashlib.sha256(signature).hexdigest() if signature else None
    if beacon.randomness != derived:
        problems.append("beacon: the randomness isn't the sha256 of the signature")
    return problems


def _case_problems(case_id: str, case: Case, roster: Roster) -> list[str]:
    match = CASE_ID.fullmatch(case_id)
    if match is None:
        return [f"case ID '{case_id}' must look like <app>-<bug|benign>-NNN"]
    problems = []
    if (case.app, case.kind) != (match["app"], match["kind"]):
        problems.append(
            f"{case_id}: its ID says {match['app']} and {match['kind']}, "
            f"its row {case.app} and {case.kind}"
        )
    if (case.kind == "bug") != (case.category is not None):
        problems.append(f"{case_id}: a bug has a category, a benign case has none")
    if not case.family.startswith(f"{case.app}-"):
        problems.append(
            f"{case_id}: family '{case.family}' must look like {case.app}-<name>"
        )
    batch = BATCHES.get(case.batch)
    if batch is None:
        problems.append(f"{case_id}: no batch '{case.batch}'")
    elif batch.app != case.app:
        problems.append(f"{case_id}: {case.batch} is a {batch.app} batch")
    specs = roster.specs.get(case.app, {})
    problems.extend(
        f"{case_id}: spec '{spec}' isn't in the roster"
        for spec in case.specs
        if spec not in specs
    )
    if case.batch not in {specs[spec].batch for spec in case.specs if spec in specs}:
        problems.append(f"{case_id}: targets no spec of its own batch, {case.batch}")
    return problems


def _count_problems(roster: Roster) -> list[str]:
    cases = Counter((case.batch, case.kind) for case in roster.cases.values())
    specs = Counter(
        (str(app), spec.batch)
        for app, rows in roster.specs.items()
        for spec in rows.values()
    )
    problems = []
    for name, batch in BATCHES.items():
        counts = Batch(
            batch.app,
            cases[name, "bug"],
            cases[name, "benign"],
            specs[batch.app, name],
        )
        if counts != batch:
            problems.append(
                f"{name} has {counts.bugs} bugs, {counts.benign} benign cases and "
                f"{counts.specs} specs, not {batch.bugs}, {batch.benign} and {batch.specs}"
            )
    categories = Counter(case.category for case in roster.cases.values())
    problems.extend(
        f"{category} has {categories[category]} bugs, not {BUGS_PER_CATEGORY}"
        for category in CATEGORIES
        if categories[category] != BUGS_PER_CATEGORY
    )
    return problems


def row_problems(roster: Roster) -> list[str]:
    """What's wrong with the rows people write, the splits aside."""
    problems = [
        problem
        for case_id, case in roster.cases.items()
        for problem in _case_problems(case_id, case, roster)
    ]
    return _beacon_problems(roster.beacon) + problems + _count_problems(roster)


# The draw.


def _seeded(seed: str, names: Sequence[str]) -> list[str]:
    """`names` in the order of the sha256 of `<seed>:<name>`, which no Python
    release or order of the rows changes."""
    return sorted(
        names, key=lambda name: hashlib.sha256(f"{seed}:{name}".encode()).hexdigest()
    )


def _fill(
    order: list[str], families: Mapping[str, Counter[str]], quota: Counter[str]
) -> frozenset[str] | None:
    if not quota.total():
        return frozenset()
    supply = sum((families[family] for family in order), Counter[str]())
    if not quota <= supply:
        return None
    first, rest = order[0], order[1:]
    if families[first] <= quota:
        filled = _fill(rest, families, quota - families[first])
        if filled is not None:
            return filled | {first}
    return _fill(rest, families, quota)


def draw(
    seed: str, families: Mapping[str, Counter[str]], quota: Counter[str]
) -> frozenset[str] | None:
    """The families that fill `quota` exactly, each taken whole, or None when
    no set of whole families does. `families` gives each family's cases per
    stratum. In the seeded order, a family is taken when it fits and the
    families after it can still fill the rest."""
    return _fill(_seeded(seed, list(families)), families, quota)


def _stratum(case: Case) -> str:
    return case.category or case.kind


def _dev_quota(seed: str) -> Counter[str]:
    """Dev's cases per stratum. Six categories share 20 bugs, so each gets
    three and the first two in the seeded order get a fourth."""
    each, more = divmod(DEV["bug"], len(CATEGORIES))
    extra = _seeded(seed, CATEGORIES)[:more]
    quota = Counter({category: each + (category in extra) for category in CATEGORIES})
    quota["benign"] = DEV["benign"]
    return quota


def dev_families(roster: Roster) -> frozenset[str]:
    """The dev split's families: the pilot's, which are planted and stay in
    dev, and the ones drawn to fill the rest of dev's quota."""
    families: dict[str, Counter[str]] = {}
    for case in roster.cases.values():
        families.setdefault(case.family, Counter())[_stratum(case)] += 1
    pilot = {case.family for case in roster.cases.values() if case.batch == PILOT}
    seed = roster.beacon.randomness
    if seed is None:
        raise RosterError([f"no draw yet: round {roster.beacon.round} isn't recorded"])
    quota = _dev_quota(seed)
    quota.subtract(sum((families.pop(family) for family in pilot), Counter[str]()))
    drawn = draw(seed, families, quota) if min(quota.values()) >= 0 else None
    if drawn is None:
        raise RosterError(
            [f"no draw of whole families fills dev's {dict(_dev_quota(seed))}"]
        )
    return drawn | pilot


# What --assign writes.


def _mixed(roster: Roster, cases: Mapping[str, Case], app: App) -> tuple[str, ...]:
    splits: dict[str, set[str | None]] = {}
    for case in cases.values():
        if case.app == app:
            for spec in case.specs:
                splits.setdefault(spec, set()).add(case.split)
    return tuple(spec for spec in roster.specs[app] if len(splits.get(spec, ())) > 1)


def _twins(roster: Roster, cases: Mapping[str, Case]) -> tuple[Twin, ...]:
    targets: dict[tuple[App, str], list[str]] = {}
    for case_id, case in cases.items():
        if (case.split, case.category) == ("dev", "visual"):
            for spec in case.specs:
                targets.setdefault((case.app, spec), []).append(case_id)
    twins = []
    for (app, spec), ids in targets.items():
        batch = roster.specs[app][spec].batch
        twins.append(
            Twin(
                id=f"{spec}-model",
                app=app,
                twin_of=spec,
                cases=tuple(ids),
                batch=PILOT_TWINS if batch == PILOT else batch,
            )
        )
    return tuple(twins)


def assigned(roster: Roster) -> Roster:
    """`roster` with the splits its seed draws, and the spec lists its rows
    give. Raises RosterError when no draw fills the dev split."""
    dev = dev_families(roster)
    cases = {
        case_id: case.model_copy(
            update={"split": "dev" if case.family in dev else "test"}
        )
        for case_id, case in roster.cases.items()
    }
    ten_steps = {
        app: tuple(
            name for name, spec in rows.items() if spec.planned_steps >= TEN_STEPS
        )
        for app, rows in roster.specs.items()
    }
    return roster.model_copy(
        update={
            "cases": cases,
            "ten_step_specs": ten_steps,
            "mixed_specs": {app: _mixed(roster, cases, app) for app in roster.specs},
            "twin_specs": _twins(roster, cases),
        }
    )


def render(roster: Roster) -> str:
    data = roster.model_dump(mode="json", exclude_none=True)
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def split_hash(roster: Roster) -> str:
    """The manifest's split hash, over the roster's cases: equal to the
    manifest's own once every case is planted (#389 compares them)."""
    return manifest.split_hash(roster.model_dump(mode="json"))


# The check.


def _split_problems(roster: Roster) -> list[str]:
    splits: dict[str, set[str]] = {}
    for case in roster.cases.values():
        splits.setdefault(case.family, set()).add(str(case.split))
    problems = [
        f"family '{family}' spans splits: {', '.join(sorted(found))}"
        for family, found in sorted(splits.items())
        if len(found) > 1
    ]
    dev = Counter(
        str(case.kind) for case in roster.cases.values() if case.split == "dev"
    )
    problems.extend(
        f"dev has {dev[kind]} {kind} cases, not {count}"
        for kind, count in DEV.items()
        if dev[kind] != count
    )
    return problems


def _draw_problems(roster: Roster, text: str) -> list[str]:
    try:
        expected = assigned(roster)
    except RosterError as error:
        return error.errors
    moved = [
        f"{case_id}: split is {case.split}, the draw says {expected.cases[case_id].split}"
        for case_id, case in roster.cases.items()
        if case.split != expected.cases[case_id].split
    ]
    if moved or text == render(expected):
        return moved
    message = (
        f"{ROSTER} isn't what --assign writes from it for round "
        f"{roster.beacon.round}, byte for byte"
    )
    return [message]


def _hash_problems(roster: Roster, root: Path) -> list[str]:
    path = root / SPLIT_HASH
    if not path.is_file():
        return [f"missing {SPLIT_HASH}"]
    recorded, actual = path.read_text().strip(), split_hash(roster)
    if recorded == actual:
        return []
    message = (
        f"split assignment changed: {SPLIT_HASH} has {recorded[:12]}, the roster "
        f"hashes to {actual[:12]}. The splits and families were fixed before "
        "planting (ADR-0022, D2), so undo the change"
    )
    return [message]


def _case_disagreements(
    case: manifest.Case, row: Case, known: set[str], written: set[str]
) -> list[str]:
    where = case.id
    fields = (
        *((field, field) for field in ("app", "kind", "category", "family", "split")),
        ("summary", "idea"),
    )
    problems = [
        f"{where}: the manifest's {ours} is '{found}', the roster's {field} is '{planned}'"
        for ours, field in fields
        if (found := getattr(case, ours)) != (planned := getattr(row, field))
    ]
    verdicts = {entry.spec: entry.verdict for entry in case.expected}
    wanted = VIOLATED if row.kind == "bug" else DRIFT
    problems.extend(
        f"{where}: the roster targets '{spec}', so the manifest expects {wanted} there"
        for spec in row.specs
        if spec in written and verdicts.get(spec) != wanted
    )
    problems.extend(
        f"{where}: spec '{spec}' isn't in the roster"
        for spec in verdicts
        if spec not in known
    )
    return problems


def disagreements(
    roster: Roster, cases: Mapping[str, manifest.Case], written: Mapping[str, set[str]]
) -> list[str]:
    """Where the manifest's cases differ from their roster rows. `written`
    gives each app's spec files. A case may show in more of the roster's specs
    than the ones it targets. A case not planted yet isn't a disagreement, nor
    is a target spec not written yet."""
    problems = []
    for case_id, case in cases.items():
        row = roster.cases.get(case_id)
        if row is None:
            problems.append(f"{case_id}: the manifest has it, the roster doesn't")
            continue
        twins = {twin.id for twin in roster.twin_specs if twin.app == row.app}
        known = twins | set(roster.specs[row.app])
        problems += _case_disagreements(case, row, known, written[row.app])
    return problems


def written_specs(root: Path) -> dict[str, set[str]]:
    suffix = ".spec.md"
    return {
        app: {
            path.name.removesuffix(suffix)
            for path in (root / manifest.APPS / app / "qa").glob(f"*{suffix}")
        }
        for app in APPS
    }


def check(root: Path) -> list[str]:
    """Every problem with the committed roster, or an empty list."""
    try:
        text = _read(root)
        roster = parse(text)
        cases = manifest.load(root).cases
    except (RosterError, manifest.ManifestError) as error:
        return error.errors
    return [
        *row_problems(roster),
        *_split_problems(roster),
        *_draw_problems(roster, text),
        *_hash_problems(roster, root),
        *disagreements(roster, cases, written_specs(root)),
    ]


def load(root: Path = manifest.REPO_ROOT) -> Roster:
    """The committed roster; raises RosterError when its check fails."""
    problems = check(root)
    if problems:
        raise RosterError(problems)
    return parse(_read(root))


def assign(root: Path) -> None:
    """Write the drawn splits, the spec lists and the hash over the roster.
    Raises RosterError, having written nothing, when the rows are wrong or no
    draw fills the dev split."""
    roster = parse(_read(root))
    problems = row_problems(roster)
    if problems:
        raise RosterError(problems)
    roster = assigned(roster)
    (root / ROSTER).write_text(render(roster))
    (root / SPLIT_HASH).write_text(split_hash(roster) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The benchmark's case roster.")
    parser.add_argument(
        "--root", type=Path, default=manifest.REPO_ROOT, help="repository root"
    )
    parser.add_argument(
        "--assign",
        action="store_true",
        help=f"write the drawn splits, the spec lists and {SPLIT_HASH}",
    )
    args = parser.parse_args(argv)
    root: Path = args.root
    try:
        if args.assign:
            assign(root)
        roster = load(root)
    except RosterError as error:
        print("\n".join(error.errors), file=sys.stderr)
        return 1
    specs = sum(len(rows) for rows in roster.specs.values())
    print(
        f"{ROSTER}: OK, {len(roster.cases)} cases and {specs} specs, "
        f"split hash {split_hash(roster)[:12]}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
