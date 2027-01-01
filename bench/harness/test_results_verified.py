"""Tests for `results.py write --verified`: verified.py's reports in a dev baseline's
results file (#486; ADR-0015's #486 amendment).

Each report is what run.py, flake.py or verified.py writes over the throwaway repository
of test_overlays.py, to which `setUp` adds two compiled twins. Docker, the runs, the
replays, the roster and the model client are faked, and no browser starts.

Run: uv run pytest bench/harness/test_results_verified.py
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

import starts
import verified
import verified_report
from roster import RosterError, Twin
from test_overlays import (
    AT,
    FOLDER,
    HAIKU,
    HEALER,
    OPUS,
    SONNET,
    VERIFIER,
    AblationTestCase,
    NotingClient,
    recorded,
    told,
)
from test_results import BUG, OTHER, resigned
from test_run import HEALED, MACHINE, KeyedDocker, raising
from test_run_inputs import MODEL
from test_verified import (
    CONTRAST,
    FOUND,
    UNSURE,
    End,
    FakeReplays,
    RefusingClient,
    twin_script,
)
from test_verified import LOST as UNREACHED

# The twins in ID order, and the one case of each.
FIRST, SECOND = "other-model", "twin"
CASES = {FIRST: OTHER, SECOND: BUG}
# By the flag that is on and the spec, in turn.
type Ends = Mapping[tuple[str, str], Sequence[End]]
# One bug is caught at the second try, and the other is missed. One clean run is a
# false alarm.
MIXED: Ends = {
    ("", FIRST): [End("expectation_violated", (1,), spends=("0.02",))],
    ("bug2", FIRST): [UNREACHED, FOUND],
    ("bug1", SECOND): [UNSURE],
}
UNFIT = "not what a full verified run that completed has"
NOT_GIVEN = {"measured": False, "reason": "No verified report was given"}


class VerifiedResultsTestCase(AblationTestCase):
    """Finished runs of Conduit: a split run, and verified runs of its twins."""

    def setUp(self) -> None:
        super().setUp()
        bench = self.bench
        for twin, case_id in CASES.items():
            spec = json.loads(json.dumps(bench.specs["alpha"]))
            bench.specs[twin] = spec | {"expect": [*spec["expect"], MODEL]}
            rows = [r for r in bench.cases[case_id]["expected"] if r["spec"] != twin]
            row = {"spec": twin, "verdict": "expectation_violated", "expect": [1]}
            bench.cases[case_id]["expected"] = [*rows, row]
        bench.uncompiled = set()
        bench.freeze()
        self.compiled(twin_script())
        self.twinned(CASES)

    def compiled(self, script: Mapping[str, Any]) -> None:
        """Commit `script` as each twin's."""
        for twin in CASES:
            path = self.bench.qa() / ".compiled" / f"{twin}.json"
            compiled = json.loads(path.read_text()) | script | {"steps": []}
            path.write_text(json.dumps(compiled))
        self.repo.commit()

    def twinned(self, cases: Mapping[str, str]) -> None:
        """Give the roster these twins, each with its one case."""
        twins = tuple(
            Twin(id=n, app="conduit", twin_of="alpha", cases=(each,), batch="#381")
            for n, each in cases.items()
        )
        self.roster = self.roster.model_copy(update={"twin_specs": twins})

    def judged(
        self,
        overlay: str | None = None,
        ends: Ends | None = None,
        *,
        code: int = 0,
        client: NotingClient | None = None,
    ) -> Path:
        """The folder of a verified run of Conduit's twins, which exits `code`."""
        self.count += 1
        out = self.root / ".scratch" / f"verified-{self.count}"
        docker, client = KeyedDocker(), client or NotingClient()
        replays = FakeReplays(docker, client, out)
        replays.ends = {key: list(value) for key, value in (ends or {}).items()}
        tools = verified.Tools(
            *(docker, starts.read_source, client, replays),
            machine=lambda: MACHINE,
            roster=lambda _: self.roster,
        )
        argv = ["conduit", "--max-usd", "5", "--out", str(out.relative_to(self.root))]
        argv += [] if overlay is None else ["--overlay", overlay]
        shown = StringIO()
        with (
            patch("sys.argv", ["bench/harness/verified.py"]),
            redirect_stdout(shown),
            redirect_stderr(shown),
        ):
            ended = verified.main(argv, self.root, tools)
        self.assertEqual(ended, code, shown.getvalue())
        return out

    def write(
        self, *folders: Path, flakes: Iterable[Path] = (), judged: Iterable[Path] = ()
    ) -> tuple[int, str]:
        names = [str(folder) for folder in folders]
        for option, given in (("--flake", flakes), ("--verified", judged)):
            names += [part for each in given for part in (option, str(each))]
        return self.main("write", *names, "--root", str(self.root))

    def written(
        self, *folders: Path, flakes: Iterable[Path] = (), judged: Iterable[Path] = ()
    ) -> Any:
        for path in self.files():
            path.unlink()
        code, shown = self.write(*folders, flakes=flakes, judged=judged)
        self.assertEqual(code, 0, shown)
        (file, _table) = self.files()
        return json.loads(file.read_text())

    def report(self, folder: Path) -> Any:
        return json.loads((folder / "report.json").read_text())


class TablesTests(VerifiedResultsTestCase):
    def test_each_verified_report_gives_a_table_and_changes_nothing_else(self) -> None:
        folder, flake = self.finish(ends={("ben1", "alpha"): [HEALED]}), self.flaked()
        plain, haiku = self.judged(ends=MIXED), self.judged("verifier-haiku")
        without = self.written(folder, flakes=[flake])
        found = self.written(folder, flakes=[flake], judged=[haiku, plain])
        tables = found["verified"].pop("tables")
        self.assertEqual(found.pop("verified"), {"measured": True})
        self.assertEqual(without.pop("verified"), NOT_GIVEN)
        self.assertEqual(found, without)

        overlay = recorded(self.root, "verifier-haiku")
        self.assertEqual([each["overlay"] for each in tables], [None, overlay])
        self.assertEqual([each["model"]["model"] for each in tables], [SONNET, HAIKU])
        for each, report in zip(tables, map(self.report, (plain, haiku)), strict=True):
            table, runs = report["table"], report["runs"]
            costs = [run["cost_usd"] for run in table["cost_by_run"]]
            self.assertEqual(
                each,
                {
                    "app": "conduit",
                    "model": report["models"]["verifier"],
                    "overlay": report["overlay"],
                    "runs": [
                        {
                            "run": run["number"],
                            **{name: run[name] for name in ("case", "spec", "outcome")},
                            "cost_usd": cost,
                            "model_checks": run["model_checks"],
                            "others_failed": False,
                        }
                        for run, cost in zip(runs, costs, strict=True)
                    ],
                    **{
                        name: {"measured": True} | table[name]
                        for name in (
                            *("detected", "exact_match", "false_positives"),
                            *("no_verdict", "no_verdict_clean"),
                        )
                    },
                    "cost_usd": table["cost_usd"],
                    "command": report["commands"][0],
                    "machine": report["machine"],
                    "ended_at": report["ended_at"],
                    "notes": list(verified_report.NOTES),
                },
            )
        caught = [
            [(each[name]["count"], each[name]["total"]) for each in tables]
            for name in ("detected", "false_positives")
        ]
        self.assertEqual(caught, [[(1, 2), (0, 2)], [(1, 2), (0, 2)]])
        # The run that gave no answer cost money too.
        self.assertEqual((len(tables[0]["runs"]), tables[0]["cost_usd"]), (5, "0.06"))
        # The missed bug's one check was undecided.
        self.assertEqual(
            [tables[0][name] for name in ("no_verdict", "no_verdict_clean")],
            [{"measured": True, "count": count, "total": 2} for count in (1, 0)],
        )

    def test_a_check_beside_the_models_is_told_in_its_run_and_counts_nowhere(
        self,
    ) -> None:
        """ADR-0015's #546 amendment."""
        self.compiled(twin_script(beside=True))
        judged = self.judged(
            ends={
                ("", FIRST): [CONTRAST],
                ("", SECOND): [replace(CONTRAST, model=None)],
                ("bug2", FIRST): [replace(CONTRAST, failed=(1,), model="as it ended")],
                ("bug1", SECOND): [CONTRAST],
            }
        )
        (table,) = self.written(self.finish(), judged=[judged])["verified"]["tables"]
        counted = {
            name: (table[name]["count"], table[name]["total"])
            for name in table
            if isinstance(table[name], dict) and "count" in table[name]
        }
        self.assertEqual(
            counted,
            {
                "detected": (1, 2),
                "exact_match": (1, 2),
                "false_positives": (0, 2),
                "no_verdict": (0, 2),
                "no_verdict_clean": (1, 2),
            },
        )
        # Each clean run, then each case in ID order.
        verdicts = "pass", None, "pass", "expectation_violated"
        self.assertEqual(
            [(each["model_checks"], each["others_failed"]) for each in table["runs"]],
            [
                ([{"expect": 1, "verdict": each, "failed_beside": True}], True)
                for each in verdicts
            ],
        )
        section = self.files()[1].read_text().partition("## The verified tables\n")[2]
        rows = [
            row.split(" | ")[5:]
            for row in re.findall(r"^\| \d \|.*", section, re.MULTILINE)
        ]
        self.assertEqual(
            rows,
            [[f"expectation 1: {each or 'no verdict'}", "yes |"] for each in verdicts],
        )

    def test_a_failure_of_another_check_or_an_invariant_is_told_in_its_run(
        self,
    ) -> None:
        invariant = {"invariant": "http_5xx", "verdict": "expectation_violated"}
        judged = self.judged(
            ends={
                ("", FIRST): [End("expectation_violated", (0,))],
                ("", SECOND): [End("expectation_violated", also=(invariant,))],
                ("bug2", FIRST): [End("expectation_violated", (0, 1))],
            }
        )
        (table,) = self.written(self.finish(), judged=[judged])["verified"]["tables"]
        told_apart = [each["others_failed"] for each in table["runs"]]
        self.assertEqual(told_apart, [True, True, False, True])
        self.assertEqual(table["false_positives"]["count"], 0)
        self.assertEqual(table["detected"]["count"], 1)

    def test_the_markdown_has_a_section_for_them_from_the_json_alone(self) -> None:
        judged = self.judged(ends=MIXED), self.judged("verifier-haiku")
        folder = self.finish()
        plain = self.written(folder)
        before = self.files()[1].read_text()
        self.assertEqual(before.count(plain["verified"]["reason"]), 1)
        self.assertNotIn("The verified tables", before)
        self.written(folder, judged=judged)
        file, table = self.files()
        kept = table.read_bytes()
        table.unlink()
        self.assertEqual(self.main("table", str(file))[0], 0)
        self.assertEqual(table.read_bytes(), kept)

        text = kept.decode()
        head, _, rest = text.partition("## The verified tables\n")
        section, _, tail = rest.partition("\n## ")
        # All but the section and the sentence that sends there is as without them.
        self.assertEqual(
            f"{head}## {tail}",
            before.replace(
                f"not measured: {plain['verified']['reason']}.",
                "see *The verified tables*, below.",
            ),
        )
        self.assertIn(
            "Nothing here is in a figure or an amount above.", section.split("###")[0]
        )
        for said in (
            "Only the model's own check counts here.",
            "Another check that failed is shown in the run's row",
            "counts nowhere: it makes no detection and no false alarm.",
            "on an expectation that no model checks, still rules out an exact match.",
            "the run is a miss with a bug on, and no false alarm on the clean app.",
        ):
            self.assertIn(said, section.split("###")[0])
        (_, first, second) = section.split("\n### ")
        self.assertIn("| Bugs detected | 1 of 2 (50.0%) | 9.5% to 90.5% | ", first)
        self.assertIn("| Bugs matched exactly | 1 of 2 (50.0%) | ", first)
        self.assertIn("| False alarms on the clean app | 1 of 2 (50.0%) | ", first)
        self.assertIn(
            f"| 1 | clean app | {FIRST} | expectation_violated | 0.02 USD |", first
        )
        self.assertIn(f"| 3 | {BUG} | {SECOND} | inconclusive | 0.01 USD |", first)
        self.assertIn(
            "| Runs with a bug where the model gave no verdict | 1 of 2 | none | A plain "
            "count, so it has no interval |\n"
            "| Runs of the clean app where the model gave no verdict | 0 of 2 | none | ",
            first,
        )
        self.assertIn(
            "| Run | Case | Spec | The tool said | Model cost | The model's check | "
            "Another check failed |\n",
            first,
        )
        self.assertIn(
            "| inconclusive | 0.01 USD | expectation 1: inconclusive | no |", first
        )
        self.assertIn("\n- Overlay: none\n", first)
        self.assertIn(r"- Overlay (bench\/overlays\/verifier\-haiku\.yaml): ", second)
        self.assertIn(r"claude\-haiku\-4\-5", second)
        for each in (first, second):
            self.assertIn(r"- Command: bench\/harness\/verified\.py conduit ", each)
            self.assertIn(
                "Chromium 149\\.0\\.1\\.2, processor: Fake CPU, logical processors: 12, "
                "memory: 24 GiB\n",
                each,
            )
            self.assertIn(
                "Nothing counts verified runs, so this one", each.replace("\\", "")
            )

    def test_verified_reports_need_no_flake_report(self) -> None:
        found = self.written(self.finish(), judged=[self.judged("verifier-opus")])
        (table,) = found["verified"]["tables"]
        self.assertEqual(table["model"]["model"], OPUS)
        self.assertEqual(
            found["figures"]["strict_replay_cost"],
            {"measured": False, "reason": "No flake report was given"},
        )

    def test_without_one_a_reason_says_so_and_nothing_is_read_for_it(self) -> None:
        folder = self.finish()
        unread = AssertionError("fake-read")
        with (
            patch("roster.load", raising(RosterError(["fake-roster"]))),
            patch("subprocess.run", side_effect=unread),
        ):
            found = self.written(folder)
        self.assertEqual(found["verified"], NOT_GIVEN)
        self.assertIn(
            "They count only in a table of their own: not measured: No verified report "
            "was given.",
            self.files()[1].read_text(),
        )

    def test_another_app_of_the_file_needs_none(self) -> None:
        found = self.written(self.finish("shop"), self.finish(), judged=[self.judged()])
        self.assertEqual(found["apps"]["given"], ["conduit", "shop"])
        self.assertEqual([t["app"] for t in found["verified"]["tables"]], ["conduit"])

    def test_whatever_was_typed_or_reported_is_escaped(self) -> None:
        typed, shown = "[x](y)|\n`<z>`", "\\[x\\]\\(y\\)\\|\\u000a\\`\\<z\\>\\`"
        self.written(self.finish(), judged=[self.judged("verifier-haiku")])
        file, table = self.files()
        found = json.loads(file.read_text())
        (entry,) = found["verified"]["tables"]
        entry |= {"command": typed, "notes": [typed]}
        entry["model"] = dict.fromkeys(entry["model"], typed)
        entry["machine"] = dict.fromkeys(entry["machine"], typed)
        entry["overlay"]["hash"] = typed
        file.write_text(json.dumps(found))
        self.assertEqual(self.main("table", str(file))[0], 0)
        text = table.read_text()
        section = text.partition("## The verified tables\n")[2].partition("\n## ")[0]
        # Four of the model, one of them in the heading too, and six of the machine.
        self.assertEqual(section.count(shown), 5 + 6 + 3)
        self.assertNotIn(typed, text)


class StrictCostTests(VerifiedResultsTestCase):
    """A plain replay costs nothing, and a verified one's cost is never in its place."""

    def setUp(self) -> None:
        super().setUp()
        self.given = self.finish()
        self.flakes, self.verifieds = [self.flaked()], [self.judged()]

    def test_neither_command_puts_a_verified_table_beside_a_strict_cost(self) -> None:
        self.written(self.given, flakes=self.flakes, judged=self.verifieds)
        file, table = self.files()
        good, kept = json.loads(file.read_text()), table.read_bytes()
        for changes in ({"usd": "0.01"}, {"clients_built": 1}):
            with self.subTest(changes):
                wrong = json.loads(json.dumps(good))
                wrong["figures"]["strict_replay_cost"].update(changes)
                file.write_text(json.dumps(wrong))
                code, shown = self.main("table", str(file))
                self.assertEqual(
                    (code, shown), (2, f"error: {file}: not a results file\n")
                )
                self.assertEqual(table.read_bytes(), kept)
                # Without a verified table, it is what a flake run was seen to do.
                wrong["verified"] = NOT_GIVEN
                file.write_text(json.dumps(wrong))
                self.assertEqual(self.main("table", str(file))[0], 0)
                table.write_bytes(kept)
        for path in (file, table):
            path.unlink()
        # No receipt can give `write` such a cost, so its figures are replaced.
        for changes in ({"usd": "0.01"}, {"clients_built": 1}):
            figures = json.loads(json.dumps(good["figures"]))
            figures["strict_replay_cost"].update(changes)
            costing = patch("results._repeated_figures", return_value=figures)
            with self.subTest("write", changes=changes), costing:
                code, _ = self.write(
                    self.given, flakes=self.flakes, judged=self.verifieds
                )
                self.assertEqual((code, self.files()), (2, []))


class RefusalTests(VerifiedResultsTestCase):
    """Each verified report that `write` refuses, with neither file written. The whole
    message is compared, so none has a value that a report holds."""

    def setUp(self) -> None:
        super().setUp()
        self.ours = self.finish()

    def refuses(
        self,
        said: str,
        *folders: Path,
        flakes: Iterable[Path] = (),
        judged: Iterable[Path] = (),
    ) -> None:
        with told() as errors:
            code, shown = self.write(*folders, flakes=flakes, judged=judged)
        self.assertEqual((code, shown), (2, f"error: {said}\n"))
        self.assertEqual((errors, self.files()), ([""], []))

    def declines(self, folder: Path, said: str) -> None:
        """`said` of the verified report in `folder`, beside a good split run."""
        self.refuses(f"{folder / 'report.json'}: {said}", self.ours, judged=[folder])

    def holding(self, folder: Path, **fields: object) -> Path:
        """A copy of the run in `folder` whose report says `fields`."""
        return self.edited(folder, lambda report: report.update(fields))

    def test_a_file_that_is_no_dev_baselines(self) -> None:
        judged = [self.judged()]
        only = "only the results file of a dev baseline takes verified reports"
        self.named = "healer-haiku"
        ablated = self.finish()
        self.refuses(
            f"{ablated / 'report.json'}: overlay: {only}", ablated, judged=judged
        )
        self.named = None
        tests = [self.finish(app, split="test") for app in ("conduit", "shop")]
        self.refuses(
            f"{tests[0] / 'report.json'}: split: {only}", *tests, judged=judged
        )

    def test_a_folder_of_another_kind_of_run(self) -> None:
        flake, judged = self.flaked(), self.judged()
        for folder in (self.ours, flake):
            with self.subTest(folder.name):
                code, shown = self.write(self.ours, judged=[folder])
                self.assertEqual((code, self.files()), (2, []))
                self.assertRegex(
                    shown,
                    rf"^error: {folder}/report\.json: [a-z_, ]*\bkind\b[a-z_, ]*: "
                    f"{UNFIT}\n$",
                )
        path = judged / "report.json"
        code, shown = self.write(judged)
        self.assertEqual((code, self.files()), (2, []))
        self.assertRegex(
            shown,
            rf"^error: {path}: [a-z_, ]*: not what a full run that completed has\n$",
        )
        code, shown = self.write(self.ours, flakes=[judged])
        self.assertEqual((code, self.files()), (2, []))
        self.assertRegex(
            shown,
            rf"^error: {path}: [a-z_, ]*\bkind\b[a-z_, ]*: not what a full flake run "
            r"that completed has\n$",
        )

    def test_reports_that_one_file_cannot_hold(self) -> None:
        plain, haiku = self.judged(), self.judged("verifier-haiku")
        twice = "conduit: given two verified reports of one configuration"
        for folder in (plain, haiku):
            with self.subTest(folder.name):
                both = [folder, self.edited(folder, lambda _: None)]
                self.refuses(twice, self.ours, judged=both)
        self.refuses(
            "conduit: given a verified report and no split run",
            self.finish("shop"),
            judged=[plain],
        )

    def test_a_run_that_did_not_end_as_a_measurement(self) -> None:
        stopped = self.judged(ends={("", FIRST): [End(lost=1)]}, code=3)
        self.declines(stopped, f"completed, exit, stops, table, unpriced: {UNFIT}")
        good = self.judged()
        report = self.report(good)
        for name, value in {
            "commands": report["commands"] * 2,
            "completed": False,
            "exit": 3,
            "kind": "flake",
            "models": report["models"] | {"healer": report["models"]["verifier"]},
            "schema_version": 2,
            "source_unchanged": False,
            "split": "test",
            "stops": [{"after_run": 4, "why": "interrupted"}],
            "table": None,
            "unfinished": report["runs"][0],
            "unpriced": report["unpriced"] | {"calls": 1, "run": 4},
        }.items():
            with self.subTest(name):
                wrong = self.holding(good, **{name: value})
                self.declines(wrong, f"{name}: {UNFIT}")
        notes = [*report["notes"][1:], "fake-note"]
        self.declines(
            self.holding(good, notes=notes), "notes: not those of every verified report"
        )

    def test_another_source_than_the_split_runs(self) -> None:
        good, path = self.judged(), self.ours / "report.json"
        hashes = self.report(good)["hashes"] | {"manifest": f"sha256:{'0' * 64}"}
        for name, fields in {
            "commit": {"commit": "0" * 40},
            "tree": {"tree": "0" * 40},
            "hashes.manifest": {"hashes": hashes},
        }.items():
            with self.subTest(name):
                self.declines(
                    self.holding(good, **fields), f"{name}: not that of {path}"
                )

    def test_a_run_of_other_twins_or_cases(self) -> None:
        good = self.judged()
        self.declines(
            self.holding(good, specs={"selected": [SECOND, FIRST]}),
            "specs: not the roster's twins, each once in ID order",
        )
        self.declines(
            self.holding(good, cases={"selected": [BUG]}),
            "cases: not each dev case that the manifest gives a twin",
        )
        every = "runs: not each twin on the clean app and under its own cases"

        def missing(report: Any) -> None:
            del report["runs"][-1]

        def extra(report: Any) -> None:
            # The first twin, under the other one's case.
            report["runs"].append(json.loads(json.dumps(report["runs"][-1])))
            resigned(report["runs"][-1], number=5, case=BUG)

        def renumbered(report: Any) -> None:
            resigned(report["runs"][-1], number=5)

        self.declines(self.edited(good, missing), every)
        self.declines(self.edited(good, extra), every)
        self.declines(self.edited(good, renumbered), "runs: not numbered from 1 up")

    def test_figures_that_the_receipts_do_not_give(self) -> None:
        good = self.judged()
        report = self.report(good)
        table, pairs = report["table"], report["pairs"]
        said = "pairs, table: not what its receipts give"
        for name, fields in {
            "a count": {
                "table": table | {"detected": table["detected"] | {"count": 1}}
            },
            "a count of no verdict": {
                "table": table | {"no_verdict": table["no_verdict"] | {"count": 1}}
            },
            "no count of it": {
                "table": {k: v for k, v in table.items() if k != "no_verdict"}
            },
            "a cost": {"table": table | {"cost_usd": "0.01"}},
            "a pair": {"pairs": pairs[1:]},
        }.items():
            with self.subTest(name):
                self.declines(self.holding(good, **fields), said)
        self.declines(
            self.holding(good, spent_usd="0.01"),
            "spent_usd: not the sum of what its runs spent",
        )

        def unsigned(report: Any) -> None:
            report["runs"][2]["outcome"] = "passed"
            report["runs"][2]["seconds"] = 9.5

        def thrice(report: Any) -> None:
            for number in (5, 6):
                report["runs"].append(json.loads(json.dumps(report["runs"][-1])))
                resigned(report["runs"][-1], number=number)
            report["spent_usd"] = "0.06"

        def without(report: Any) -> None:
            del report["runs"][2]["model_checks"]
            resigned(report["runs"][2])

        def decided(report: Any) -> None:
            check = {"expect": 1, "verdict": "inconclusive", "failed_beside": False}
            resigned(report["runs"][2], model_checks=[check])

        self.declines(self.edited(good, without), f"runs: {UNFIT}")
        self.declines(self.edited(good, decided), said)
        self.declines(self.edited(good, unsigned), "runs.2: digest: not its receipt's")
        self.declines(self.edited(good, thrice), "runs: scoring.py refuses them")

    def test_calls_that_the_reports_verifier_does_not_make(self) -> None:
        good = self.judged()
        said = "runs.0: calls, models: they don't agree"

        def verifier(**changes: object) -> Path:
            return self.edited(
                good, lambda report: report["models"]["verifier"].update(changes)
            )

        def calling(**changes: str) -> Path:
            def change(report: Any) -> None:
                (call,) = report["runs"][0]["calls"]
                resigned(report["runs"][0], calls=[call | changes])

            return self.edited(good, change)

        self.declines(verifier(model=OPUS), said)
        self.declines(verifier(provider="fake-provider"), said)
        for name, value in {
            "role": "healer",
            "mode": "heal",
            "provider": "fake-provider",
            "model": "fake-model",
        }.items():
            with self.subTest(name):
                self.declines(calling(**{name: value}), said)
        # The real model as the fallback, which nothing here was refused for.
        self.declines(verifier(model=OPUS, fallback=SONNET), said)

        def renamed(report: Any) -> None:
            report["overlay"] = recorded(self.root, "verifier-opus")
            report["models"]["verifier"] |= {"model": OPUS, "fallback": HAIKU}

        self.declines(self.edited(self.judged("verifier-haiku"), renamed), said)
        code, shown = self.write(self.ours, judged=[verifier(fallback=OPUS)])
        self.assertEqual(code, 0, shown)

    def test_a_fallbacks_call_comes_right_after_a_refusal(self) -> None:
        """The one way that `ModelRouter.call` makes one."""
        config = self.bench.config | {"roles": {"verifier": {"fallback": OPUS}}}
        (self.bench.qa() / "config.yaml").write_text(json.dumps(config))
        self.repo.commit()
        self.ours = self.finish()
        good = self.judged(client=RefusingClient())
        calls = self.report(good)["runs"][0]["calls"]
        made = [(call["model"], call["status"]) for call in calls]
        self.assertEqual(made, [(SONNET, "refusal"), (OPUS, "ok")])
        for status in ("ok", "invalid"):

            def answered(report: Any, status: str = status) -> None:
                first, second = report["runs"][0]["calls"]
                calls = [first | {"status": status}, second]
                resigned(report["runs"][0], calls=calls)

            with self.subTest(status):
                self.declines(
                    self.edited(good, answered),
                    "runs.0: calls, models: they don't agree",
                )
        (table,) = self.written(self.ours, judged=[good])["verified"]["tables"]
        self.assertEqual(table["model"]["fallback"], OPUS)
        self.assertEqual(table["cost_usd"], self.report(good)["table"]["cost_usd"])

    def test_an_overlay_that_is_not_the_verifiers_own_file(self) -> None:
        good = self.judged("verifier-haiku")
        ours, other = (
            recorded(self.root, f"verifier-{name}") for name in ("haiku", "opus")
        )
        for name, overlay in {
            "a heal's": recorded(self.root, "healer-haiku"),
            "a heal's beside it": ours | {"values": ours["values"] | {HEALER: HAIKU}},
            "nothing set": ours | {"values": {}},
            "a key more": ours | {"fake-key": 1},
        }.items():
            with self.subTest(name):
                self.declines(self.holding(good, overlay=overlay), f"overlay: {UNFIT}")
        self.declines(
            self.holding(good, overlay=ours | {"values": {VERIFIER: OPUS}}),
            "overlay, models: they don't agree",
        )
        for name, overlay in {
            "a name over another's values": ours | {"name": "verifier-opus"},
            "a heal's name": ours | {"name": "healer-haiku"},
            "another's hash": ours | {"hash": other["hash"]},
        }.items():
            with self.subTest(name):
                self.declines(
                    self.holding(good, overlay=overlay),
                    f"overlay: not {FOLDER}/{overlay['name']}.yaml as Git has it {AT}",
                )
        self.declines(
            self.holding(good, overlay=ours | {"name": "fake-other"}),
            "overlay: not one of healer-haiku, healer-opus, tree-only, verifier-haiku, "
            "verifier-opus, vision-fallback-haiku, vision-fallback-opus, vision-only",
        )
        gone = [self.holding(each, commit="0" * 40) for each in (self.ours, good)]
        self.refuses(
            f"{FOLDER}/verifier-haiku.yaml: Git has no such file {AT}",
            gone[0],
            judged=[gone[1]],
        )

    def test_twins_that_break_the_twin_rule_or_are_none(self) -> None:
        good = self.judged()
        self.twinned({FIRST: OTHER})
        self.refuses(
            "conduit: the roster's twins have to be its visual: model specs, and these "
            f"differ: {SECOND}",
            self.ours,
            judged=[good],
        )
        self.twinned({FIRST: BUG, SECOND: BUG})
        self.refuses(
            "conduit: a twin's cases in the manifest have to be the roster's, and these "
            f"differ: {BUG} with {FIRST}, {OTHER} with {FIRST}",
            self.ours,
            judged=[good],
        )
        self.twinned({})
        self.refuses("conduit: no twin in the roster", self.ours, judged=[good])

    def test_a_twins_row_that_names_what_no_model_checks(self) -> None:
        for row in self.bench.cases[BUG]["expected"]:
            row["expect"] = [0]
        self.bench.freeze()
        self.compiled(twin_script())
        judged = self.judged(code=2)
        self.assertFalse(judged.exists())
        with patch("run_inputs.refuse_twins"):
            judged = self.judged()
        self.refuses(
            "conduit: a twin's row has to name visual: model expectations and nothing "
            f"else, and these don't: {BUG} with {SECOND}",
            self.finish(),
            judged=[judged],
        )

    def test_the_split_runs_and_the_flake_reports_are_judged_first(self) -> None:
        judged = [self.holding(self.judged(), exit=3)]
        path = self.holding(self.ours, exit="fake-exit")
        self.refuses(
            f"{path / 'report.json'}: exit: not what a full run that completed has",
            path,
            judged=judged,
        )
        self.refuses(
            "conduit: given no flake report, where another app has one",
            self.ours,
            flakes=[self.flaked("shop")],
            judged=judged,
        )

    def test_a_file_that_exists_takes_no_report_afterwards(self) -> None:
        judged = [self.judged()]
        self.written(self.ours)
        kept = [path.read_bytes() for path in self.files()]
        code, shown = self.write(self.ours, judged=judged)
        self.assertEqual(code, 2)
        self.assertIn(
            "verified and flake reports have to be given when it is first written",
            shown,
        )
        self.assertEqual([path.read_bytes() for path in self.files()], kept)
