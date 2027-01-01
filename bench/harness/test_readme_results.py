"""Tests for readme_results.py: results files in, README's results section out (#398).

The files are `test_results_table.repeated` and `test_comparison.dev`, made up, in
throwaway folders, and in one test what `results.py write` gives for faked runs. Their
numbers measure nothing. No Docker, no browser and no provider key, and Git only for the
faked runs.

Run: uv run pytest bench/harness/test_readme_results.py
"""

import json
import re
import runpy
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from functools import reduce
from io import StringIO
from itertools import count, product
from operator import getitem
from pathlib import Path
from typing import Any
from unittest.mock import patch

import manifest
import readme_results
from comparison import CHANCE
from results_table import (
    CLEAN,
    DEFINED,
    FLAKE_RUNS_TEXT,
    MEASURED_TEXT,
    MISSES,
    OPENING,
    PER_APP,
    RESULTS_TEXT,
    VERIFIED_TEXT,
    escaped,
    file_name,
    render,
)
from test_comparison import dev, judged, unescaped
from test_results import ResultsTestCase
from test_results_table import COMMIT, repeated, rows, start, unmeasured
from test_run import FOUND

FOLDER = "bench/results"
COMMAND = "uv run python bench/harness/readme_results.py"
START = (
    "<!-- benchmark results: start. bench/harness/readme_results.py writes what is "
    "between these two lines, and a test compares it with the files it names. -->"
)
END = "<!-- benchmark results: end -->"
MARKED = (
    "README.md: has to have each marker exactly once, on a line of its own, the start "
    "before the end"
)
DIFFERS = (
    "README.md: its results section isn't what the files in its command give. Write it "
    "again with --write"
)
NO_COMMAND = "README.md: its results section has to have its command exactly once, with its files"
# Another line ending, a tab and no newline at the end, none of which may change.
BEFORE, AFTER = "# Fake caf\u00e9\r\n\n\tbefore\n\n", "\n\nafter \r\nthe end"


def two_apps() -> Any:
    """A made-up test-split file of two apps with flake figures. Its second app stands
    last in each object, as no file that `write` gives has it."""
    found = repeated()
    figures, shop = found["figures"], found["runs"]["shop"]
    for part in (found["runs"], found["flake_runs"], figures["by_app"]):
        part["conduit"] = deepcopy(part["shop"])
    found["apps"]["given"] = ["conduit", "shop"]
    found["runs"]["conduit"]["start"] = 1
    found["starts"].insert(0, start(1, None) | {"app": "conduit"})
    shop["commands"].append("again")
    shop["stops"] = [{"after_run": 3, "why": "interrupted"}]
    undetected = found["misses"]["bugs_not_detected"]
    undetected.append(undetected[0] | {"case": "shop-bug-003"})
    return found


class SectionTestCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / FOLDER).mkdir(parents=True)

    def put(self, held: Any, name: str | None = None) -> str:
        """The place of `held`, once it is on disk under its own name or `name`, with a
        Markdown file beside it."""
        place = f"{FOLDER}/{name or file_name(held)}.json"
        text = held if isinstance(held, str) else json.dumps(held)
        (self.root / place).write_text(text)
        (self.root / place).with_suffix(".md").write_text("fake-table\n")
        return place

    def readme(self, text: str) -> Path:
        path = self.root / "README.md"
        path.write_bytes(text.encode())
        return path

    def run_it(self, *argv: str) -> tuple[int, str]:
        shown = StringIO()
        with redirect_stdout(shown), redirect_stderr(shown):
            code = readme_results.main([*argv, "--root", str(self.root)])
        return code, shown.getvalue()

    def printed(self, *places: str) -> str:
        code, shown = self.run_it(*places)
        self.assertEqual(code, 0, shown)
        return shown


def between(text: str, start: str, end: str) -> str:
    """What stands between two headings of the section, each there once."""
    (_, after) = text.split(f"\n{start}\n")
    (found, _) = after.split(f"\n{end}\n")
    return found


NAME = "2026-12-23-cccccccccccc"
LINK = (
    f"[`{COMMIT}`](https://github.com/norbertesekiel47/agentic-qa-platform/commit/"
    f"{COMMIT})"
)
RATE = r"1 of 3 \(33\.3\%\)"
WILSON = r"Wilson score\, two\-sided\, 95\%"
RATED = rf"{RATE} | 6\.2\% to 79\.2\% | {WILSON}"
IN_ONE = rf"{RATE}\, 6\.2\% to 79\.2\%"
COUNTED = r"A plain count\, so it has no interval"
COST = r"0\.03 USD over 3 attempts"
DRAWN = r"percentile bootstrap of the median\, two\-sided\, 95\%\, 10000 resamples\, seed 374"
EXACT = r"exact \(Clopper\-Pearson\)\, one\-sided upper\, 95\%"
SPREAD = r"median 3\.0 s\, slowest 5\.0 s"
NO_BUG = r"not measured\: There was no bug to detect"
MACHINE = r"Fake 1\.0, arm64, Chromium 149\.0\.1\.2"
MODEL = r"claude\-x (anthropic), effort none, fallback none"
# A file has a command from its script's name on, and the section has all that is typed.
RUN = r"uv run python bench\/harness\/run\.py shop \-\-split test"
FLAKE_RUN = r"uv run python bench\/harness\/flake\.py shop \-\-out \.scratch\/x"
VERIFIER = r"claude\-y (anthropic), effort none, fallback none"
NO_CLEAN = r"not measured\: No spec ran on the clean app"
# The whole section, so a changed word, a lost blank line or a part out of its order shows.
WHOLE = rf"""## Benchmark results

{MEASURED_TEXT}

{OPENING["test"]}

| App | Bugs | Harmless changes | Specs |
|---|---|---|---|
| conduit | 3 | 1 | 2 |
| shop | 3 | 1 | 2 |

The apps are open-source web apps that other people wrote. [bench/README.md](bench/README.md) says more about them and the cases.

### What came out

**Source:** [`bench/results/{NAME}-test.json`](bench/results/{NAME}-test.json), or [the same file as tables](bench/results/{NAME}-test.md). Every run was made at commit {LINK}, on version v1 of the benchmark, and the last one ended on 2026\-12\-23. The commands are under *How it was run*, below.

{RESULTS_TEXT}

| What | Result | Interval | How the interval was computed |
|---|---|---|---|
| Bugs detected | {RATED} |
| Bugs matched exactly | {RATED} |
| Detected bugs found only by a general page check | 0 of 2 | none | {COUNTED} |
| Harmless changes repaired | {RATED} |
| False alarms on the clean app | {RATED} |
| Problems reported by other specs | 0 of 2 | none | {COUNTED} |
| Median model cost of a repair attempt | {COST} | 0\.01 to 0\.05 USD | {DRAWN} |
| Unreliable replays | 3 of 60 \(5\.0\%\) | at most 12\.4\% | {EXACT}\; assumes replays are conditionally independent |
| Specs with an unreliable replay | {RATE} | at most 86\.5\% | {EXACT} |
| Model cost of a plain replay | 0 USD over 100 replays | none | No replay asked for a model client\. It isn\'t a sum of costs |

{DEFINED}
- **Unreliable replay:** see *Repeated replays*, below.
- **Plain replay:** the saved script run again as it is, with no model and no repair.

[bench/README.md](bench/README.md#what-the-results-must-say) lists the limits to read with these numbers.

### By app

| What | conduit | shop |
|---|---|---|
| Bugs detected | {IN_ONE} | {IN_ONE} |
| Bugs matched exactly | {IN_ONE} | {IN_ONE} |
| Detected bugs found only by a general page check | 0 of 2 | 0 of 2 |
| Harmless changes repaired | {IN_ONE} | {IN_ONE} |
| False alarms on the clean app | {IN_ONE} | {IN_ONE} |
| Problems reported by other specs | 0 of 2 | 0 of 2 |
| Median model cost of a repair attempt | {COST}\, 0\.01 to 0\.05 USD | {COST}\, 0\.01 to 0\.05 USD |

How the intervals were computed: {WILSON}; {COUNTED}; {DRAWN}.

### By kind of bug

| Kind | Detected | Matched exactly | Found only by a general page check |
|---|---|---|---|
| backend\_5xx | {NO_BUG} | {NO_BUG} | {NO_BUG} |
| broken\_flow | {NO_BUG} | {NO_BUG} | {NO_BUG} |
| data\_display | {NO_BUG} | {NO_BUG} | {NO_BUG} |
| functional | {IN_ONE} | {IN_ONE} | 0 of 2 |
| js\_error | {NO_BUG} | {NO_BUG} | {NO_BUG} |
| visual | {NO_BUG} | {NO_BUG} | {NO_BUG} |

How the intervals were computed: There was no bug to detect; {WILSON}; {COUNTED}.

### Misses

Every miss is here, by its case's ID and its spec. Look a case up by its ID in bench\/manifest\.v1\.json. [The results file's tables](bench/results/{NAME}-test.md#misses) say what each answer should have been and what the tool said.

- **Bugs not detected:** shop\-bug\-001: alpha; shop\-bug\-003: alpha
- **Bugs detected but not matched exactly:** shop\-bug\-002: beta
- **Harmless changes not repaired:** shop\-benign\-001: beta
- **False alarms on the clean app:** clean app: alpha
- **Problems reported by other specs:** shop\-bug\-001: beta
- **Runs repeated because the first gave no answer:** clean app: beta (unreachable, then passed)
- **Specs that gave no answer twice, where none was expected:** shop\-bug\-002: alpha

### Repeated replays

{FLAKE_RUNS_TEXT}

- **Specs that never passed.** Each has a broken script, not an unreliable one, and is in neither rate above: shop\: gamma
- **Specs that both passed and failed:** shop\: alpha

| App | Spec | Steps | Cold | Back to back |
|---|---|---|---|---|
| shop | alpha | 12 | {SPREAD} | {SPREAD}\; sample 3\: unreachable\; sample 5\: inconclusive |
| shop | beta | 9\, so not a 10\-step time | {SPREAD} | {SPREAD} |

Cold is a spec's first replay after the app's containers were recreated, in a new browser. Back to back is the same spec replayed again at once. A time is the replay's own, with the spec's reset, and leaves out starting and stopping the tool. There is no single time over several specs, and no interval. These times were measured on the machine named below. No time was measured on hosted machines. That is milestone M6's.

### How it was run

| App | Runs | Command | Models | Machine | Spent on models |
|---|---|---|---|---|---|
| conduit | test split | {RUN} | healer: {MODEL} | {MACHINE} | 0\.09 USD |
| shop | test split | {RUN}; uv run python again | healer: {MODEL} | {MACHINE} | 0\.09 USD |
| conduit | repeated replays | {FLAKE_RUN} | none | {MACHINE} | none |
| shop | repeated replays | {FLAKE_RUN} | none | {MACHINE} | none |

### Runs of the test split

| App | Run | Started | Commit | In this section | Reason for running again |
|---|---|---|---|---|---|
| conduit | 1 | 2026\-12\-21T09\:00\:00Z | {COMMIT} | yes | none |
| shop | 1 | 2026\-12\-21T09\:00\:00Z | {COMMIT} | no | none |
| shop | 2 | 2026\-12\-22T09\:00\:00Z | {COMMIT} | yes | Power cut |

### Development numbers, not published results

{OPENING["dev"]}

{CHANCE}

Every run in this part was made at commit {LINK}. Each figure is over every app in the files: conduit and shop.

| Configuration | Its overlay sets | Bugs detected | Bugs matched exactly | Detected bugs found only by a general page check | Harmless changes repaired | False alarms on the clean app | Problems reported by other specs | Median model cost of a repair attempt |
|---|---|---|---|---|---|---|---|---|
| baseline | nothing | {IN_ONE} | {IN_ONE} | 0 of 2 | {IN_ONE} | {IN_ONE} | 0 of 2 | {COST}\, 0\.01 to 0\.05 USD |
| tree\-only | heal\.perception: tree\_only | {IN_ONE} | {IN_ONE} | 0 of 2 | {IN_ONE} | {IN_ONE} | 0 of 2 | {COST}\, 0\.01 to 0\.05 USD |

- Bugs detected: {WILSON}
- Bugs matched exactly: {WILSON}
- Detected bugs found only by a general page check: {COUNTED}
- Harmless changes repaired: {WILSON}
- False alarms on the clean app: {WILSON}
- Problems reported by other specs: {COUNTED}
- Median model cost of a repair attempt: {DRAWN}

| Configuration | Perception | Models | File | Commands |
|---|---|---|---|---|
| baseline | conduit and shop: tree\_only | conduit and shop: healer: {MODEL} | [`{NAME}-dev.json`](bench/results/{NAME}-dev.json) | {RUN}; {RUN} |
| tree\-only | conduit and shop: tree\_only | conduit and shop: healer: {MODEL} | [`{NAME}-dev-tree-only.json`](bench/results/{NAME}-dev-tree-only.json) | {RUN}; {RUN} |

**Checks that a model makes.** {VERIFIED_TEXT}

| App | Model | Bugs detected | Bugs matched exactly | False alarms on the clean app | Runs with a bug where the model gave no verdict | Runs of the clean app where the model gave no verdict | Spent on the model |
|---|---|---|---|---|---|---|---|
| conduit | verifier: {VERIFIER} | {IN_ONE} | {IN_ONE} | {NO_CLEAN} | 1 of 4 | {NO_CLEAN} | 0\.0625 USD |
| shop | verifier: {VERIFIER} | {IN_ONE} | {IN_ONE} | {NO_CLEAN} | 1 of 4 | {NO_CLEAN} | 0\.25 USD |

What to read with these numbers:
- fake\-note

The verified tables are in the baseline's file. Their commands:
- conduit, judged by claude\-y: uv run python fake\-command
- shop, judged by claude\-y: uv run python fake\-command

---

This section is made from the files in this command. A test fails when the two differ, so don't edit it by hand.

```bash
{COMMAND} bench/results/{NAME}-test.json bench/results/{NAME}-dev.json bench/results/{NAME}-dev-tree-only.json
```
"""


def numbered(figures: Any) -> None:
    """Give every rate, count and median in `figures` a count, an interval and words that
    no other one has."""
    number = count(10)

    def change(found: Any) -> None:
        if not isinstance(found, dict):
            return
        if "total" in found and "count" in found:
            found["count"] = next(number)
        if "median" in found and "heals" in found:
            found["heals"] = next(number)
        if "method" in found:
            found["level"] = f"level {next(number)}"
            upper = next(number)
            found["upper"] = f"0.{upper}" if "heals" in found else upper / 1000
        for each in found.values():
            change(each)

    change(figures)


class SectionTests(SectionTestCase):
    def files(self) -> tuple[str, str, str]:
        """A test file, a baseline with two verified tables, and an ablation."""
        baseline = dev()
        tables = [judged(), judged(app="shop", cost_usd="0.25")]
        baseline["verified"] = {"measured": True, "tables": tables}
        return self.put(two_apps()), self.put(baseline), self.put(dev("tree-only"))

    def test_the_whole_section_follows_the_layout(self) -> None:
        self.maxDiff = None
        self.assertEqual(self.printed(*self.files()), WHOLE)

    def test_the_order_of_the_dev_files_and_of_the_keys_changes_nothing(self) -> None:
        test, baseline, ablation = self.files()
        self.assertEqual(self.printed(test, ablation, baseline), WHOLE)
        for place in (test, baseline, ablation):
            held = json.loads((self.root / place).read_text())
            self.put(json.dumps(held, sort_keys=True), Path(place).stem)
        self.assertEqual(self.printed(test, baseline, ablation), WHOLE)

    def test_without_dev_files_there_is_no_dev_part(self) -> None:
        text = self.printed(self.put(two_apps()))
        before, _, after = WHOLE.partition("### Development numbers")
        command = f"{COMMAND} bench/results/{NAME}-test.json\n```\n"
        closing = after[after.index("---\n\nThis section") : after.index(COMMAND)]
        self.assertEqual(text, f"{before}{closing}{command}")

    def test_each_figure_is_the_one_in_the_files_own_markdown(self) -> None:
        held = two_apps()
        numbered(held["figures"])
        own, text = render(held), self.printed(self.put(held))
        came_out = between(text, "### What came out", "### By app")
        by_app = between(text, "### By app", "### By kind of bug")
        ways = set()
        apps = ("conduit", "shop")
        for what, _ in PER_APP:
            found = {row[1]: row[2:] for row in rows(own, what)}
            (total,), (each,) = rows(came_out, what), rows(by_app, what)
            self.assertEqual(unescaped(total[1:]), found["All apps"], what)
            self.assertEqual(
                unescaped(each[1:]), [self.in_one(*found[app]) for app in apps], what
            )
            ways |= {found[app][2] for app in apps}
        self.assertEqual(self.ways(by_app), ways)
        plain = "Model cost of a plain replay"
        for what in ("Unreliable replays", "Specs with an unreliable replay", plain):
            ((_, _, *cells),), (row,) = rows(own, what), rows(came_out, what)
            self.assertEqual(unescaped(row[1:]), cells, what)

    def test_each_kinds_figures_are_those_in_the_files_own_markdown(self) -> None:
        held = two_apps()
        numbered(held["figures"])
        own, text = render(held), self.printed(self.put(held))
        by_kind = between(text, "### By kind of bug", "### Misses")
        # The file's own table has no words for a plain count in this place.
        ways = {"A plain count, so it has no interval"}
        for kind in held["figures"]["by_category"]:
            ((_, *cells, general, how),) = rows(own, kind)
            reason = how if general == "not measured" else ""
            wanted = [
                self.in_one(cells[0], cells[1], reason),
                self.in_one(cells[2], cells[3], reason),
                self.in_one(general, "none", reason),
            ]
            (row,) = rows(by_kind, escaped(kind))
            self.assertEqual(unescaped(row[1:]), wanted, kind)
            ways |= set(how.split("; "))
        self.assertEqual(self.ways(by_kind), ways)

    def in_one(self, result: str, interval: str, how: str) -> str:
        if result == "not measured":
            return f"{result}: {how}"
        return result if interval == "none" else f"{result}, {interval}"

    def ways(self, part: str) -> set[str]:
        """Each way that the one line under a table has, which it has once."""
        opening = "How the intervals were computed: "
        (line,) = (each for each in part.splitlines() if each.startswith(opening))
        found = unescaped(line.removeprefix(opening).removesuffix(".").split("; "))
        self.assertEqual(len(found), len(set(found)))
        return set(found)

    def test_without_flake_reports_each_place_says_not_measured_and_why(self) -> None:
        held = two_apps()
        for name in ("flake", "replay_time", "strict_replay_cost"):
            held["figures"][name] = unmeasured(f"No {name} yet")
        del held["flake_runs"]
        text = self.printed(self.put(held))
        for what, name in (
            ("Unreliable replays", "flake"),
            ("Model cost of a plain replay", "strict_replay_cost"),
        ):
            (row,) = rows(text, what)
            self.assertEqual(
                unescaped(row), [what, "not measured", "none", f"No {name} yet"]
            )
        self.assertNotIn("10-step replay", text)
        self.assertEqual(
            between(text, "### Repeated replays", "### How it was run"),
            f"""
{FLAKE_RUNS_TEXT}

- **Which specs failed a replay:** not measured\\: No flake yet
- **How long a replay takes:** not measured\\: No replay\\_time yet

No time was measured on hosted machines. That is milestone M6's.
""",
        )
        made = between(text, "### How it was run", "### Runs of the test split")
        self.assertNotIn("repeated replays", made)

    def test_a_list_with_nothing_in_it_says_none(self) -> None:
        held = two_apps() | {"repeated": [], "unanswered": []}
        held["misses"] = {kind: [] for kind in held["misses"]}
        held["figures"]["flake"] |= {"broken": [], "flaky": []}
        text = self.printed(self.put(held))
        missed = between(text, "### Misses", "### Repeated replays").splitlines()
        self.assertEqual(
            [line for line in missed if line.startswith("- ")],
            [
                "- **Bugs not detected:** None.",
                "- **Bugs detected but not matched exactly:** None.",
                "- **Harmless changes not repaired:** None.",
                "- **False alarms on the clean app:** None.",
                "- **Problems reported by other specs:** None.",
                "- **Runs repeated because the first gave no answer:** None.",
                (
                    "- **Specs that gave no answer twice, where none was expected:** "
                    "None."
                ),
            ],
        )
        self.assertIn("and is in neither rate above: None.\n", text)
        self.assertIn("- **Specs that both passed and failed:** None.\n", text)

    def test_an_app_that_a_file_lacks_is_said_in_that_files_part(self) -> None:
        held, baseline = two_apps(), dev()
        held["apps"]["missing"], baseline["apps"]["missing"] = ["one-app"], ["other"]
        text = self.printed(self.put(held), self.put(baseline))
        test, _, later = text.partition("### Development numbers")
        for part, app in ((test, r"one\-app"), (later, "other")):
            said = (
                f"\n\n**{app} is not in these files.** No figure below covers it.\n\n"
            )
            self.assertEqual((part.count(said), text.count(said)), (1, 1))

    def test_a_baseline_without_a_verified_table_says_why(self) -> None:
        text = self.printed(self.put(two_apps()), self.put(dev()))
        after = text.partition(f"{VERIFIED_TEXT}\n\n")[2]
        self.assertTrue(
            after.startswith("not measured\\: No verified table yet\n\n---")
        )
        self.assertNotIn("Their commands", text)


class PrintTests(SectionTestCase):
    def test_it_prints_the_section_and_writes_nothing(self) -> None:
        """In a folder that isn't a repository, and with a README to leave alone."""
        places = self.put(two_apps()), self.put(dev())
        (self.root / "README.md").write_text("# Fake\n")

        def files() -> dict[Path, tuple[bytes, int]]:
            return {
                path: (path.read_bytes(), path.stat().st_mtime_ns)
                for path in self.root.rglob("*")
                if path.is_file()
            }

        before = files()
        self.assertEqual(len(before), 5)
        self.assertTrue(self.printed(*places).startswith("## Benchmark results\n"))
        self.assertEqual(files(), before)
        self.assertFalse((self.root / ".git").exists())

    def test_the_file_itself_is_the_command(self) -> None:
        script, shown = readme_results.__file__, StringIO()
        with (
            patch("sys.argv", [script, "fake.json"]),
            redirect_stderr(shown),
            self.assertRaises(SystemExit) as ended,
        ):
            runpy.run_path(script, run_name="__main__")
        self.assertEqual(ended.exception.code, 2)
        self.assertTrue(shown.getvalue().startswith("error: file 1: not "))


class WrittenTests(ResultsTestCase):
    def test_what_write_gives_makes_a_section(self) -> None:
        """From faked runs of the test split and faked flake runs of both apps."""
        ends = {("", "beta"): [FOUND], ("tst2", "alpha"): [FOUND]}
        folders = (
            self.finish(ends=ends, split="test"),
            self.finish("shop", split="test"),
        )
        flakes = self.flaked(), self.flaked("shop")
        found = self.written(*folders, flakes=flakes)
        (place,) = (path for path in self.files() if path.suffix == ".json")
        shown = StringIO()
        argv = [f"{FOLDER}/{place.name}", "--root", str(self.root)]
        with redirect_stdout(shown), redirect_stderr(shown):
            code = readme_results.main(argv)
        text = shown.getvalue()
        self.assertEqual(code, 0, text)
        begun = between(text, "### Runs of the test split", "---").splitlines()
        self.assertEqual(len(found["starts"]), 2)
        for each in found["starts"]:
            cells = (each["app"], str(each["number"]), escaped(each["started_at"]))
            row = f"| {' | '.join(cells)} | {each['commit']} | yes | none |"
            self.assertIn(row, begun)
        missed = between(text, "### Misses", "### Repeated replays").splitlines()
        none = {kind for kind, pairs in found["misses"].items() if not pairs}
        self.assertEqual(none, {"bugs_not_matched_exactly"})
        for title, key in MISSES:
            pairs = [
                f"{escaped(each['case'] or CLEAN)}: {escaped(each['spec'])}"
                for each in found["misses"][key]
            ]
            self.assertIn(f"- **{title}:** {'; '.join(pairs) or 'None.'}", missed)


class WriteTests(SectionTestCase):
    def test_it_changes_what_is_between_the_markers_alone(self) -> None:
        path = self.readme(f"{BEFORE}{START}\n{END}{AFTER}")
        test, baseline, ablation = (
            self.put(held) for held in (two_apps(), dev(), dev("tree-only"))
        )
        text = self.printed(test, baseline, ablation)
        wanted = f"{BEFORE}{START}\n{text}{END}{AFTER}".encode()
        for places in (
            (baseline, ablation),
            (baseline, ablation),
            (ablation, baseline),
        ):
            code, shown = self.run_it(test, *places, "--write")
            self.assertEqual((code, shown), (0, f"{path}\n"))
            self.assertEqual(path.read_bytes(), wanted)
        # What stood there goes, whatever it was.
        self.readme(f"{BEFORE}{START}\nfake-old\n\ntext\n{END}{AFTER}")
        self.assertEqual(self.run_it(test, baseline, ablation, "--write")[0], 0)
        self.assertEqual(path.read_bytes(), wanted)

    def test_a_readme_without_each_marker_once_in_order_is_refused(self) -> None:
        place = self.put(two_apps())
        for name, lines in {
            "none": ["fake-text"],
            "the start alone": [START],
            "the end alone": [END],
            "the start twice": [START, START, END],
            "the end twice": [START, END, END],
            "both twice": [START, END, START, END],
            "the wrong order": [END, START],
            "in a line with more": [f"See {START}", END],
            "one again in a line with more": [START, END, f"See {END}"],
        }.items():
            with self.subTest(name):
                path = self.readme("\n".join(["# Fake", *lines, "after", ""]))
                before = path.read_bytes()
                self.assertEqual(
                    self.run_it(place, "--write"), (2, f"error: {MARKED}\n")
                )
                self.assertEqual(path.read_bytes(), before)
                # To print the section, README isn't asked.
                self.printed(place)


class RefusalTests(SectionTestCase):
    """Each refusal in its own words, in both modes, with README as it was."""

    def refuses(self, said: str, *places: str) -> None:
        path = self.readme(f"{START}\nfake-old\n{END}\n")
        before = path.read_bytes()
        for mode in ((), ("--write",)):
            self.assertEqual(self.run_it(*places, *mode), (2, f"error: {said}\n"))
        self.assertEqual(path.read_bytes(), before)

    def test_a_place_of_another_shape(self) -> None:
        test, other = self.put(two_apps()), self.put(dev())
        said = "not bench/results/NAME.json with a name that `write` gives"
        for place, number in ((test, 1), (other, 2)):
            name = Path(place).name
            for typed in (
                f"{FOLDER}/fake.json",
                f"./{place}",
                f"{FOLDER}/../results/{name}",
                f"bench/other/{name}",
                str(self.root / place),
                place.replace(".json", ".md"),
                f"{place}\n",
                "",
            ):
                with self.subTest(typed, number=number):
                    places = (typed,) if number == 1 else (test, typed)
                    self.refuses(f"file {number}: {said}", *places)

    def test_a_file_of_the_wrong_split_by_its_name(self) -> None:
        test, baseline = self.put(two_apps()), self.put(dev())
        overlaid = self.put(two_apps(), f"{NAME}-test-tree-only")
        said = "split: the first file has to be a test split's, without an overlay"
        for place in (baseline, self.put(dev("tree-only")), overlaid):
            self.refuses(f"{place}: {said}", place, baseline)
        said = "split: the table is of the dev split alone"
        for place in (test, overlaid):
            self.refuses(f"{place}: {said}", test, baseline, place)

    def test_a_file_that_is_not_there(self) -> None:
        test, other = self.put(two_apps()), self.put(dev())
        said = "no such file, or not one to read"
        (self.root / other).unlink()
        self.refuses(f"{other}: {said}", test, other)
        (self.root / other).mkdir()
        self.refuses(f"{other}: {said}", test, other)
        table = (self.root / test).with_suffix(".md")
        table.unlink()
        linked = f"{FOLDER}/{table.name}: no such file, and the section links to it"
        self.refuses(linked, test, other)
        (self.root / test).unlink()
        self.refuses(f"{test}: {said}", test, other)

    def test_a_file_that_is_no_results_file(self) -> None:
        test, other = self.put(two_apps()), self.put(dev())
        for place, held in ((test, two_apps()), (other, dev())):
            without = deepcopy(held)
            del without["figures"]["total"]["off_target"]
            for name, wrong in {
                "not JSON": "fake-text",
                "nested too deep": "[" * 1_000_000,
                "a list": [],
                "another schema": held | {"schema_version": 2},
                "a list for the runs": held | {"runs": []},
                "a figure short": without,
            }.items():
                with self.subTest(name, place=place):
                    self.put(wrong, Path(place).stem)
                    self.refuses(f"{place}: not a results file", test, other)
            self.put(held)
        self.printed(test, other)

    def test_a_list_or_an_object_where_one_value_is_printed(self) -> None:
        """Put into a sentence, either would show as Python writes it, and `escaped`
        leaves the strings in a list as they are."""
        test, other = self.put(two_apps()), self.put(dev())
        detected, timed = ("figures", "total", "detected"), "replay_time"
        cost, flake = ("figures", "strict_replay_cost"), ("figures", "flake")
        first = ("figures", timed, "specs", 0)
        baseline = dev() | {"verified": {"measured": True, "tables": [judged()]}}
        for place, held, paths in (
            (
                test,
                two_apps(),
                (
                    *((*detected, key) for key in ("method", "count", "level")),
                    ("figures", "by_app", "shop", "off_target", "count"),
                    ("figures", "by_category", "visual", "detected", "reason"),
                    *((*cost, key) for key in ("usd", "replays")),
                    (*flake, "pooled", "assumption"),
                    (*flake, "incidence", "method"),
                    *((*flake, "broken", 0, key) for key in ("app", "spec")),
                    *((*first, key) for key in ("app", "spec", "steps")),
                    (*first, "cold", "seconds", "median"),
                    (*first, "back_to_back", "outcomes", 2),
                    ("manifest", "version"),
                    ("apps", "missing"),
                    *(("runs", "shop", "machine", key) for key in ("os", "chromium")),
                    ("runs", "shop", "models", "healer", "model"),
                    ("runs", "shop", "commands", 1),
                    ("runs", "shop", "spent_usd"),
                    ("flake_runs", "shop", "machine", "architecture"),
                    ("flake_runs", "shop", "commands", 0),
                    *(("starts", 0, key) for key in ("number", "started_at", "commit")),
                    ("starts", 2, "reason"),
                    *(("misses", "bugs_not_detected", 0, k) for k in ("case", "spec")),
                    ("repeated", 0, "outcomes", 1),
                    ("unanswered", 0, "spec"),
                ),
            ),
            (
                other,
                baseline,
                (
                    ("runs", "shop", "commands", 0),
                    ("runs", "shop", "perception"),
                    ("verified", "tables", 0, "command"),
                    ("verified", "tables", 0, "model", "model"),
                ),
            ),
        ):
            for path, wrong in product(paths, (["<z>"], {"<z>": "<z>"})):
                with self.subTest(path, wrong=type(wrong).__name__):
                    changed = deepcopy(held)
                    *parents, last = path
                    value = [[wrong]] if last == "missing" else wrong
                    reduce(getitem, parents, changed)[last] = value
                    self.put(changed, Path(place).stem)
                    self.refuses(f"{place}: not a results file", test, other)
            self.put(held)
        self.printed(test, other)

    def test_a_file_that_is_not_what_its_name_says(self) -> None:
        test, other = self.put(two_apps()), self.put(dev())
        said = "not the name that its contents give"
        for place, held in ((test, two_apps()), (other, dev())):
            for change in (
                {"date": "2026-12-24"},
                {"commit": "d" * 40},
                {"split": "dev", "starts": None}
                if place == test
                else {"split": "test"},
                {"overlay": dev("tree-only")["overlay"]},
            ):
                if "split" in change and place == other:
                    change["starts"] = []
                with self.subTest(place, change=[*change]):
                    self.put(held | change, Path(place).stem)
                    self.refuses(f"{place}: {said}", test, other)
            self.put(held)

    def test_a_run_whose_source_changed_and_a_commit_that_is_no_full_id(self) -> None:
        test, other = self.put(two_apps()), self.put(dev())
        said = "source_unchanged: false, so no commit has these numbers"
        for place, held in ((test, two_apps()), (other, dev())):
            moved = deepcopy(held)
            moved["runs"]["shop"]["source_unchanged"] = False
            self.put(moved)
            self.refuses(f"{place}: {said}", test, other)
            for commit in (COMMIT[:12], f"{COMMIT[:39]}`", f"{COMMIT}\n", COMMIT * 2):
                with self.subTest(place, commit=commit):
                    self.put(held | {"commit": commit})
                    self.refuses(f"{place}: commit: not a full ID", test, other)
            self.put(held)

    def test_dev_files_that_one_table_cannot_hold(self) -> None:
        test, baseline = self.put(two_apps()), self.put(dev())
        ablation = self.put(dev("tree-only"))
        said = "overlay: no file is the baseline, which has none"
        self.refuses(said, test, ablation)
        self.refuses(
            f"{baseline}: overlay: that of {baseline} too", test, *[baseline] * 2
        )
        other = dev("tree-only") | {"commit": f"{COMMIT[:39]}d"}
        self.put(other)
        said = f"{ablation}: commit: not that of {baseline}"
        self.refuses(said, test, ablation, baseline)

    def test_the_test_file_and_the_dev_files_can_be_of_two_commits(self) -> None:
        text = self.printed(
            self.put(two_apps() | {"commit": "d" * 40}), self.put(dev())
        )
        for commit in ("d" * 40, COMMIT):
            self.assertIn(f"made at commit [`{commit}`](", text)

    def test_the_refusals_come_in_their_order(self) -> None:
        """A command with every fault, which loses them one at a time."""
        readme = self.readme("fake-text\n")
        alone = f"{FOLDER}/{NAME}-dev-tree-only.json"
        place = f"{FOLDER}/{NAME}-test.json"

        def first(said: str, typed: str = place) -> None:
            argv = (typed, alone, "--write")
            self.assertEqual(self.run_it(*argv), (2, f"error: {said}\n"))
            self.assertEqual(readme.read_text(), "fake-text\n")

        place_of = "file 1: not bench/results/NAME.json with a name that `write` gives"
        first(place_of, "fake.json")
        split = "split: the first file has to be a test split's, without an overlay"
        first(f"{alone}: {split}", alone)
        first(f"{place}: no such file, or not one to read")
        (self.root / place).write_text("fake-text")
        table = place.replace(".json", ".md")
        first(f"{table}: no such file, and the section links to it")
        held = two_apps() | {"commit": COMMIT[:12], "date": "2026-12-24"}
        held["runs"]["shop"]["source_unchanged"] = False
        self.put("fake-text", Path(place).stem)
        first(f"{place}: not a results file")
        self.put(held, Path(place).stem)
        first(f"{place}: not the name that its contents give")
        self.put(held | {"date": "2026-12-23"})
        said = "source_unchanged: false, so no commit has these numbers"
        first(f"{place}: {said}")
        self.put(two_apps() | {"commit": COMMIT[:12]})
        first(f"{place}: commit: not a full ID")
        self.put(two_apps())
        first(f"{alone}: no such file, or not one to read")
        self.put(dev("tree-only"))
        first("overlay: no file is the baseline, which has none")
        self.assertEqual(self.run_it(place, "--write"), (2, f"error: {MARKED}\n"))

    def test_an_error_that_is_not_our_own_shows_its_types_name_alone(self) -> None:
        place = self.put(two_apps())
        self.assertEqual(
            self.run_it(place, "--write"), (2, "error: FileNotFoundError\n")
        )
        (self.root / "README.md").write_bytes(b"\xff fake")
        self.assertEqual(
            self.run_it(place, "--write"), (2, "error: UnicodeDecodeError\n")
        )


class CheckTests(SectionTestCase):
    """What the one test of this repository's own README, below, would find in it."""

    def setUp(self) -> None:
        super().setUp()
        self.test, self.baseline = self.put(two_apps()), self.put(dev())
        self.path = self.readme(f"{BEFORE}{START}\n{END}{AFTER}")
        code, shown = self.run_it(self.test, self.baseline, "--write")
        self.assertEqual(code, 0, shown)
        self.text = self.path.read_bytes().decode()

    def passes(self) -> None:
        readme_results.check(self.root)

    def fails(self, said: str) -> None:
        with self.assertRaises(ValueError) as caught:
            readme_results.check(self.root)
        self.assertEqual(str(caught.exception), said)

    def edited(self, old: str, new: str) -> None:
        """README with the first `old` in it changed."""
        self.assertIn(old, self.text)
        self.readme(self.text.replace(old, new, 1))

    def test_this_repositorys_readme_passes(self) -> None:
        readme_results.check(manifest.REPO_ROOT)

    def test_a_readme_without_the_section_passes(self) -> None:
        self.readme("# Fake\n\nSee bench/harness/readme_results.py.\n")
        self.passes()

    def test_a_section_that_was_just_written_passes(self) -> None:
        self.passes()
        self.readme(f"{self.text}\nmore")
        self.passes()

    def test_a_section_that_its_files_do_not_give_fails(self) -> None:
        for old, new in (
            (r"1 of 3 \(33\.3\%\)", r"2 of 3 \(33\.3\%\)"),
            (r"1 of 3 \(33\.3\%\)", r"1 of 3 \(33\.4\%\)"),
            (r"; shop\-bug\-003: alpha", ""),
            ("### Misses", "### Misses "),
            (f"```\n{END}", f"```\n\n{END}"),
            (f"```\n{END}", f"```\r\n{END}"),
            (f"{START}\n", f"{START}\nfake-text\n"),
        ):
            with self.subTest(old, new=new):
                self.edited(old, new)
                self.fails(DIFFERS)

    def test_a_file_that_changed_after_the_section_was_written_fails(self) -> None:
        for held in (two_apps(), dev()):
            held["figures"]["total"]["detected"]["count"] = 2
            with self.subTest(held["split"]):
                self.put(held)
                self.fails(DIFFERS)
                self.put(two_apps())
                self.put(dev())
                self.passes()

    def test_a_named_file_that_is_gone_fails(self) -> None:
        for place in (self.baseline, self.test):
            (self.root / place).unlink()
            self.fails(f"{place}: no such file, or not one to read")

    def test_a_command_that_names_other_files_fails(self) -> None:
        other = self.put(two_apps() | {"date": "2026-12-24"})
        typed = f"{COMMAND} {self.test} {self.baseline}"
        for new, said in (
            (f"{COMMAND} {other} {self.baseline}", DIFFERS),
            (f"{COMMAND} {self.test}", DIFFERS),
            (f"{COMMAND}  {self.test} {self.baseline}", DIFFERS),
            (COMMAND, NO_COMMAND),
            (f"{typed}\n{typed}", NO_COMMAND),
            (f"# {typed}", NO_COMMAND),
            (
                f"{typed} --write",
                "file 3: not bench/results/NAME.json with a name that `write` gives",
            ),
        ):
            with self.subTest(new):
                self.edited(typed, new)
                self.fails(said)

    def test_markers_with_nothing_between_them_fail(self) -> None:
        for found in ("", "\n"):
            self.readme(f"{BEFORE}{START}\n{found}{END}{AFTER}")
            self.fails(NO_COMMAND)

    def test_a_section_whose_markers_were_deleted_fails(self) -> None:
        for gone in ((START,), (END,), (START, END)):
            with self.subTest(len(gone)):
                text = self.text
                for marker in gone:
                    text = text.replace(marker, "")
                self.readme(text)
                self.fails(MARKED)


TYPED = f"[x](y)|\n`<z>`{END}"
# What has to keep its shape in a file that `table` takes, or for all files of one table.
KEPT = {"date", "split", "commit", "app", "why", "hash", "manifest", "given"}


class EscapeTests(SectionTestCase):
    """A link, a tag, a table cell, a line and the end marker, in every string."""

    def planted(self, held: Any) -> dict[str, tuple[str, str]]:
        """Put `TYPED`, each time with a number of its own, in place of every string in
        `held` whose key isn't one of `KEPT`. For each, its first and its last key."""
        placed: dict[str, tuple[str, str]] = {}

        def change(found: Any, *path: str) -> Any:
            if isinstance(found, dict):
                return {key: change(each, *path, key) for key, each in found.items()}
            if isinstance(found, list):
                return [change(each, *path) for each in found]
            if not isinstance(found, str) or path[-1] in KEPT:
                return found
            typed = f"#{len(placed)} {TYPED}"
            placed[typed] = path[0], path[-1]
            return typed

        held |= change(held)
        return placed

    def rename(self, held: Any, old: str) -> str:
        """Give the key `old` of an object `TYPED` for a name."""
        new = f"{old} {TYPED}"
        held[new] = held.pop(old)
        return new

    def test_no_string_of_a_file_breaks_out(self) -> None:
        held, baseline, ablation = two_apps(), dev(), dev("tree-only")
        baseline["verified"] = {"measured": True, "tables": [judged(app=TYPED)]}
        for each in (held, baseline, ablation):
            model = each["runs"]["shop"]["models"]["healer"]
            model |= {"effort": "low", "fallback": "fake-model"}
        held["apps"]["missing"] = ["fake-app"]
        cold = held["figures"]["replay_time"]["specs"][0]["cold"]
        cold["seconds"] = unmeasured("fake-reason")
        ours, theirs = self.planted(held), self.planted(baseline)
        # The name has to be the file's, and the apps those of the baseline.
        name = ablation["overlay"].pop("name")
        self.planted(ablation)
        ablation["overlay"]["name"] = name
        for each in (baseline, ablation):
            each["apps"]["missing"] = [f"missing {TYPED}"]
        names = [
            self.rename(held["figures"]["by_category"], "visual"),
            self.rename(held["runs"]["shop"]["models"], "healer"),
            self.rename(ablation["overlay"]["values"], "heal.perception"),
            f"missing {TYPED}",
        ]
        by_app = (held["runs"], held["flake_runs"], held["figures"]["by_app"])
        names.extend(self.rename(part, "shop") for part in by_app)
        for each in held["starts"][1:]:
            each["app"] = names[-1]
        places = [self.put(each) for each in (held, baseline, ablation)]
        text = self.printed(*places)

        for typed in names:
            self.assertIn(escaped(typed), text)
        # These are in the file's own Markdown, or in its JSON alone.
        self.assertEqual(
            {path for typed, path in ours.items() if escaped(typed) not in text},
            {
                *(("misses", key) for key in ("verdict", "outcome", "invariants")),
                *(("model_checked", key) for key in ("case", "spec")),
                *(("runs", key) for key in ("ended_at", "perception", "price_map")),
                ("flake_runs", "ended_at"),
                ("verified", "reason"),
            },
        )
        self.assertLessEqual(
            {
                *(("runs", key) for key in ("commands", "perception", "model")),
                *(("figures", key) for key in ("method", "median", "level")),
                *(("verified", key) for key in ("command", "model", "cost_usd")),
                ("verified", "notes"),
            },
            {path for typed, path in theirs.items() if escaped(typed) in text},
        )
        bare = re.sub(r"\\[!-/:-@\[-`{-~]", "", text)
        for part in ("[x", "x]", "(y", ")|", "`<", "<z", "z>", "<!", "-->", END):
            self.assertNotIn(part, bare)

        path = self.readme(f"{BEFORE}{START}\n{END}{AFTER}")
        self.assertEqual(self.run_it(*places, "--write"), (0, f"{path}\n"))
        written = path.read_bytes().decode()
        self.assertEqual((written.count(START), written.count(END)), (1, 1))
        readme_results.check(self.root)
