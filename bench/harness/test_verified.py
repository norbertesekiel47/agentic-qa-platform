"""Tests for verified.py: the command that runs an app's twin specs in verified mode,
under a spending limit of its own (#485).

Each command is typed at the root of a throwaway Git repository. Docker, the reading of
the source but in `SourceTests`, the model client and, but for `RealReplayTests`, the
replays are faked. A faked replay makes a real run record and prices its calls through
the real verifier's router. `RealReplayTests` makes one verified replay of a loopback
page in Chromium, with a scripted model.

Run: uv run pytest bench/harness/test_verified.py
"""

import json
import os
import unittest
from typing import Any

import flags
import run_inputs
from pilot_inputs import UnusableSecretError
from scoring import finished_run
from test_pilot import case
from test_pilot_replay import ACCOUNT, BINDING, COMPILED
from test_run_inputs import MODEL, Bench
from test_scoring import Went, document, ended, journal, script

# The twins in ID order, and the one case of each. The cases are in another order.
EARLY, LATE, MIDDLE = "early-model", "late-model", "middle-model"
TWINS = (EARLY, LATE, MIDDLE)
CASES = {
    "conduit-bug-001": MIDDLE,
    "conduit-bug-002": LATE,
    "conduit-bug-004": EARLY,
}


def twin_script() -> dict[str, Any]:
    """What a twin's script has besides another one's: a second expectation, which a
    `model_verify` check establishes."""
    script = json.loads(COMPILED)
    listed = {"subject": "send button", "claim": "look", "assertions": ["a1"]}
    script["coverage"]["expectations"].append({"expect_index": 1, **listed})
    check = {"id": "a1", "expect_index": 1, "check": "model_verify", "target": "send"}
    script["assertions"].append(check)
    return {name: script[name] for name in ("coverage", "assertions")}


class TwinBench(Bench):
    """A `Bench` with three compiled twins, each with a row under one dev bug. The
    first bug has a row on `alpha` too, which no model checks."""

    def __init__(self, test: unittest.TestCase) -> None:
        super().__init__(test)
        self.specs = {"alpha": self.specs["alpha"]}
        for twin in TWINS:
            self.specs[twin] = json.loads(json.dumps(self.specs["alpha"]))
            self.specs[twin]["expect"].append(MODEL)
        self.uncompiled = set()
        self.script |= {"steps": []}
        self.cases |= {
            case_id: case("bug", f"bug{case_id[-1]}", spec=twin, expect=[1])
            for case_id, twin in CASES.items()
        }
        shared = {"spec": "alpha", "verdict": "expectation_violated", "expect": [0]}
        self.cases["conduit-bug-001"]["expected"].insert(0, shared)

    def save_project(self, app: str) -> None:
        super().save_project(app)
        for path in (self.qa(app) / ".compiled").glob("*-model.json"):
            path.write_text(json.dumps(json.loads(path.read_text()) | twin_script()))


class AdmissionModeTests(unittest.TestCase):
    """The admission that `run_inputs.strict_runs` asks for: strict, unless told."""

    def setUp(self) -> None:
        self.bench = TwinBench(self)

    def selected(self, *specs: str) -> run_inputs.Selection:
        self.bench.save()
        project = run_inputs.project_of(self.bench.root, "conduit")
        return run_inputs.Selection(
            app="conduit",
            split="dev",
            project=project,
            cases=(),
            specs=specs,
            omitted_cases=(),
            omitted_specs=(),
            model_checked=(),
            partial=False,
        )

    def test_a_twin_is_admitted_as_verified_alone(self) -> None:
        stack, chosen = flags.stack_for("conduit"), self.selected(*TWINS)
        with self.assertRaisesRegex(ValueError, "early-model.json: invalid pilot"):
            run_inputs.strict_runs(chosen, stack)
        runs = run_inputs.strict_runs(chosen, stack, mode="verified")
        self.assertEqual([each.spec.frontmatter.id for each in runs], [*TWINS])
        self.assertEqual(runs[0].script.assertions[1].check, "model_verify")

    def test_verified_admission_refuses_all_else_that_strict_does(self) -> None:
        stack = flags.stack_for("conduit")
        self.bench.config["secrets"] = BINDING
        self.bench.specs[LATE]["preconditions"] |= {"account": ACCOUNT}
        with self.assertRaises(UnusableSecretError):
            run_inputs.strict_runs(self.selected(*TWINS), stack, mode="verified")
        self.bench.uncompiled.add(MIDDLE)
        with self.assertRaisesRegex(ValueError, "middle-model.json: invalid compiled"):
            run_inputs.strict_runs(self.selected(*TWINS), stack, mode="verified")
        os.environ["CONDUIT_BENCH_PORT"] = "4110"
        self.bench.config["base_url"] = "http://127.0.0.1:4110"
        with self.assertRaisesRegex(ValueError, "base_url is not the stack's origin"):
            run_inputs.strict_runs(
                self.selected(EARLY), flags.stack_for("conduit"), mode="verified"
            )


class VerifiedDocumentTests(unittest.TestCase):
    """What `scoring.finished_run` reads of a verified replay's document, which the
    runner itself made here."""

    def test_a_verified_document_shows_what_a_runs_does(self) -> None:
        for went in (Went(), Went(checks={"a1": "failed"}, violated=("http_5xx",))):
            with self.subTest(went):
                made = document(went, mode="verified")
                self.assertNotIn("heal_proposal", made)
                found = finished_run(made, script(), journal(went), mode="verified")
                self.assertEqual(found, ended(went))
                self.assertFalse(found.proposed)

    def test_a_proposal_that_a_verified_replay_cannot_make_is_not_read(self) -> None:
        made = document(mode="verified") | {"heal_proposal": {"id": "fake-id"}}
        found = finished_run(made, script(), journal(), mode="verified")
        self.assertFalse(found.proposed)

    def test_each_mode_refuses_the_others_document(self) -> None:
        for given in ("run", "strict"):
            with self.subTest(given):
                with self.assertRaises(ValueError) as raised:
                    finished_run(
                        document(mode=given), script(), journal(), mode="verified"
                    )
                self.assertEqual(
                    str(raised.exception), "sign-in: the document's mode isn't verified"
                )
        made = document(mode="verified") | {"heal_proposal": None}
        with self.assertRaises(ValueError) as raised:
            finished_run(made, script(), journal())
        self.assertEqual(
            str(raised.exception), "sign-in: the document's mode isn't run"
        )


if __name__ == "__main__":
    unittest.main()
