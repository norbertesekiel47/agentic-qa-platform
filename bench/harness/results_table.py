"""The Markdown of a results file (#374; bench/README.md, *Results files*).

`render` is pure: it reads the JSON alone, as it was read back from disk, and nothing
else, so the same file always gives the same text. It computes no figure and retypes
none of an interval's words."""

import string
from collections.abc import Iterable, Sequence
from typing import Any, Final

SCHEMA_VERSION: Final = 1
SPLITS: Final = {"dev": "development", "test": "test"}
CLEAN: Final = "clean app"
NOT_MEASURED: Final = "not measured"

OPENING: Final = {
    "dev": (
        "**These are development numbers.** The tool is tuned on these cases, so they "
        "are not published as results."
    ),
    "test": (
        "These cases are kept out of all tuning. The test split is meant to be run once "
        "for each app and version of the benchmark; *Runs of the test split* below "
        "lists every run."
    ),
}
# The rows of *Results* that every app has, and the key of each one's figure.
PER_APP: Final = (
    ("Bugs detected", "detected"),
    ("Bugs matched exactly", "exact_match"),
    ("Detected bugs found only by a general page check", "invariants_only"),
    ("Harmless changes repaired", "heal_accuracy"),
    ("False alarms on the clean app", "false_positives"),
    ("Problems reported by other specs", "off_target"),
    ("Median model cost of a repair attempt", "median_heal_cost"),
)
OVERALL: Final = (
    ("Unreliable replays", "flake"),
    ("Time for a 10-step replay", "replay_time"),
    ("Model cost of a plain replay", "strict_replay_cost"),
)

MISSES: Final = (
    ("Bugs not detected", "bugs_not_detected"),
    ("Bugs detected but not matched exactly", "bugs_not_matched_exactly"),
    ("Harmless changes not repaired", "changes_not_repaired"),
    ("False alarms on the clean app", "clean_app_findings"),
    ("Problems reported by other specs", "off_target_findings"),
)
NO_ROW: Final = ("clean_app_findings", "off_target_findings")

CUT_SHORT: Final = (
    "This money is in the total and not in the median cost of a repair attempt"
)
# Why a command stopped before the run was whole.
STOPS: Final = {
    "interrupted": "someone interrupted it",
    "spend_limit": "the next run might not have fitted in the spending limit",
    "switch_failed": "the app couldn't be built or switched",
    "source_changed": "the source had changed, or couldn't be read",
    "unexpected": "an unexpected error",
    "no_report": (
        "the command ended without a report, as after a kill, a closed terminal or a "
        "power cut"
    ),
    "clean_unanswered": "a spec gave no answer twice on the clean app",
}

MEASURED: Final = """## What was measured

The tool checks a web app against specs: short tests written in plain English. To measure it, known changes were switched on one at a time in a copy of an open-source app, every spec was run each time, and the tool's answers were compared with the right ones, which were written down beforehand.

- **Bug:** a planted fault that makes something a spec expects untrue. The tool should report a problem.
- **Harmless change:** the page changes, but everything the specs expect is still true. The tool should repair its script and pass.
- **Clean app:** nothing is switched on. The tool should report nothing."""

RESULTS: Final = """## Results

An interval shows how far the true rate could plausibly be from the measured one. Few cases make a wide interval."""

DEFINITIONS: Final = """- **Detected:** at least one spec failed on something the bug was known to break.
- **Matched exactly:** in every spec listed for the bug, the tool gave exactly the known answer, and every other check passed.
- **General page check:** an error the page raised, a failed server request or a broken image, not something the spec's text expects.
- **Repaired:** in every spec listed for the change, the tool noticed it, found the element again, and every expectation then passed. Passing without a repair counts as a miss.
- **Problems reported by other specs:** reports by specs that the change wasn't listed under. They may be real effects that nobody listed.
- **Repair attempt:** any run that called a paid model, whether or not the repair worked. A run cut short when its command stopped is left out, because what it spent isn't the cost of a whole attempt.

[bench/README.md](../README.md#what-the-results-must-say) lists the limits to read with these numbers."""

REPEATED: Final = """### Runs repeated because the first gave no answer
The repeat is the one that counts in the figures."""
UNANSWERED: Final = """### Specs that gave no answer twice, where none was expected
These are in no figure."""
MODEL_CHECKED: Final = """### Checks that a model makes
These are in no figure above. They count only in a table of their own:"""

ANSWERS: Final = """## What the tool's answers mean
| Answer | Meaning |
|---|---|
| `passed` | Everything the spec expects was true |
| `drift_consistent` | The page had changed. The tool repaired its script, and everything the spec expects was true |
| `expectation_violated` | Something the spec expects was false, or a general page check failed. The tool reports a problem |
| `inconclusive` | The tool couldn't tell |
| `non_resumable` | The run stopped at an action it couldn't safely repeat |
| `no_sandbox`, `reset_unsafe`, `unreachable`, `record_error`, `no_response`, `egress_blocked` | No answer: the run couldn't be started or finished |
| `stopped_while_running` | Not an answer: the command was stopped while the run was under way. It counts as a run that gave no answer |"""


def file_name(results: Any) -> str:
    """The name both files share, without its suffix."""
    return f"{results['date']}-{results['commit'][:12]}-{results['split']}"


def escaped(text: str) -> str:
    """`text` as it was typed, whatever it holds: no link, tag, table cell or line of
    its own. Markdown takes a backslash before any ASCII punctuation as "print this",
    and a character that doesn't print shows as its UTF-16 code units."""
    return "".join(map(_escaped, text))


def _escaped(char: str) -> str:
    if char in string.punctuation:
        return f"\\{char}"
    if char.isprintable():
        return char
    units = char.encode("utf-16-be", "surrogatepass").hex()
    return "".join(f"\\u{units[at : at + 4]}" for at in range(0, len(units), 4))


def render(results: Any) -> str:
    """The Markdown of the results file `results`. One that isn't raises a
    ValueError, a LookupError or a TypeError."""
    if results["schema_version"] != SCHEMA_VERSION:
        raise ValueError("another schema version")
    blocks = [
        *_opening(results),
        MEASURED,
        _cases(results),
        RESULTS,
        _figures(results),
        DEFINITIONS,
        f"## Bugs by category\n\n{_categories(results)}",
        *_misses(results),
        *_apart(results),
        *_made(results),
        ANSWERS,
    ]
    return "\n\n".join(blocks) + "\n"


def _table(header: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    lines = [_row(header), "|" + "---|" * len(header), *map(_row, rows)]
    return "\n".join(lines) if len(lines) > 2 else "None."


def _row(cells: Sequence[object]) -> str:
    return f"| {' | '.join(map(str, cells))} |"


def _list(items: Iterable[str]) -> str:
    return "\n".join(f"- {item}" for item in items) or "None."


def _opening(results: Any) -> list[str]:
    split = results["split"]
    return [
        f"# Benchmark results: {SPLITS[split]} split, {results['date']}",
        (
            f"Written by `bench/harness/results.py` from `{file_name(results)}.json`. "
            "Don't edit this file by hand."
        ),
        OPENING[split],
        *(
            f"**{app} is not in this file.** None of the figures below covers it."
            for app in results["apps"]["missing"]
        ),
        *(
            f"**The source changed while {app} was running,** so its numbers can't be "
            "tied to the commit."
            for app, run in results["runs"].items()
            if not run["source_unchanged"]
        ),
    ]


def _cases(results: Any) -> str:
    rows = [
        (app, run["cases"]["bugs"], run["cases"]["benign"], run["specs"])
        for app, run in results["runs"].items()
    ]
    total = ("All apps", *(sum(row[place] for row in rows) for place in (1, 2, 3)))
    return _table(("App", "Bugs", "Harmless changes", "Specs"), [*rows, total])


def _figures(results: Any) -> str:
    figures = results["figures"]
    places = {"All apps": figures["total"], **figures["by_app"]}
    rows = [
        (what, app, *_cells(found[key]))
        for what, key in PER_APP
        for app, found in places.items()
    ]
    rows += [(what, "All apps", *_cells(figures[key])) for what, key in OVERALL]
    header = ("What", "Apps", "Result", "Interval", "How the interval was computed")
    return _table(header, rows)


def _cells(figure: Any) -> tuple[str, str, str]:
    """A figure's result, its interval, and how the interval was computed or why there
    is none."""
    if not figure["measured"]:
        return NOT_MEASURED, "none", figure["reason"]
    if "median" in figure:
        result = f"{figure['median']} USD over {figure['heals']} attempts"
        if figure["degenerate"]:
            return (
                result,
                "none",
                "Every attempt cost the same, so there is no interval",
            )
        draws = f"{figure['resamples']} resamples, seed {figure['seed']}"
        interval = f"{figure['lower']} to {figure['upper']} USD"
        return result, interval, f"{_how(figure)}, {draws}"
    result = f"{figure['count']} of {figure['total']}"
    if "method" not in figure:
        return result, "none", "A plain count, so it has no interval"
    interval = f"{figure['lower']:.1%} to {figure['upper']:.1%}"
    return f"{result} ({figure['point']:.1%})", interval, _how(figure)


def _how(figure: Any) -> str:
    how = f"{figure['method']}, {figure['sidedness']}, {figure['level']}"
    assumed = figure.get("assumption")
    return f"{how}; assumes {assumed}" if assumed else how


def _categories(results: Any) -> str:
    rows = []
    for category, found in results["figures"]["by_category"].items():
        detected, exact = _cells(found["detected"]), _cells(found["exact_match"])
        general = found["invariants_only"]
        hows = [detected[2], exact[2]]
        if not general["measured"]:
            hows.append(general["reason"])
        how = "; ".join(dict.fromkeys(hows))
        rows.append((category, *detected[:2], *exact[:2], _cells(general)[0], how))
    header = (
        *("Category", "Detected", "Interval", "Matched exactly", "Interval"),
        *("Found only by a general page check", "How the intervals were computed"),
    )
    return _table(header, rows)


def _misses(results: Any) -> list[str]:
    opening = (
        f"## Misses\n\nLook a case up by its ID in `{_manifest(results)}`. Expectations "
        "are numbered from 0, in the spec file's order."
    )
    return [opening, *(_missed(results, *each) for each in MISSES)]


def _missed(results: Any, title: str, key: str) -> str:
    """One kind of miss. A pair with no row in the manifest had nothing to be."""
    has_row = key not in NO_ROW
    rows = [
        (
            *_place(miss),
            *([_expected(miss["expected"])] if has_row else []),
            _given(miss["given"]),
        )
        for miss in results["misses"][key]
    ]
    known = ("Should have been",) if has_row else ()
    return f"### {title}\n{_table(('Case', 'Spec', *known, 'The tool said'), rows)}"


def _manifest(results: Any) -> str:
    return f"bench/manifest.{results['manifest']['version']}.json"


def _place(found: Any) -> tuple[str, str]:
    return found["case"] or CLEAN, found["spec"]


def _expected(row: Any) -> str:
    return _said(row["verdict"], row)


def _given(run: Any) -> str:
    parts = [_said(run["outcome"], run)]
    if not run["every_check_decided"]:
        parts.append("not every check was decided")
    if not run["every_page_settled"]:
        parts.append("a page was still loading")
    return "; ".join(parts)


def _said(verdict: str, found: Any) -> str:
    """A verdict and what failed under it, leaving out what it has none of."""
    failed = []
    if found["expectations"]:
        failed.append(f"expectation {', '.join(map(str, found['expectations']))}")
    if found["invariants"]:
        failed.append(", ".join(found["invariants"]))
    return f"{verdict}: {'; '.join(failed)}" if failed else verdict


def _apart(results: Any) -> list[str]:
    repeated = _table(
        ("Case", "Spec", "First run", "Repeat"),
        [(*_place(each), *each["outcomes"]) for each in results["repeated"]],
    )
    reason = results["verified"]["reason"]
    return [
        "## Listed apart",
        f"{REPEATED}\n\n{repeated}",
        f"{UNANSWERED}\n\n{_pairs(results['unanswered'])}",
        f"{MODEL_CHECKED} {NOT_MEASURED}: {reason}.\n\n"
        + _pairs(results["model_checked"]),
    ]


def _pairs(found: Any) -> str:
    return _list(": ".join(_place(each)) for each in found)


def _made(results: Any) -> list[str]:
    blocks = ["## How it was run"]
    blocks += [_run(results, app, run) for app, run in results["runs"].items()]
    if results["split"] == "test":
        blocks.append(f"### Runs of the test split\n{_starts(results)}")
    freeze = results["freeze"]
    prints = (
        f"Case list (`{_manifest(results)}`): `{results['manifest']['hash']}`",
        f"Split: {_frozen(freeze['split'])}",
        f"Test cases, their specs and their checks: {_frozen(freeze['content'])}",
    )
    return [*blocks, f"### Fingerprints\n{_list(prints)}"]


def _frozen(held: str | None) -> str:
    return "not frozen yet" if held is None else f"`{held}`"


def _run(results: Any, app: str, run: Any) -> str:
    machine = run["machine"]
    system = f"{escaped(machine['os'])}, {escaped(machine['architecture'])}"
    first, *others = run["commands"]
    lines = (
        f"Commit: `{results['commit']}`",
        f"Command: {escaped(first)}",
        f"Machine: {system}, Chromium {escaped(machine['chromium'])}",
        f"Models: {'; '.join(_model(*each) for each in run['models'].items())}",
        f"Price list: {escaped(run['price_map'])}",
        f"Spent on models: {run['spent_usd']} USD",
        *_stops(run, others),
    )
    return f"### {app}\n{_list(lines)}"


def _stops(run: Any, others: Sequence[str]) -> list[str]:
    """Each stop, with the one of the `others` that resumed after it, and then the
    runs that stops cut short."""
    if not (run["stops"] or others):
        return ["Stops: none"]
    lines = []
    for stop, command in zip(run["stops"], others, strict=True):
        after, why = stop["after_run"], STOPS[stop["why"]]
        when = f"after run {after}" if after else "before run 1"
        lines.append(f"Stopped {when}: {why}. Resumed with: {escaped(command)}")
    cut = run["stopped_runs"]
    spent = [
        f"Run {each['run']} ({': '.join(_place(each))}) spent {each['spent_usd']} USD."
        for each in cut
    ]
    told = f"{len(cut)}. {' '.join(spent)} {CUT_SHORT}" if cut else "none"
    return [*lines, f"Runs cut short by a stop: {told}"]


def _model(role: str, model: Any) -> str:
    name, provider = escaped(model["model"]), escaped(model["provider"])
    effort, fallback = (escaped(model[key] or "none") for key in ("effort", "fallback"))
    return f"{escaped(role)}: {name} ({provider}), effort {effort}, fallback {fallback}"


def _starts(results: Any) -> str:
    runs = results["runs"]
    rows = [
        (
            each["app"],
            each["number"],
            each["started_at"],
            f"`{each['commit']}`",
            "yes" if runs[each["app"]]["start"] == each["number"] else "no",
            "none" if each["reason"] is None else escaped(each["reason"]),
        )
        for each in results["starts"]
    ]
    header = (
        *("App", "Run", "Started", "Commit", "In this file"),
        "Reason for running again",
    )
    return _table(header, rows)
