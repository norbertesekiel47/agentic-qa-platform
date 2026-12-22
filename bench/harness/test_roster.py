"""Tests for roster.py: the case roster and its seeded split draw (ADR-0022).

Every fault is planted in a copy of the committed roster, which passes as it is.

Run: uv run python -m unittest discover -s bench/harness
"""

from __future__ import annotations

import copy
import io
import json
import shutil
import tempfile
import unittest
from collections import Counter
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from typing import Any, ClassVar

import manifest
import roster

REPO = Path(__file__).resolve().parents[2]
CONDUIT_QA = Path("bench/apps/conduit/qa")

type Data = dict[str, Any]


def committed() -> Data:
    data: Data = json.loads((REPO / roster.ROSTER).read_text())
    return data


class DrawTest(unittest.TestCase):
    """The draw alone, on small families."""

    FAMILIES: ClassVar = {
        "a": Counter(x=1),
        "b": Counter(x=1, y=1),
        "c": Counter(y=2),
        "d": Counter(x=1),
        "e": Counter(x=2),
        "f": Counter(y=1),
    }

    def test_every_draw_fills_the_quota_with_whole_families(self) -> None:
        for number in range(50):
            with self.subTest(seed=number):
                drawn = roster.draw(str(number), self.FAMILIES, Counter(x=2, y=2))
                total: Counter[str] = Counter()
                for family in drawn or ():
                    total += self.FAMILIES[family]
                self.assertEqual(total, Counter(x=2, y=2))

    def test_the_same_seed_draws_the_same_families_in_any_order_given(self) -> None:
        backwards = dict(reversed(self.FAMILIES.items()))
        quota = Counter(x=2, y=2)
        self.assertEqual(
            roster.draw("7", self.FAMILIES, quota), roster.draw("7", backwards, quota)
        )

    def test_the_seed_decides_the_draw(self) -> None:
        quota = Counter(x=2, y=2)
        draws = {roster.draw(str(n), self.FAMILIES, quota) for n in range(50)}
        self.assertGreater(len(draws), 1)

    def test_a_quota_no_whole_families_fill_draws_nothing(self) -> None:
        pairs = {"a": Counter(x=2), "b": Counter(x=2)}
        self.assertIsNone(roster.draw("7", pairs, Counter(x=3)))
        self.assertIsNone(roster.draw("7", pairs, Counter(x=6)))


class CommittedRosterTest(unittest.TestCase):
    """The committed roster against D1's and D2's counts (ADR-0015 and
    ADR-0022, 2026-12-10 amendments), written out here."""

    def setUp(self) -> None:
        self.data = committed()
        self.cases = self.data["cases"].values()

    def test_it_passes_its_check(self) -> None:
        self.assertEqual(roster.check(REPO), [])

    def test_the_cases_match_d1(self) -> None:
        kinds = Counter((c["app"], c["kind"]) for c in self.cases)
        self.assertEqual(
            kinds,
            {
                ("conduit", "bug"): 25,
                ("conduit", "benign"): 8,
                ("medusa", "bug"): 35,
                ("medusa", "benign"): 12,
            },
        )
        categories = Counter(c["category"] for c in self.cases if c["kind"] == "bug")
        self.assertEqual(categories, dict.fromkeys(manifest.CATEGORIES, 10))

    def test_the_splits_match_the_ticket(self) -> None:
        splits = Counter((c["split"], c["kind"]) for c in self.cases)
        self.assertEqual(
            splits,
            {
                ("dev", "bug"): 20,
                ("dev", "benign"): 6,
                ("test", "bug"): 40,
                ("test", "benign"): 14,
            },
        )
        dev = Counter(
            c["category"]
            for c in self.cases
            if (c["split"], c["kind"]) == ("dev", "bug")
        )
        self.assertEqual(sorted(dev.values()), [3, 3, 3, 3, 4, 4])

    def test_the_specs_match_d1(self) -> None:
        specs = self.data["specs"]
        self.assertEqual(
            {app: len(rows) for app, rows in specs.items()},
            {"conduit": 13, "medusa": 17},
        )
        for app, rows in specs.items():
            targeted = {s for c in self.cases if c["app"] == app for s in c["specs"]}
            self.assertEqual(targeted, set(rows))

    def test_each_app_has_a_spec_of_ten_or_more_steps(self) -> None:
        for app, listed in self.data["ten_step_specs"].items():
            rows = self.data["specs"][app]
            self.assertTrue(listed, app)
            self.assertEqual(
                set(listed), {s for s, r in rows.items() if r["planned_steps"] >= 10}
            )
        self.assertEqual(set(self.data["ten_step_specs"]), {"conduit", "medusa"})

    def test_every_dev_visual_case_has_a_twin_spec(self) -> None:
        visual = {
            case_id
            for case_id, c in self.data["cases"].items()
            if (c["split"], c.get("category")) == ("dev", "visual")
        }
        twins = self.data["twin_specs"]
        self.assertEqual({case for twin in twins for case in twin["cases"]}, visual)
        for twin in twins:
            self.assertEqual(twin["id"], f"{twin['twin_of']}-model")
            for case_id in twin["cases"]:
                self.assertIn(twin["twin_of"], self.data["cases"][case_id]["specs"])

    def test_the_pilot_is_all_dev(self) -> None:
        pilot = [c["split"] for c in self.cases if c["batch"] == "pilot"]
        self.assertEqual(pilot, ["dev"] * 7)


class CopiedRosterTestCase(unittest.TestCase):
    """A throwaway repo root holding a copy of the committed roster, its hash,
    the manifest and the Conduit specs that the manifest names."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copytree(REPO / CONDUIT_QA, self.root / CONDUIT_QA)
        for path in (
            roster.ROSTER,
            roster.SPLIT_HASH,
            manifest.MANIFEST,
            manifest.SPLIT_HASH,
        ):
            shutil.copy(REPO / path, self.root / path)

    def plant(self, fault: Callable[[Data], object]) -> list[str]:
        data = committed()
        fault(data)
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        (self.root / roster.ROSTER).write_text(text)
        return roster.check(self.root)

    def assert_caught(self, fault: Callable[[Data], object], fragment: str) -> None:
        errors = self.plant(fault)
        self.assertTrue(
            any(fragment in error for error in errors),
            f"expected an error containing {fragment!r}, got {errors!r}",
        )

    def test_the_copy_passes(self) -> None:
        self.assertEqual(self.plant(copy.copy), [])


def of_split(data: Data, split: str, kind: str = "benign") -> str:
    """The ID of the first case of `split` and `kind` that isn't the pilot's."""
    return next(
        str(case_id)
        for case_id, case in data["cases"].items()
        if (case["split"], case["kind"]) == (split, kind) and case["batch"] != "pilot"
    )


class AssignmentFaultTest(CopiedRosterTestCase):
    def test_a_moved_case_fails_the_counts_the_draw_and_the_hash(self) -> None:
        def move(data: Data) -> None:
            data["cases"][of_split(data, "test")]["split"] = "dev"

        case_id = of_split(committed(), "test")
        self.assert_caught(move, "dev has 7 benign cases, not 6")
        self.assert_caught(move, f"{case_id}: split is dev, the draw says test")
        self.assert_caught(move, "split assignment changed")

    def test_swapping_two_cases_keeps_the_counts_and_still_fails(self) -> None:
        def swap(data: Data) -> None:
            leaving = data["cases"][of_split(data, "dev", "bug")]
            joining = next(
                case
                for case in data["cases"].values()
                if (case["split"], case.get("category"))
                == ("test", leaving["category"])
            )
            leaving["split"], joining["split"] = "test", "dev"

        errors = self.plant(swap)
        self.assertFalse(any("cases, not" in error for error in errors), errors)
        self.assertTrue(any("the draw says" in error for error in errors), errors)

    def test_a_family_over_two_splits_fails(self) -> None:
        def split_family(data: Data) -> None:
            sizes = Counter(c["family"] for c in data["cases"].values())
            row = next(c for c in data["cases"].values() if sizes[c["family"]] > 1)
            row["split"] = "test" if row["split"] == "dev" else "dev"

        self.assert_caught(split_family, "spans splits: dev, test")

    def test_a_missing_split_fails(self) -> None:
        def drop(data: Data) -> None:
            del data["cases"][of_split(data, "test")]["split"]

        self.assert_caught(drop, "split is None, the draw says test")

    def test_a_new_seed_fails_against_the_old_draw(self) -> None:
        def reseed(data: Data) -> None:
            data["seed"] = "another seed"

        self.assert_caught(reseed, "the draw says")

    def test_a_case_moved_to_another_family_fails(self) -> None:
        def refamily(data: Data) -> None:
            data["cases"][of_split(data, "test")]["family"] = "medusa-another"

        self.assert_caught(refamily, "split assignment changed")

    def test_an_edited_list_of_ten_step_or_twin_specs_fails(self) -> None:
        self.assert_caught(
            lambda data: data["ten_step_specs"]["medusa"].pop(), "isn't what --assign"
        )
        self.assert_caught(lambda data: data["twin_specs"].pop(), "isn't what --assign")

    def test_a_layout_the_tool_does_not_write_fails(self) -> None:
        (self.root / roster.ROSTER).write_text(json.dumps(committed()))
        message = (
            f"{roster.ROSTER} isn't what --assign writes from it for seed "
            f"'{committed()['seed']}', byte for byte"
        )
        self.assertEqual(roster.check(self.root), [message])

    def test_a_changed_or_missing_hash_file_fails(self) -> None:
        (self.root / roster.SPLIT_HASH).write_text("0" * 64 + "\n")
        self.assertIn("split assignment changed", "\n".join(roster.check(self.root)))
        (self.root / roster.SPLIT_HASH).unlink()
        self.assertEqual(roster.check(self.root), [f"missing {roster.SPLIT_HASH}"])

    def test_families_that_cannot_fill_dev_are_reported(self) -> None:
        def merge(data: Data) -> None:
            for case in data["cases"].values():
                if case["app"] == "medusa":
                    case["family"] = "medusa-all"
                elif case["batch"] != "pilot":
                    case["family"] = "conduit-all"

        self.assert_caught(merge, "no draw of whole families fills dev")


class RowFaultTest(CopiedRosterTestCase):
    def test_a_row_that_contradicts_its_id_fails(self) -> None:
        def wrong_app(data: Data) -> None:
            data["cases"]["medusa-bug-001"]["app"] = "conduit"

        def wrong_kind(data: Data) -> None:
            data["cases"]["medusa-bug-001"]["kind"] = "benign"

        self.assert_caught(wrong_app, "medusa-bug-001: its ID says medusa and bug")
        self.assert_caught(wrong_kind, "medusa-bug-001: its ID says medusa and bug")

    def test_a_malformed_id_fails(self) -> None:
        def rename(data: Data) -> None:
            data["cases"]["medusa-1"] = data["cases"].pop("medusa-bug-001")

        self.assert_caught(rename, "case ID 'medusa-1' must look like")

    def test_only_a_bug_has_a_category(self) -> None:
        def benign_with(data: Data) -> None:
            data["cases"]["medusa-benign-001"]["category"] = "visual"

        def bug_without(data: Data) -> None:
            del data["cases"]["medusa-bug-001"]["category"]

        self.assert_caught(benign_with, "medusa-benign-001: a bug has a category")
        self.assert_caught(bug_without, "medusa-bug-001: a bug has a category")

    def test_a_category_off_its_ten_fails(self) -> None:
        def recategorize(data: Data) -> None:
            row = data["cases"]["medusa-bug-001"]
            row["category"] = (
                "visual" if row["category"] == "functional" else "functional"
            )

        self.assert_caught(recategorize, "functional has 11 bugs, not 10")

    def test_a_family_of_another_app_fails(self) -> None:
        def refamily(data: Data) -> None:
            data["cases"]["medusa-bug-001"]["family"] = "conduit-header"

        self.assert_caught(refamily, "family 'conduit-header' must look like medusa-")

    def test_a_spec_outside_the_cases_batch_fails(self) -> None:
        def retarget(data: Data) -> None:
            data["cases"]["conduit-bug-006"]["specs"] = ["login"]

        def invent(data: Data) -> None:
            data["cases"]["conduit-bug-006"]["specs"] = ["no-such-spec"]

        self.assert_caught(retarget, "conduit-bug-006: spec 'login' isn't in #381")
        self.assert_caught(invent, "conduit-bug-006: spec 'no-such-spec' isn't in #381")

    def test_a_batch_off_its_counts_fails(self) -> None:
        def move(data: Data) -> None:
            data["cases"]["conduit-bug-006"]["batch"] = "#382"

        def drop_spec(data: Data) -> None:
            del data["specs"]["medusa"]["sign-in"]

        self.assert_caught(move, "#381 has 6 bugs, 2 benign cases and 3 specs, not 7")
        self.assert_caught(drop_spec, "#387 has 7 bugs, 3 benign cases and 2 specs")

    def test_a_batch_of_the_other_app_or_of_no_issue_fails(self) -> None:
        def to_medusa(data: Data) -> None:
            data["cases"]["conduit-bug-006"]["batch"] = "#384"

        def to_nowhere(data: Data) -> None:
            data["cases"]["conduit-bug-006"]["batch"] = "#999"

        self.assert_caught(to_medusa, "conduit-bug-006: #384 is a medusa batch")
        self.assert_caught(to_nowhere, "conduit-bug-006: no batch '#999'")

    def test_a_malformed_row_names_its_place(self) -> None:
        def unknown_key(data: Data) -> None:
            data["cases"]["conduit-bug-006"]["flag"] = "k3q9"

        self.assert_caught(unknown_key, "cases.conduit-bug-006.flag: ")
        self.assert_caught(lambda data: data.pop("seed"), "seed: Field required")

    def test_an_unreadable_file_fails(self) -> None:
        path = self.root / roster.ROSTER
        path.write_text("{")
        self.assertIn("is not valid JSON", roster.check(self.root)[0])
        path.write_text('{"seed": "1", "seed": "2"}')
        self.assertEqual(
            roster.check(self.root), [f"{roster.ROSTER}: duplicate key 'seed'"]
        )
        path.unlink()
        self.assertEqual(roster.check(self.root), [f"missing {roster.ROSTER}"])


class ManifestAgreementTest(CopiedRosterTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.roster = roster.load(REPO)
        self.cases = dict(manifest.load(REPO).cases)

    def disagreements(self, case_id: str, **changes: Any) -> list[str]:
        cases = self.cases | {case_id: replace(self.cases[case_id], **changes)}
        return roster.disagreements(self.roster, cases)

    def test_the_committed_manifest_agrees(self) -> None:
        self.assertEqual(roster.disagreements(self.roster, self.cases), [])

    def test_each_field_the_roster_fixes_must_agree(self) -> None:
        for field, value in (
            ("app", "medusa"),
            ("kind", "benign"),
            ("category", "functional"),
            ("family", "conduit-elsewhere"),
            ("split", "test"),
        ):
            with self.subTest(field=field):
                errors = self.disagreements("conduit-bug-001", **{field: value})
                self.assertIn(
                    f"conduit-bug-001: the manifest's {field} is '{value}'", errors[0]
                )

    def test_a_case_the_roster_lacks_fails(self) -> None:
        extra = {"conduit-bug-999": self.cases["conduit-bug-001"]}
        self.assertEqual(
            roster.disagreements(self.roster, self.cases | extra),
            ["conduit-bug-999: the manifest has it, the roster doesn't"],
        )

    def test_a_target_spec_the_manifest_lacks_or_scores_otherwise_fails(self) -> None:
        expected = manifest.Expected(
            "publish-article", manifest.VIOLATED, (0,), invariants=()
        )
        self.assertIn(
            "conduit-bug-001: the roster targets 'read-article'",
            self.disagreements("conduit-bug-001", expected=(expected,))[0],
        )
        drift = manifest.Expected("read-article", manifest.DRIFT, (), invariants=())
        self.assertIn(
            "conduit-bug-001: the roster targets 'read-article'",
            self.disagreements("conduit-bug-001", expected=(drift,))[0],
        )

    def test_the_manifest_may_name_more_of_the_rosters_specs_only(self) -> None:
        row = self.cases["conduit-bug-001"].expected
        more = manifest.Expected("post-comment", manifest.VIOLATED, (0,), invariants=())
        self.assertEqual(
            self.disagreements("conduit-bug-001", expected=(*row, more)), []
        )
        self.assertEqual(
            self.disagreements(
                "conduit-bug-001", expected=(*row, replace(more, spec="unplanned"))
            ),
            ["conduit-bug-001: spec 'unplanned' isn't in the roster"],
        )

    def test_the_check_reads_the_manifest_beside_the_roster(self) -> None:
        path = self.root / manifest.MANIFEST
        data = json.loads(path.read_text())
        for case in data["cases"].values():
            if case["family"] == "conduit-header":
                case["split"] = "test"
        path.write_text(json.dumps(data))
        self.assertEqual(
            roster.check(self.root),
            [
                "conduit-bug-005: the manifest's split is 'test', the roster's is 'dev'",
            ],
        )

    def test_an_invalid_manifest_fails(self) -> None:
        (self.root / manifest.MANIFEST).write_text("{")
        self.assertIn("is not valid JSON", roster.check(self.root)[0])


class MainTest(CopiedRosterTestCase):
    def run_main(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = roster.main(["--root", str(self.root), *args])
        return code, out.getvalue(), err.getvalue()

    def test_it_reports_the_committed_roster(self) -> None:
        digest = (REPO / roster.SPLIT_HASH).read_text()[:12]
        code, out, err = self.run_main()
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"OK, 80 cases and 30 specs, split hash {digest}", out)

    def test_it_reports_each_error(self) -> None:
        (self.root / roster.SPLIT_HASH).unlink()
        self.assertEqual(self.run_main(), (1, "", f"missing {roster.SPLIT_HASH}\n"))

    def test_assign_writes_the_committed_bytes_from_rows_with_no_split(self) -> None:
        def strip(data: Data) -> None:
            data["ten_step_specs"], data["twin_specs"] = {}, []
            for case in data["cases"].values():
                del case["split"]

        self.assertNotEqual(self.plant(strip), [])
        (self.root / roster.SPLIT_HASH).unlink()
        code, _, err = self.run_main("--assign")
        self.assertEqual((code, err), (0, ""))
        for path in (roster.ROSTER, roster.SPLIT_HASH):
            self.assertEqual(
                (self.root / path).read_bytes(), (REPO / path).read_bytes()
            )

    def test_assign_writes_nothing_over_a_broken_roster(self) -> None:
        def break_it(data: Data) -> None:
            data["cases"]["conduit-bug-006"]["batch"] = "#382"

        self.plant(break_it)
        before = (self.root / roster.ROSTER).read_bytes()
        code, out, err = self.run_main("--assign")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("#381 has 6 bugs", err)
        self.assertEqual((self.root / roster.ROSTER).read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
