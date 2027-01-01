"""Tests for comparison.py: committed results files in, one Markdown document out (#509).

The files are `test_results_table.document`, made up, in a throwaway repository, and in
one test what `results.py write` gives for faked runs. Their numbers measure nothing. No
Docker, no browser and no provider key.

Run: uv run pytest bench/harness/test_comparison.py
"""

import json
import re
import subprocess
import sys
import unittest
from collections.abc import Iterable
from contextlib import redirect_stderr, redirect_stdout
from functools import reduce
from io import StringIO
from itertools import cycle
from operator import getitem
from pathlib import Path
from typing import Any
from unittest.mock import patch

import comparison
from results_table import (
    DEFINITIONS,
    PER_APP,
    RESULTS,
    VERIFIED,
    escaped,
    file_name,
    render,
)
from test_overlays import HAIKU, SONNET
from test_results_table import COMMIT, MEDIAN, RATE, document, rows, unmeasured
from test_results_verified import VerifiedResultsTestCase
from test_starts import Repo

FOLDER = Path("bench/results")
TABLE = f"comparison-{COMMIT[:12]}.md"


def dev(name: str | None = None, value: str = "tree_only") -> Any:
    """A made-up dev file of two apps: the baseline's, or that of the ablation `name`."""
    found = document() | {"split": "dev", "starts": None}
    found["apps"] = {"given": ["conduit", "shop"], "missing": []}
    found["runs"] = {app: document()["runs"]["shop"] for app in ("conduit", "shop")}
    if name is not None:
        values, digest = {"heal.perception": value}, "sha256:" + "e" * 64
        found["overlay"] = {"name": name, "values": values, "hash": digest}
    return found


def judged(**changes: object) -> dict[str, Any]:
    """One made-up verified table."""
    model = {"provider": "anthropic", "model": "claude-y", "effort": None}
    return {
        "app": "conduit",
        "model": model | {"fallback": None},
        "overlay": None,
        "runs": [],
        "detected": RATE,
        "exact_match": RATE,
        "false_positives": unmeasured("No spec ran on the clean app"),
        "no_verdict": {"measured": True, "count": 1, "total": 4},
        "no_verdict_clean": unmeasured("No spec ran on the clean app"),
        "cost_usd": "0.0625",
        "command": "fake-command",
        "machine": document()["runs"]["shop"]["machine"],
        "ended_at": "2026-12-23T10:00:00Z",
        "notes": ["fake-note"],
    } | changes


def compare(root: Path, *places: str) -> tuple[int, str]:
    shown = StringIO()
    with redirect_stdout(shown), redirect_stderr(shown):
        code = comparison.main([*places, "--root", str(root)])
    return code, shown.getvalue()


def own_cells(own: str) -> list[str]:
    """What `own`, a file's own Markdown, says of all its apps for each figure."""
    cells = []
    for title, _ in PER_APP:
        by_app = {row[1]: row[2:] for row in rows(own, title)}
        result, interval, how = by_app["All apps"]
        if result == "not measured":
            cells.append(f"{result}: {how}")
        else:
            cells.append(result if interval == "none" else f"{result}, {interval}")
    return cells


def unescaped(cells: Iterable[str]) -> list[str]:
    return [re.sub(r"\\(.)", r"\1", cell) for cell in cells]


class ComparisonTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Repo(self)
        self.folder = self.repo.root / FOLDER
        self.folder.mkdir(parents=True)

    def put(self, held: Any, name: str | None = None) -> str:
        """The place of `held`, once it is on disk under its own name or `name`."""
        place = FOLDER / f"{name or file_name(held)}.json"
        text = held if isinstance(held, str) else json.dumps(held)
        (self.repo.root / place).write_text(text)
        return place.as_posix()

    def compare(self, *places: str) -> tuple[int, str]:
        return compare(self.repo.root, *places)

    def table(self, *places: str) -> str:
        """What is written for the files at `places`, once they are committed."""
        self.repo.commit()
        path = self.folder / TABLE
        self.assertEqual(self.compare(*places), (0, f"{path}\n"))
        return path.read_text()


RATED = r"1 of 3 \(33\.3\%\)\, 6\.2\% to 79\.2\%"
ONCE = r"0\.03 USD over 3 attempts"
WILSON = r"Wilson score\, two\-sided\, 95\%"
COUNTED = r"A plain count\, so it has no interval"
MODEL = r"claude\-x (anthropic), effort none, fallback none"
# The whole outline, so a changed word or a lost blank line shows. A table stands between
# the definitions and the intervals, since Markdown makes one list of two in a row.
WHOLE = rf"""# Benchmark comparison: development split

Written by `bench/harness/comparison.py` from the results files in this command, as Git has them. Don't edit this file by hand.

```bash
uv run python bench/harness/comparison.py bench/results/2026-12-23-cccccccccccc-dev.json bench/results/2026-12-23-cccccccccccc-dev-tree-only.json
```

**These are development numbers.** The tool is tuned on these cases, so they are not published as results.

**Each row is one run of its configuration, and a heal isn't deterministic.** So a difference between two rows can be chance. None is worked out here, and no row is called the best. Nothing counts the runs of this split, so a configuration may have been run more than once, and only the file that was given shows.

Every run was made at commit {COMMIT}. Each figure is over every app in the files: conduit and shop.

**medusa is not in these files.** No figure below covers it.

{RESULTS}

| Configuration | Its overlay sets | Bugs detected | Bugs matched exactly | Detected bugs found only by a general page check | Harmless changes repaired | False alarms on the clean app | Problems reported by other specs | Median model cost of a repair attempt |
|---|---|---|---|---|---|---|---|---|
| baseline | nothing | {RATED} | {RATED} | 0 of 2 | {RATED} | {RATED} | 0 of 2 | {ONCE}\, 0\.01 to 0\.05 USD |
| tree\-only | heal\.perception: tree\_only | 7 of 5 \(12\.3\%\)\, 6\.2\% to 79\.2\% | {RATED} | 0 of 2 | not measured\: There was no harmless change to repair | {RATED} | 0 of 2 | {ONCE} |

{DEFINITIONS}

### What each configuration ran
| Configuration | Perception | Models | File |
|---|---|---|---|
| baseline | conduit: tree\_only; shop: hybrid | conduit and shop: healer: {MODEL} | `2026-12-23-cccccccccccc-dev.json` |
| tree\-only | conduit and shop: tree\_only | conduit and shop: healer: {MODEL} | `2026-12-23-cccccccccccc-dev-tree-only.json` |

### How the intervals were computed
- Bugs detected: {WILSON}
- Bugs matched exactly: {WILSON}
- Detected bugs found only by a general page check: {COUNTED}
- Harmless changes repaired: {WILSON}; There was no harmless change to repair
- False alarms on the clean app: {WILSON}
- Problems reported by other specs: {COUNTED}
- Median model cost of a repair attempt: percentile bootstrap of the median\, two\-sided\, 95\%\, 10000 resamples\, seed 374; Every attempt cost the same\, so there is no interval

{VERIFIED}

| App | Model | Bugs detected | Bugs matched exactly | False alarms on the clean app | Runs with a bug where the model gave no verdict | Runs of the clean app where the model gave no verdict | Spent on the model |
|---|---|---|---|---|---|---|---|
| conduit | verifier: claude\-y (anthropic), effort none, fallback none | {RATED} | {RATED} | not measured\: No spec ran on the clean app | 1 of 4 | not measured\: No spec ran on the clean app | 0\.0625 USD |
| shop | verifier: claude\-y (anthropic), effort none, fallback none | {RATED} | {RATED} | not measured\: No spec ran on the clean app | 1 of 4 | not measured\: No spec ran on the clean app | 0\.25 USD |

What to read with these numbers:
- fake\-note
- fake\-other
"""


class TableTests(ComparisonTestCase):
    def test_the_whole_file_follows_the_outline(self) -> None:
        plain, other = dev(), dev("tree-only")
        for each in (plain, other):
            each["apps"]["missing"] = ["medusa"]
        plain["runs"]["shop"]["perception"] = "hybrid"
        notes = ["fake-note", "fake-other"]
        tables = [judged(), judged(app="shop", cost_usd="0.25", notes=notes)]
        plain["verified"] = {"measured": True, "tables": tables}
        total = other["figures"]["total"]
        # No pairs give this one, so it can only have been read.
        total["detected"] = RATE | {"count": 7, "total": 5, "point": 0.123}
        total["heal_accuracy"] = unmeasured("There was no harmless change to repair")
        total["median_heal_cost"] = MEDIAN | {"degenerate": True}
        ours, theirs = self.put(plain), self.put(other)
        text = self.table(theirs, ours)
        self.maxDiff = None
        self.assertEqual(text, WHOLE)
        # In the other order, and at a later commit, which has the table itself.
        self.assertEqual(self.table(ours, theirs), text)

    def test_the_ablations_stand_by_name_in_whatever_order_they_are_typed(self) -> None:
        names = (None, "healer-opus", "tree-only")
        base, opus, tree = (self.put(dev(name)) for name in names)
        text = self.table(tree, base, opus)
        self.assertIn(f"comparison.py {base} {opus} {tree}\n", text)
        self.assertEqual(self.table(opus, tree, base), text)

    def test_each_figure_is_the_one_in_the_files_own_markdown(self) -> None:
        held = dev()
        for number, (_, key) in enumerate(PER_APP, 10):
            held["figures"]["total"][key]["count"] = number
        text = self.table(self.put(held))
        header, row = (rows(text, first)[0] for first in ("Configuration", "baseline"))
        self.assertEqual(header[2:], [title for title, _ in PER_APP])
        self.assertEqual(unescaped(row[2:]), own_cells(render(held)))

    def test_the_committed_file_is_read_and_not_the_one_on_disk(self) -> None:
        held = dev()
        text = self.table(self.put(held))
        held["figures"]["total"]["detected"]["count"] = 2
        place = self.put(held)
        self.assertEqual(self.compare(place)[0], 0)
        self.assertEqual((self.folder / TABLE).read_text(), text)
        self.assertNotEqual(self.table(place), text)

    def test_a_baseline_without_a_verified_table_says_why(self) -> None:
        text = self.table(self.put(dev()))
        after = text.partition(f"{VERIFIED}\n\n")[2]
        self.assertEqual(after, "not measured\\: No verified table yet\n")

    def test_every_string_of_a_file_is_escaped(self) -> None:
        typed, shown = "[x](y)|\n`<z>`", "\\[x\\]\\(y\\)\\|\\u000a\\`\\<z\\>\\`"
        held, other = dev(), dev("a-b", typed)
        other["overlay"]["values"][typed] = typed
        rate = RATE | {"count": typed, "method": typed}
        cost = MEDIAN | {"median": typed, "upper": typed, "sidedness": typed}
        for each in (held, other):
            run = each["runs"]["shop"] | {"perception": typed}
            run["models"] = {typed: dict.fromkeys(judged()["model"], typed)}
            each["runs"], each["commit"] = {typed: run}, "c" * 12 + typed
            each["apps"]["missing"] = [typed]
            each["figures"]["total"] |= {"detected": rate, "median_heal_cost": cost}
            each["figures"]["total"]["off_target"] = unmeasured(typed)
        model = dict.fromkeys(judged()["model"], typed)
        lost = unmeasured(typed)
        table = judged(app=typed, model=model, cost_usd=typed, notes=[typed])
        table |= {"detected": rate, "false_positives": lost}
        held["verified"] = {"measured": True, "tables": [table]}
        text = self.table(self.put(held), self.put(other))
        # The commit, its line's app and the missing app; the overlay's three; four in
        # the figures of each row, and its app twice, perception, role and model's four;
        # each figure's words once; and the verified app, model, figures, cost and note.
        self.assertEqual(text.count(shown), 3 + 3 + 2 * (4 + 8) + 3 + (1 + 4 + 2 + 2))
        for part in ("[x", "(y", ")|", "`<", "<z", "z>"):
            self.assertNotIn(part, text.replace(shown, ""))


class RefusalTests(ComparisonTestCase):
    """Each refusal in its own words, with nothing written."""

    def refuses(self, said: str, *places: str) -> None:
        self.repo.commit()
        self.assertEqual(self.compare(*places), (2, f"error: {said}\n"))
        self.assertEqual([*self.folder.glob("*.md")], [])

    def test_a_place_that_is_no_dev_files(self) -> None:
        base = self.put(dev())
        said = "not bench/results/NAME.json with a name that `write` gives"
        for typed in (
            f"{FOLDER}/fake.json",
            f"./{base}",
            f"{FOLDER}/../results/{Path(base).name}",
            f"bench/other/{Path(base).name}",
            str(self.repo.root / base),
            base.replace(".json", ".md"),
            f"{base}\n",
            "",
        ):
            with self.subTest(typed):
                self.refuses(f"file 2: {said}", base, typed)
        # Its name is enough: nothing of a file of the test split is read.
        said = "split: the table is of the dev split alone"
        for name in ("test", "test-tree-only"):
            place = self.put(dev(), f"2026-12-23-{'c' * 12}-{name}")
            with patch("starts.file_at", side_effect=AssertionError):
                self.refuses(f"{place}: {said}", place)

    def test_run_as_a_script_a_refusal_is_the_exit_code(self) -> None:
        ended = subprocess.run(
            [sys.executable, comparison.__file__, "none.json"],
            cwd=self.repo.root,
            capture_output=True,
            text=True,
            check=False,
        )
        said = f"file 1: not {FOLDER}/NAME.json with a name that `write` gives"
        self.assertEqual((ended.returncode, ended.stdout), (2, ""))
        self.assertEqual(ended.stderr, f"error: {said}\n")

    def test_a_file_that_git_does_not_have_or_that_is_no_results_file(self) -> None:
        base, other = self.put(dev()), dev("tree-only")
        self.repo.commit()
        place = self.put(other)
        said = f"error: {place}: Git has no such file at HEAD\n"
        self.assertEqual(self.compare(base, place), (2, said))
        huge = dev("tree-only")
        huge["figures"]["total"]["detected"] = RATE | {"upper": 10**400}
        without_hashes = dev("tree-only")
        del without_hashes["runs"]["shop"]["hashes"]
        without_total = dev("tree-only")
        del without_total["figures"]["total"]["off_target"]
        for name, held in {
            "not JSON": "fake-text",
            "nested too deep": "[" * 1_000_000,
            "a list": [],
            "another schema": other | {"schema_version": 2},
            "a list for the runs": other | {"runs": []},
            "no overlay's key": {key: other[key] for key in other if key != "overlay"},
            "a number that no float holds": huge,
            "a run without its hashes": without_hashes,
            "a figure short": without_total,
        }.items():
            with self.subTest(name):
                self.put(held, Path(place).stem)
                self.refuses(f"{place}: not a results file", base, place)

    def test_a_list_or_an_object_where_a_string_is_printed(self) -> None:
        """`escaped` leaves the strings in one as they are."""
        model = judged()["model"]
        paths: tuple[tuple[Any, ...], ...] = (
            ("runs", "shop", "perception"),
            *(("runs", "shop", "models", "healer", key) for key in model),
            ("apps", "missing", 0),
            ("overlay", "values", "heal.perception"),
            ("figures", "total", "detected", "reason"),
            ("verified", "tables", 0, "app"),
            *(("verified", "tables", 0, "model", key) for key in model),
            ("verified", "tables", 0, "notes", 0),
        )
        for path, wrong in zip(paths, cycle((["<z>"], {"<z>": 1})), strict=False):
            held = dev("tree-only")
            held["apps"]["missing"] = ["medusa"]
            held["figures"]["total"]["detected"] = unmeasured("fake-reason")
            held["verified"] = {"measured": True, "tables": [judged()]}
            *parents, last = path
            reduce(getitem, parents, held)[last] = wrong
            with self.subTest(path):
                place = self.put(held)
                self.refuses(f"{place}: not a results file", place)

    def test_an_overlays_name_that_is_no_string(self) -> None:
        """A 0 gives the file a name of the right shape, and is as false as no name."""
        base, held = self.put(dev()), dev("tree-only")
        held["overlay"]["name"] = 0
        place = self.put(held)
        for places in ((place,), (base, place)):
            with self.subTest(len(places)):
                self.refuses(f"{place}: not a results file", *places)

    def test_an_error_that_is_not_our_own_shows_its_types_name_alone(self) -> None:
        place = self.put(dev())
        self.repo.commit()
        (self.folder / TABLE).mkdir()
        self.assertEqual(self.compare(place), (2, "error: IsADirectoryError\n"))

    def test_json_too_deep_to_compare_ends_in_no_traceback(self) -> None:
        """Python reads a value that is nested deeper than it can compare. How deep that
        is depends on the machine, so either ending will do."""
        places = []
        for held in (dev(), dev("tree-only")):
            held["runs"]["shop"]["hashes"] = "fake-hashes"
            deep = "[" * 60_000 + "]" * 60_000
            text = json.dumps(held).replace('"fake-hashes"', deep)
            places.append(self.put(text, file_name(held)))
        self.repo.commit()
        refused = f"error: {places[0]}: not a results file\n"
        written = f"{self.folder / TABLE}\n"
        self.assertIn(self.compare(*places), ((2, refused), (0, written)))

    def test_a_file_that_is_not_what_its_name_says(self) -> None:
        name = file_name(dev("tree-only"))
        for held in (
            dev(),
            dev("vision-only"),
            dev("tree-only") | {"date": "2026-12-24"},
            dev("tree-only") | {"commit": "d" * 40},
            document(),
        ):
            place = self.put(held, name)
            with self.subTest(file_name(held)):
                self.refuses(f"{place}: not the name that its contents give", place)
        moved = dev()
        moved["runs"]["shop"]["source_unchanged"] = False
        place = self.put(moved)
        said = "source_unchanged: false, so no commit has these numbers"
        self.refuses(f"{place}: {said}", place)

    def test_files_that_one_table_cannot_hold(self) -> None:
        base, other = self.put(dev()), self.put(dev("tree-only"))
        later = self.put(dev("tree-only") | {"date": "2026-12-24"})
        self.refuses("overlay: no file is the baseline, which has none", other, later)
        self.refuses(f"{base}: overlay: that of {base} too", base, base)
        self.refuses(f"{later}: overlay: that of {other} too", base, other, later)
        held = dev("healer-opus")
        held["runs"]["shop"]["hashes"]["spec:alpha"] = "sha256:" + "f" * 64
        # Each one is said before those above it.
        for key, change in {
            "hashes": {},
            "apps": {"apps": {"given": ["shop"], "missing": []}},
            "manifest": {"manifest": {"version": "v1", "hash": "sha256:" + "f" * 64}},
            # Alike in the 12 digits that a name has.
            "commit": {"commit": "c" * 39 + "d"},
        }.items():
            held |= change
            with self.subTest(key):
                place = self.put(held)
                self.refuses(f"{place}: {key}: not that of {base}", place, base)
        said = f"{later}: overlay: that of {other} too"
        self.refuses(said, place, base, other, later)


class WrittenTests(VerifiedResultsTestCase):
    def test_what_write_gives_makes_a_table(self) -> None:
        """From faked runs of a baseline, an ablation and a verifier (#486)."""
        plain, tree = self.both(None), self.both("tree-only")
        verified = self.judged("verifier-haiku")
        self.assertEqual(self.write(*plain, judged=[verified])[0], 0)
        self.assertEqual(self.write(*tree)[0], 0)
        self.repo.commit()
        files = [path for path in self.files() if path.suffix == ".json"]
        code, shown = compare(self.root, *(f"{FOLDER}/{path.name}" for path in files))
        self.assertEqual(code, 0, shown)
        text = Path(shown.strip()).read_text()
        for path, name, seen, roles in zip(
            sorted(files, key=lambda path: len(path.name)),
            ("baseline", "tree\\-only"),
            ("hybrid", "tree\\_only"),
            (("healer", "vision\\_fallback"), ("healer",)),
            strict=True,
        ):
            figures, ran = rows(text, name)
            own = path.with_suffix(".md").read_text()
            self.assertEqual(unescaped(figures[2:]), own_cells(own))
            sonnet = f"{escaped(SONNET)} (anthropic), effort none, fallback none"
            models = "; ".join(f"{role}: {sonnet}" for role in roles)
            both = "conduit and shop"
            self.assertEqual(
                ran[1:], [f"{both}: {seen}", f"{both}: {models}", f"`{path.name}`"]
            )
        (table,) = rows(text.partition(VERIFIED)[2], "conduit")
        self.assertIn(escaped(HAIKU), table[1])
        cost = json.loads((verified / "report.json").read_text())["table"]["cost_usd"]
        self.assertEqual(unescaped(table[-1:]), [f"{cost} USD"])
