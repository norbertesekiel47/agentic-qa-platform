"""Break each test-first module in one small way at a time, and count what its tests notice.

mutmut makes the broken versions, the mutants, and runs the tests on each. It can't
read this repository's layout from its root, so this stages each module of
check_test_first.py's MODULES for it, splits the mutants into shards, and adds up
what the shards found. Everything that defines the score is here or in that map:
CONSTRAINTS.md holds only the floor (ADR-0028's amendment on #377).

--shard judges shard K of N of every module, or of one with --module, and writes its
record. --score adds up the records and holds the floor. .github/workflows/mutation.yml
runs both.

Run: uv run python .github/scripts/mutation.py --shard K/N [--module PATH] | --score
"""

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import TypedDict

from check_test_first import MODULES, Module

DURATIONS = Path(".github/shard-durations.json")
WORK = Path(".scratch/mutation")
RECORDS = WORK / "records"
# mutmut runs in RUN, which holds one module, and mutates it in the clone, STAGE.
RUN = WORK / "run"
STAGE = WORK / "stage/repo"

# mutmut copies this file into the clone, where a test's child process may read it.
# From there `mutants_dir` names nothing, as it has to: mutmut stops a process that
# runs in the directory it names.
CONFIG = """[mutmut]
source_paths = {place}
mutants_dir = ../stage/repo
use_git_change_detection = false
process_isolation = forkserver
timeout_multiplier = 3
timeout_constant = 10
pytest_add_cli_args_test_selection =
    {tests}
"""
AT_ONCE = "4"
# What decides a score, besides the locked packages: the code and its tests.
JUDGED_BY = ("packages", "bench/harness", "tests")

# A shard's share of a module is the mutants whose number ends in one of its digits.
# mutmut numbers each function's from 1, so the first digits have the most.
DIGITS = "1234567890"

KILLED = {"killed", "timeout"}
NOT_KILLED = {"survived", "no tests", "suspicious", "check was interrupted by user"}
UNCHECKED = "not checked"

FLOOR = re.compile(
    r"^\| Mutation score, test-first modules \| ≥ (\d+) of (\d+) mutants killed \|",
    re.MULTILINE,
)


class Judged(TypedDict):
    path: str
    digits: str
    seconds: float
    outcomes: dict[str, str]  # every mutant of the module, whichever shard judges it
    problems: list[str]


class Record(TypedDict):
    commit: str
    shard: str
    modules: list[Judged]


def say(text: str) -> None:
    """Write a line now, since a shard's log is read while it runs."""
    sys.stdout.write(f"{text}\n")
    sys.stdout.flush()


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True)


# --- one shard -------------------------------------------------------------------


def split(modules: Sequence[Module], count: int) -> list[dict[str, str]]:
    """Each shard's digits by module path. The units, one module's mutants that end in
    one digit, stay in order. A shard takes them up to an equal share of what the shards
    before it left, so two that fill a shard each never meet in one."""
    recorded: dict[str, float] = json.loads(DURATIONS.read_text())
    unknown = statistics.median(recorded.values())
    # The constant is for what a module costs however fast its tests are.
    weights = [
        len(Path(module.path).read_text().splitlines())
        * sum(recorded.get(test, unknown) for test in module.tests)
        + 1000
        for module in modules
    ]
    shards: list[dict[str, str]] = [{}]
    left, load = sum(weights) * len(DIGITS), 0.0
    for module, weight in zip(modules, weights, strict=True):
        for digit in DIGITS:
            share = left / (count - len(shards) + 1)
            if load and load + weight / 2 > share and len(shards) < count:
                shards.append({})
                left, load = left - load, 0.0
            mine = shards[-1]
            mine[module.path] = mine.get(module.path, "") + digit
            load += weight
    return shards + [{} for _ in range(count - len(shards))]


def exempted(path: str) -> list[str]:
    """Where the file at `path` has the comment that keeps mutmut off a line."""
    return [
        f"{path}:{number}"
        for number, line in enumerate(Path(path).read_text().splitlines(), 1)
        if "# pragma:" in line and "no mutate" in line
    ]


def stage(module: Module) -> None:
    """Lay `module` out for mutmut, which names a module by its path from `.` or `src`.
    The clone has every module at the path the tests import it by, as a link."""
    for old in (STAGE, RUN):
        if old.exists():
            shutil.rmtree(old)
    # CI checks out a commit, not a branch, and Git would explain that to the log.
    quiet = ("-c", "advice.detachedHead=false")
    git(*quiet, "clone", "--quiet", "--shared", ".", str(STAGE))
    (STAGE / "src").mkdir()
    for name in ("core", "runner", "cli"):
        link = STAGE / f"src/aqa_{name}"
        link.symlink_to(f"../packages/{name}/src/aqa_{name}")
    source = Path(module.path)
    if "src" in source.parts:
        place = Path(*source.parts[source.parts.index("src") :])
    else:
        place = Path(source.name)
        (STAGE / place).symlink_to(source)
    (RUN / place).parent.mkdir(parents=True)
    # After the clone: mutmut makes no mutants of a file older than the clone's.
    shutil.copy(source, RUN / place)
    tests = "\n    ".join(module.tests)
    (RUN / "setup.cfg").write_text(CONFIG.format(place=place, tests=tests))


def mutmut(*args: str) -> tuple[int, str]:
    """mutmut's exit code and output in RUN. Child processes of the tests import the
    clone's code too. The output goes through a file, since a browser that outlives a
    killed mutant would hold a pipe open."""
    log = RUN / "mutmut.log"
    with log.open("w") as output:
        code = subprocess.run(
            ["mutmut", *args],
            cwd=RUN,
            env=os.environ | {"PYTHONPATH": str((STAGE / "src").resolve())},
            stdout=output,
            stderr=subprocess.STDOUT,
            check=False,
        ).returncode
    # A spinner rewrites its line: keep what it said last.
    lines = log.read_text().replace("\r\n", "\n").split("\n")
    return code, "\n".join(line.rpartition("\r")[2] for line in lines)


def judge(module: Module, digits: str) -> Judged:
    """Run `module`'s tests on each of its mutants whose number ends in `digits`."""
    judged = Judged(
        path=module.path, digits=digits, seconds=0, outcomes={}, problems=[]
    )
    if lines := exempted(module.path):
        judged["problems"] = [f"`no mutate` comment at {', '.join(lines)}"]
        return judged
    started = time.monotonic()
    stage(module)
    code, output = mutmut("run", "--max-children", AT_ONCE, f"*__mutmut_*[{digits}]")
    _, listed = mutmut("results", "--all", "true")
    judged["seconds"] = round(time.monotonic() - started, 1)
    for line in listed.splitlines():
        name, _, outcome = line.strip().rpartition(": ")
        if "__mutmut_" in name:
            judged["outcomes"][name] = outcome
    mine = [said for name, said in judged["outcomes"].items() if name[-1] in digits]
    if not judged["outcomes"]:
        judged["problems"].append("no mutants: unparsed, or nothing to change")
    # Few mutants may leave a shard none, and mutmut fails when its pattern has none.
    if code and (mine or not judged["outcomes"]):
        judged["problems"].append(f"mutmut ended with exit code {code}")
        say(output)
    if without := sum(said not in KILLED | NOT_KILLED for said in mine):
        judged["problems"].append(f"{without} mutants without a result")
    return judged


def report(judged: Judged) -> None:
    """What a shard found in one module: counts, then each mutant not plainly killed."""
    path, digits = judged["path"], judged["digits"]
    mine = {n: said for n, said in judged["outcomes"].items() if n[-1] in digits}
    counts = summary(Counter(mine.values()))
    say(f"{path}, mutants ending in {digits}: {counts}, in {judged['seconds']} s")
    for name, said in mine.items():
        if said != "killed":
            say(f"  {said}: {name}")
    for problem in judged["problems"]:
        say(f"  FAILED: {problem}")


def run_shard(modules: Sequence[Module], shard: tuple[int, int], prefix: str) -> None:
    """Judge shard K of N of `modules`, and keep a record of each as it's done."""
    k, n = shard
    if changed := git("status", "--porcelain", "--", *JUDGED_BY):
        sys.exit(f"a score belongs to a commit, and these differ from HEAD:\n{changed}")
    record = Record(
        commit=git("rev-parse", "HEAD").strip(), shard=f"{k}/{n}", modules=[]
    )
    RECORDS.mkdir(parents=True, exist_ok=True)
    kept = RECORDS / f"{prefix}{k}-of-{n}.json"
    kept.write_text(json.dumps(record))
    mine = split(modules, n)[k - 1]
    for module in modules:
        if module.path in mine:
            say(f"{module.path}: started")
            record["modules"].append(judge(module, mine[module.path]))
            kept.write_text(json.dumps(record))
            report(record["modules"][-1])
    say(
        "To see a mutant's diff, run --module PATH --shard 1/1, which can be stopped "
        f"once its tests start, then, in {RUN}: uv run mutmut show NAME"
    )
    if failed := [judged["path"] for judged in record["modules"] if judged["problems"]]:
        sys.exit(f"not measured: {', '.join(failed)}")


# --- the score -------------------------------------------------------------------


def incomplete(records: Sequence[Record]) -> list[str]:
    """What keeps `records` from being each shard of one run, once, without a failure."""
    if not records:
        return [f"no records under {RECORDS}"]
    found = []
    commits = sorted({record["commit"] for record in records})
    if len(commits) > 1:
        found.append(f"the records are of {len(commits)} commits: {', '.join(commits)}")
    shards = Counter(record["shard"] for record in records)
    counts = sorted({int(shard.split("/")[1]) for shard in shards})
    if len(counts) > 1:
        found.append(f"the records disagree on the shard count: {', '.join(shards)}")
    found += [
        f"{shards[shard]} records for shard {shard}"
        for shard in (f"{k}/{counts[-1]}" for k in range(1, counts[-1] + 1))
        if shards[shard] != 1
    ]
    return found + [
        f"shard {record['shard']} failed: {judged['path']}: {problem}"
        for record in records
        for judged in record["modules"]
        for problem in judged["problems"]
    ]


def tally(path: str, records: Sequence[Record]) -> tuple[Counter[str], list[str]]:
    """How many mutants of the module at `path` had each outcome in all the shards, and
    each mutant that wasn't judged once."""
    found = [j for record in records for j in record["modules"] if j["path"] == path]
    if not found:
        return Counter(), [f"{path}: in no record"]
    said: dict[str, list[str]] = {}
    for judged in found:
        for name, outcome in judged["outcomes"].items():
            said.setdefault(name, []).extend([outcome] * (outcome != UNCHECKED))
    problems = [] if said else [f"{path}: no mutants"]
    counts: Counter[str] = Counter()
    for name, outcomes in said.items():
        outcome = outcomes[0] if outcomes else UNCHECKED
        counts[outcome] += 1
        if len(outcomes) > 1:
            problems.append(f"{name}: judged {len(outcomes)} times")
        elif outcome not in KILLED | NOT_KILLED:
            problems.append(f"{name}: {outcome}")
    return counts, problems


def below_floor(killed: int, total: int) -> list[str]:
    """Why `killed` of `total` isn't enough, compared as whole numbers."""
    row = FLOOR.search(Path("CONSTRAINTS.md").read_text())
    if row is None:
        return ["CONSTRAINTS.md has no row `Mutation score, test-first modules`"]
    floor_killed, floor_total = int(row[1]), int(row[2])
    if killed * floor_total < floor_killed * total:
        return [f"{killed} of {total} is below the floor, {row[1]} of {row[2]}"]
    return []


def score() -> None:
    """Print each module's counts and the total, and fail unless the records are whole
    and the total holds the floor."""
    records: list[Record] = [
        json.loads(path.read_text()) for path in sorted(RECORDS.rglob("*.json"))
    ]
    problems = incomplete(records)
    every: Counter[str] = Counter()
    for module in MODULES:
        counts, found = tally(module.path, records)
        say(f"{module.path}: {summary(counts)}")
        every += counts
        problems += found
    say(f"mutation score: {summary(every)}")
    killed = sum(every[outcome] for outcome in KILLED)
    if problems := problems + below_floor(killed, every.total()):
        sys.exit("\n".join(problems))


def summary(counts: Counter[str]) -> str:
    killed = sum(counts[outcome] for outcome in KILLED)
    each = ", ".join(f"{n} {outcome}" for outcome, n in sorted(counts.items()))
    return f"{killed} of {counts.total()} killed ({each})"


def k_of_n(value: str) -> tuple[int, int]:
    """K/N, with 1 <= K <= N. argparse reports the ValueError as a usage error."""
    k, n = map(int, value.split("/"))
    if not 1 <= k <= n:
        raise ValueError(value)
    return k, n


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--shard", type=k_of_n, metavar="K/N", help="judge shard K of N")
    what.add_argument("--score", action="store_true", help="add up the records")
    paths = {module.path: module for module in MODULES}
    parser.add_argument(
        "--module", choices=paths, metavar="PATH", help="with --shard, this one alone"
    )
    args = parser.parse_args()
    if args.score and args.module:
        parser.error("--module needs --shard")
    if args.score:
        score()
    elif args.module:
        run_shard([paths[args.module]], args.shard, f"{Path(args.module).stem}-")
    else:
        run_shard(MODULES, args.shard, "")


if __name__ == "__main__":
    main()
