"""Tests for readme_results.py: results files in, README's results section out (#398).

The files are `test_results_table.repeated` and `test_comparison.dev`, made up, in
throwaway folders, and in one test what `results.py write` gives for faked runs. Their
numbers measure nothing. No Docker, no browser and no provider key, and Git only for the
faked runs.

Run: uv run pytest bench/harness/test_readme_results.py
"""

import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
from itertools import count
from pathlib import Path
from typing import Any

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
RUN = r"bench\/harness\/run\.py shop \-\-split test"
FLAKE_RUN = r"bench\/harness\/flake\.py shop \-\-out \.scratch\/x"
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
| shop | test split | {RUN}; again | healer: {MODEL} | {MACHINE} | 0\.09 USD |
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
- conduit, judged by claude\-y: fake\-command
- shop, judged by claude\-y: fake\-command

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
