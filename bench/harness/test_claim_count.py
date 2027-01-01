"""Tests for claim_count.jq: the lost rows with a heal that a claim's spelling ended
(ADR-0025's #301 amendment).

Every report is made up, and has only what the program reads of one.

Run: uv run pytest bench/harness/test_claim_count.py
"""

import json
import shutil
import subprocess
import unittest
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from test_results import MISSES, ResultsTestCase, resigned

PROGRAM = Path(__file__).with_name("claim_count.jq")
LOST_BUG = {
    "kind": "bug",
    "detected": True,
    "invariants_only": False,
    "exact_match": False,
}
LOST_CHANGE = {"kind": "benign", "healed": False}


def ended(outcome: str, dropped: int = 0, refused: int = 0) -> Any:
    """How a run ended, and its two counts."""
    return {
        "outcome": outcome,
        "heals_claim_dropped": dropped,
        "heals_claim_refused": refused,
    }


def report(app: str, *pairs: tuple[str | None, str, Any, Sequence[Any]]) -> Any:
    """The dev report of `app` with `pairs`, each its case, its spec, its score and how
    each of its runs ended. The runs are numbered from 1 in each report."""
    found: Any = {"app": app, "split": "dev", "commit": "c" * 40}
    found |= {"runs": [], "pairs": []}
    for case, spec, score, endings in pairs:
        numbers = [len(found["runs"]) + place for place in range(1, len(endings) + 1)]
        found["runs"] += [
            {"number": number, "case": case, "spec": spec} | ending
            for number, ending in zip(numbers, endings, strict=True)
        ]
        found["pairs"].append(
            {"case": case, "spec": spec, "runs": numbers, "score": score}
        )
    return found


def reports() -> tuple[Any, Any]:
    """A report of each app. Every run but three has a count above 0, and only the two
    rows of the spec `lost` are lost in a scored run with one."""
    clean = {"kind": "clean", "finding": False}
    unscored = {"kind": "unscored", "finding": False}
    healed, matched = LOST_CHANGE | {"healed": True}, LOST_BUG | {"exact_match": True}
    stuck = ended("inconclusive")
    conduit = report(
        "conduit",
        (None, "sign-in", clean, [ended("inconclusive", dropped=1)]),
        (
            "conduit-benign-001",
            "lost",
            LOST_CHANGE,
            [ended("inconclusive", dropped=2, refused=1)],
        ),
        (
            "conduit-bug-001",
            "lost",
            LOST_BUG,
            [ended("expectation_violated", refused=1)],
        ),
        ("conduit-bug-001", "no-row", unscored, [ended("inconclusive", dropped=1)]),
        (
            "conduit-benign-002",
            "repeated",
            LOST_CHANGE,
            [ended("no_response", dropped=1), stuck],
        ),
    )
    medusa = report(
        "medusa",
        ("medusa-benign-001", "healed", healed, [ended("drift_consistent")]),
        (
            "medusa-bug-001",
            "matched",
            matched,
            [ended("expectation_violated", dropped=1)],
        ),
        ("medusa-benign-002", "lost-another-way", LOST_CHANGE, [stuck]),
    )
    return conduit, medusa


class ClaimCountTests(unittest.TestCase):
    def setUp(self) -> None:
        # Without it every refusal below would pass.
        self.assertTrue(shutil.which("jq"), "the count needs jq on PATH (AGENTS.md)")
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def count(self, *given: Any) -> tuple[int, str, str]:
        """How the command bench/README.md gives ends on the reports `given`, and what
        it prints and says."""
        files = [self.root / f"{place}.json" for place in range(len(given))]
        for file, report in zip(files, given, strict=True):
            file.write_text(json.dumps(report))
        ended = subprocess.run(
            ["jq", "-s", "-f", str(PROGRAM), *map(str, files)],
            capture_output=True,
            text=True,
            check=False,
        )
        return ended.returncode, ended.stdout, ended.stderr

    def refused(self, *given: Any, said: str) -> None:
        code, printed, error = self.count(*given)
        self.assertEqual((code, printed), (5, ""))
        self.assertIn(said, error)

    def test_only_a_lost_row_whose_scored_run_has_one_counts(self) -> None:
        code, printed, error = self.count(*reports())
        self.assertEqual((code, error), (0, ""))
        self.assertEqual(
            json.loads(printed),
            {
                "C": 2,
                "apps": ["conduit", "medusa"],
                "commits": ["c" * 40],
                "rows": [
                    {
                        "app": "conduit",
                        "case": "conduit-benign-001",
                        "spec": "lost",
                        "run": 2,
                        "outcome": "inconclusive",
                        "heals_claim_dropped": 2,
                        "heals_claim_refused": 1,
                    },
                    {
                        "app": "conduit",
                        "case": "conduit-bug-001",
                        "spec": "lost",
                        "run": 3,
                        "outcome": "expectation_violated",
                        "heals_claim_dropped": 0,
                        "heals_claim_refused": 1,
                    },
                ],
                "heals": {"dropped": 6, "refused": 2},
            },
        )

    def test_reports_of_two_commits_name_both(self) -> None:
        conduit, medusa = reports()
        medusa["commit"] = "a" * 40
        found = json.loads(self.count(conduit, medusa)[1])
        self.assertEqual((found["C"], found["commits"]), (2, ["a" * 40, "c" * 40]))

    def test_a_receipt_without_both_counts_is_no_silent_zero(self) -> None:
        for name in ("heals_claim_dropped", "heals_claim_refused"):
            for place in (0, 1):
                with self.subTest(name, place=place):
                    given = reports()
                    # A run that no pair's count is read from, in either report.
                    del given[place]["runs"][0][name]
                    self.refused(*given, said="a receipt without its counts")
                    given[place]["runs"][0][name] = None
                    self.refused(*given, said="a receipt without its counts")

    def test_a_report_of_another_split_than_dev_is_refused(self) -> None:
        for place in (0, 1):
            for split in ("test", None):
                with self.subTest(place=place, split=split):
                    given = reports()
                    given[place]["split"] = split
                    self.refused(*given, said="a report of another split than dev")


class RealReportTests(ResultsTestCase):
    """What run.py writes, with faked runs."""

    def test_each_row_of_it_is_a_miss_in_the_results_file(self) -> None:
        also = {("bug1", "alpha"): ("js_exceptions",)}
        folders = self.finish(ends=MISSES, also=also), self.finish("shop")
        misses = self.written(*folders)["misses"]

        def counting(report: Any) -> None:
            for each in report["runs"]:
                resigned(each, heals_claim_dropped=1)

        paths = [
            str(self.edited(folder, counting) / "report.json") for folder in folders
        ]
        printed = subprocess.check_output(
            ["jq", "-s", "-f", str(PROGRAM), *paths], text=True
        )
        found = json.loads(printed)
        rows = [
            {name: each[name] for name in ("app", "case", "spec", "run")}
            for each in found["rows"]
        ]
        listed = [
            {name: each[name] for name in ("app", "case", "spec", "run")}
            for kind in (
                "changes_not_repaired",
                "bugs_not_matched_exactly",
                "bugs_not_detected",
            )
            for each in misses[kind]
        ]
        self.assertEqual(rows, listed)
        self.assertEqual((found["C"], found["apps"]), (4, ["conduit", "shop"]))


if __name__ == "__main__":
    unittest.main()
