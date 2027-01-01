"""One Markdown document that compares a dev baseline with its ablations, made from their
committed results files (#509; TESTING.md §5, ADR-0015's #509 amendment).

It prints the figures that the files hold and works out none. It reads the files from Git
and nothing else, and starts no Docker, no browser and no model. A refusal is a ValueError
that names a file or a key, never what was typed or held.

Run: uv run python bench/harness/comparison.py bench/results/NAME.json
     [bench/results/NAME.json ...] [--root DIR]
"""

import argparse
import json
import re
import sys
from collections.abc import Callable, Iterator, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any, Final, NamedTuple

import manifest
import results_table
import starts
from results_table import (
    _NAME,
    NOT_MEASURED,
    PER_APP,
    VERIFIED_FIGURES,
    _cells,
    _list,
    _model,
    _table,
    escaped,
)

FOLDER: Final = "bench/results"
COMMAND: Final = "uv run python bench/harness/comparison.py"
_PLACE: Final = re.compile(rf"{FOLDER}/({_NAME.pattern})\.json")
# What JSON of any other shape can raise while it is read and printed.
_UNFIT: Final = (
    *(ArithmeticError, AttributeError, LookupError),
    *(RecursionError, TypeError, ValueError),
)

WRITTEN: Final = (
    "Written by `bench/harness/comparison.py` from the results files in this command, as "
    "Git has them. Don't edit this file by hand."
)
CHANCE: Final = (
    "**Each row is one run of its configuration, and a heal isn't deterministic.** So a "
    "difference between two rows can be chance. None is worked out here, and no row is "
    "called the best. Nothing counts the runs of this split, so a configuration may have "
    "been run more than once, and only the file that was given shows."
)


class File(NamedTuple):
    """One results file: its place below the root, its overlay's name, empty for the
    baseline, and all that it holds."""

    place: str
    overlay: str
    held: Any

    @property
    def shared(self) -> dict[str, str]:
        """What every file of one table has to have alike. It is text, because Python
        reads JSON that is nested deeper than it can compare."""
        same = {key: self.held[key] for key in ("commit", "manifest", "apps")}
        same["hashes"] = {app: run["hashes"] for app, run in self.held["runs"].items()}
        return {key: json.dumps(each, sort_keys=True) for key, each in same.items()}


def _read(root: Path, number: int, typed: str) -> File:
    """The dev results file that was `typed` as the file of that `number`, as Git has it.
    Its place is judged before it is shown or becomes part of a command."""
    _refuse_split(number, typed)
    try:
        raw = starts.file_at(root, "HEAD", typed)
    except ValueError:
        raise ValueError(f"{typed}: Git has no such file at HEAD") from None
    return _checked(typed, raw, lambda file: compared([file]))


def _named_file(number: int, typed: str) -> re.Match[str]:
    """The place that was `typed` as the file of that `number`, once it has its shape."""
    named = _PLACE.fullmatch(typed)
    if named is None:
        raise ValueError(
            f"file {number}: not {FOLDER}/NAME.json with a name that `write` gives"
        )
    return named


def _refuse_split(number: int, typed: str) -> None:
    """Refuse a place that isn't a dev file's by its name."""
    if _named_file(number, typed)[2] != "dev":
        raise ValueError(f"{typed}: split: the table is of the dev split alone")


def _checked(place: str, raw: str | bytes, shown: Callable[[File], object]) -> File:
    """The results file at `place`, which holds `raw`, once `shown` can print it."""
    try:
        held = json.loads(raw)
        results_table.render(held)  # as `results.py table` judges it
        file = File(place, (held["overlay"] or {"name": ""})["name"], held)
        name, _, _ = results_table.file_name(held), file.shared, shown(file)
        kept = all(run["source_unchanged"] for run in held["runs"].values())
    except _UNFIT:
        raise ValueError(f"{place}: not a results file") from None
    if name != Path(place).stem:
        raise ValueError(f"{place}: not the name that its contents give")
    if not kept:
        raise ValueError(
            f"{place}: source_unchanged: false, so no commit has these numbers"
        )
    return file


def ordered(files: Sequence[File]) -> list[File]:
    """The baseline of `files`, and then the others by their overlay's name, once they
    can stand in one table."""
    first, *others = found = sorted(files, key=lambda each: each.overlay)
    if first.overlay:
        raise ValueError("overlay: no file is the baseline, which has none")
    for before, each in pairwise(found):
        if each.overlay == before.overlay:
            raise ValueError(f"{each.place}: overlay: that of {before.place} too")
    for key, ours in first.shared.items():
        for each in others:
            if each.shared[key] != ours:
                raise ValueError(f"{each.place}: {key}: not that of {first.place}")
    return found


def compared(files: Sequence[File]) -> str:
    """The Markdown of `files`, the baseline first. Each string of a file is escaped,
    but for the files' names, whose shape was checked."""
    held = files[0].held
    titles = [what for what, _ in PER_APP]
    ran = _table(("Configuration", "Perception", "Models", "File"), map(_ran, files))
    blocks = [
        "# Benchmark comparison: development split",
        WRITTEN,
        f"```bash\n{' '.join([COMMAND, *(each.place for each in files)])}\n```",
        results_table.OPENING["dev"],
        CHANCE,
        f"Every run was made at commit {_text(held['commit'])}. {_covered(held)}",
        *_missing(held),
        results_table.RESULTS,
        _table(("Configuration", "Its overlay sets", *titles), map(_figures, files)),
        results_table.DEFINITIONS,
        f"### What each configuration ran\n{ran}",
        f"### How the intervals were computed\n{_list(_hows(files))}",
        results_table.VERIFIED,
        _judged(held["verified"]),
    ]
    return "\n\n".join(blocks) + "\n"


def _covered(held: Any) -> str:
    apps = " and ".join(map(_text, held["runs"]))
    return f"Each figure is over every app in the files: {apps}."


def _missing(held: Any) -> list[str]:
    return [
        f"**{_text(app)} is not in these files.** No figure below covers it."
        for app in held["apps"]["missing"]
    ]


def _text(held: Any) -> str:
    """The string `held`, escaped. In a list of strings, `escaped` would escape none."""
    if not isinstance(held, str):
        raise TypeError("not a string")
    return escaped(held)


def _named(role: str, model: Any) -> str:
    """`_model`, which escapes its own strings, of nothing but strings and nulls."""
    for value in model.values():
        _text(value or "")
    return _model(role, model)


def _figures(file: File) -> list[str]:
    overlay = file.held["overlay"]
    values = overlay["values"].items() if overlay else ()
    sets = "; ".join(f"{_text(key)}: {_text(value)}" for key, value in values)
    total = file.held["figures"]["total"]
    cells = (_cell(total[key]) for _, key in PER_APP)
    return [_text(file.overlay) or "baseline", sets or "nothing", *cells]


def _hows(files: Sequence[File]) -> Iterator[str]:
    """How each figure's intervals were computed, or why there is none, each way once."""
    for what, key in PER_APP:
        hows = [_text(_cells(file.held["figures"]["total"][key])[2]) for file in files]
        yield f"{what}: {'; '.join(dict.fromkeys(hows))}"


def _ran(file: File) -> list[str]:
    runs = file.held["runs"]
    return [
        _text(file.overlay) or "baseline",
        _by_app(runs, lambda run: _text(run["perception"])),
        _by_app(runs, lambda run: "; ".join(_named(*m) for m in run["models"].items())),
        f"`{Path(file.place).name}`",
    ]


def _cell(figure: Any) -> str:
    """A figure and its interval, as its file's own Markdown shows them, or the reason
    why it wasn't measured."""
    result, interval, how = _cells(figure)
    if result == NOT_MEASURED:
        return _text(f"{result}: {how}")
    return _text(result if interval == "none" else f"{result}, {interval}")


def _by_app(runs: Any, shown: Callable[[Any], str]) -> str:
    """What `shown` gives for each app's run, said once for the apps that share it."""
    apps: dict[str, list[str]] = {}
    for app, run in runs.items():
        apps.setdefault(shown(run), []).append(_text(app))
    return "; ".join(f"{' and '.join(who)}: {what}" for what, who in apps.items())


def _judged(verified: Any) -> str:
    """One line for each verified table, with its own cost, and then their limits."""
    if not verified["measured"]:
        return _text(f"{NOT_MEASURED}: {verified['reason']}")
    figures = [what for what, _ in VERIFIED_FIGURES]
    rows = [
        (
            _text(each["app"]),
            _named("verifier", each["model"]),
            *(_cell(each[key]) for _, key in VERIFIED_FIGURES),
            _text(f"{each['cost_usd']} USD"),
        )
        for each in verified["tables"]
    ]
    table = _table(("App", "Model", *figures, "Spent on the model"), rows)
    notes = dict.fromkeys(note for each in verified["tables"] for note in each["notes"])
    return f"{table}\n\nWhat to read with these numbers:\n{_list(map(_text, notes))}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare the results files of a dev baseline and its ablations."
    )
    parser.add_argument("files", nargs="+", metavar=f"{FOLDER}/NAME.json")
    parser.add_argument("--root", type=Path, default=manifest.REPO_ROOT)
    args = parser.parse_args(argv)
    try:
        files = ordered([_read(args.root, *each) for each in enumerate(args.files, 1)])
        path = args.root / FOLDER / f"comparison-{files[0].held['commit'][:12]}.md"
        path.write_text(compared(files), encoding="utf-8")
    except (ValueError, OSError) as error:
        # Any error but our own can quote what a file holds.
        shown = str(error) if type(error) is ValueError else type(error).__name__
        print(f"error: {shown}", file=sys.stderr)
        return 2
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
