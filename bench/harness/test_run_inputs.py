"""Tests for run_inputs.py: which cases and specs a benchmark run takes, and
the input each spec's run is given (#428).

Run: uv run pytest bench/harness/test_run_inputs.py
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import flags
import manifest
import run_inputs
from aqa_core.project import load_project, read_compiled
from aqa_core.spec import canonical_hash
from aqa_runner.anthropic_client import KEY_VARIABLE
from pilot_inputs import UnusableSecretError
from test_flags import STACK_VARIABLES
from test_pilot import SPEC, case
from test_pilot_replay import ACCOUNT, BINDING, COMPILED, SECRET, SEND

MODEL = {"text": "Title looks right", "visual": "model"}


class Bench:
    """A throwaway repo root: Conduit's QA project, with specs `alpha` and
    `beta`, each compiled, and `twin`, which a model checks; and a manifest of
    three dev cases and a test-split one. `save` writes what the fields hold."""

    def __init__(self, test: unittest.TestCase) -> None:
        directory = tempfile.TemporaryDirectory()
        test.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config: dict[str, Any] = {"base_url": "http://127.0.0.1:4100"}
        self.specs = {name: json.loads(SPEC) for name in ("alpha", "beta", "twin")}
        self.specs["twin"]["expect"] = [MODEL]
        self.uncompiled = {"twin"}
        self.script: dict[str, Any] = json.loads(COMPILED) | {"steps": [SEND]}
        bug = case("bug", "bug1", spec="alpha", expect=[0])
        bug["expected"].append(
            {"spec": "twin", "verdict": "expectation_violated", "expect": [0]}
        )
        self.cases = {
            "conduit-bug-002": case("bug", "bug2", spec="beta", expect=[0]),
            "conduit-bug-001": bug,
            "conduit-bug-003": case("bug", "tst1", "test", spec="alpha", expect=[0]),
            "conduit-benign-001": case("benign", "ben1", spec="alpha"),
        }
        test.enterContext(patch.dict(os.environ))
        for name in ("DEBUG", "DEBUGP", *SECRET, *STACK_VARIABLES, KEY_VARIABLE):
            os.environ.pop(name, None)

    def qa(self, app: str = "conduit") -> Path:
        return self.root / "bench" / "apps" / app / "qa"

    def save(self) -> None:
        self.save_project("conduit")
        document = {"schema_version": 1, "cases": self.cases}
        (self.root / "bench" / "manifest.v1.json").write_text(json.dumps(document))

    def save_project(self, app: str) -> None:
        compiled = self.qa(app) / ".compiled"
        compiled.mkdir(parents=True, exist_ok=True)
        (self.qa(app) / "config.yaml").write_text(json.dumps(self.config))
        for name, spec in self.specs.items():
            text = f"---\n{json.dumps(spec | {'id': name})}\n---\n"
            (self.qa(app) / f"{name}.spec.md").write_text(text)
        for name, spec in load_project(self.qa(app)).specs.items():
            fresh = {"spec_id": name, "spec_hash": spec.spec_hash}
            (compiled / f"{name}.json").write_text(json.dumps(self.script | fresh))
            if name in self.uncompiled:
                (compiled / f"{name}.json").unlink()

    def add_medusa(self) -> None:
        """Another app, whose spec and dev case have the names Conduit's have."""
        self.save_project("medusa")
        other = case("bug", "med1", spec="alpha", expect=[0])
        other |= {"app": "medusa", "family": "medusa-med1"}
        self.cases["medusa-bug-001"] = other


class RunInputsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bench = Bench(self)

    def select(
        self, cases: tuple[str, ...] = (), specs: tuple[str, ...] = ()
    ) -> run_inputs.Selection:
        self.bench.save()
        return run_inputs.select(self.bench.root, "conduit", "dev", cases, specs)

    def refused(self, cases: tuple[str, ...] = (), specs: tuple[str, ...] = ()) -> str:
        with self.assertRaises(ValueError) as raised:
            self.select(cases, specs)
        self.assertIsNone(raised.exception.__cause__)
        self.assertIsNone(raised.exception.__context__)
        return str(raised.exception)

    def runs(self, **selected: tuple[str, ...]) -> tuple[Any, ...]:
        return run_inputs.strict_runs(
            self.select(**selected), flags.stack_for("conduit")
        )

    def test_a_full_selection_is_every_dev_case_and_unmodelled_spec_by_id(
        self,
    ) -> None:
        chosen = self.select()
        self.assertEqual(
            [each.id for each in chosen.cases],
            ["conduit-benign-001", "conduit-bug-001", "conduit-bug-002"],
        )
        self.assertEqual(chosen.specs, ("alpha", "beta"))
        self.assertEqual(chosen.model_checked, ("twin",))
        self.assertEqual((chosen.omitted_cases, chosen.omitted_specs), ((), ()))
        self.assertFalse(chosen.partial)

    def test_a_narrowed_selection_is_partial_and_lists_what_it_omits(self) -> None:
        chosen = self.select(
            ("conduit-bug-002", "conduit-bug-001", "conduit-bug-002"),
            ("beta", "beta"),
        )
        self.assertEqual(
            [each.id for each in chosen.cases], ["conduit-bug-001", "conduit-bug-002"]
        )
        self.assertEqual(chosen.omitted_cases, ("conduit-benign-001",))
        self.assertEqual(chosen.specs, ("beta",))
        self.assertEqual(chosen.omitted_specs, ("alpha",))
        self.assertEqual(chosen.model_checked, ("twin",))
        self.assertTrue(chosen.partial)

    def test_naming_everything_is_still_partial(self) -> None:
        every = ("conduit-benign-001", "conduit-bug-001", "conduit-bug-002")
        self.assertTrue(self.select(cases=every).partial)
        self.assertTrue(self.select(specs=("beta", "alpha")).partial)
        self.assertEqual(self.select(specs=("beta", "alpha")).specs, ("alpha", "beta"))

    def test_another_apps_cases_and_specs_are_never_taken(self) -> None:
        self.bench.add_medusa()
        chosen = self.select()
        self.assertEqual({each.app for each in chosen.cases}, {"conduit"})
        roots = {run.root for run in self.runs()}
        self.assertEqual(roots, {self.bench.qa("conduit")})
        self.assertIn("medusa-bug-001", self.refused(cases=("medusa-bug-001",)))

    def test_a_case_that_is_not_a_dev_case_of_the_app_is_refused(self) -> None:
        for named in ("conduit-bug-003", "conduit-bug-999"):
            with self.subTest(named):
                message = self.refused(cases=("conduit-bug-001", named))
                self.assertEqual(message, f"{named}: not a dev case of conduit")

    def test_an_unknown_spec_and_a_twin_are_refused_for_their_own_reasons(self) -> None:
        self.assertEqual(self.refused(specs=("gamma",)), "gamma: not a spec of conduit")
        self.assertRegex(self.refused(specs=("alpha", "twin")), "^twin: .*model")

    def test_a_project_of_twins_alone_is_refused(self) -> None:
        """`load_pilots` reads no named spec as every spec, the twins included."""
        self.bench.cases = {}
        self.bench.specs = {"twin": self.bench.specs["twin"]}
        self.assertEqual(self.refused(), "conduit: no spec that aqa run takes")

    def test_a_project_that_does_not_load_is_named_by_its_path_alone(self) -> None:
        self.bench.save()
        config = self.bench.qa() / "config.yaml"
        config.write_text("base_url: [fake-sensitive]\n")
        with self.assertRaises(ValueError) as raised:
            run_inputs.project_of(self.bench.root, "conduit")
        self.assertEqual(
            str(raised.exception), f"{self.bench.qa()}: a QA project that doesn't load"
        )
        self.assertIsNone(raised.exception.__context__)

    def test_each_run_is_what_aqa_run_is_given(self) -> None:
        self.bench.config["secrets"] = BINDING
        self.bench.specs["beta"]["preconditions"]["account"] = ACCOUNT
        os.environ.update(SECRET)
        os.environ["CONDUIT_BENCH_PORT"] = "4110"
        alpha, beta = self.runs()
        project = load_project(self.bench.qa())
        self.assertEqual(
            (alpha.root, alpha.spec), (project.root, project.specs["alpha"])
        )
        self.assertEqual(
            (alpha.config, alpha.start), (project.config, "http://127.0.0.1:4110")
        )
        compiled = self.bench.qa() / ".compiled" / "alpha.json"
        blob = subprocess.check_output(
            ["git", "hash-object", "--no-filters", str(compiled)], text=True
        )
        self.assertEqual(alpha.blob_sha, blob.strip())
        self.assertEqual(alpha.script.spec_id, "alpha")
        self.assertEqual((list(alpha.bound), list(beta.bound)), ([], ["TEST_PASSWORD"]))
        scan = run_inputs.scan_of((alpha, beta))
        self.assertTrue(
            scan.finds(f"the page shows {SECRET['AQA_SECRET_TEST_PASSWORD']}")
        )

    def test_a_spec_the_pilots_admission_refuses_is_refused(self) -> None:
        self.bench.uncompiled.add("beta")
        with self.assertRaisesRegex(ValueError, "beta.json: invalid compiled input"):
            self.runs()
        self.assertEqual(len(self.runs(specs=("alpha",))), 1)

    def test_an_unusable_secret_has_an_error_of_its_own(self) -> None:
        self.bench.config["secrets"] = BINDING
        self.bench.specs["alpha"]["preconditions"]["account"] = ACCOUNT
        with self.assertRaises(UnusableSecretError):
            self.runs()

    def test_a_script_that_changes_while_it_is_read_is_refused(self) -> None:
        chosen = self.select(specs=("alpha",))

        def moved(path: Path, config: Any) -> Any:
            document = json.loads(path.read_text()) | {"steps": []}
            path.write_text(json.dumps(document))
            return read_compiled(path, config)

        with (
            patch("run_inputs.read_compiled", moved),
            self.assertRaisesRegex(ValueError, "alpha.json: changed while it was read"),
        ):
            run_inputs.strict_runs(chosen, flags.stack_for("conduit"))

    def test_cases_that_score_would_refuse_whatever_the_runs_show_are_refused(
        self,
    ) -> None:
        run_inputs.rehearse(self.select())
        blind = self.bench.cases["conduit-bug-001"]
        blind["expected"] = [row for row in blind["expected"] if row["spec"] == "twin"]
        with self.assertRaisesRegex(ValueError, "^conduit-bug-001: .*model-checked"):
            run_inputs.rehearse(self.select())

    def test_the_hashes_name_the_manifest_and_each_run_input(self) -> None:
        (alpha,) = self.runs(specs=("alpha",))
        hashes = run_inputs.hashes(self.bench.root, (alpha,))
        self.assertEqual(list(hashes), ["manifest", "spec:alpha", "script:alpha"])
        self.assertEqual(hashes["spec:alpha"], alpha.spec.spec_hash)
        self.assertEqual(
            hashes["script:alpha"], canonical_hash(alpha.script.model_dump(mode="json"))
        )
        before = hashes["manifest"]
        path = self.bench.root / manifest.MANIFEST
        path.write_text(path.read_text() + "\n")
        after = run_inputs.hashes(self.bench.root, (alpha,))["manifest"]
        self.assertNotEqual(before, after)
