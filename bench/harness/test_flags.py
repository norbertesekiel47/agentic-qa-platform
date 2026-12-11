"""Tests for flags.py: switching a benchmark app between cases (ADR-0022).

Docker is faked here. The real stack is exercised by `flags.py selftest`,
whose output is the evidence in the pull request that added it.

Run: uv run python -m unittest discover -s bench/harness
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import unittest
from collections.abc import Mapping, Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import patch

import flags
import manifest
from aqa_core import strict_yaml
from aqa_core.project import load_config
from test_manifest import Workspace, valid_data

STACK_VARIABLES = (
    "CONDUIT_BENCH_PROJECT",
    "CONDUIT_BENCH_PORT",
    "COMPOSE_PROJECT_NAME",
)
# What every harness Compose call carries for Conduit with the variables unset.
PINNED = {"COMPOSE_PROJECT_NAME": "conduit-bench", "CONDUIT_BENCH_PORT": "4100"}
OVERRIDE = {"CONDUIT_BENCH_PROJECT": "conduit-b", "CONDUIT_BENCH_PORT": "4110"}
BAD_PORTS = (
    *("0", "65536", "abc", "+4100", " 4100", "04100", "4_100"),
    *("٤١٠٠", "4100\n", "1" * 5000),
)
BAD_PROJECTS = ("Bad", "-x", "_x", "a.b", "a b")
# Each invalid value, with the variable that holds it.
INVALID = [
    *(("CONDUIT_BENCH_PORT", value) for value in BAD_PORTS),
    *(("CONDUIT_BENCH_PROJECT", value) for value in BAD_PROJECTS),
]


def stack_environment(test: unittest.TestCase, **values: str) -> None:
    """The rest of `test` runs with `values` as the only stack variables in
    the environment, whatever the shell that runs it holds."""
    test.enterContext(patch.dict(os.environ))
    for name in STACK_VARIABLES:
        os.environ.pop(name, None)
    os.environ.update(values)


class FakeDocker:
    """A Compose stack in memory: `up` recreates containers and sets BENCH_FLAGS."""

    def __init__(self) -> None:
        self.bench_flags = ""
        self.generation = 0
        self.calls: list[tuple[str, tuple[str, ...], dict[str, str]]] = []
        # Knobs that break one part of the stack, to prove verification catches it.
        self.recreate = True
        self.backend_env: str | None = None
        self.html: str | None = None

    def compose(
        self, app_dir: Path, args: Sequence[str], env: Mapping[str, str] | None = None
    ) -> str:
        self.calls.append((app_dir.name, tuple(args), dict(env or {})))
        if args[0] == "up":
            self.bench_flags = (env or {})["BENCH_FLAGS"]
            self.generation += 1 if self.recreate else 0
            return ""
        if tuple(args[:2]) == ("ps", "-q"):
            return f"{args[2]}-{self.generation}\n"
        if args[0] == "exec":
            env_value = (
                self.bench_flags if self.backend_env is None else self.backend_env
            )
            return env_value + "\n"
        if args[0] == "port":
            return "127.0.0.1:4100\n"
        if args[0] == "build":
            return ""
        raise AssertionError(f"unexpected compose call {args}")

    def fetch(self, url: str) -> str:
        if self.html is not None:
            return self.html
        ids = [f for f in self.bench_flags.split(",") if f]
        return page(json.dumps(ids, separators=(",", ":")))

    def up_calls(self) -> list[tuple[tuple[str, ...], dict[str, str]]]:
        return [(args, env) for _, args, env in self.calls if args[0] == "up"]


class ProjectsDocker:
    """Docker with an in-memory stack per Compose project, each published on
    the port its calls pin, as two shells' stacks would be."""

    def __init__(self) -> None:
        self.stacks: dict[str, FakeDocker] = {}
        self.published: dict[str, str] = {}

    def compose(
        self, app_dir: Path, args: Sequence[str], env: Mapping[str, str] | None = None
    ) -> str:
        pinned = dict(env or {})
        project = pinned["COMPOSE_PROJECT_NAME"]
        address = f"127.0.0.1:{pinned['CONDUIT_BENCH_PORT']}"
        self.published[address] = project
        stack = self.stacks.setdefault(project, FakeDocker())
        answer = stack.compose(app_dir, args, env)
        return f"{address}\n" if args[0] == "port" else answer

    def fetch(self, url: str) -> str:
        project = self.published[url.removeprefix("http://").removesuffix("/")]
        return self.stacks[project].fetch(url)


def page(flag_json: str) -> str:
    element = f'<script id="app-flags" type="application/json">{flag_json}</script>'
    return f"<!doctype html><html><head><title>Conduit</title>{element}</head></html>"


class ServedFlagsTest(unittest.TestCase):
    def test_reads_the_flag_list(self) -> None:
        self.assertEqual(flags.served_flags(page('["k3q9","h3k8"]')), ("k3q9", "h3k8"))
        self.assertEqual(flags.served_flags(page("[]")), ())

    def test_missing_element(self) -> None:
        with self.assertRaisesRegex(flags.FlagError, "found 0 flag elements"):
            flags.served_flags("<html><head></head></html>")

    def test_two_elements(self) -> None:
        html = page("[]").replace("</head>", page("[]"))
        with self.assertRaisesRegex(flags.FlagError, "found 2 flag elements"):
            flags.served_flags(html)

    def test_not_a_list_of_strings(self) -> None:
        for bad in ('{"k3q9": true}', "[1]", "not json"):
            with self.subTest(bad=bad), self.assertRaises(flags.FlagError):
                flags.served_flags(page(bad))


class SwitchTest(unittest.TestCase):
    def setUp(self) -> None:
        stack_environment(self)
        self.docker = FakeDocker()
        self.root = Path("/repo")

    def test_recreates_with_the_flags_and_verifies(self) -> None:
        result = flags.switch(self.root, "conduit", ("k3q9",), self.docker)
        self.assertEqual(result.flags, ("k3q9",))
        ups = self.docker.up_calls()
        self.assertEqual(len(ups), 1)
        args, env = ups[0]
        self.assertIn("--force-recreate", args)
        self.assertIn("--wait", args)
        self.assertEqual(env, {**PINNED, "BENCH_FLAGS": "k3q9"})
        self.assertEqual(self.docker.calls[-1][0], "conduit")

    def test_clean_app_is_an_empty_flag_set(self) -> None:
        flags.switch(self.root, "conduit", (), self.docker)
        self.assertEqual(self.docker.up_calls()[0][1], {**PINNED, "BENCH_FLAGS": ""})

    def test_rejects_invalid_flag_ids_before_touching_docker(self) -> None:
        with self.assertRaisesRegex(flags.FlagError, "invalid flag id 'K3Q9'"):
            flags.switch(self.root, "conduit", ("K3Q9",), self.docker)
        self.assertEqual(self.docker.calls, [])

    def test_unknown_app(self) -> None:
        with self.assertRaisesRegex(flags.FlagError, "no stack for app 'shop'"):
            flags.switch(self.root, "shop", (), self.docker)

    def test_backend_environment_mismatch(self) -> None:
        self.docker.backend_env = ""
        with self.assertRaisesRegex(flags.FlagError, "backend has BENCH_FLAGS=''"):
            flags.switch(self.root, "conduit", ("k3q9",), self.docker)

    def test_served_flag_list_mismatch(self) -> None:
        self.docker.html = page("[]")
        with self.assertRaisesRegex(flags.FlagError, r"frontend serves \(\)"):
            flags.switch(self.root, "conduit", ("k3q9",), self.docker)

    def test_containers_must_be_recreated(self) -> None:
        self.docker.recreate = False
        with self.assertRaisesRegex(
            flags.FlagError, "backend container was not recreated"
        ):
            flags.switch(self.root, "conduit", ("k3q9",), self.docker)

    def test_build_builds_the_app_images(self) -> None:
        flags.build(self.root, "conduit", self.docker)
        self.assertEqual(self.docker.calls, [("conduit", ("build", "--quiet"), PINNED)])

    def test_build_unknown_app(self) -> None:
        with self.assertRaisesRegex(flags.FlagError, "no stack for app 'shop'"):
            flags.build(self.root, "shop", self.docker)
        self.assertEqual(self.docker.calls, [])


class PinnedComposeTest(unittest.TestCase):
    """Every harness Compose call names the derived project and port, over
    COMPOSE_PROJECT_NAME and any `.env` file."""

    def setUp(self) -> None:
        self.ws = Workspace()
        self.addCleanup(self.ws.close)
        self.ws.write_manifest(valid_data())

    def test_every_call_carries_the_derived_project_and_port(self) -> None:
        override = {"COMPOSE_PROJECT_NAME": "conduit-b", "CONDUIT_BENCH_PORT": "4110"}
        for values, pinned in (({}, PINNED), (OVERRIDE, override)):
            with self.subTest(values=values):
                stack_environment(self, COMPOSE_PROJECT_NAME="other", **values)
                docker = FakeDocker()
                flags.build(self.ws.root, "conduit", docker)
                flags.switch(self.ws.root, "conduit", ("k3q9",), docker)
                flags.show(self.ws.root, "conduit", docker)
                flags.selftest(self.ws.root, "conduit", 1, docker)
                commands = {args[0] for _, args, _ in docker.calls}
                self.assertEqual(commands, {"build", "up", "ps", "exec", "port"})
                for _, args, env in docker.calls:
                    rest = {k: v for k, v in env.items() if k != "BENCH_FLAGS"}
                    self.assertEqual(rest, pinned, args)

    def test_local_docker_lays_them_over_the_inherited_environment(self) -> None:
        stack_environment(self, COMPOSE_PROJECT_NAME="other", **OVERRIDE)
        done = subprocess.CompletedProcess[str]([], 0, "", "")
        with patch.object(subprocess, "run", return_value=done) as run:
            flags.build(self.ws.root, "conduit", flags.LocalDocker())
        (command,), options = run.call_args
        self.assertEqual(command, ["docker", "compose", "build", "--quiet"])
        env = options["env"]
        found = (env["COMPOSE_PROJECT_NAME"], env["CONDUIT_BENCH_PORT"], env["PATH"])
        self.assertEqual(found, ("conduit-b", "4110", os.environ["PATH"]))


class StackTest(unittest.TestCase):
    def setUp(self) -> None:
        stack_environment(self)

    def test_the_conduit_stack_is_where_compose_publishes_it(self) -> None:
        """The committed files agree on the default project and port. The
        variables move both at run time, and every harness Compose call pins
        them (ADR-0022's and ADR-0023's 2026-12-11 amendments)."""
        stack = flags.stack_for("conduit")
        app = manifest.REPO_ROOT / manifest.APPS / "conduit"
        compose: Any = strict_yaml.parse((app / "compose.yaml").read_text())
        self.assertEqual(compose["name"], "${CONDUIT_BENCH_PROJECT:-conduit-bench}")
        published = compose["services"][stack.frontend]["ports"]
        self.assertEqual(published, ["127.0.0.1:${CONDUIT_BENCH_PORT:-4100}:80"])
        base_url = load_config(app / "qa" / "config.yaml").base_url
        found = (stack.host_origin, stack.default_origin, base_url)
        self.assertEqual(found, ("http://127.0.0.1:4100",) * 3)

    def test_the_defaults(self) -> None:
        for values in ({}, {"CONDUIT_BENCH_PROJECT": "", "CONDUIT_BENCH_PORT": ""}):
            with self.subTest(values=values):
                stack_environment(self, **values)
                stack = flags.stack_for("conduit")
                found = (stack.host_origin, stack.network, dict(stack.compose_env))
                want = ("http://127.0.0.1:4100", "conduit-bench_default", PINNED)
                self.assertEqual(found, want)
                self.assertEqual(stack.default_origin, "http://127.0.0.1:4100")

    def test_the_variables_move_the_project_and_port(self) -> None:
        stack_environment(self, **OVERRIDE)
        stack = flags.stack_for("conduit")
        found = (stack.host_origin, stack.network, dict(stack.compose_env))
        pinned = {"COMPOSE_PROJECT_NAME": "conduit-b", "CONDUIT_BENCH_PORT": "4110"}
        self.assertEqual(found, ("http://127.0.0.1:4110", "conduit-b_default", pinned))
        self.assertEqual(stack.default_origin, "http://127.0.0.1:4100")

    def test_each_lookup_reads_the_environment_then(self) -> None:
        before = flags.stack_for("conduit")
        os.environ.update(OVERRIDE)
        after = flags.stack_for("conduit")
        origins = (before.host_origin, after.host_origin)
        self.assertEqual(origins, ("http://127.0.0.1:4100", "http://127.0.0.1:4110"))

    def test_compose_project_name_never_names_the_project(self) -> None:
        stack_environment(self, COMPOSE_PROJECT_NAME="other")
        stack = flags.stack_for("conduit")
        found = (stack.network, dict(stack.compose_env))
        self.assertEqual(found, ("conduit-bench_default", PINNED))

    def test_the_rules_edges_are_valid(self) -> None:
        for project, port in (("a", "1"), ("0", "65535"), ("a_b-c9", "80")):
            with self.subTest(project=project, port=port):
                values = {"CONDUIT_BENCH_PROJECT": project, "CONDUIT_BENCH_PORT": port}
                stack_environment(self, **values)
                stack = flags.stack_for("conduit")
                found = (stack.host_origin, stack.network)
                self.assertEqual(
                    found, (f"http://127.0.0.1:{port}", f"{project}_default")
                )

    def test_an_invalid_value_is_refused_without_quoting_it(self) -> None:
        for variable, value in INVALID:
            with self.subTest(variable=variable, value=value[:8]):
                stack_environment(self, **{variable: value})
                with self.assertRaises(flags.FlagError) as caught:
                    flags.stack_for("conduit")
                self.assertIn(variable, str(caught.exception))
                self.assertNotIn(value, str(caught.exception))


class ManifestBackedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = Workspace()
        self.addCleanup(self.ws.close)
        self.ws.write_manifest(valid_data())
        self.docker = FakeDocker()
        stack_environment(self)

    def test_set_case_switches_to_its_flag(self) -> None:
        result = flags.set_case(self.ws.root, "conduit-benign-001", self.docker)
        self.assertEqual(result.flags, ("h3k8",))

    def test_set_case_refuses_unknown_case(self) -> None:
        with self.assertRaisesRegex(flags.FlagError, "no case 'conduit-bug-999'"):
            flags.set_case(self.ws.root, "conduit-bug-999", self.docker)
        self.assertEqual(self.docker.calls, [])

    def test_set_case_refuses_an_invalid_manifest(self) -> None:
        data = valid_data()
        data["cases"]["conduit-bug-001"]["split"] = "train"
        self.ws.write_manifest(data)
        with self.assertRaises(manifest.ManifestError):
            flags.set_case(self.ws.root, "conduit-bug-001", self.docker)

    def test_selftest_alternates_and_ends_clean(self) -> None:
        results = flags.selftest(self.ws.root, "conduit", 3, self.docker)
        self.assertEqual(
            [r.flags for r in results],
            [(flags.SELFTEST,), (), (flags.SELFTEST,), (), (flags.SELFTEST,), ()],
        )
        self.assertEqual(self.docker.bench_flags, "")

    def test_show_names_the_active_case(self) -> None:
        flags.set_case(self.ws.root, "conduit-bug-001", self.docker)
        self.assertEqual(
            flags.show(self.ws.root, "conduit", self.docker),
            "conduit-bug-001 (flag k3q9)",
        )
        flags.switch(self.ws.root, "conduit", (), self.docker)
        self.assertEqual(
            flags.show(self.ws.root, "conduit", self.docker), "clean (no flags)"
        )

    def test_show_reports_tiers_that_disagree(self) -> None:
        flags.set_case(self.ws.root, "conduit-bug-001", self.docker)
        self.docker.html = page("[]")
        with self.assertRaisesRegex(flags.FlagError, "tiers disagree"):
            flags.show(self.ws.root, "conduit", self.docker)


class CliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = Workspace()
        self.addCleanup(self.ws.close)
        self.ws.write_manifest(valid_data())
        self.docker = FakeDocker()
        stack_environment(self)

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = flags.main(["--root", str(self.ws.root), *args], self.docker)
        return code, out.getvalue(), err.getvalue()

    def test_set(self) -> None:
        code, out, _ = self.run_cli("set", "conduit-bug-001")
        self.assertEqual(code, 0)
        self.assertIn("conduit-bug-001", out)
        self.assertIn("k3q9", out)

    def test_set_unknown_case_fails(self) -> None:
        code, _, err = self.run_cli("set", "conduit-bug-999")
        self.assertEqual(code, 1)
        self.assertIn("no case 'conduit-bug-999'", err)

    def test_clean(self) -> None:
        code, out, _ = self.run_cli("clean", "conduit")
        self.assertEqual(code, 0)
        self.assertIn("clean", out)

    def test_selftest_summary(self) -> None:
        code, out, _ = self.run_cli("selftest", "conduit", "--cycles", "2")
        self.assertEqual(code, 0)
        self.assertIn("4 switches, all verified", out)

    def test_an_invalid_variable_exits_1_before_docker(self) -> None:
        commands = [
            ("set", "conduit-bug-001"),
            ("clean", "conduit"),
            ("show", "conduit"),
            ("selftest", "conduit"),
        ]
        for variable, value in INVALID:
            for command in commands:
                label = {"variable": variable, "value": value[:8], "command": command}
                with self.subTest(**label):
                    stack_environment(self, **{variable: value})
                    code, out, err = self.run_cli(*command)
                    self.assertEqual((code, out, self.docker.calls), (1, "", []))
                    self.assertTrue(err.startswith(f"error: {variable} must be"), err)
                    self.assertNotIn(value, err)


class TwoStacksTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = Workspace()
        self.addCleanup(self.ws.close)
        self.ws.write_manifest(valid_data())
        self.docker = ProjectsDocker()
        stack_environment(self)

    def run_cli(self, values: Mapping[str, str], *args: str) -> str:
        """flags.py's output for `args`, from a shell that sets `values`."""
        out = io.StringIO()
        with patch.dict(os.environ, values), redirect_stdout(out):
            code = flags.main(["--root", str(self.ws.root), *args], self.docker)
        self.assertEqual(code, 0)
        return out.getvalue()

    def test_each_environment_drives_its_own_stack(self) -> None:
        a = {"CONDUIT_BENCH_PROJECT": "conduit-a", "CONDUIT_BENCH_PORT": "4110"}
        b = {"CONDUIT_BENCH_PROJECT": "conduit-b", "CONDUIT_BENCH_PORT": "4120"}
        for on, off in ((a, b), (b, a)):
            with self.subTest(on=on["CONDUIT_BENCH_PROJECT"]):
                self.docker = ProjectsDocker()
                for values in (on, off):
                    self.run_cli(values, "clean", "conduit")
                self.run_cli(on, "set", "conduit-bug-001")
                shown = [self.run_cli(v, "show", "conduit") for v in (on, off)]
                case, clean = "conduit-bug-001 (flag k3q9)", "clean (no flags)"
                self.assertEqual(shown, [f"conduit: {case}\n", f"conduit: {clean}\n"])
                self.assertEqual(set(self.docker.stacks), {"conduit-a", "conduit-b"})


if __name__ == "__main__":
    unittest.main()
