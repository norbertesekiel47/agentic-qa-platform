"""Tests for results.py: finished runs' reports in, one results file out (#374).

Each report is what run.py writes, over a throwaway repository with two apps and
faked Docker, runs and model client.

Run: uv run pytest bench/harness/test_results.py
"""

import asyncio
import json
import shutil
import unittest
from collections.abc import Callable, Mapping
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
from typing import Any, NoReturn
from unittest.mock import patch

import flags
import manifest
import metrics
import results
import starts
from aqa_core.spec import canonical_hash
from test_pilot import case
from test_run import FOUND, HEALED, LOST, End, FakeRuns, ctrl_c, step
from test_run_test_split import GuardTestCase

BENIGN, BUG, OTHER = "conduit-benign-001", "conduit-bug-001", "conduit-bug-002"
BUSY = step(0, None) + step(0, "timeout")
CUT = End(spends=("0.50",), error=asyncio.CancelledError())
type Ends = dict[tuple[str, str], list[End]]
# A run of Conduit with one of each kind of miss.
MISSES: Ends = {
    ("", "beta"): [FOUND],
    ("ben1", "beta"): [FOUND],
    ("bug1", "alpha"): [FOUND],
    ("bug2", "beta"): [End("inconclusive", journal=BUSY)],
}


class StoryRuns(FakeRuns):
    """Fake runs that also violate the invariants `also` gives for a flag and spec."""

    also: Mapping[tuple[str, str], tuple[str, ...]]

    def document(self, spec_id: str, end: End) -> Mapping[str, object]:
        shown: dict[str, Any] = {**super().document(spec_id, end)}
        named = self.also.get((self.docker.bench_flags, spec_id), ())
        shown["verdicts"] = [
            *shown["verdicts"],
            *({"invariant": name, "verdict": "expectation_violated"} for name in named),
        ]
        return shown


class ResultsTestCase(GuardTestCase):
    def setUp(self) -> None:
        super().setUp()
        extra = case("bug", "shp2", spec="beta", expect=[0])
        extra |= {"app": "shop", "family": "shop-shp2"}
        self.bench.cases["shop-bug-002"] = extra
        self.bench.freeze()
        self.count = 0

    def finish(
        self,
        app: str = "conduit",
        ends: Ends | None = None,
        also: Mapping[tuple[str, str], tuple[str, ...]] | None = None,
        *,
        split: str = "dev",
    ) -> Path:
        """The folder of a run of `app` that completed."""
        self.count += 1
        self.fresh(f"{app}-{self.count}")
        self.runs = StoryRuns(self.docker, self.client, self.out)
        self.runs.also = also or {}
        self.runs.ends = {key: list(value) for key, value in (ends or {}).items()}
        code, shown = self.command(app=app, split=split)
        self.assertEqual(code, 0, shown)
        return self.out

    def main(self, *argv: str) -> tuple[int, str]:
        shown = StringIO()
        with redirect_stdout(shown), redirect_stderr(shown):
            code = results.main(argv)
        return code, shown.getvalue()

    def write(self, *folders: Path) -> tuple[int, str]:
        names = [str(folder) for folder in folders]
        return self.main("write", *names, "--root", str(self.root))

    def files(self) -> list[Path]:
        return sorted((self.root / "bench" / "results").glob("*.*"))

    def written(self, *folders: Path) -> Any:
        """The one results JSON there is once `write` has taken `folders`."""
        for path in self.files():
            path.unlink()
        code, shown = self.write(*folders)
        self.assertEqual(code, 0, shown)
        (file, _table) = self.files()
        return json.loads(file.read_text())

    def edited(self, folder: Path, change: Callable[[Any], object]) -> Path:
        """A copy of the run in `folder` whose report `change` has edited."""
        self.count += 1
        copy = folder.with_name(f"edited-{self.count}")
        shutil.copytree(folder, copy)
        path = copy / "report.json"
        document = json.loads(path.read_text())
        change(document)
        path.write_text(json.dumps(document))
        return copy


class WriteTests(ResultsTestCase):
    def test_both_files_are_written_and_the_table_comes_back_from_the_json_alone(
        self,
    ) -> None:
        folders = self.finish(ends=MISSES), self.finish("shop")
        found = self.written(*folders)
        file, table = self.files()
        name = f"{found['date']}-{found['commit'][:12]}-dev"
        self.assertEqual((file.name, table.name), (f"{name}.json", f"{name}.md"))
        first = table.read_bytes()
        self.assertIn(b"# Benchmark results: development split", first)
        table.unlink()
        code, shown = self.main("table", str(file))
        self.assertEqual((code, table.read_bytes()), (0, first), shown)
        table.write_text("edited by hand")
        self.main("table", str(file))
        self.assertEqual(table.read_bytes(), first)

    def test_the_json_says_what_ran_and_what_it_ran_on(self) -> None:
        folder = self.finish()
        report = json.loads((folder / "report.json").read_text())
        found = self.written(folder, self.finish("shop"))
        self.assertEqual(
            (found["schema_version"], found["split"], found["commit"]),
            (1, "dev", report["commit"]),
        )
        self.assertEqual(
            found["manifest"], {"version": "v1", "hash": report["hashes"]["manifest"]}
        )
        self.assertEqual(found["freeze"], report["freeze"])
        self.assertEqual(found["apps"], {"given": ["conduit", "shop"], "missing": []})
        self.assertIsNone(found["starts"])
        run = found["runs"]["conduit"]
        for name in (
            *("commands", "machine", "models", "price_map", "hashes", "spent_usd"),
            *("source_unchanged", "stops", "exit", "ended_at"),
        ):
            self.assertEqual(run[name], report[name], name)
        self.assertEqual(
            (run["cases"], run["specs"], run["start"]),
            ({"bugs": 2, "benign": 1}, 2, None),
        )
        ours = [each for each in found["pairs"] if each["app"] == "conduit"]
        self.assertEqual(ours, [{"app": "conduit"} | each for each in report["pairs"]])
        text = self.files()[0].read_text()
        self.assertEqual(text, json.dumps(found, indent=2, sort_keys=True) + "\n")

    def test_the_date_is_when_the_last_run_ended_whatever_the_day(self) -> None:
        first, second = self.finish(), self.finish("shop")
        before = "2026-12-23T23:59:59Z"
        after = "2026-12-24T00:00:00Z"
        folders = [
            self.edited(first, lambda report: report.update(ended_at=after)),
            self.edited(second, lambda report: report.update(ended_at=before)),
        ]
        self.assertEqual(self.written(*folders)["date"], "2026-12-24")
        kept = [path.read_bytes() for path in self.files()]
        self.assertEqual(self.files()[0].name[:11], "2026-12-24-")
        with patch("time.time", return_value=2e9):
            code, shown = self.write(*reversed(folders))
        self.assertEqual((code, len(kept)), (2, 2))
        self.assertIn("exists", shown)
        self.assertEqual([path.read_bytes() for path in self.files()], kept)

    def test_neither_file_is_ever_replaced(self) -> None:
        folder = self.finish()
        self.written(folder)
        for path in self.files():
            with self.subTest(path.suffix):
                kept = path.read_bytes()
                other = next(each for each in self.files() if each != path)
                aside = other.rename(self.root / ".scratch" / other.name)
                code, shown = self.write(folder)
                self.assertEqual((code, self.files()), (2, [path]))
                self.assertIn(f"{path.name}: exists", shown)
                self.assertEqual(path.read_bytes(), kept)
                aside.rename(other)

    def test_a_file_that_cannot_be_written_whole_leaves_neither(self) -> None:
        folder = self.finish()

        def half_json(path: Path, _: object) -> NoReturn:
            path.write_text("{")
            raise OSError("fake-full")

        def half_table(path: Path) -> NoReturn:
            path.with_suffix(".md").write_text("#")
            raise OSError("fake-full")

        for name, half in (("write_once", half_json), ("write_table", half_table)):
            with self.subTest(name), patch(f"results.{name}", half):
                code, shown = self.write(folder)
                self.assertEqual((code, self.files()), (2, []))
                self.assertNotIn("fake-full", shown)
        self.assertEqual(self.write(folder)[0], 0)

    def test_a_file_that_another_command_just_wrote_is_left_alone(self) -> None:
        folder = self.finish()

        def beaten(path: Path, _: object) -> NoReturn:
            path.write_text("theirs")
            raise FileExistsError

        with patch("results.write_once", beaten):
            self.assertEqual(self.write(folder)[0], 2)
        self.assertEqual([path.read_text() for path in self.files()], ["theirs"])

    def test_nothing_a_run_showed_is_in_either_file(self) -> None:
        """Every fake run's document holds a URL and page text."""
        self.written(self.finish(ends=MISSES), self.finish("shop"))
        for path in self.files():
            text = path.read_text()
            self.assertGreater(len(text), 2000)
            for private in ("fake-sensitive", "http:", "https:"):
                self.assertNotIn(private, text, path.name)

    def test_a_file_that_is_no_results_file_is_refused(self) -> None:
        path = self.root / ".scratch" / "file.json"
        path.parent.mkdir(exist_ok=True)
        for name, text in {
            "not JSON": "fake-text",
            "a list": "[]",
            "another schema": '{"schema_version": 2}',
            "half of one": '{"schema_version": 1, "split": "fake-split"}',
        }.items():
            with self.subTest(name):
                path.write_text(text)
                code, shown = self.main("table", str(path))
                self.assertEqual((code, path.with_suffix(".md").exists()), (2, False))
                self.assertIn(str(path), shown)
                self.assertNotIn("fake-", shown)
        notes = path.with_suffix(".md")
        notes.write_text("{}")
        self.assertEqual(self.main("table", str(notes))[0], 2)
        self.assertEqual(notes.read_text(), "{}")
        self.assertEqual(self.main("table", str(path.with_name("none.json")))[0], 2)


class FigureTests(ResultsTestCase):
    def test_each_kind_of_miss_is_listed_with_what_was_expected_and_given(
        self,
    ) -> None:
        also = {("bug1", "alpha"): ("js_exceptions",)}
        folder = self.finish(ends=MISSES, also=also)
        found = self.written(folder, self.finish("shop", {("shp2", "beta"): [FOUND]}))

        def given(outcome: str, **changes: object) -> dict[str, object]:
            passed: dict[str, object] = {"expectations": [], "invariants": []}
            passed |= {"every_check_decided": True, "every_page_settled": True}
            return passed | {"outcome": outcome} | changes

        violated = {
            "verdict": "expectation_violated",
            "expectations": [0],
            "invariants": [],
        }
        drift = {"verdict": "drift_consistent", "expectations": [], "invariants": []}
        finding = given("expectation_violated", expectations=[0])
        misses = found["misses"]
        self.assertEqual(
            misses,
            {
                "bugs_not_detected": [
                    {
                        "app": "conduit",
                        "case": OTHER,
                        "spec": "beta",
                        "run": 8,
                        "expected": violated,
                        "given": given("inconclusive", every_page_settled=False),
                    }
                ],
                "bugs_not_matched_exactly": [
                    {
                        "app": "conduit",
                        "case": BUG,
                        "spec": "alpha",
                        "run": 5,
                        "expected": violated,
                        "given": finding | {"invariants": ["js_exceptions"]},
                    }
                ],
                "changes_not_repaired": [
                    {
                        "app": "conduit",
                        "case": BENIGN,
                        "spec": "alpha",
                        "run": 3,
                        "expected": drift,
                        "given": given("passed"),
                    }
                ],
                "clean_app_findings": [
                    {
                        "app": "conduit",
                        "case": None,
                        "spec": "beta",
                        "run": 2,
                        "expected": None,
                        "given": finding,
                    }
                ],
                "off_target_findings": [
                    {
                        "app": "conduit",
                        "case": BENIGN,
                        "spec": "beta",
                        "run": 4,
                        "expected": None,
                        "given": finding,
                    }
                ],
            },
        )
        total = found["figures"]["total"]
        self.assertEqual(
            (total["detected"]["count"], total["detected"]["total"]), (2, 3)
        )
        self.assertEqual(total["exact_match"]["count"], 1)
        self.assertEqual(total["heal_accuracy"]["count"], 0)
        self.assertEqual(total["false_positives"]["count"], 1)
        self.assertEqual(total["off_target"]["count"], 1)
        shop = found["figures"]["by_app"]["shop"]
        self.assertEqual((shop["detected"]["count"], shop["detected"]["total"]), (1, 1))
        for miss in misses["bugs_not_detected"]:
            receipts = json.loads((folder / "report.json").read_text())["runs"]
            self.assertEqual(receipts[miss["run"] - 1]["case"], OTHER)

    def test_an_undetected_bug_lists_every_scored_pair_a_detected_one_its_mismatches(
        self,
    ) -> None:
        both = [
            {"spec": name, "verdict": "expectation_violated", "expect": [0]}
            for name in ("alpha", "beta")
        ]
        self.bench.cases[BUG]["expected"] = both
        self.bench.cases[OTHER]["expected"] = both
        self.bench.freeze()
        misses = self.written(self.finish(ends={("bug2", "beta"): [FOUND]}))["misses"]
        self.assertEqual(
            [(each["case"], each["spec"]) for each in misses["bugs_not_detected"]],
            [(BUG, "alpha"), (BUG, "beta")],
        )
        self.assertEqual(
            [
                (each["case"], each["spec"])
                for each in misses["bugs_not_matched_exactly"]
            ],
            [(OTHER, "alpha")],
        )

    def test_every_figure_and_its_words_are_those_of_metrics(self) -> None:
        ends = {("bug1", "alpha"): [FOUND], ("ben1", "alpha"): [HEALED]}
        found = self.written(self.finish(ends=ends))["figures"]
        rate = metrics.wilson(1, 2)
        for place in (found["total"], found["by_app"]["conduit"]):
            for name in ("detected", "exact_match"):
                self.assertEqual(place[name], {"measured": True} | vars(rate), name)
            healed = {"measured": True} | vars(metrics.wilson(1, 1))
            self.assertEqual(place["heal_accuracy"], healed)
            count = {"measured": True, "count": 0, "total": 1}
            self.assertEqual(place["invariants_only"], count)
        self.assertEqual(set(found["by_category"]), set(manifest.CATEGORIES))
        self.assertEqual(
            found["by_category"]["functional"],
            {
                name: found["total"][name]
                for name in ("detected", "exact_match", "invariants_only")
            },
        )

    def test_what_nobody_measured_says_so_with_a_reason(self) -> None:
        found = self.written(self.finish())
        table = self.files()[1].read_text()
        figures = found["figures"]
        places = {
            "flake": figures["flake"],
            "replay time": figures["replay_time"],
            "strict replay cost": figures["strict_replay_cost"],
            "the verified table": found["verified"],
            "a category with no case": figures["by_category"]["visual"]["detected"],
            "a median with no priced run": figures["total"]["median_heal_cost"],
            "invariants of no detected bug": figures["total"]["invariants_only"],
        }
        for name, place in places.items():
            with self.subTest(name):
                self.assertEqual(place.keys(), {"measured", "reason"})
                self.assertIs(place["measured"], False)
                self.assertTrue(place["reason"])
                self.assertIn(place["reason"], table)
        self.assertGreaterEqual(table.count("not measured"), len(places))

    def test_an_app_with_no_case_of_a_kind_has_no_rate_of_it(self) -> None:
        shop = self.written(self.finish("shop"))["figures"]["by_app"]["shop"]
        self.assertFalse(shop["heal_accuracy"]["measured"])
        self.assertTrue(shop["detected"]["measured"])

    def test_a_twins_row_is_in_no_figure_and_no_miss(self) -> None:
        ends = {("bug1", "alpha"): [FOUND], ("ben1", "alpha"): [HEALED]}
        found = self.written(self.finish(ends=ends))
        rows = self.bench.cases[BUG]["expected"]
        self.bench.cases[BUG]["expected"] = [r for r in rows if r["spec"] != "twin"]
        self.assertEqual(len(rows), 2)
        self.bench.freeze()
        without = self.written(self.finish(ends=ends))
        for place in ("total", "by_app", "by_category"):
            self.assertEqual(found["figures"][place], without["figures"][place])
        twin = {"app": "conduit", "case": BUG, "spec": "twin"}
        self.assertEqual(
            (found["model_checked"], without["model_checked"]), ([twin], [])
        )
        self.assertNotIn("twin", json.dumps(found["misses"]))

    def test_every_run_that_called_a_model_counts_in_the_median_cost(self) -> None:
        ends: Ends = {
            ("", "alpha"): [
                End("unreachable", spends=("0.01", "0.02")),
                End(spends=("0.07",)),
            ],
            ("ben1", "alpha"): [End("inconclusive", spends=("0.05",))],
            ("bug1", "beta"): [HEALED],
        }
        median = self.written(self.finish(ends=ends))["figures"]["total"][
            "median_heal_cost"
        ]
        # 0.03, 0.07, 0.05 and 0.02: the failed attempt, the repeat and the clean app
        # are in, and the runs that called no model aren't.
        self.assertEqual((median["heals"], median["median"]), (4, "0.04"))
        self.assertEqual((median["seed"], median["resamples"]), (374, 10_000))
        self.assertEqual((median["lower"], median["upper"]), ("0.02", "0.07"))
        self.assertEqual(median["method"], "percentile bootstrap of the median")

    def test_repeats_and_pairs_with_no_answer_are_listed_apart(self) -> None:
        ends = {("bug1", "alpha"): [LOST, FOUND], ("bug1", "beta"): [LOST, LOST]}
        found = self.written(self.finish(ends=ends))
        alpha = {"app": "conduit", "case": BUG, "spec": "alpha"}
        beta = {"app": "conduit", "case": BUG, "spec": "beta"}
        self.assertEqual(
            found["repeated"],
            [
                alpha
                | {"runs": [5, 6], "outcomes": ["unreachable", "expectation_violated"]},
                beta | {"runs": [7, 8], "outcomes": ["unreachable", "unreachable"]},
            ],
        )
        self.assertEqual(found["unanswered"], [beta])
        # Of the three pairs with no row, the unanswered one is in no total.
        self.assertEqual(found["figures"]["total"]["off_target"]["total"], 2)
        self.assertEqual(found["figures"]["total"]["detected"]["count"], 1)


class RefusalTests(ResultsTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.good, self.shop = self.finish(ends=MISSES), self.finish("shop")

    def refuses(self, *folders: Path) -> str:
        code, shown = self.write(*folders)
        self.assertEqual((code, self.files()), (2, []), shown)
        self.assertNotIn("fake-", shown)
        return shown.removeprefix("error: ").strip()

    def test_a_report_that_is_missing_or_no_report(self) -> None:
        self.assertIn("report.json", self.refuses(self.root / "nowhere"))
        folder = self.edited(self.good, dict)
        for name, text in {
            "not JSON": "fake-text",
            "a list": "[]",
            "nested too deep": "[" * 100_000,
        }.items():
            with self.subTest(name):
                (folder / "report.json").write_text(text)
                self.assertIn(str(folder / "report.json"), self.refuses(folder))

    def test_a_report_with_a_field_that_is_missing_or_wrong(self) -> None:
        for name in results.Report.model_fields:
            with self.subTest(name):

                def missing(report: Any, name: str = name) -> None:
                    del report[name]

                said = self.refuses(self.edited(self.good, missing))
                self.assertRegex(said, rf"report\.json: {name}: ")
        wrong: dict[str, object] = {
            "schema_version": 2,
            "partial": True,
            "completed": False,
            "commit": "fake-commit",
            "app": "fake-app http:",
            "split": "fake-split",
            "ended_at": "fake-yesterday",
            "spent_usd": "fake-cost",
        }
        for name, value in wrong.items():
            with self.subTest(name):

                def changed(
                    report: Any, name: str = name, value: object = value
                ) -> None:
                    report[name] = value

                said = self.refuses(self.edited(self.good, changed))
                self.assertRegex(said, rf"report\.json: {name}: ")

    def test_a_run_that_stopped_or_was_narrowed(self) -> None:
        """As run.py leaves them, not edited."""
        self.fresh("narrowed")
        self.assertEqual(self.command("--case", BUG, split="dev")[0], 0)
        self.assertIn("partial", self.refuses(self.out))
        self.fresh("stopped")
        self.runs.ends = {("", "alpha"): [LOST, LOST]}
        self.assertEqual(self.command(split="dev")[0], 3)
        self.assertIn("completed", self.refuses(self.out))

    def test_a_receipt_that_its_digest_does_not_match(self) -> None:
        def changed(report: Any) -> None:
            report["runs"][3]["seconds"] += 1

        self.assertIn("runs.3: digest", self.refuses(self.edited(self.good, changed)))

        def endless(report: Any) -> None:
            report["runs"][3]["seconds"] = float("inf")

        folder = self.edited(self.good, endless)
        text = (folder / "report.json").read_text()
        (folder / "report.json").write_text(text.replace("Infinity", "1e999"))
        self.assertIn("runs.3: digest", self.refuses(folder))

    def test_scores_that_are_not_what_the_receipts_score(self) -> None:
        def detected(report: Any) -> None:
            pair = next(p for p in report["pairs"] if p["case"] == OTHER)
            pair["score"] = {"kind": "unscored", "finding": True}

        def forgiven(report: Any) -> None:
            report["scores"]["clean"][1]["finding"] = False

        for name, change in (("pairs", detected), ("scores", forgiven)):
            with self.subTest(name):
                said = self.refuses(self.edited(self.good, change))
                self.assertIn("pairs, scores: ", said)

    def test_receipts_that_make_no_pair(self) -> None:
        """An answered run is never repeated, whatever its digest."""

        def reran(report: Any) -> None:
            report["runs"].append(deepcopy(report["runs"][-1]))

        said = self.refuses(self.edited(self.good, reran))
        self.assertIn("runs: ", said)

    def test_a_pair_that_nobody_ran(self) -> None:
        """No score needs a spec that a case's row doesn't name, so nothing else
        would miss this one."""

        def dropped(report: Any) -> None:
            for name in ("runs", "pairs"):
                report[name] = [
                    each
                    for each in report[name]
                    if (each["case"], each["spec"]) != (BUG, "beta")
                ]
            report["scores"]["unscored"] = [
                each for each in report["scores"]["unscored"] if each["case_id"] != BUG
            ]

        said = self.refuses(self.edited(self.good, dropped))
        self.assertRegex(said, "runs: .*each spec")

        def unclean(report: Any) -> None:
            for name in ("runs", "pairs"):
                report[name] = [
                    each
                    for each in report[name]
                    if (each["case"], each["spec"]) != (None, "alpha")
                ]
            report["scores"]["clean"] = report["scores"]["clean"][1:]

        said = self.refuses(self.edited(self.good, unclean))
        self.assertRegex(said, "runs: .*each spec")

    def test_cases_that_are_not_the_manifests(self) -> None:
        def fewer(report: Any) -> None:
            del report["cases"]["selected"][-1]

        said = self.refuses(self.edited(self.good, fewer))
        self.assertRegex(said, r"report\.json: cases: ")

    def test_reports_that_do_not_belong_together(self) -> None:
        def other_manifest(report: Any) -> None:
            report["hashes"]["manifest"] = "sha256:" + "0" * 64

        def other_freeze(report: Any) -> None:
            report["freeze"]["content"] = "0" * 64

        changes: dict[str, Callable[[Any], object]] = {
            "commit": lambda report: report.update(commit="0" * 40),
            "split": lambda report: report.update(split="test"),
            "hashes.manifest": other_manifest,
            "freeze": other_freeze,
        }
        for name, change in changes.items():
            with self.subTest(name):
                folder = self.edited(self.shop, change)
                self.assertIn(f"{name}: ", self.refuses(self.good, folder))
        copy = self.edited(self.good, dict)
        self.assertIn("conduit: given twice", self.refuses(self.good, copy))

    def test_a_manifest_that_is_not_the_plans(self) -> None:
        path = self.root / manifest.MANIFEST
        path.write_text(path.read_text() + "\n")
        self.assertIn(str(manifest.MANIFEST), self.refuses(self.good, self.shop))

    def test_a_dev_file_can_lack_an_app_and_names_it(self) -> None:
        found = self.written(self.good)
        self.assertEqual(found["apps"], {"given": ["conduit"], "missing": ["shop"]})
        table = self.files()[1].read_text()
        self.assertIn("**shop is not in this file.**", table)

    def test_a_dev_file_from_a_changed_source_says_so(self) -> None:
        folder = self.edited(
            self.good, lambda report: report.update(source_unchanged=False)
        )
        self.assertFalse(self.written(folder)["runs"]["conduit"]["source_unchanged"])
        table = self.files()[1].read_text()
        self.assertIn("**The source changed while conduit was running,**", table)


def resigned(receipt: Any, **changes: object) -> None:
    """Change a receipt, and give it the digest of what it then holds."""
    receipt.update(changes)
    del receipt["digest"]
    receipt["digest"] = canonical_hash(receipt)


class StoppedTests(ResultsTestCase):
    """A run that stopped twice and then completed (#430)."""

    def until(self, code: int, *extra: str) -> str:
        got, shown = self.command(*extra, split="dev")
        self.assertEqual(got, code, shown)
        return shown

    def stopped_twice(self) -> Path:
        """A Ctrl-C in the switch to the first bug, so in no run, then one in the
        fifth run, once it has spent 0.50 USD."""
        self.count += 1
        self.fresh(f"stopped-{self.count}")
        self.runs.ends = {("ben1", "alpha"): [HEALED]}
        died = ctrl_c(flags.FlagError("fake-died"))
        self.docker.on_up = lambda flag: died() if flag == "bug1" else None
        self.until(130)
        self.docker.on_up = lambda _flags: None
        self.runs.ends["bug1", "alpha"] = [CUT]
        self.until(130, "--resume")
        self.runs.ends["bug1", "alpha"] = [End(FOUND.outcome, True, spends=("0.04",))]
        self.runs.ends["bug2", "alpha"] = [End(spends=("0.03",))]
        self.until(0, "--resume")
        return self.out

    def test_the_file_says_what_stopped_and_what_was_cut_short(self) -> None:
        found = self.written(self.stopped_twice())
        run = found["runs"]["conduit"]
        self.assertEqual(
            run["stops"],
            [
                {"after_run": 4, "why": "interrupted"},
                {"after_run": 4, "why": "interrupted"},
            ],
        )
        first, second, third = run["commands"]
        self.assertTrue(first.endswith("/stopped-1"), first)
        self.assertEqual([second, third], [f"{first} --resume"] * 2)
        self.assertEqual(
            run["stopped_runs"],
            [{"run": 5, "case": BUG, "spec": "alpha", "spent_usd": "0.5"}],
        )
        self.assertEqual(
            found["repeated"],
            [
                {
                    "app": "conduit",
                    "case": BUG,
                    "spec": "alpha",
                    "runs": [5, 6],
                    "outcomes": ["stopped_while_running", "expectation_violated"],
                }
            ],
        )
        # 0.02, 0.5 cut short, 0.04 and 0.03.
        self.assertEqual(run["spent_usd"], "0.59")
        median = found["figures"]["total"]["median_heal_cost"]
        self.assertEqual((median["median"], median["heals"]), ("0.03", 3))

    def test_when_only_a_run_cut_short_called_a_model_no_attempt_was_measured(
        self,
    ) -> None:
        self.fresh("one")
        self.runs.ends = {("", "alpha"): [CUT]}
        self.until(130)
        self.until(0, "--resume")
        found = self.written(self.out)
        self.assertEqual(
            found["figures"]["total"]["median_heal_cost"],
            {"measured": False, "reason": "No run that ended called a paid model"},
        )
        self.assertEqual(found["runs"]["conduit"]["spent_usd"], "0.5")

    def test_a_run_that_never_stopped_has_an_empty_list_and_no_other_new_key(
        self,
    ) -> None:
        run = self.written(self.finish())["runs"]["conduit"]
        self.assertEqual(run["stopped_runs"], [])
        today = {
            *("commands", "machine", "models", "price_map", "hashes", "spent_usd"),
            *("source_unchanged", "stops", "exit", "ended_at", "cases", "specs"),
        }
        self.assertEqual(run.keys(), today | {"start", "stopped_runs"})

    def test_a_dev_run_that_a_changed_source_stopped_says_so(self) -> None:
        notes = self.root / "notes.txt"
        self.fresh("moved")

        def edited(flag: str) -> None:
            if flag == "ben1":
                notes.write_text("fake")

        self.docker.on_up = edited
        self.until(3)
        notes.unlink()
        self.docker.on_up = lambda _flags: None
        self.until(3, "--resume")
        found = self.written(self.out)
        run = found["runs"]["conduit"]
        self.assertFalse(run["source_unchanged"])
        self.assertEqual(run["stops"], [{"after_run": 4, "why": "source_changed"}])
        text = self.files()[1].read_text()
        self.assertIn("**The source changed while conduit was running,**", text)

    def test_a_report_whose_account_of_the_run_does_not_add_up(self) -> None:
        folder = self.stopped_twice()

        def one_up(report: Any) -> None:
            for receipt in report["runs"]:
                resigned(receipt, number=receipt["number"] + 1)
            for pair in report["pairs"]:
                pair["runs"] = [number + 1 for number in pair["runs"]]

        def after(*numbers: int) -> Callable[[Any], None]:
            def change(report: Any) -> None:
                for stop, number in zip(report["stops"], numbers, strict=True):
                    stop["after_run"] = number

            return change

        def changed(report: Any) -> None:
            report["stops"][0]["why"] = "source_changed"

        faults: dict[str, tuple[Callable[[Any], object], str]] = {
            "numbers that start at 2": (one_up, "runs"),
            "a command more": (
                lambda report: report["commands"].append("x"),
                "commands, stops",
            ),
            "a command fewer": (
                lambda report: report["commands"].pop(),
                "commands, stops",
            ),
            "a stop that goes back": (after(5, 4), "stops"),
            "a stop after a run there isn't": (after(4, 11), "stops"),
            "a stop before the first run": (after(-1, 4), "stops"),
            "a run cut short where nothing stopped": (after(3, 3), "runs, stops"),
            "a source that changed and didn't": (changed, "source_unchanged, stops"),
            "a sum that is off": (
                lambda report: report.update(spent_usd="0.58"),
                "spent_usd",
            ),
        }
        for name, (change, fields) in faults.items():
            with self.subTest(name):
                edited = self.edited(folder, change)
                code, shown = self.write(edited)
                self.assertEqual(code, 2, shown)
                self.assertIn(f"{edited / 'report.json'}: {fields}: ", shown)
                self.assertEqual(self.files(), [])
        self.assertEqual(self.write(folder)[0], 0)

    def test_the_refusals_from_before_come_first(self) -> None:
        def both(report: Any) -> None:
            report["spent_usd"] = "0.58"
            report["scores"]["unanswered"] = []
            report["pairs"].pop()

        code, shown = self.write(self.edited(self.stopped_twice(), both))
        self.assertEqual(code, 2)
        self.assertIn(": pairs, scores: ", shown)


class TestSplitTests(ResultsTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ours = self.finish(split="test")
        self.theirs = self.finish("shop", split="test")

    def refuses(self, *folders: Path) -> str:
        code, shown = self.write(*folders)
        self.assertEqual((code, self.files()), (2, []), shown)
        return shown

    def test_both_apps_are_written_with_every_start_record(self) -> None:
        found = self.written(self.ours, self.theirs)
        self.assertEqual(
            [(each["app"], each["number"]) for each in found["starts"]],
            [("conduit", 1), ("shop", 1)],
        )
        starts = {app: run["start"] for app, run in found["runs"].items()}
        self.assertEqual(starts, {"conduit": 1, "shop": 1})

    def test_an_app_with_test_cases_that_is_not_given(self) -> None:
        self.assertIn("shop: ", self.refuses(self.ours))

    def test_a_source_that_changed(self) -> None:
        folder = self.edited(
            self.ours, lambda report: report.update(source_unchanged=False)
        )
        self.assertIn("source_unchanged", self.refuses(folder, self.theirs))

    def test_a_run_that_no_start_record_belongs_to(self) -> None:
        folder = self.edited(
            self.ours, lambda report: report["machine"].update(os="Fake 2.0")
        )
        self.assertIn("no start record", self.refuses(folder, self.theirs))

    def test_a_start_record_of_an_app_that_no_report_is_of(self) -> None:
        (ours, _) = starts.records(self.root)
        starts.claim(self.root, ours.model_copy(update={"app": "gone"}))
        said = self.refuses(self.ours, self.theirs)
        self.assertIn(f"{starts.STARTS}: a record of gone, ", said)

    def test_a_report_without_the_money_that_its_plans_hash_is_of(self) -> None:
        folder = self.edited(self.ours, lambda report: report.pop("money"))
        self.assertIn("report.json: money: ", self.refuses(folder, self.theirs))

    def test_a_folder_of_records_that_the_guard_would_refuse(self) -> None:
        (self.root / "bench/results/starts/notes.txt").write_text("fake")
        self.assertIn(
            "notes.txt: not a start record", self.refuses(self.ours, self.theirs)
        )


class DigestTests(unittest.TestCase):
    def test_a_receipt_is_intact_only_with_its_own_digest(self) -> None:
        rest = {"number": 1, "seconds": 1.5}
        self.assertTrue(results.intact(rest | {"digest": canonical_hash(rest)}))
        self.assertFalse(results.intact(rest | {"digest": "sha256:" + "0" * 64}))
