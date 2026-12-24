"""Tests for machine.py: what a benchmark run says of the machine it ran on (#374).

The only new test file that starts Chromium.

Run: uv run pytest bench/harness/test_machine.py
"""

import platform
import socket
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import machine
from aqa_runner.sandbox import Chromium, SandboxUnavailableError, launch
from playwright.async_api import Browser
from playwright.async_api import Error as PlaywrightError

PRIVATE = "fake-sensitive"


class MachineTests(unittest.TestCase):
    def test_the_version_is_that_of_a_browser_started_with_its_sandbox_proved(
        self,
    ) -> None:
        versions: list[str] = []

        async def noting(chromium: Chromium) -> Browser:
            browser = await launch(chromium)
            versions.append(browser.version)
            return browser

        with patch("machine.launch", noting):
            found = machine.read_machine()
        self.assertEqual([found.chromium], versions)
        self.assertRegex(found.chromium, r"\A\d+(\.\d+){3}\Z")
        self.assertEqual(found.os, f"{platform.system()} {platform.release()}")
        self.assertEqual(found.architecture, platform.machine())
        for name in {platform.node(), socket.gethostname()} - {""}:
            self.assertNotIn(name, " ".join(found))

    def test_a_browser_that_cannot_start_is_refused_without_its_error(self) -> None:
        for error in (
            SandboxUnavailableError(PRIVATE),
            PlaywrightError(PRIVATE),
            OSError(PRIVATE),
        ):
            with self.subTest(type(error).__name__):
                with (
                    patch("machine.async_playwright", MagicMock()),
                    patch("machine.launch", AsyncMock(side_effect=error)),
                    self.assertRaises(ValueError) as raised,
                ):
                    machine.read_machine()
                self.assertIn(type(error).__name__, str(raised.exception))
                self.assertNotIn(PRIVATE, str(raised.exception))
