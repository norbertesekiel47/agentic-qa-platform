"""Static checks of the Medusa stack's committed files (ADR-0020): the lockfile
installs no Enterprise Edition package, nothing but the gateway is reachable
from the host or can reach out of the Compose network, and the storefront runs
with no privilege and no volume. The running stack is checked by
bench/apps/medusa/verify.py and verify_browser.py, whose output is the evidence
in the pull requests that added them.

Run: uv run pytest bench/harness/test_medusa_stack.py
"""

from __future__ import annotations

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
