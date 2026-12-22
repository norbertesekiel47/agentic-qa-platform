"""Tests for roster.py: the case roster and its seeded split draw (ADR-0022).

Every fault is planted in a copy of the committed roster, which passes as it is.

Run: uv run python -m unittest discover -s bench/harness
"""

from __future__ import annotations

import json
import unittest
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar

import manifest
import roster

REPO = Path(__file__).resolve().parents[2]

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


class CommittedRowsTest(unittest.TestCase):
    """The committed rows against D1's counts (ADR-0015's 2026-12-10
    amendment), written out here."""

    def setUp(self) -> None:
        self.data = committed()
        self.cases = self.data["cases"].values()

    def test_the_rows_pass_their_check(self) -> None:
        text = (REPO / roster.ROSTER).read_text()
        self.assertEqual(roster.row_problems(roster.parse(text)), [])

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

    def test_the_specs_match_d1(self) -> None:
        specs = self.data["specs"]
        self.assertEqual(
            {app: len(rows) for app, rows in specs.items()},
            {"conduit": 13, "medusa": 17},
        )
        for app, rows in specs.items():
            targeted = {s for c in self.cases if c["app"] == app for s in c["specs"]}
            self.assertEqual(targeted, set(rows))

    def test_each_app_plans_a_spec_of_ten_or_more_steps(self) -> None:
        for app, rows in self.data["specs"].items():
            self.assertGreaterEqual(
                max(row["planned_steps"] for row in rows.values()), 10, app
            )


class BeaconTest(unittest.TestCase):
    """The drand round that seeds the draw."""

    SIGNATURE = "ab" * 48
    # sha256 of the signature's 48 bytes.
    RANDOMNESS = "2b5194b12b01058a369ef70fdb8b9b3e1fbadf6d08b23c1d602d7b567163cffc"

    def problems(self, **changes: object) -> list[str]:
        data = committed()
        kept = ("chain_hash", "round", "time", "url")
        data["beacon"] = {key: data["beacon"][key] for key in kept} | changes
        return roster.row_problems(roster.parse(json.dumps(data)))

    def test_a_round_not_published_yet_passes(self) -> None:
        self.assertEqual(self.problems(), [])

    def test_a_round_is_due_when_the_chain_says(self) -> None:
        # drand served this round 0.2 s after this time, on 2026-12-22.
        due = {
            "round": 35050804,
            "time": "2026-12-22T16:09:36Z",
            "url": f"https://api.drand.sh/{roster.QUICKNET}/public/35050804",
        }
        self.assertEqual(self.problems(**due), [])
        self.assertEqual(
            self.problems(**due | {"time": "2026-12-22T16:09:39Z"}),
            [
                (
                    "beacon: round 35050804's time is 2026-12-22T16:09:36Z, "
                    "not 2026-12-22T16:09:39Z"
                )
            ],
        )

    def test_another_chain_or_url_fails(self) -> None:
        self.assertIn("'s chain is", self.problems(chain_hash="ab" * 32)[0])
        self.assertIn("'s url is", self.problems(url="https://example.com/1")[0])

    def test_the_randomness_must_be_the_signatures(self) -> None:
        recorded = {"signature": self.SIGNATURE, "randomness": self.RANDOMNESS}
        self.assertEqual(self.problems(**recorded), [])
        wrong = ["beacon: the randomness isn't the sha256 of the signature"]
        for changes in (
            recorded | {"randomness": "cd" * 32},
            {"randomness": self.RANDOMNESS},
            {"signature": self.SIGNATURE},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self.problems(**changes), wrong)

    def test_no_draw_is_possible_before_the_round_is_recorded(self) -> None:
        data = committed()
        for key in ("signature", "randomness"):
            data["beacon"].pop(key, None)
        rows = roster.parse(json.dumps(data))
        with self.assertRaisesRegex(roster.RosterError, "isn't recorded"):
            roster.assigned(rows)


class RowFaultTest(unittest.TestCase):
    """Each fault, planted in the committed rows."""

    def problems(self, fault: Callable[[Data], object]) -> list[str]:
        data = committed()
        fault(data)
        try:
            return roster.row_problems(roster.parse(json.dumps(data)))
        except roster.RosterError as error:
            return error.errors

    def assert_caught(self, fault: Callable[[Data], object], fragment: str) -> None:
        errors = self.problems(fault)
        self.assertTrue(
            any(fragment in error for error in errors),
            f"expected an error containing {fragment!r}, got {errors!r}",
        )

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

    def test_a_target_spec_must_be_the_rosters_and_one_the_batchs_own(self) -> None:
        def retarget(*specs: str) -> Callable[[Data], None]:
            def fault(data: Data) -> None:
                data["cases"]["conduit-bug-006"]["specs"] = list(specs)

            return fault

        self.assertEqual(self.problems(retarget("register", "login")), [])
        self.assertEqual(
            self.problems(retarget("login")),
            ["conduit-bug-006: targets no spec of its own batch, #381"],
        )
        self.assertEqual(
            self.problems(retarget("register", "no-such-spec")),
            ["conduit-bug-006: spec 'no-such-spec' isn't in the roster"],
        )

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
        self.assert_caught(lambda data: data.pop("beacon"), "beacon: Field required")


if __name__ == "__main__":
    unittest.main()
