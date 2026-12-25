"""Static checks of the Medusa stack's committed files (ADR-0020): the lockfile
installs no Enterprise Edition package, nothing but the gateway is reachable
from the host or can reach out of the Compose network, the gateway passes no
packets on, Docker's own machine has no IPv4 address on that network, which has
no IPv6, all four containers run with no privilege and the storefront with no
volume, its server alone loads the script that steadies its clock, and BENCH_FLAGS
and the stack's two variables reach the places they must (ADR-0022). The running
stack is checked by bench/apps/medusa/verify.py, verify_browser.py and
verify_flags.py, whose output is the evidence in the pull requests that added them.

Run: uv run pytest bench/harness/test_medusa_stack.py
"""

from __future__ import annotations

import subprocess
import unittest
from typing import Any, cast

import manifest
from aqa_core import strict_yaml

APP = manifest.REPO_ROOT / manifest.APPS / "medusa"
ENTERPRISE = ("@medusajs/audit", "@medusajs/rbac", "@medusajs/auth-oidc")


class LockfileTest(unittest.TestCase):
    def setUp(self) -> None:
        lockfile = (APP / "pnpm-lock.yaml").read_text()
        before, found, rest = lockfile.partition("\noverrides:\n")
        self.assertTrue(found)
        # The block ends at the blank line before the next top-level key.
        block, _, after = rest.partition("\n\n")
        self.overrides = block.splitlines()
        self.elsewhere = before + after

    def test_the_overrides_remove_the_enterprise_packages(self) -> None:
        for package in ENTERPRISE:
            named = [line for line in self.overrides if package in line]
            self.assertEqual(named, [f"  '{package}': '-'"])

    def test_nothing_else_names_an_enterprise_package(self) -> None:
        for package in ENTERPRISE:
            self.assertNotIn(package, self.elsewhere)


class NetworkTest(unittest.TestCase):
    def setUp(self) -> None:
        text = (APP / "compose.yaml").read_text()
        self.compose = cast("dict[str, Any]", strict_yaml.parse(text))
        self.services: dict[str, dict[str, Any]] = self.compose["services"]

    def test_only_the_gateway_publishes_a_port_and_only_on_loopback(self) -> None:
        published = {n: s["ports"] for n, s in self.services.items() if "ports" in s}
        self.assertEqual(list(published), ["gateway"])
        for port in published["gateway"]:
            self.assertRegex(port, r"^127\.0\.0\.1:")

    def test_only_the_gateway_leaves_the_internal_default_network(self) -> None:
        self.assertIs(self.compose["networks"]["default"]["internal"], True)
        for name, service in self.services.items():
            # Another container's network, or the host's, would be a way round it.
            self.assertNotIn("network_mode", service)
            if name != "gateway":
                self.assertEqual(service.get("networks", ["default"]), ["default"])

    def test_dockers_own_machine_has_no_address_on_the_internal_network(self) -> None:
        option = {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"}
        default = self.compose["networks"]["default"]
        self.assertEqual(default.get("driver_opts"), option)

    def test_the_internal_network_has_no_ipv6_whatever_dockers_default_is(self) -> None:
        # `isolated` is for IPv4 only. Without this line, Docker's own default decides.
        default = self.compose["networks"]["default"]
        self.assertIs(default.get("enable_ipv6"), False)

    def test_the_gateway_passes_no_packets_on(self) -> None:
        sysctls = self.services["gateway"].get("sysctls")
        self.assertEqual(sysctls, {"net.ipv4.ip_forward": 0})


class LeastPrivilegeTest(unittest.TestCase):
    def test_the_storefront_runs_unprivileged_and_keeps_nothing(self) -> None:
        compose = strict_yaml.parse((APP / "compose.yaml").read_text())
        storefront = cast("dict[str, Any]", compose)["services"]["storefront"]
        self.assertEqual(storefront["user"], "node")
        self.assertEqual(storefront["cap_drop"], ["ALL"])
        self.assertNotIn("cap_add", storefront)
        self.assertEqual(storefront["security_opt"], ["no-new-privileges:true"])
        self.assertNotIn("privileged", storefront)
        # A volume would carry Next.js's caches past a recreate, which is the full reset.
        self.assertNotIn("volumes", storefront)

    def test_the_other_three_run_unprivileged_too(self) -> None:
        compose = strict_yaml.parse((APP / "compose.yaml").read_text())
        services = cast("dict[str, Any]", compose)["services"]
        users = {"postgres": "postgres", "backend": "node", "gateway": "nginx"}
        for name, user in users.items():
            with self.subTest(service=name):
                service = services[name]
                self.assertEqual(service.get("user"), user)
                self.assertEqual(service.get("cap_drop"), ["ALL"])
                self.assertNotIn("cap_add", service)
                options = service.get("security_opt")
                self.assertEqual(options, ["no-new-privileges:true"])
                self.assertNotIn("privileged", service)


class VariablesTest(unittest.TestCase):
    """What compose.yaml takes from the environment. Compose reads `${NAME:-x}`
    as x when NAME is unset or empty."""

    def setUp(self) -> None:
        text = (APP / "compose.yaml").read_text()
        self.compose = cast("dict[str, Any]", strict_yaml.parse(text))
        self.services: dict[str, dict[str, Any]] = self.compose["services"]

    def test_the_flags_reach_the_backend_and_the_storefront_only(self) -> None:
        environments = {n: s.get("environment", {}) for n, s in self.services.items()}
        reached = {
            name: environment["BENCH_FLAGS"]
            for name, environment in environments.items()
            if "BENCH_FLAGS" in environment
        }
        value = "${BENCH_FLAGS:-}"
        self.assertEqual(reached, {"backend": value, "storefront": value})
        # No build argument or label carries the list either.
        self.assertEqual(str(self.compose).count("BENCH_FLAGS"), 4)

    def test_the_project_has_its_variable_and_default(self) -> None:
        self.assertEqual(self.compose["name"], "${MEDUSA_BENCH_PROJECT:-medusa-bench}")

    def test_the_port_reaches_every_place_that_names_the_origin(self) -> None:
        port = "${MEDUSA_BENCH_PORT:-4200}"
        origin = f"http://127.0.0.1:{port}"
        self.assertEqual(self.services["gateway"]["ports"], [f"127.0.0.1:{port}:80"])
        backend = self.services["backend"]["environment"]
        for name in ("STORE_CORS", "ADMIN_CORS", "AUTH_CORS"):
            self.assertEqual(backend[name], origin, name)
        args = self.services["storefront"]["build"]["args"]
        for name in ("NEXT_PUBLIC_MEDUSA_BACKEND_URL", "NEXT_PUBLIC_BASE_URL"):
            self.assertEqual(args[name], origin, name)
        # And nothing names the port without its variable.
        self.assertEqual(str(self.compose).count("4200"), 6)


class StartCheckTest(unittest.TestCase):
    """docker/bench-flags.sh, the entrypoint of the backend's and the
    storefront's images: a container never starts with a list it can't honour."""

    ACCEPTED = ("", "k3q9", "k3q9,h3k8")
    REFUSED = (
        *("K3Q9", "k3q", "k3q9,", ",k3q9", "k3q9,,h3k8", "k3q9;h3k8"),
        *(" k3q9", "*", "</script>", "k3q9\nh3k8"),
    )

    def start(self, environment: dict[str, str]) -> tuple[int, str, str]:
        """The exit code, stdout and stderr of the image's command run through it."""
        script = str(APP / "docker" / "bench-flags.sh")
        done = subprocess.run(
            ["sh", script, "echo", "started with", "two  spaces"],
            env={"PATH": "/usr/bin:/bin", **environment},
            capture_output=True,
            text=True,
            check=False,
        )
        return done.returncode, done.stdout, done.stderr

    def test_a_valid_list_runs_the_command_as_it_was_given(self) -> None:
        for environment in ({}, *({"BENCH_FLAGS": value} for value in self.ACCEPTED)):
            with self.subTest(environment=environment):
                self.assertEqual(
                    self.start(environment), (0, "started with two  spaces\n", "")
                )

    def test_any_other_list_exits_1_without_running_the_command(self) -> None:
        for value in self.REFUSED:
            with self.subTest(value=value):
                code, out, err = self.start({"BENCH_FLAGS": value})
                self.assertEqual((code, out), (1, ""))
                self.assertIn("BENCH_FLAGS", err)

    def test_it_is_the_entrypoint_of_both_images(self) -> None:
        for name in ("backend", "storefront"):
            dockerfile = (APP / "docker" / f"{name}.Dockerfile").read_text()
            copied = (
                "COPY --chmod=0755 docker/bench-flags.sh /usr/local/bin/bench-flags"
            )
            self.assertIn(copied, dockerfile.splitlines())
            entrypoints = [
                line for line in dockerfile.splitlines() if "ENTRYPOINT" in line
            ]
            self.assertEqual(entrypoints, ['ENTRYPOINT ["bench-flags"]'])


class SteadyClockTest(unittest.TestCase):
    """docker/steady-clock.cjs (ADR-0020): the storefront's server loads it, and
    neither `next build` nor the backend does."""

    def test_only_the_storefronts_server_loads_it(self) -> None:
        docker = APP / "docker"
        lines = (docker / "storefront.Dockerfile").read_text().splitlines()
        script = "/usr/local/lib/steady-clock.cjs"
        self.assertIn(f"COPY docker/steady-clock.cjs {script}", lines)
        self.assertTrue((docker / "steady-clock.cjs").is_file())
        options = [line for line in lines if "NODE_OPTIONS" in line]
        self.assertEqual(
            options, [f"ENV NODE_ENV=production NODE_OPTIONS=--require={script}"]
        )
        (build,) = (
            i for i, line in enumerate(lines) if line.startswith("RUN pnpm exec next")
        )
        self.assertGreater(lines.index(options[0]), build)
        for other in (APP / "compose.yaml", docker / "backend.Dockerfile"):
            self.assertNotIn("NODE_OPTIONS", other.read_text(), other.name)
