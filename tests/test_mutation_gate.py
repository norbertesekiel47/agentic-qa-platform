"""The mutation gate: every mutant counts once, and one more survivor fails (#377).

`.github/scripts/mutation.py` runs mutmut on the test-first modules in shards, and adds
up their records against CONSTRAINTS.md's floor (ADR-0028's 2027-01-01 amendment on
#377). These tests run the script on records they plant, or with a fake `mutmut`; none
starts the real one, which `.github/workflows/mutation.yml` does.
"""

import json
import os
import runpy
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / ".github/scripts"
# The comment that keeps mutmut off a line, in two parts so that this file has none.
NO_MUTATE = "# pragma: " + "no mutate"

CORE = "packages/core/src/aqa_core/core.py"
SCRIPT = "bench/harness/script.py"
MAP = f"""\
from typing import NamedTuple


class Module(NamedTuple):
    path: str
    tests: tuple[str, ...]


MODULES = (Module({CORE!r}, ("test_core.py",)), Module({SCRIPT!r}, ("test_script.py",)))
"""
ROW = (
    "| Mutation score, test-first modules | ≥ {} of {} mutants killed | Every mutant "
    "| `a command` | Measured once |\n"
)


def run(
    root: Path, *args: str, path: str = os.environ["PATH"]
) -> subprocess.CompletedProcess[str]:
    """The script in `root`, outside this suite's own coverage run."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("COVERAGE_")}
    return subprocess.run(
        [sys.executable, ".github/scripts/mutation.py", *args],
        capture_output=True,
        text=True,
        cwd=root,
        env=env | {"PATH": path},
        timeout=60,
        check=False,
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A tree with the real script, a map of two modules and a floor of 3 in 5."""
    scripts = tmp_path / ".github/scripts"
    scripts.mkdir(parents=True)
    shutil.copy(SCRIPTS / "mutation.py", scripts)
    (scripts / "check_test_first.py").write_text(MAP)
    (tmp_path / "CONSTRAINTS.md").write_text(ROW.format(3, 5))
    return tmp_path


# --- the score -------------------------------------------------------------------

# Three of five killed: mutant 1 of each module is shard 1's, and the rest shard 2's.
CORE_MUTANTS = {"core.x_f__mutmut_1": "killed", "core.x_f__mutmut_2": "timeout"}
SCRIPT_MUTANTS = {
    "script.x_g__mutmut_1": "killed",
    "script.x_g__mutmut_2": "survived",
    "script.x_g__mutmut_3": "no tests",
}


def plant(
    root: Path,
    core: Mapping[str, str] = CORE_MUTANTS,
    script: Mapping[str, str] = SCRIPT_MUTANTS,
) -> None:
    """The records of two shards that found these outcomes, as CI downloads them."""
    for k, digits in ((1, "1"), (2, "234567890")):
        modules = [
            {
                "path": path,
                "digits": digits,
                "seconds": 1.5,
                "outcomes": {
                    name: outcome if name[-1] in digits else "not checked"
                    for name, outcome in mutants.items()
                },
                "problems": [],
            }
            for path, mutants in ((CORE, core), (SCRIPT, script))
        ]
        kept = root / f".scratch/mutation/records/mutation-{k}/{k}-of-2.json"
        kept.parent.mkdir(parents=True)
        kept.write_text(
            json.dumps({"commit": "c" * 40, "shard": f"{k}/2", "modules": modules})
        )


def edit(root: Path, k: int, **changes: Any) -> None:
    """Change shard `k`'s planted record."""
    [kept] = root.glob(f".scratch/mutation/records/*/{k}-of-2.json")
    kept.write_text(json.dumps(json.loads(kept.read_text()) | changes))


def modules_of(root: Path, k: int) -> list[dict[str, Any]]:
    [kept] = root.glob(f".scratch/mutation/records/*/{k}-of-2.json")
    modules: list[dict[str, Any]] = json.loads(kept.read_text())["modules"]
    return modules


def test_a_score_at_the_floor_passes_and_prints_every_module(root: Path) -> None:
    plant(root)

    result = run(root, "--score")

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        f"{CORE}: 2 of 2 killed (1 killed, 1 timeout)",
        f"{SCRIPT}: 1 of 3 killed (1 killed, 1 no tests, 1 survived)",
        "mutation score: 3 of 5 killed (2 killed, 1 no tests, 1 survived, 1 timeout)",
    ]


def test_a_score_above_the_floor_passes(root: Path) -> None:
    plant(root, script=SCRIPT_MUTANTS | {"script.x_g__mutmut_2": "killed"})

    assert run(root, "--score").returncode == 0


@pytest.mark.parametrize(
    ("script", "found"),
    [
        (SCRIPT_MUTANTS | {"script.x_g__mutmut_1": "survived"}, "2 of 5"),
        (SCRIPT_MUTANTS | {"script.x_g__mutmut_4": "survived"}, "3 of 6"),
    ],
    ids=["a-killed-one-survives", "a-new-one-survives"],
)
def test_one_more_survivor_fails(
    root: Path, script: dict[str, str], found: str
) -> None:
    plant(root, script=script)

    result = run(root, "--score")

    assert result.returncode == 1
    assert result.stderr == f"{found} is below the floor, 3 of 5\n"


def test_a_score_that_rounds_up_to_the_floor_fails(root: Path) -> None:
    # 60% against 60.0008%: the same to the hundredth.
    plant(root)
    (root / "CONSTRAINTS.md").write_text(ROW.format(30001, 50001))

    result = run(root, "--score")

    assert result.returncode == 1
    assert result.stderr == "3 of 5 is below the floor, 30001 of 50001\n"


@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        ("killed", 0),
        ("timeout", 0),
        ("survived", 1),
        ("no tests", 1),
        ("suspicious", 1),
    ],
)
def test_only_killed_and_timeout_count_as_killed(
    root: Path, outcome: str, code: int
) -> None:
    plant(root, script=SCRIPT_MUTANTS | {"script.x_g__mutmut_1": outcome})

    assert run(root, "--score").returncode == code


def without_shard_2(root: Path) -> None:
    shutil.rmtree(root / ".scratch/mutation/records/mutation-2")


def without_the_script(root: Path) -> None:
    for k in (1, 2):
        edit(root, k, modules=modules_of(root, k)[:1])


def without_the_scripts_mutants(root: Path) -> None:
    for k in (1, 2):
        core, script = modules_of(root, k)
        edit(root, k, modules=[core, script | {"outcomes": {}}])


def with_a_mutant_in_both(root: Path) -> None:
    edit(root, 2, modules=[modules_of(root, 1)[0], *modules_of(root, 2)])


def with_an_unchecked_mutant(root: Path) -> None:
    core, script = modules_of(root, 2)
    left = script["outcomes"] | {"script.x_g__mutmut_2": "not checked"}
    edit(root, 2, modules=[core, script | {"outcomes": left}])


def with_a_segfault(root: Path) -> None:
    core, script = modules_of(root, 2)
    crashed = script["outcomes"] | {"script.x_g__mutmut_2": "segfault"}
    edit(root, 2, modules=[core, script | {"outcomes": crashed}])


def with_two_commits(root: Path) -> None:
    edit(root, 2, commit="d" * 40)


def with_a_failed_shard(root: Path) -> None:
    core, script = modules_of(root, 2)
    edit(root, 2, modules=[core, script | {"problems": ["its tests fail"]}])


def without_a_floor(root: Path) -> None:
    planned = "| Mutation testing | Chosen then | M3 |\n"
    (root / "CONSTRAINTS.md").write_text(planned)


@pytest.mark.parametrize(
    ("damage", "named"),
    [
        (without_shard_2, "0 records for shard 2/2"),
        (without_the_script, f"{SCRIPT}: in no record"),
        (without_the_scripts_mutants, f"{SCRIPT}: no mutants"),
        (with_a_mutant_in_both, "core.x_f__mutmut_1: judged 2 times"),
        (with_an_unchecked_mutant, "script.x_g__mutmut_2: not checked"),
        (with_a_segfault, "script.x_g__mutmut_2: segfault"),
        (with_two_commits, "the records are of 2 commits"),
        (with_a_failed_shard, f"shard 2/2 failed: {SCRIPT}: its tests fail"),
        (without_a_floor, "CONSTRAINTS.md has no row"),
    ],
    ids=lambda case: getattr(case, "__name__", None),
)
def test_what_is_missing_fails_by_name_after_the_score(
    root: Path, damage: Any, named: str
) -> None:
    plant(root)
    damage(root)

    result = run(root, "--score")

    assert result.returncode == 1
    assert named in result.stderr
    assert "mutation score: " in result.stdout


def test_no_records_fail(root: Path) -> None:
    result = run(root, "--score")

    assert result.returncode == 1
    assert "no records" in result.stderr


# --- the shards ------------------------------------------------------------------


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The real script's names, with the real map."""
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.chdir(REPO)
    return runpy.run_path(str(SCRIPTS / "mutation.py"))


@pytest.mark.parametrize("count", [1, 7, 24])
@pytest.mark.parametrize("size", [None, 1], ids=["every-module", "one-module"])
def test_every_mutant_is_in_exactly_one_shard(
    gate: dict[str, Any], count: int, size: int | None
) -> None:
    modules: Sequence[Any] = gate["MODULES"][:size]

    shards: list[dict[str, str]] = gate["split"](modules, count)

    units = Counter(
        (path, digit)
        for shard in shards
        for path, digits in shard.items()
        for digit in digits
    )
    assert len(shards) == count
    assert units == Counter((m.path, digit) for m in modules for digit in "0123456789")


def test_two_units_that_fill_a_shard_each_never_meet_in_one(
    gate: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A tenth of `heavy` is 0.95 of an equal share, so cuts at each twelfth of the
    # whole put two in one shard, which then takes twice as long as the others.
    seconds = {"test_light.py": 80_000, "test_heavy.py": 300_000}
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github/shard-durations.json").write_text(json.dumps(seconds))
    for name in ("light.py", "heavy.py"):
        (tmp_path / name).write_text("x = 1\n")
    monkeypatch.chdir(tmp_path)
    map_type = type(gate["MODULES"][0])
    modules = [
        map_type(name, ("an entry",), (f"test_{name}",))
        for name in ("light.py", "heavy.py")
    ]

    shards: list[dict[str, str]] = gate["split"](modules, 12)

    assert max(len(shard.get("heavy.py", "")) for shard in shards) == 1


def test_no_test_first_module_hides_a_line_from_mutmut(gate: dict[str, Any]) -> None:
    assert [at for m in gate["MODULES"] for at in gate["exempted"](m.path)] == []


# Makes three mutants of the one module of the directory it runs in, and kills those the
# pattern asks for. Like mutmut, it writes the mutated module to the clone, and fails
# when that one is newer or when no mutant matches. `sick` in the module fails its tests.
FAKE_MUTMUT = f"""#!{sys.executable}
import configparser
import fnmatch
import sys
from pathlib import Path

config = configparser.ConfigParser()
config.read("setup.cfg")
source = Path(config["mutmut"]["source_paths"])
target = Path(config["mutmut"]["mutants_dir"]) / source
names = [f"{{source.stem}}.x_f__mutmut_{{number}}" for number in (1, 2, 11)]
killed = Path("killed")
if sys.argv[1] == "run":
    if source.stat().st_mtime < target.stat().st_mtime:
        sys.exit("the clone's module is newer")
    if "sick" in source.read_text():
        sys.exit("1 failed")
    target.write_text("mutated\\n")
    killed.write_text("\\n".join(fnmatch.filter(names, sys.argv[-1])))
    sys.exit(None if killed.read_text() else "nothing matches")
done = killed.read_text().split() if killed.exists() else []
for name in names:
    print(f"    {{name}}: {{'killed' if name in done else 'not checked'}}")
"""


@pytest.fixture
def checkout(root: Path) -> Path:
    """`root` as a repository whose two modules are committed, with a fake mutmut."""
    for path in (CORE, SCRIPT):
        (root / path).parent.mkdir(parents=True)
        (root / path).write_text("def f() -> int:\n    return 1\n")
    (root / ".gitignore").write_text(".scratch/\n__pycache__/\nbin/\n")
    (root / ".github/shard-durations.json").write_text('{"test_core.py": 2.0}')
    (root / "bin").mkdir()
    (root / "bin/mutmut").write_text(FAKE_MUTMUT)
    (root / "bin/mutmut").chmod(0o755)
    git(root, "init", "--quiet")
    commit(root)
    return root


def git(root: Path, *args: str) -> str:
    who = ("-c", "user.name=fake", "-c", "user.email=fake@example.invalid")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.check_output(["git", *who, *args], cwd=root, env=env, text=True)


def commit(root: Path) -> None:
    git(root, "add", ".")
    git(root, "commit", "--quiet", "-m", "fake")


def judge(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return run(root, *args, path=f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}")


def records(root: Path) -> dict[str, Any]:
    found = (root / ".scratch/mutation/records").glob("*.json")
    return {path.name: json.loads(path.read_text()) for path in found}


def test_shards_judge_every_mutant_for_the_score(checkout: Path) -> None:
    (checkout / "CONSTRAINTS.md").write_text(ROW.format(6, 6))

    shards = [judge(checkout, "--shard", f"{k}/3") for k in (1, 2, 3)]
    score = judge(checkout, "--score")

    assert [shard.returncode for shard in shards] == [0, 0, 0], shards
    assert score.returncode == 0, score.stderr
    assert "mutation score: 6 of 6 killed (6 killed)" in score.stdout
    head = git(checkout, "rev-parse", "HEAD").strip()
    assert {record["commit"] for record in records(checkout).values()} == {head}


@pytest.mark.parametrize("path", [CORE, SCRIPT], ids=["a-package", "the-harness"])
def test_the_clones_module_is_mutated_and_never_the_checkouts(
    checkout: Path, path: str
) -> None:
    result = judge(checkout, "--module", path, "--shard", "1/1")

    assert result.returncode == 0, result.stdout + result.stderr
    clone = checkout / ".scratch/mutation/stage/repo"
    assert (clone / path).read_text() == "mutated\n"
    assert git(checkout, "status", "--porcelain") == ""


def test_a_module_that_cannot_be_measured_fails_after_the_others_ran(
    checkout: Path,
) -> None:
    (checkout / CORE).write_text("sick = True\n")
    commit(checkout)

    result = judge(checkout, "--shard", "1/1")

    assert result.returncode == 1
    assert result.stderr == f"not measured: {CORE}\n"
    core, script = records(checkout)["1-of-1.json"]["modules"]
    assert core["problems"] == [
        "mutmut ended with exit code 1",
        "3 mutants without a result",
    ]
    assert "1 failed" in result.stdout
    assert script["problems"] == []
    assert set(script["outcomes"].values()) == {"killed"}


def test_a_line_hidden_from_mutmut_is_refused(checkout: Path) -> None:
    (checkout / CORE).write_text(f"def f() -> int:\n    return 1  {NO_MUTATE}\n")
    commit(checkout)

    result = judge(checkout, "--module", CORE, "--shard", "1/1")

    assert result.returncode == 1
    assert f"`no mutate` comment at {CORE}:2" in result.stdout


def test_a_module_with_no_mutants_in_the_shard_passes(checkout: Path) -> None:
    # Shard 10 of 10 has the mutants whose number ends in 0, and there are none.
    result = judge(checkout, "--module", CORE, "--shard", "10/10")

    assert result.returncode == 0, result.stdout + result.stderr
    [record] = records(checkout).values()
    assert set(record["modules"][0]["outcomes"].values()) == {"not checked"}


def test_uncommitted_code_is_refused(checkout: Path) -> None:
    (checkout / CORE).write_text("def f() -> int:\n    return 2\n")

    result = judge(checkout, "--shard", "1/1")

    assert result.returncode == 1
    assert CORE in result.stderr
    assert records(checkout) == {}
