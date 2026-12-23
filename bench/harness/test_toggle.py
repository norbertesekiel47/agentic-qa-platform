"""Tests for toggle.py: proving each case's flag switches its planted change (ADR-0023).

Docker and the checks container are faked here. The real run's output is the
evidence in the pull request that adds or changes cases.

Run: uv run python -m unittest discover -s bench/harness
"""

from __future__ import annotations

import io
import json
import subprocess
import unittest
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import manifest
import test_medusa_flags
import toggle
from test_flags import INVALID, OVERRIDE, PINNED, FakeDocker, stack_environment
from test_manifest import Workspace, valid_data


class FakeChecks:
    """Reports a case as planted exactly when its flag is on in the fake stack."""

    def __init__(self, root: Path, docker: FakeDocker) -> None:
        self.root = root
        self.docker = docker
        self.cases = sorted(manifest.load(root).cases)
        self.runs: list[list[str]] = []
        self.always_planted: set[str] = set()
        self.failing: set[str] = set()
        # A case whose flag also plants another case's change: {case: other case}.
        self.cross_wired: dict[str, str] = {}

    def registered(self) -> list[str]:
        return list(self.cases)

    def run(self, case_ids: Sequence[str]) -> list[toggle.Result]:
        self.runs.append(list(case_ids))
        active = {f for f in self.docker.bench_flags.split(",") if f}
        flag_of = {c.id: c.flag for c in manifest.load(self.root).cases.values()}
        results = []
        for case_id in case_ids:
            if case_id in self.failing:
                results.append(toggle.Result(case_id, None, "", "TimeoutError: boom"))
                continue
            wired = [src for src, dst in self.cross_wired.items() if dst == case_id]
            on = (
                flag_of[case_id] in active
                or case_id in self.always_planted
                or any(flag_of[src] in active for src in wired)
            )
            state = toggle.PLANTED if on else toggle.CLEAN
            results.append(toggle.Result(case_id, state, "'observed'", None))
        return results


class ToggleTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = Workspace()
        self.addCleanup(self.ws.close)
        self.ws.write_manifest(valid_data())
        self.docker = FakeDocker()
        self.checks = FakeChecks(self.ws.root, self.docker)
        stack_environment(self)

    def run_toggle(self, cycles: int = 1, only: Sequence[str] = ()) -> list[toggle.Row]:
        return toggle.toggle(
            self.ws.root, "conduit", cycles, self.docker, self.checks, only=only
        )


class ToggleRunTest(ToggleTestCase):
    def test_every_case_toggles_in_every_cycle(self) -> None:
        rows = self.run_toggle(cycles=2)
        # 2 cycles x (2 checks on the clean app + 2 flags x 2 checks)
        self.assertEqual(len(rows), 12)
        self.assertTrue(all(row.ok for row in rows))
        on = [(r.cycle, r.case) for r in rows if r.flag_on]
        self.assertEqual(
            on,
            [
                (1, "conduit-benign-001"),
                (1, "conduit-bug-001"),
                (2, "conduit-benign-001"),
                (2, "conduit-bug-001"),
            ],
        )

    def test_every_check_runs_on_the_clean_app_and_under_each_flag(self) -> None:
        self.run_toggle(cycles=1)
        both = ["conduit-benign-001", "conduit-bug-001"]
        self.assertEqual(self.checks.runs, [both, both, both])
        self.assertEqual(
            [env for _, env in self.docker.up_calls()],
            [
                {**PINNED, "BENCH_FLAGS": ""},
                {**PINNED, "BENCH_FLAGS": "h3k8"},
                {**PINNED, "BENCH_FLAGS": "k3q9"},
                {**PINNED, "BENCH_FLAGS": ""},
            ],
        )

    def test_builds_the_app_images_before_switching(self) -> None:
        self.run_toggle(cycles=1)
        self.assertEqual(
            self.docker.calls[0], ("conduit", ("build", "--quiet"), PINNED)
        )
        builds = [args for _, args, _ in self.docker.calls if args[0] == "build"]
        self.assertEqual(len(builds), 1)

    def test_ends_on_the_clean_app(self) -> None:
        self.run_toggle(cycles=1)
        self.assertEqual(self.docker.bench_flags, "")
        self.assertEqual(self.docker.up_calls()[-1][1], {**PINNED, "BENCH_FLAGS": ""})

    def test_change_present_on_the_clean_app_fails(self) -> None:
        self.checks.always_planted.add("conduit-bug-001")
        rows = self.run_toggle()
        bad = [(r.case, r.active) for r in rows if not r.ok]
        self.assertEqual(
            bad, [("conduit-bug-001", None), ("conduit-bug-001", "conduit-benign-001")]
        )

    def test_flag_that_also_switches_another_case_fails(self) -> None:
        self.checks.cross_wired["conduit-benign-001"] = "conduit-bug-001"
        rows = self.run_toggle()
        bad = [(r.case, r.active) for r in rows if not r.ok]
        self.assertEqual(bad, [("conduit-bug-001", "conduit-benign-001")])

    def test_check_error_fails(self) -> None:
        self.checks.failing.add("conduit-benign-001")
        rows = self.run_toggle()
        self.assertEqual({r.case for r in rows if not r.ok}, {"conduit-benign-001"})

    def test_case_without_a_check_stops_before_switching(self) -> None:
        self.checks.cases = ["conduit-bug-001"]
        with self.assertRaisesRegex(
            toggle.ToggleError, "no toggle check for conduit-benign-001"
        ):
            self.run_toggle()
        self.assertEqual(self.docker.calls, [])

    def test_only_switches_the_selected_flags_but_runs_every_check(self) -> None:
        rows = self.run_toggle(only=["conduit-bug-001"])
        self.assertEqual({r.active for r in rows}, {None, "conduit-bug-001"})
        self.assertEqual(
            {r.case for r in rows}, {"conduit-benign-001", "conduit-bug-001"}
        )
        self.assertTrue(all(r.ok for r in rows))

    def test_unknown_selected_case(self) -> None:
        with self.assertRaisesRegex(
            toggle.ToggleError, "no case conduit-bug-009 for app conduit"
        ):
            self.run_toggle(only=["conduit-bug-009"])

    def test_app_without_cases(self) -> None:
        self.ws.write_manifest({"schema_version": 1, "cases": {}})
        with self.assertRaisesRegex(toggle.ToggleError, "no cases for app conduit"):
            self.run_toggle()


class ParseResultsTest(unittest.TestCase):
    def test_parses_one_line_per_case(self) -> None:
        output = (
            json.dumps({"case": "a", "state": "clean", "detail": "'x'"})
            + "\n"
            + json.dumps({"case": "b", "error": "TimeoutError: slow"})
            + "\n"
        )
        results = toggle.parse_results(output, ["a", "b"])
        self.assertEqual(results[0], toggle.Result("a", "clean", "'x'", None))
        self.assertEqual(results[1], toggle.Result("b", None, "", "TimeoutError: slow"))

    def test_rejects_other_output(self) -> None:
        with self.assertRaisesRegex(
            toggle.ToggleError, "unexpected output from the checks"
        ):
            toggle.parse_results("Traceback (most recent call last):\n", ["a"])

    def test_rejects_missing_or_reordered_cases(self) -> None:
        output = json.dumps({"case": "b", "state": "clean", "detail": ""}) + "\n"
        with self.assertRaisesRegex(
            toggle.ToggleError, r"reported \['b'\], want \['a'\]"
        ):
            toggle.parse_results(output, ["a"])


class FixturePasswordTest(unittest.TestCase):
    def setUp(self) -> None:
        stack_environment(self)

    def test_reads_the_seed_build_argument(self) -> None:
        ws = Workspace()
        self.addCleanup(ws.close)
        compose = ws.root / "bench" / "apps" / "conduit" / "compose.yaml"
        compose.write_text("args:\n  CONDUIT_SEED_PASSWORD: fake-fixture-pw\n")
        self.assertEqual(toggle.fixture_password(ws.root, "conduit"), "fake-fixture-pw")

    def test_missing_build_argument(self) -> None:
        ws = Workspace()
        self.addCleanup(ws.close)
        (ws.root / "bench" / "apps" / "conduit" / "compose.yaml").write_text(
            "services: {}\n"
        )
        with self.assertRaisesRegex(toggle.ToggleError, "no CONDUIT_SEED_PASSWORD"):
            toggle.fixture_password(ws.root, "conduit")


class RecordingDockerChecks(toggle.DockerChecks):
    """DockerChecks with the docker CLI replaced by a recorder."""

    def __init__(self, root: Path, app: str) -> None:
        super().__init__(root, app)
        self.commands: list[tuple[list[str], dict[str, str]]] = []

    def _docker(self, args: Sequence[str], env: dict[str, str] | None = None) -> str:
        self.commands.append((list(args), dict(env or {})))
        if args[0] == "build":
            return ""
        case_ids = list(args[args.index("toggle_checks.py") + 1 :])
        if case_ids == ["--list"]:
            return json.dumps(["conduit-bug-001"])
        return "".join(
            json.dumps({"case": c, "state": "clean", "detail": "''"}) + "\n"
            for c in case_ids
        )


class DockerChecksTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = Workspace()
        self.addCleanup(self.ws.close)
        compose = self.ws.root / "bench" / "apps" / "conduit" / "compose.yaml"
        compose.write_text("args:\n  CONDUIT_SEED_PASSWORD: fake-fixture-pw\n")
        stack_environment(self)
        self.checks = RecordingDockerChecks(self.ws.root, "conduit")

    def networks(self) -> list[str]:
        runs = [args for args, _ in self.checks.commands if args[0] == "run"]
        return [args[args.index("--network") + 1] for args in runs]

    def test_listing_the_checks_needs_no_app_network(self) -> None:
        # toggle() lists the checks before its first switch creates the network.
        self.assertEqual(self.checks.registered(), ["conduit-bug-001"])
        self.assertEqual(self.networks(), ["none"])

    def test_checks_run_on_the_app_network(self) -> None:
        self.checks.run(["conduit-bug-001"])
        self.assertEqual(self.networks(), ["conduit-bench_default"])

    def test_checks_run_on_the_network_of_the_project_the_environment_names(
        self,
    ) -> None:
        stack_environment(self, **OVERRIDE)
        self.checks = RecordingDockerChecks(self.ws.root, "conduit")
        self.checks.run(["conduit-bug-001"])
        self.assertEqual(self.networks(), ["conduit-b_default"])

    def test_builds_the_checks_image_once(self) -> None:
        self.checks.registered()
        self.checks.run(["conduit-bug-001"])
        builds = [args for args, _ in self.checks.commands if args[0] == "build"]
        self.assertEqual(len(builds), 1)

    def test_password_travels_in_the_environment_only(self) -> None:
        self.checks.run(["conduit-bug-001"])
        for args, _ in self.checks.commands:
            self.assertNotIn("fake-fixture-pw", " ".join(args))
        run_envs = [env for args, env in self.checks.commands if args[0] == "run"]
        self.assertEqual(run_envs, [{"BENCH_FIXTURE_PASSWORD": "fake-fixture-pw"}])


class CliTest(ToggleTestCase):
    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = toggle.main(
                ["--root", str(self.ws.root), "conduit", *args],
                self.docker,
                self.checks,
            )
        return code, out.getvalue(), err.getvalue()

    def test_all_as_expected(self) -> None:
        code, out, _ = self.run_cli("--cycles", "2")
        self.assertEqual(code, 0)
        self.assertIn("12 checks over 2 cycles, all as expected", out)

    def test_case_switches_only_that_flag(self) -> None:
        code, out, _ = self.run_cli("--cycles", "1", "--case", "conduit-bug-001")
        self.assertEqual(code, 0)
        # Both checks on the clean app, then both under bug-001's flag only.
        self.assertIn("4 checks over 1 cycles, all as expected", out)

    def test_failure_exits_1(self) -> None:
        self.checks.failing.add("conduit-bug-001")
        code, out, _ = self.run_cli("--cycles", "1")
        self.assertEqual(code, 1)
        # bug-001's check fails in all 3 states: the clean app and both flags.
        self.assertIn("3 of 6 checks not as expected", out)

    def test_setup_error_exits_1(self) -> None:
        self.checks.cases = []
        code, _, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("no toggle check for", err)

    def test_an_invalid_variable_exits_1_before_docker(self) -> None:
        argv = ["--root", str(self.ws.root), "conduit"]
        trap = AssertionError("a docker call")
        for variable, value in INVALID:
            for checks in (self.checks, None):
                kind = "DockerChecks" if checks is None else "FakeChecks"
                label = {"variable": variable, "value": value[:8], "checks": kind}
                with self.subTest(**label), patch.object(subprocess, "run") as run:
                    run.side_effect = trap
                    stack_environment(self, **{variable: value})
                    out, err = io.StringIO(), io.StringIO()
                    with redirect_stdout(out), redirect_stderr(err):
                        code = toggle.main(argv, self.docker, checks)
                    calls = (run.call_count, self.docker.calls, self.checks.runs)
                    self.assertEqual(
                        (code, out.getvalue(), calls), (1, "", (0, [], []))
                    )
                    shown = err.getvalue()
                    self.assertTrue(shown.startswith(f"error: {variable} must be"))
                    self.assertNotIn(value, shown)


class MedusaDockerChecksTest(unittest.TestCase):
    """The container that runs a Medusa check: Conduit's, and the origin the
    storefront was built for (ADR-0023)."""

    def setUp(self) -> None:
        self.ws = Workspace()
        self.addCleanup(self.ws.close)
        for app, argument in (("conduit", "CONDUIT"), ("medusa", "MEDUSA")):
            path = self.ws.root / "bench" / "apps" / app / "compose.yaml"
            path.parent.mkdir(exist_ok=True)
            path.write_text(f"args:\n  {argument}_SEED_PASSWORD: fake-fixture-pw\n")
        test_medusa_flags.stack_environment(self)

    def command(self, app: str) -> list[str]:
        """The docker command that runs one check of `app`."""
        checks = RecordingDockerChecks(self.ws.root, app)
        checks.run([f"{app}-bug-001"])
        (command,) = [args for args, _ in checks.commands if args[0] == "run"]
        return command

    def test_the_network_the_address_and_the_origin_follow_the_stack(self) -> None:
        moved = {"MEDUSA_BENCH_PROJECT": "medusa-b", "MEDUSA_BENCH_PORT": "4210"}
        for values, network, port in (
            ({}, "medusa-bench_default", 4200),
            (moved, "medusa-b_default", 4210),
        ):
            with self.subTest(values=values), patch.dict("os.environ", values):
                command = self.command("medusa")
                self.assertEqual(command[command.index("--network") + 1], network)
                self.assertIn("BENCH_APP_URL=http://gateway", command)
                self.assertIn(f"BENCH_APP_ORIGIN=http://127.0.0.1:{port}", command)

    def test_nothing_else_differs_from_conduits_command(self) -> None:
        conduit, medusa = self.command("conduit"), self.command("medusa")
        self.assertNotIn("BENCH_APP_ORIGIN", " ".join(conduit))
        origin = medusa.index("BENCH_APP_ORIGIN=http://127.0.0.1:4200")
        # Without the origin and its -e, only the app's names are left to differ.
        rest = medusa[: origin - 1] + medusa[origin + 1 :]
        names = {
            "medusa-bench_default": "conduit-bench_default",
            "BENCH_APP_URL=http://gateway": "BENCH_APP_URL=http://frontend",
            "medusa-bug-001": "conduit-bug-001",
        }
        self.assertEqual([names.get(word, word) for word in rest], conduit)


class SmokeChecks:
    """The checks image, whose list holds Medusa's smoke."""

    def __init__(self, result: toggle.Result) -> None:
        self.result = result
        self.runs: list[list[str]] = []

    def registered(self) -> list[str]:
        return ["conduit-bug-001", "medusa-smoke"]

    def run(self, case_ids: Sequence[str]) -> list[toggle.Result]:
        self.runs.append(list(case_ids))
        return [self.result]


class SmokeTest(unittest.TestCase):
    def setUp(self) -> None:
        test_medusa_flags.stack_environment(self)
        self.docker = FakeDocker()
        self.checks = SmokeChecks(toggle.Result("medusa-smoke", "clean", "fine", None))

    def run_cli(self, app: str, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = toggle.main([app, *args], self.docker, self.checks)
        # It neither builds the app nor switches a flag.
        self.assertEqual(self.docker.calls, [])
        return code, out.getvalue(), err.getvalue()

    def test_it_runs_one_check_on_the_stack_that_is_up(self) -> None:
        self.assertEqual(
            self.run_cli("medusa", "--smoke"), (0, "ok   medusa-smoke  fine\n", "")
        )
        self.assertEqual(self.checks.runs, [["medusa-smoke"]])

    def test_a_failure_exits_1_with_the_reason(self) -> None:
        self.checks.result = toggle.Result(
            "medusa-smoke", None, "", "TimeoutError: slow"
        )
        self.assertEqual(
            self.run_cli("medusa", "--smoke"),
            (1, "BAD  medusa-smoke  TimeoutError: slow\n", ""),
        )

    def test_conduit_has_none(self) -> None:
        code, out, err = self.run_cli("conduit", "--smoke")
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, "error: no smoke check for app conduit\n")
        self.assertEqual(self.checks.runs, [])

    def test_it_takes_no_case(self) -> None:
        with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            toggle.main(["medusa", "--smoke", "--case", "medusa-bug-001"])
        self.assertIn("not allowed with argument", err.getvalue())

    def test_it_takes_no_cycles(self) -> None:
        """It runs once, so it refuses a number of cycles, the default's included."""
        for cycles in ("3", "10"):
            with (
                self.subTest(cycles=cycles),
                redirect_stderr(io.StringIO()) as err,
                self.assertRaises(SystemExit) as refused,
            ):
                argv = ["medusa", "--smoke", "--cycles", cycles]
                toggle.main(argv, self.docker, self.checks)
            self.assertEqual(refused.exception.code, 2)
            told = "argument --cycles: not allowed with argument --smoke"
            self.assertIn(told, err.getvalue())
            self.assertEqual(self.checks.runs, [])


class MedusaWithoutCasesTest(ToggleTestCase):
    def test_it_stops_before_any_docker_call(self) -> None:
        checks = RecordingDockerChecks(self.ws.root, "medusa")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = toggle.main(
                ["--root", str(self.ws.root), "medusa"], self.docker, checks
            )
        self.assertEqual((code, out.getvalue()), (1, ""))
        self.assertIn("no cases for app medusa", err.getvalue())
        self.assertEqual((self.docker.calls, checks.commands), ([], []))


if __name__ == "__main__":
    unittest.main()
