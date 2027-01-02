"""Tests for machine.py: what a benchmark run says of the machine it ran on (#374).

The only new test file that starts Chromium.

Run: uv run pytest bench/harness/test_machine.py
"""

import platform
import socket
import unittest
from collections.abc import Mapping
from getpass import getuser
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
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
        self.assertEqual(found[3:], machine.hardware())
        for name in {platform.node(), socket.gethostname()} - {""}:
            self.assertNotIn(name, " ".join(map(str, found)))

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


# What `os.sysconf` answers, and the one processor's name that both systems give. The
# memory isn't a whole number of GiB.
SYSCONF: Mapping[str, int | Exception] = {
    "SC_NPROCESSORS_CONF": 12,
    "SC_NPROCESSORS_ONLN": 10,
    "SC_PHYS_PAGES": 1_560_000,
    "SC_PAGE_SIZE": 16384,
}
READ = ("Fake CPU", 12, 24)
UNNAMED = (None, 12, 24)


def libsystem(answer: bytes, code: int = 0) -> MagicMock:
    """macOS's library, whose call for the processor's name answers this."""

    def call(name: bytes, into: Any, *_others: object) -> int:
        into.value = answer
        return code if name == b"machdep.cpu.brand_string" else -1

    return MagicMock(sysctlbyname=MagicMock(side_effect=call))


class HardwareTests(unittest.TestCase):
    """What `hardware` reads, and that it never raises (#549)."""

    def setUp(self) -> None:
        self.cpuinfo = Path(self.enterContext(TemporaryDirectory())) / "cpuinfo"
        self.sysconf = SYSCONF

    def read(self, system: str, library: object = None) -> tuple[object, ...]:
        """The hardware of a made-up computer. `library` is what loading macOS's gives,
        or the error that it raises."""
        loading = MagicMock(side_effect=[library])

        def sysconf(name: str) -> int:
            value = self.sysconf[name]
            if isinstance(value, Exception):
                raise value
            return value

        with (
            patch("platform.system", return_value=system),
            patch("ctypes.CDLL", loading),
            patch("machine.CPUINFO", self.cpuinfo),
            patch("os.sysconf", sysconf),
        ):
            found = machine.hardware()
        self.assertEqual(loading.call_count, system == "Darwin")
        return found

    def test_this_computers_is_the_same_each_time_and_names_nobody(self) -> None:
        found = machine.hardware()
        self.assertEqual(machine.hardware(), found)
        processor, processors, memory = found
        for number in (processors, memory):
            self.assertIs(type(number), int)
            self.assertGreaterEqual(number or 0, 1)
        self.assertNotEqual(processor, "")
        # An ARM computer's Linux gives no name.
        self.assertTrue(processor or platform.system() == "Linux")
        private = {platform.node(), socket.gethostname(), getuser(), str(Path.home())}
        for name in private - {""}:
            self.assertNotIn(name, " ".join(map(str, found)))

    def test_macos_gives_the_name_or_none(self) -> None:
        self.assertEqual(self.read("Darwin", libsystem(b" Fake CPU ")), READ)
        for why, library in (
            ("the call failed", libsystem(PRIVATE.encode(), -1)),
            ("an empty name", libsystem(b" ")),
            ("no text", libsystem(b"\xff")),
            ("no such call", MagicMock(spec=())),
            ("no library", OSError(PRIVATE)),
        ):
            with self.subTest(why):
                self.assertEqual(self.read("Darwin", library), UNNAMED)

    def test_linux_gives_the_first_name_or_none(self) -> None:
        self.cpuinfo.write_text(
            "processor\t: 0\nmodel\t\t: 85\nmodel name\t: Fake CPU \n\n"
            "processor\t: 1\nmodel name\t: Another CPU\n"
        )
        self.assertEqual(self.read("Linux"), READ)
        for why, text in (
            ("an ARM computer", f"processor\t: 0\n\nSerial\t\t: {PRIVATE}\n".encode()),
            ("an empty name", b"model name\t: \nmodel name\t: Another CPU\n"),
            ("no text", b"model name\t: \xff\n"),
        ):
            with self.subTest(why):
                self.cpuinfo.write_bytes(text)
                self.assertEqual(self.read("Linux"), UNNAMED)
        self.cpuinfo.unlink()
        self.assertEqual(self.read("Linux"), UNNAMED)

    def test_another_system_gives_no_name(self) -> None:
        self.cpuinfo.write_text("model name\t: Fake CPU\n")
        self.assertEqual(self.read("FreeBSD"), UNNAMED)

    def test_processors_that_go_offline_change_nothing(self) -> None:
        """Or a run that stopped couldn't be resumed in another power mode."""
        self.cpuinfo.write_text("model name\t: Fake CPU\n")
        for online in (12, 4, -1):
            with self.subTest(online=online):
                self.sysconf = {**SYSCONF, "SC_NPROCESSORS_ONLN": online}
                self.assertEqual(self.read("Linux"), READ)

    def test_a_number_that_cannot_be_read_leaves_the_other_values(self) -> None:
        self.cpuinfo.write_text("model name\t: Fake CPU\n")
        for name, left in (
            ("SC_NPROCESSORS_CONF", ("Fake CPU", None, 24)),
            ("SC_PHYS_PAGES", ("Fake CPU", 12, None)),
            ("SC_PAGE_SIZE", ("Fake CPU", 12, None)),
        ):
            for answer in (ValueError(PRIVATE), OSError(PRIVATE), -1, 0):
                with self.subTest(name, answer=answer):
                    self.sysconf = {**SYSCONF, name: answer}
                    self.assertEqual(self.read("Linux"), left)
        # Less than half a GiB would read as none.
        self.sysconf = {**SYSCONF, "SC_PHYS_PAGES": 1}
        self.assertEqual(self.read("Linux"), ("Fake CPU", 12, None))
