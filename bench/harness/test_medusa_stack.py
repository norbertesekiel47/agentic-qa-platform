"""Static checks of the Medusa stack's committed files (ADR-0020): the lockfile
installs no Enterprise Edition package, nothing from outside the registry and only
the Medusa packages on a list, the one line with `install` in each app's Dockerfile
is the frozen one and the license check follows it, nothing but the gateway is
reachable from the host or can reach out of the Compose network, the gateway passes
no packets on, Docker's own machine has no IPv4 address on that network, which has
no IPv6, all four containers run with no privilege and the storefront with no
volume, its server alone loads the script that steadies its clock, and BENCH_FLAGS
and the stack's two variables reach the places they must (ADR-0022). The running
stack is checked by bench/apps/medusa/verify.py, verify_browser.py and
verify_flags.py, whose output is the evidence in the pull requests that added them.

Run: uv run pytest bench/harness/test_medusa_stack.py
"""

from __future__ import annotations

import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any, cast

import manifest
from aqa_core import strict_yaml

APP = manifest.REPO_ROOT / manifest.APPS / "medusa"
ENTERPRISE = ("@medusajs/audit", "@medusajs/rbac", "@medusajs/auth-oidc")
# Every `@medusajs/*` package in the lockfile. The README counts their licenses.
LICENSES_READ = (
    "@medusajs/admin-bundler@2.23.2",
    "@medusajs/admin-sdk@2.23.2",
    "@medusajs/admin-shared@2.23.2",
    "@medusajs/admin-vite-plugin@2.23.2",
    "@medusajs/analytics-local@2.23.2",
    "@medusajs/analytics-posthog@2.23.2",
    "@medusajs/analytics@2.23.2",
    "@medusajs/api-key@2.23.2",
    "@medusajs/auth-emailpass@2.23.2",
    "@medusajs/auth-github@2.23.2",
    "@medusajs/auth-google@2.23.2",
    "@medusajs/auth@2.23.2",
    "@medusajs/bundler@2.23.2",
    "@medusajs/cache-inmemory@2.23.2",
    "@medusajs/cache-redis@2.23.2",
    "@medusajs/caching-redis@2.23.2",
    "@medusajs/caching@2.23.2",
    "@medusajs/cart@2.23.2",
    "@medusajs/cli@2.23.2",
    "@medusajs/cloud@2.23.2",
    "@medusajs/core-flows@2.23.2",
    "@medusajs/currency@2.23.2",
    "@medusajs/customer@2.23.2",
    "@medusajs/dashboard@2.23.2",
    "@medusajs/deps@2.23.2",
    "@medusajs/draft-order@2.23.2",
    "@medusajs/eslint-plugin@2.23.2",
    "@medusajs/event-bus-local@2.23.2",
    "@medusajs/event-bus-redis@2.23.2",
    "@medusajs/file-local@2.23.2",
    "@medusajs/file-s3@2.23.2",
    "@medusajs/file@2.23.2",
    "@medusajs/framework@2.23.2",
    "@medusajs/fulfillment-manual@2.23.2",
    "@medusajs/fulfillment@2.23.2",
    "@medusajs/icons@2.23.0",
    "@medusajs/icons@2.23.2",
    "@medusajs/index@2.23.2",
    "@medusajs/instantsearch-adapter@2.23.2",
    "@medusajs/inventory@2.23.2",
    "@medusajs/js-sdk@2.23.2",
    "@medusajs/link-modules@2.23.2",
    "@medusajs/locking-postgres@2.23.2",
    "@medusajs/locking-redis@2.23.2",
    "@medusajs/locking@2.23.2",
    "@medusajs/medusa@2.23.2",
    "@medusajs/modules-sdk@2.23.2",
    "@medusajs/notification-local@2.23.2",
    "@medusajs/notification-sendgrid@2.23.2",
    "@medusajs/notification@2.23.2",
    "@medusajs/orchestration@2.23.2",
    "@medusajs/order@2.23.2",
    "@medusajs/payment-adyen@2.23.2",
    "@medusajs/payment-stripe@2.23.2",
    "@medusajs/payment@2.23.2",
    "@medusajs/pricing@2.23.2",
    "@medusajs/product@2.23.2",
    "@medusajs/promotion@2.23.2",
    "@medusajs/query@2.23.2",
    "@medusajs/region@2.23.2",
    "@medusajs/sales-channel@2.23.2",
    "@medusajs/search-postgres@2.23.2",
    "@medusajs/search@2.23.2",
    "@medusajs/settings@2.23.2",
    "@medusajs/stock-location@2.23.2",
    "@medusajs/store@2.23.2",
    "@medusajs/tax@2.23.2",
    "@medusajs/telemetry@2.23.2",
    "@medusajs/test-utils@2.23.2",
    "@medusajs/translation@2.23.2",
    "@medusajs/types@2.23.2",
    "@medusajs/ui-preset@2.23.2",
    "@medusajs/ui@4.3.0",
    "@medusajs/ui@4.3.2",
    "@medusajs/user@2.23.2",
    "@medusajs/utils@2.23.2",
    "@medusajs/workflow-engine-inmemory@2.23.2",
    "@medusajs/workflow-engine-redis@2.23.2",
    "@medusajs/workflows-sdk@2.23.2",
)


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


class LicenseGuardTest(unittest.TestCase):
    """What keeps a proprietary package out of both images (the README, "Provenance
    and licenses"): CI reads the lockfile, and the builds run a script on what they
    installed. Neither finds a copy that comes from outside `@medusajs/*` with the
    license's name wrapped over two lines or missing. In the Dockerfiles, CI looks for
    the lines with `install` or the script's name. Another command that fetches a
    package, such as `pnpm add`, isn't found, and review has to see it."""

    INTEGRITY = f"integrity: sha512-{'A' * 86}=="
    # The lines that `packages:` may hold: a name with a version, a field, and what a
    # field holds. Whether pnpm writes such a field isn't checked.
    LINE = r"  '?(@[\w.-]+/)?[\w.-]+@\d[\w.+-]*'?:|    \w+:.*|      .*"
    LAYOUT = (
        "pnpm doesn't lay out a package from the registry like this, so these tests "
        "can't read the lockfile. They expect one document with one `packages:` block, "
        "where each key is a name with a version. If pnpm's layout changed, change this "
        "class with it."
    )

    def setUp(self) -> None:
        self.lockfile = (APP / "pnpm-lock.yaml").read_text()

    def packages(self, lockfile: str) -> dict[str, str]:
        """Each entry under `packages:`, by its real name and version even for an
        alias, with its first line, where pnpm writes the entry's source. Any other
        layout fails, so that a change in pnpm's can't hide an entry."""
        starts = re.findall(r"^(?:packages:|---).*", lockfile, re.MULTILINE)
        self.assertEqual(starts, ["packages:"], self.LAYOUT)
        block = lockfile.partition("\npackages:\n")[2].partition("\nsnapshots:\n")[0]
        lines = filter(None, block.split("\n"))
        other = [line for line in lines if not re.fullmatch(self.LINE, line)]
        self.assertEqual(other, [], self.LAYOUT)
        entries = re.findall(r"^  (\S.*):\n(.*)", block, re.MULTILINE)
        return {name.strip("'"): first for name, first in entries}

    def from_elsewhere(self, lockfile: str) -> list[str]:
        """What doesn't come from the registry by its hash alone. A linked folder has
        no entry under `packages:`, only a `link:` where it is used."""
        registry = r"    resolution: \{integrity: sha512-[A-Za-z0-9+/]{86}==\}"
        entries = self.packages(lockfile).items()
        named = [name for name, first in entries if not re.fullmatch(registry, first)]
        return named + re.findall(r"^ .*\blink:\S.*", lockfile, re.MULTILINE)

    def medusa(self, lockfile: str) -> set[str]:
        return {
            name for name in self.packages(lockfile) if name.startswith("@medusajs/")
        }

    def with_entry(self, name: str, source: str) -> str:
        entry = f"\n  {name}:\n    resolution: {{{source}}}\n"
        return self.lockfile.replace("\nsnapshots:\n", f"{entry}\nsnapshots:\n")

    def test_every_package_comes_from_the_registry(self) -> None:
        self.assertEqual(self.from_elsewhere(self.lockfile), [])

    def test_a_layout_that_these_tests_cant_read_fails(self) -> None:
        keys = (
            '  "@medusajs/kit@1.0.0":',
            "    '@medusajs/kit@1.0.0':",
            "  kit@https://example.com/kit.tgz:",
        )
        end = "\nsnapshots:\n"
        planted = {key: self.lockfile.replace(end, f"\n{key}\n{end}") for key in keys}
        for start in ("---", "packages:"):
            planted[start] = f"{self.lockfile}{start}\n"
        for line, lockfile in planted.items():
            with (
                self.subTest(line=line),
                self.assertRaisesRegex(AssertionError, "pnpm doesn't lay out"),
            ):
                self.packages(lockfile)

    def test_any_other_source_is_found(self) -> None:
        url = "https://example.com/kit"
        sources = (
            f"{self.INTEGRITY}, tarball: {url}.tgz",
            f"tarball: {url}.tgz",
            f"commit: {'a' * 40}, repo: {url}.git, type: git",
            "directory: vendor/kit, type: directory",
        )
        for source in sources:
            with self.subTest(source=source):
                # With an address as its key, the layout would fail first.
                planted = self.with_entry("kit@1.0.0", source)
                self.assertEqual(self.from_elsewhere(planted), ["kit@1.0.0"])
        links = ["        version: link:../../vendor/kit", "        version: 'link:'"]
        uses = "\n".join([*links, "      apollo-link: 1.2.14"])
        planted = self.lockfile.replace("\npackages:\n", f"{uses}\n\npackages:\n")
        self.assertEqual(self.from_elsewhere(planted), links)

    def test_medusas_packages_are_the_ones_whose_licenses_were_read(self) -> None:
        self.assertEqual(
            self.medusa(self.lockfile),
            set(LICENSES_READ),
            "Read the license of each package that is new or has another version, "
            "redo the README's counts, and only then change LICENSES_READ.",
        )

    def test_a_new_medusa_package_or_version_is_found(self) -> None:
        new = self.with_entry("'@medusajs/kit@1.0.0'", self.INTEGRITY)
        moved = self.lockfile.replace("@medusajs/cart@2.23.2", "@medusajs/cart@2.23.3")
        read = set(LICENSES_READ)
        self.assertEqual(self.medusa(new) - read, {"@medusajs/kit@1.0.0"})
        both = {"@medusajs/cart@2.23.2", "@medusajs/cart@2.23.3"}
        self.assertEqual(self.medusa(moved) ^ read, both)

    def test_each_dockerfiles_install_line_is_frozen_and_then_checked(self) -> None:
        script = "/usr/local/bin/no-enterprise-packages"
        for name in ("backend", "storefront"):
            with self.subTest(image=name):
                dockerfile = (APP / "docker" / f"{name}.Dockerfile").read_text()
                steps = [
                    line
                    for line in dockerfile.splitlines()
                    if not line.startswith("#")
                    and re.search("install|no-enterprise-packages", line)
                ]
                self.assertEqual(
                    steps,
                    [
                        f"RUN pnpm install --frozen-lockfile --filter @dtc/{name}",
                        f"COPY --chmod=0755 docker/no-enterprise-packages.sh {script}",
                        "RUN no-enterprise-packages /repo",
                    ],
                )
        # pnpm would install these too, and its lockfile doesn't hold them.
        for name in ("package.json", "pnpm-workspace.yaml"):
            self.assertNotIn("configDependencies", (APP / name).read_text(), name)

    def check(self, package: str, text: str) -> tuple[int, str]:
        """The script's exit code and stderr on a tree with one package's LICENSE."""
        script = str(APP / "docker" / "no-enterprise-packages.sh")
        with tempfile.TemporaryDirectory() as tree:
            folder = Path(tree, "node_modules/.pnpm", package)
            folder.mkdir(parents=True)
            (folder / "LICENSE").write_text(text)
            done = subprocess.run(
                ["sh", script, tree],
                env={"PATH": "/usr/bin:/bin"},
                capture_output=True,
                text=True,
                check=False,
            )
        return done.returncode, done.stderr

    def test_the_script_passes_a_tree_without_them(self) -> None:
        cart = "@medusajs+cart@2.23.2/node_modules/@medusajs/cart"
        self.assertEqual(self.check(cart, "MIT License\n"), (0, ""))

    def test_the_script_names_each_removed_package_and_a_renamed_copy(self) -> None:
        planted = {
            f"{name.replace('/', '+')}@2.23.2/node_modules/{name}": ""
            for name in ENTERPRISE
        }
        planted["kit@1.0.0/node_modules/kit"] = "Medusa Enterprise Edition License\n"
        for package, text in planted.items():
            with self.subTest(package=package):
                code, err = self.check(package, text)
                self.assertEqual(code, 1)
                self.assertIn(package, err)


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
