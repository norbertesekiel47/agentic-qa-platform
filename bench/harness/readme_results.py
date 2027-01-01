"""README's results section, made from committed results files (#398; TESTING.md §5,
ADR-0015's #398 amendment).

It prints the figures that the files hold, as their own Markdown and comparison.py print
them, and works out none. It reads the files from the disk, and starts no Docker, no
browser, no model and no Git. A refusal is a ValueError that names a file or a key, never
what was typed or held.

Run: uv run python bench/harness/readme_results.py bench/results/NAME.json
     [bench/results/NAME.json ...] [--write] [--root DIR]
"""

import argparse
import json
import re
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any, Final

import manifest
from comparison import (
    CHANCE,
    FOLDER,
    File,
    _cell,
    _checked,
    _covered,
    _figures,
    _hows,
    _judged,
    _missing,
    _named,
    _named_file,
    _ran,
    _refuse_split,
    _text,
    ordered,
)
from results_table import (
    BROKEN_TEXT,
    BROKEN_TITLE,
    DEFINED,
    FLAKE_RUNS_TEXT,
    FLAKY_TITLE,
    LIMITS,
    MEASURED_TEXT,
    MISSES,
    MODEL_CHECKED_TITLE,
    OPENING,
    OVERALL,
    PER_APP,
    REPEATED_TITLE,
    RESULTS_TEXT,
    UNANSWERED_TITLE,
    VERIFIED_TEXT,
    _cells,
    _list,
    _machine,
    _manifest,
    _overall,
    _place,
    _replayed,
    _samples,
    _steps,
    _table,
)

README: Final = "README.md"
# The section stands between these two lines of README, and has neither.
START: Final = (
    "<!-- benchmark results: start. bench/harness/readme_results.py writes what is "
    "between these two lines, and a test compares it with the files it names. -->"
)
END: Final = "<!-- benchmark results: end -->"
COMMAND: Final = "uv run python bench/harness/readme_results.py"
COMMITS: Final = "https://github.com/norbertesekiel47/agentic-qa-platform/commit"
_COMMIT: Final = re.compile("[0-9a-f]{40}")

APPS: Final = (
    "The apps are open-source web apps that other people wrote. "
    "[bench/README.md](bench/README.md) says more about them and the cases."
)
# Two rows of *What came out* need these beside `DEFINED`.
ALSO_DEFINED: Final = """- **Unreliable replay:** see *Repeated replays*, below.
- **Plain replay:** the saved script run again as it is, with no model and no repair."""
TIMES: Final = (
    "Cold is a spec's first replay after the app's containers were recreated, in a new "
    "browser. Back to back is the same spec replayed again at once. A time is the "
    "replay's own, with the spec's reset, and leaves out starting and stopping the tool. "
    "There is no single time over several specs, and no interval. These times were "
    "measured on the machine named below."
)
HOSTED: Final = "No time was measured on hosted machines. That is milestone M6's."
CLOSING: Final = (
    "This section is made from the files in this command. A test fails when the two "
    "differ, so don't edit it by hand."
)
# The figures of one kind of bug.
KINDS: Final = ("detected", "exact_match", "invariants_only")


def section(root: Path, typed: Sequence[str]) -> str:
    """The section that the files at the places `typed` give: the test split's first, and
    then any of a dev baseline and its ablations."""
    first, *others = typed
    test = _test_file(root, first)
    dev = [_dev_file(root, *each) for each in enumerate(others, 2)]
    files = [test, *(ordered(dev) if dev else ())]
    command = " ".join([COMMAND, *(each.place for each in files)])
    blocks = [
        *_tested(test),
        *(_developed(files[1:]) if dev else ()),
        "---",
        CLOSING,
        f"```bash\n{command}\n```",
    ]
    return "\n\n".join(blocks) + "\n"


def _test_file(root: Path, typed: str) -> File:
    named = _named_file(1, typed)
    if (named[2], named[3]) != ("test", None):
        raise ValueError(
            f"{typed}: split: the first file has to be a test split's, without an overlay"
        )
    table = Path(typed).with_suffix(".md").as_posix()
    if (root / typed).is_file() and not (root / table).is_file():
        raise ValueError(f"{table}: no such file, and the section links to it")
    return _read(root, typed, _tested)


def _dev_file(root: Path, number: int, typed: str) -> File:
    _refuse_split(number, typed)
    return _read(root, typed, lambda file: _developed([file]))


def _read(root: Path, place: str, shown: Callable[[File], object]) -> File:
    """The results file at the checked `place`, as the disk has it, once `shown` can
    print it. Each of its objects has its keys in order, so theirs changes nothing."""
    try:
        raw = (root / place).read_bytes()
    except OSError:
        raise ValueError(f"{place}: no such file, or not one to read") from None
    try:
        in_order = json.dumps(json.loads(raw), sort_keys=True)
    except (RecursionError, ValueError):
        raise ValueError(f"{place}: not a results file") from None
    file = _checked(place, in_order, shown)
    if _COMMIT.fullmatch(file.held["commit"]) is None:
        raise ValueError(f"{place}: commit: not a full ID")
    return file


def _one(value: Any) -> Any:
    """`value`, which is no list and no object. Put into a sentence, either would show as
    Python writes it."""
    if isinstance(value, list | dict):
        raise TypeError("a list or an object in place of one value")
    return value


def _flat(held: Any) -> Any:
    """The object `held`, none of whose values is a list or an object."""
    for value in held.values():
        _one(value)
    return held


def _tested(file: File) -> list[str]:
    """What the section says of the test split's file."""
    held, figures = file.held, file.held["figures"]
    return [
        "## Benchmark results",
        MEASURED_TEXT,
        OPENING["test"],
        *_missing(held),
        _cases(held["runs"]),
        APPS,
        "### What came out",
        _source(file),
        RESULTS_TEXT,
        _came_out(figures),
        f"{DEFINED}\n{ALSO_DEFINED}",
        LIMITS.format("bench/"),
        "### By app",
        *_by_app(figures["by_app"]),
        "### By kind of bug",
        *_by_kind(figures["by_category"]),
        "### Misses",
        (
            "Every miss is here, by its case's ID and its spec. Look a case up by its ID "
            f"in {_text(_manifest(held))}. [The results file's tables]({_table_of(file)}"
            "#misses) say what each answer should have been and what the tool said."
        ),
        _missed(held),
        "### Repeated replays",
        FLAKE_RUNS_TEXT,
        *_replays(figures),
        "### How it was run",
        _made(held),
        "### Runs of the test split",
        _starts(held),
    ]


def _cases(runs: Any) -> str:
    rows = (
        # `render` has added these three up over the apps, so each is a number.
        (_text(app), run["cases"]["bugs"], run["cases"]["benign"], run["specs"])
        for app, run in runs.items()
    )
    return _table(("App", "Bugs", "Harmless changes", "Specs"), rows)


def _source(file: File) -> str:
    held = file.held
    version, date = _text(held["manifest"]["version"]), _text(held["date"])
    return (
        f"**Source:** [`{file.place}`]({file.place}), or [the same file as tables]"
        f"({_table_of(file)}). Every run was made at commit {_commit(held)}, on version "
        f"{version} of the benchmark, and the last one ended on {date}. The commands are "
        "under *How it was run*, below."
    )


def _table_of(file: File) -> str:
    return f"{FOLDER}/{Path(file.place).stem}.md"


def _commit(held: Any) -> str:
    return f"[`{held['commit']}`]({COMMITS}/{held['commit']})"


def _came_out(figures: Any) -> str:
    """Every figure over all of the apps, but for the time, which is none over them."""
    flake, (_, (time, _), _) = figures["flake"], OVERALL
    if flake["measured"]:
        _flat(flake["pooled"])
        _flat(flake["incidence"])
    _flat(figures["strict_replay_cost"])
    found = [(what, _cells(_flat(figures["total"][key]))) for what, key in PER_APP]
    found += [each for each in _overall(figures) if each[0] != time]
    header = ("What", "Result", "Interval", "How the interval was computed")
    return _table(header, [(what, *map(_text, cells)) for what, cells in found])


def _by_app(apps: Any) -> list[str]:
    rows = [
        (what, *(_cell(_flat(found[key])) for found in apps.values()))
        for what, key in PER_APP
    ]
    ways = _ways(found[key] for _, key in PER_APP for found in apps.values())
    return [_table(("What", *map(_text, apps)), rows), ways]


def _by_kind(kinds: Any) -> list[str]:
    rows = [
        (_text(kind), *(_cell(_flat(found[key])) for key in KINDS))
        for kind, found in kinds.items()
    ]
    header = ("Detected", "Matched exactly", "Found only by a general page check")
    ways = _ways(found[key] for found in kinds.values() for key in KINDS)
    return [_table(("Kind", *header), rows), ways]


def _ways(figures: Iterable[Any]) -> str:
    """How the intervals of `figures` were computed, or why there is none, each once."""
    ways = dict.fromkeys(_text(_cells(figure)[2]) for figure in figures)
    return f"How the intervals were computed: {'; '.join(ways)}."


def _missed(held: Any) -> str:
    listed = (
        *((title, map(_pair, held["misses"][key])) for title, key in MISSES),
        (REPEATED_TITLE, map(_rerun, held["repeated"])),
        (UNANSWERED_TITLE, map(_pair, held["unanswered"])),
    )
    return _list(f"**{title}:** {_each(found)}" for title, found in listed)


def _each(items: Iterable[str]) -> str:
    return "; ".join(items) or "None."


def _pair(found: Any) -> str:
    return ": ".join(map(_text, _place(found)))


def _rerun(found: Any) -> str:
    return f"{_pair(found)} ({', then '.join(map(_text, found['outcomes']))})"


def _replays(figures: Any) -> Iterator[str]:
    """Which specs failed a replay, and how long one takes, or why nobody knows."""
    flake, times = figures["flake"], figures["replay_time"]
    if not flake["measured"]:
        yield _list(
            (
                f"**Which specs failed a replay:** {_cell(_flat(flake))}",
                f"**How long a replay takes:** {_cell(_flat(times))}",
            )
        )
        yield HOSTED
        return
    broken, flaky = (_each(map(_spec, flake[name])) for name in ("broken", "flaky"))
    yield _list(
        (
            f"**{BROKEN_TITLE}.** {BROKEN_TEXT}: {broken}",
            f"**{FLAKY_TITLE}:** {flaky}",
        )
    )
    header = ("App", "Spec", "Steps", "Cold", "Back to back")
    yield _table(header, map(_timed, times["specs"]))
    yield f"{TIMES} {HOSTED}"


def _spec(found: Any) -> str:
    """One spec that never passed, or that both passed and failed, with whatever the
    file's own Markdown says of it."""
    _text(found["app"])
    _text(found["spec"])
    return _text(_replayed(found))


def _timed(found: Any) -> tuple[str, ...]:
    _one(found["steps"])
    samples = (_sampled(found[kind]) for kind in ("cold", "back_to_back"))
    return _text(found["app"]), _text(found["spec"]), _text(_steps(found)), *samples


def _sampled(found: Any) -> str:
    """The time of one spec's samples, and each one that didn't pass."""
    _flat(found["seconds"])
    for outcome in found["outcomes"]:
        _text(outcome)
    _, seconds, _, lost = _samples(found)
    return _text(seconds if lost == "none" else f"{seconds}; {lost}")


def _made(held: Any) -> str:
    rows = [
        (
            *(_text(app), "test split", _commands(run), _models(run["models"])),
            *(_machine(_flat(run["machine"])), f"{_text(run['spent_usd'])} USD"),
        )
        for app, run in held["runs"].items()
    ]
    flakes = held["flake_runs"] if held["figures"]["flake"]["measured"] else {}
    rows += [
        (
            *(_text(app), "repeated replays", _commands(run), "none"),
            *(_machine(_flat(run["machine"])), "none"),
        )
        for app, run in flakes.items()
    ]
    header = ("App", "Runs", "Command", "Models", "Machine", "Spent on models")
    return _table(header, rows)


def _commands(*runs: Any) -> str:
    return "; ".join(_typed(each) for run in runs for each in run["commands"])


def _typed(command: Any) -> str:
    """All that is typed for the recorded `command`. A file has it from the script's name
    on, as Python saw it, and the scripts can't be run by their names alone."""
    return f"uv run python {_text(command)}"


def _models(models: Any) -> str:
    return "; ".join(_named(*each) for each in models.items())


def _starts(held: Any) -> str:
    rows = [
        (
            _text(each["app"]),
            _text(str(_one(each["number"]))),
            _text(each["started_at"]),
            _text(each["commit"]),
            "yes" if held["runs"][each["app"]]["start"] == each["number"] else "no",
            "none" if each["reason"] is None else _text(each["reason"]),
        )
        # A dev file has none. Under this name, it is refused for that name.
        for each in held["starts"] or ()
    ]
    header = ("App", "Run", "Started", "Commit", "In this section")
    return _table((*header, "Reason for running again"), rows)


def _developed(files: Sequence[File]) -> list[str]:
    """What the section says of a dev baseline and its ablations, the baseline first."""
    held = files[0].held
    titles = [what for what, _ in PER_APP]
    verified = held["verified"]
    header = ("Configuration", "Perception", "Models", "File", "Commands")
    blocks = [
        "### Development numbers, not published results",
        OPENING["dev"],
        CHANCE,
        f"Every run in this part was made at commit {_commit(held)}. {_covered(held)}",
        *_missing(held),
        _table(("Configuration", "Its overlay sets", *titles), map(_figures, files)),
        _list(_hows(files)),
        _table(header, map(_configured, files)),
        f"**{MODEL_CHECKED_TITLE}.** {VERIFIED_TEXT}",
        _judged(verified),
    ]
    if verified["measured"]:
        commands = _list(
            f"{_text(each['app'])}, judged by {_text(each['model']['model'])}: "
            f"{_typed(each['command'])}"
            for each in verified["tables"]
        )
        blocks.append(
            "The verified tables are in the baseline's file. Their commands:\n"
            f"{commands}"
        )
    return blocks


def _configured(file: File) -> list[str]:
    """What one configuration ran, as the comparison has it, its file linked, and how."""
    *ran, _ = _ran(file)
    link = f"[`{Path(file.place).name}`]({file.place})"
    return [*ran, link, _commands(*file.held["runs"].values())]


def check(root: Path) -> None:
    """Refuse README's results section unless it is, to the byte, what the files in its
    own command give. A README that has no part of one passes."""
    readme = (root / README).read_bytes().decode()
    if not any(each in readme for each in (START, END, COMMAND)):
        return
    _, found, _ = _parted(readme)
    typed = [
        line.removeprefix(COMMAND).split()
        for line in found.splitlines()
        if line.startswith(COMMAND)
    ]
    if len(typed) != 1 or not typed[0]:
        raise ValueError(
            f"{README}: its results section has to have its command exactly once, with "
            "its files"
        )
    if section(root, typed[0]) != found:
        raise ValueError(
            f"{README}: its results section isn't what the files in its command give. "
            "Write it again with --write"
        )


def _parted(readme: str) -> tuple[str, str, str]:
    """`readme` up to where the section starts, the section, and all that is after it."""
    both = (START, END)
    once = all(readme.count(each) == 1 for each in both)
    apart = all(f"\n{each}\n" in f"\n{readme}\n" for each in both)
    before, _, rest = readme.partition(f"{START}\n")
    if not (once and apart and END in rest):
        raise ValueError(
            f"{README}: has to have each marker exactly once, on a line of its own, the "
            "start before the end"
        )
    found, _, after = rest.partition(END)
    return f"{before}{START}\n", found, f"{END}{after}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Make README's results section from committed results files."
    )
    parser.add_argument(
        "files",
        nargs="+",
        metavar=f"{FOLDER}/NAME.json",
        help="the test split's file, then any of a dev baseline and its ablations",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help=f"put it between the two markers in {README}, and don't print it",
    )
    parser.add_argument("--root", type=Path, default=manifest.REPO_ROOT)
    args = parser.parse_args(argv)
    path = args.root / README
    try:
        text = section(args.root, args.files)
        if args.write:
            # As bytes, so that no line ending changes.
            before, _, after = _parted(path.read_bytes().decode())
            path.write_bytes(f"{before}{text}{after}".encode())
    except (ValueError, OSError) as error:
        # Any error but our own can quote what a file holds.
        shown = str(error) if type(error) is ValueError else type(error).__name__
        print(f"error: {shown}", file=sys.stderr)
        return 2
    print(f"{path}\n" if args.write else text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
