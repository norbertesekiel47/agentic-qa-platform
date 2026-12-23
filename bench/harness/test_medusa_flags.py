"""Tests for flags.py on Medusa's stack: four containers, a storefront built for
one origin, and three places that hold the flag list (ADR-0022).

Docker is faked here. The real stack is exercised by `flags.py selftest medusa`,
whose output is the evidence in the pull request that added it.

Run: uv run pytest bench/harness/test_medusa_flags.py
"""

from __future__ import annotations

import http.client
import io
import json
import os
import unittest
import urllib.error
from collections.abc import Mapping, Sequence
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
from pathlib import Path
from typing import Any
from unittest.mock import patch

import flags
import manifest
from aqa_core import strict_yaml
from test_flags import FakeDocker, page
from test_manifest import Workspace, spec_text, valid_data

SERVICES = ("postgres", "backend", "storefront", "gateway")
STACK_VARIABLES = (
    *("MEDUSA_BENCH_PROJECT", "MEDUSA_BENCH_PORT"),
    *("CONDUIT_BENCH_PROJECT", "CONDUIT_BENCH_PORT", "COMPOSE_PROJECT_NAME"),
)
# What every harness Compose call carries for Medusa with the variables unset.
PINNED = {"COMPOSE_PROJECT_NAME": "medusa-bench", "MEDUSA_BENCH_PORT": "4200"}
OVERRIDE = {"MEDUSA_BENCH_PROJECT": "medusa-b", "MEDUSA_BENCH_PORT": "4210"}
ORIGIN = "http://127.0.0.1:4200"


def stack_environment(test: unittest.TestCase, **values: str) -> None:
    """The rest of `test` runs with `values` as the only stack variables in
    the environment, whatever the shell that runs it holds."""
    test.enterContext(patch.dict(os.environ))
    for name in STACK_VARIABLES:
        os.environ.pop(name, None)
    os.environ.update(values)


def bad_gateway(test: unittest.TestCase) -> urllib.error.HTTPError:
    error = urllib.error.HTTPError(ORIGIN, 502, "Bad Gateway", Message(), io.BytesIO())
    test.addCleanup(error.close)
    return error


class MedusaDocker:
    """Medusa's Compose stack in memory. `up` recreates its four containers,
    and two of them hold the flag list they started with."""

    def __init__(self) -> None:
        self.generation = dict.fromkeys(SERVICES, 0)
        self.lists = {"backend": "", "storefront": ""}
        self.calls: list[tuple[str, tuple[str, ...], dict[str, str]]] = []
        # Knobs that break one part of the stack, to prove verification catches it.
        self.kept: str | None = None
        self.stuck: dict[str, str] = {}
        self.built_for = ORIGIN
        self.html: str | None = None
        self.failure: Exception | None = None

    def compose(
        self, app_dir: Path, args: Sequence[str], env: Mapping[str, str] | None = None
    ) -> str:
        self.calls.append((app_dir.name, tuple(args), dict(env or {})))
        match list(args):
            case ["up", *_]:
                for service in set(SERVICES) - {self.kept}:
                    self.generation[service] += 1
                started_with = (env or {})["BENCH_FLAGS"]
                self.lists = dict.fromkeys(self.lists, started_with) | self.stuck
                return ""
            case ["ps", "-q", service]:
                return f"{service}-{self.generation[service]}\n"
            case ["exec", "-T", service, "printenv", "BENCH_FLAGS"]:
                return self.lists[service] + "\n"
            case ["exec", "-T", "storefront", "printenv", name]:
                return {"NEXT_PUBLIC_MEDUSA_BACKEND_URL": self.built_for}[name] + "\n"
            case ["port", "gateway", "80"]:
                return "127.0.0.1:4200\n"
        raise AssertionError(f"unexpected compose call {args}")

    def fetch(self, url: str) -> str:
        self.calls.append(("fetch", (url,), {}))
        if self.failure is not None:
            raise self.failure
        if self.html is not None:
            return self.html
        ids = [f for f in self.lists["storefront"].split(",") if f]
        return page(json.dumps(ids, separators=(",", ":")))

    def commands(self) -> list[str]:
        """The calls in order, each by its first word and the service it asks about."""
        return [
            " ".join(a for a in args if not a.startswith("-"))
            for _, args, _ in self.calls
        ]


class StackTest(unittest.TestCase):
    def setUp(self) -> None:
        stack_environment(self)

    def test_the_stack_is_where_compose_publishes_it(self) -> None:
        stack = flags.stack_for("medusa")
        app = manifest.REPO_ROOT / manifest.APPS / "medusa"
        compose: Any = strict_yaml.parse((app / "compose.yaml").read_text())
        self.assertEqual(set(stack.services), set(compose["services"]))
        self.assertIn("ports", compose["services"][stack.frontend])
        found = (stack.host_origin, stack.default_origin, stack.network)
        self.assertEqual(found, (ORIGIN, ORIGIN, "medusa-bench_default"))
        self.assertEqual(stack.internal_url, "http://gateway")
        self.assertEqual(dict(stack.compose_env), PINNED)
        self.assertEqual(stack.password_arg, "MEDUSA_SEED_PASSWORD")

    def test_the_variables_move_the_project_and_port(self) -> None:
        stack_environment(self, **OVERRIDE)
        stack = flags.stack_for("medusa")
        pinned = {"COMPOSE_PROJECT_NAME": "medusa-b", "MEDUSA_BENCH_PORT": "4210"}
        found = (stack.host_origin, stack.network, dict(stack.compose_env))
        self.assertEqual(found, ("http://127.0.0.1:4210", "medusa-b_default", pinned))
        self.assertEqual(stack.default_origin, ORIGIN)

    def test_each_app_reads_its_own_variables_only(self) -> None:
        conduit = {"CONDUIT_BENCH_PROJECT": "conduit-b", "CONDUIT_BENCH_PORT": "4110"}
        for app, other in (("conduit", OVERRIDE), ("medusa", conduit)):
            with self.subTest(app=app):
                stack_environment(self)
                before = flags.stack_for(app)
                stack_environment(self, **other)
                self.assertEqual(flags.stack_for(app), before)


class SwitchTest(unittest.TestCase):
    def setUp(self) -> None:
        stack_environment(self)
        self.docker = MedusaDocker()

    def switch(self, *flag_ids: str) -> flags.Switch:
        return flags.switch(Path("/repo"), "medusa", flag_ids, self.docker)

    def assert_refused(self, message: str) -> None:
        with self.assertRaises(flags.FlagError) as caught:
            self.switch("k3q9")
        self.assertEqual(str(caught.exception), message)

    def test_recreates_then_checks_containers_origin_and_readings(self) -> None:
        result = self.switch("k3q9")
        self.assertEqual((result.app, result.flags), ("medusa", ("k3q9",)))
        ids = [f"ps {service}" for service in SERVICES]
        want = [
            *(*ids, "up", *ids),
            "exec storefront printenv NEXT_PUBLIC_MEDUSA_BACKEND_URL",
            "exec backend printenv BENCH_FLAGS",
            "exec storefront printenv BENCH_FLAGS",
            "port gateway 80",
            "http://127.0.0.1:4200/",
        ]
        self.assertEqual(self.docker.commands(), want)

    def test_every_call_is_pinned_and_only_up_carries_the_flags(self) -> None:
        self.switch("k3q9")
        calls = [(args, env) for app, args, env in self.docker.calls if app != "fetch"]
        for args, env in calls:
            flag = {"BENCH_FLAGS": "k3q9"} if args[0] == "up" else {}
            self.assertEqual(env, PINNED | flag, args)
        self.assertIn(("up", "-d", "--wait", "--force-recreate"), dict(calls))

    def test_the_clean_app_is_an_empty_list_everywhere(self) -> None:
        self.switch("k3q9")
        self.assertEqual(self.switch().flags, ())
        self.assertEqual(self.docker.lists, {"backend": "", "storefront": ""})

    def test_each_of_the_four_containers_must_be_recreated(self) -> None:
        for service in SERVICES:
            with self.subTest(service=service):
                self.docker = MedusaDocker()
                self.docker.kept = service
                self.assert_refused(
                    f"{service} container was not recreated, so the database was not "
                    "reseeded"
                )

    def test_each_reading_must_be_the_wanted_list(self) -> None:
        on, off = ("k3q9",), ()
        for reading, lists in (
            ("backend", (off, on, on)),
            ("storefront", (on, off, on)),
            ("page", (on, on, off)),
        ):
            with self.subTest(reading=reading):
                self.docker = MedusaDocker()
                if reading == "page":
                    self.docker.html = page("[]")
                else:
                    self.docker.stuck = {reading: ""}
                    self.docker.html = page('["k3q9"]')
                backend, storefront, served = lists
                self.assert_refused(
                    f"backend has {backend}, storefront has {storefront}, "
                    f"the page has {served}; want ('k3q9',)"
                )

    def test_an_image_built_for_another_origin_is_refused(self) -> None:
        self.docker.built_for = "http://127.0.0.1:4210"
        self.assert_refused(
            "the storefront image was built for http://127.0.0.1:4210, but this stack "
            "is at http://127.0.0.1:4200: run `COMPOSE_PROJECT_NAME=medusa-bench "
            "MEDUSA_BENCH_PORT=4200 docker compose build` in bench/apps/medusa"
        )
        # Its lists aren't read: they are another stack's concern.
        self.assertNotIn("exec backend printenv BENCH_FLAGS", self.docker.commands())

    def test_a_page_that_cant_be_read_is_an_error_naming_it(self) -> None:
        for failure, reason in (
            (bad_gateway(self), "HTTP Error 502: Bad Gateway"),
            (TimeoutError("timed out"), "timed out"),
            (http.client.IncompleteRead(b""), "IncompleteRead(0 bytes read)"),
        ):
            with self.subTest(reason=reason):
                self.docker.failure = failure
                self.assert_refused(
                    f"can't read the page at http://127.0.0.1:4200/: {reason}"
                )

    def test_a_page_without_the_list_is_an_error_naming_it(self) -> None:
        self.docker.html = "<html><head></head></html>"
        self.assert_refused(
            "can't read the page at http://127.0.0.1:4200/: "
            "found 0 flag elements in the served page, want 1"
        )


class ManifestBackedTest(unittest.TestCase):
    """The commands, on a repository whose manifest has one Medusa case."""

    def setUp(self) -> None:
        stack_environment(self)
        self.ws = Workspace()
        self.addCleanup(self.ws.close)
        qa = self.ws.root / "bench" / "apps" / "medusa" / "qa"
        qa.mkdir(parents=True)
        (qa / "config.yaml").write_text("# Every key is optional (DATA_MODEL §9).\n")
        (qa / "favorite-article.spec.md").write_text(spec_text("favorite-article"))
        case = valid_data()["cases"]["conduit-bug-001"]
        case |= {"app": "medusa", "family": "medusa-article-meta"}
        data = {"schema_version": 1, "cases": {"medusa-bug-001": case}}
        self.ws.write_manifest(data)
        self.docker = MedusaDocker()

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = flags.main(["--root", str(self.ws.root), *args], self.docker)
        return code, out.getvalue(), err.getvalue()

    def test_set_switches_to_the_case_and_show_names_it(self) -> None:
        code, out, _ = self.run_cli("set", "medusa-bug-001")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"^medusa-bug-001: flag k3q9 on in \d+\.\d s, verified$")
        shown = self.run_cli("show", "medusa")
        self.assertEqual(shown, (0, "medusa: medusa-bug-001 (flag k3q9)\n", ""))

    def test_clean_then_show(self) -> None:
        self.assertEqual(self.run_cli("clean", "medusa")[0], 0)
        shown = self.run_cli("show", "medusa")
        self.assertEqual(shown, (0, "medusa: clean (no flags)\n", ""))

    def test_selftest_alternates_and_ends_clean(self) -> None:
        code, out, _ = self.run_cli("selftest", "medusa", "--cycles", "2")
        self.assertEqual(code, 0)
        self.assertIn("medusa: 4 switches, all verified", out)
        ups = [env["BENCH_FLAGS"] for _, a, env in self.docker.calls if a[0] == "up"]
        self.assertEqual(ups, ["0000", "", "0000", ""])

    def test_show_names_all_three_readings_when_two_differ(self) -> None:
        for service, lists in (
            ("backend", "backend has ('0000',), storefront has (), the page has ()"),
            (
                "storefront",
                "backend has (), storefront has ('0000',), the page has ('0000',)",
            ),
        ):
            with self.subTest(service=service):
                self.docker.lists = {"backend": "", "storefront": ""} | {
                    service: "0000"
                }
                shown = self.run_cli("show", "medusa")
                self.assertEqual(shown, (1, "", f"error: tiers disagree: {lists}\n"))

    def test_show_fails_when_one_reading_alone_differs(self) -> None:
        for storefront, served, lists in (
            ("", '["0000"]', "storefront has (), the page has ('0000',)"),
            ("0000", "[]", "storefront has ('0000',), the page has ()"),
        ):
            with self.subTest(storefront=storefront):
                self.docker.lists["storefront"] = storefront
                self.docker.html = page(served)
                code, _, err = self.run_cli("show", "medusa")
                want = f"error: tiers disagree: backend has (), {lists}\n"
                self.assertEqual((code, err), (1, want))

    def test_show_refuses_an_image_built_for_another_origin(self) -> None:
        stack_environment(self, MEDUSA_BENCH_PORT="4210")
        code, _, err = self.run_cli("show", "medusa")
        self.assertEqual(code, 1)
        self.assertIn("built for http://127.0.0.1:4200", err)
        self.assertIn("this stack is at http://127.0.0.1:4210", err)

    def test_show_reports_a_page_it_cant_read(self) -> None:
        self.docker.failure = bad_gateway(self)
        code, _, err = self.run_cli("show", "medusa")
        want = "error: can't read the page at http://127.0.0.1:4200/: "
        self.assertEqual((code, err), (1, f"{want}HTTP Error 502: Bad Gateway\n"))

    def test_an_invalid_variable_exits_1_before_docker(self) -> None:
        for variable, value in (
            ("MEDUSA_BENCH_PORT", "+4200"),
            ("MEDUSA_BENCH_PORT", "65536"),
            ("MEDUSA_BENCH_PROJECT", "Bad.Name"),
        ):
            for command in (
                ("set", "medusa-bug-001"),
                *((name, "medusa") for name in ("clean", "show", "selftest")),
            ):
                with self.subTest(variable=variable, value=value, command=command):
                    stack_environment(self, **{variable: value})
                    code, out, err = self.run_cli(*command)
                    self.assertEqual((code, out, self.docker.calls), (1, "", []))
                    self.assertTrue(err.startswith(f"error: {variable} must be"), err)
                    self.assertNotIn(value, err)


class ConduitTest(unittest.TestCase):
    def test_an_unreadable_page_stays_as_it_was(self) -> None:
        """Conduit's behaviour doesn't change: its fetch errors aren't caught."""
        stack_environment(self)
        docker = FakeDocker()
        with (
            patch.object(docker, "fetch", side_effect=bad_gateway(self)),
            self.assertRaises(urllib.error.HTTPError),
        ):
            flags.show(Path("/repo"), "conduit", docker)


if __name__ == "__main__":
    unittest.main()
