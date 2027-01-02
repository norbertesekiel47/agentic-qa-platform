"""The machine that a benchmark run's numbers come from (#374; TESTING.md §5)."""

import asyncio
import ctypes
import os
import platform
from collections.abc import Callable
from pathlib import Path
from typing import Final, NamedTuple

from aqa_runner.sandbox import SandboxUnavailableError, launch
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

CPUINFO: Final = Path("/proc/cpuinfo")
# What a read raises where the system lacks the file, the library, the call or the name,
# or gives bytes that are no text.
UNREAD: Final = (OSError, ValueError, AttributeError)


class Machine(NamedTuple):
    """The operating system and its release, the processor's architecture, the version
    of the Chromium that runs start, and the hardware: the processor's model, how many
    logical processors are configured, and the memory in whole GiB, each None when it
    couldn't be read. It never names the host."""

    os: str
    architecture: str
    chromium: str
    processor: str | None
    logical_processors: int | None
    memory_gib: int | None


type ReadMachine = Callable[[], Machine]


def read_machine() -> Machine:
    """This machine, its Chromium started as a run starts it, sandbox check
    included. A browser that can't start is a ValueError that names the error's type
    alone, since its text can quote a path."""
    try:
        version = asyncio.run(_chromium())
    except (SandboxUnavailableError, PlaywrightError, OSError) as error:
        raise ValueError(
            f"Chromium didn't start ({type(error).__name__}), so no report could "
            "name its version"
        ) from error
    system = f"{platform.system()} {platform.release()}"
    return Machine(system, platform.machine(), version, *hardware())


def hardware() -> tuple[str | None, int | None, int | None]:
    """The last three values of a `Machine` (ADR-0015's #549 amendment). Each is the
    same on every read, since a resumed run has to match its plan. None of it raises: a
    value that can't be read is None, and the error is dropped."""
    # The configured processors: how many are online can change with the power mode.
    pages, size = _number("SC_PHYS_PAGES"), _number("SC_PAGE_SIZE")
    memory = round(pages * size / 2**30) if pages and size else None
    return _model_name(), _number("SC_NPROCESSORS_CONF"), memory or None


def _number(name: str) -> int | None:
    try:
        found = os.sysconf(name)
    except UNREAD:
        return None
    return found if found >= 1 else None


def _model_name() -> str | None:
    # Asked of `platform`, not `sys`, so that mypy checks both branches on both systems.
    readers = {"Darwin": _read_macos, "Linux": _read_linux}
    read = readers.get(platform.system())
    if read is None:
        return None
    try:
        return read().strip() or None
    except UNREAD:
        return None


def _read_macos() -> str:
    libsystem = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    sysctlbyname = libsystem.sysctlbyname
    sysctlbyname.argtypes = (
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.c_void_p,
        ctypes.c_size_t,
    )
    sysctlbyname.restype = ctypes.c_int
    name = ctypes.create_string_buffer(256)
    size = ctypes.c_size_t(len(name))
    key = b"machdep.cpu.brand_string"
    if sysctlbyname(key, name, ctypes.byref(size), None, 0) != 0:
        return ""
    return name.value.decode()


def _read_linux() -> str:
    """The first processor's. An ARM computer's file has no name, and may have a serial
    number, so nothing else of it is kept."""
    with CPUINFO.open(encoding="utf-8") as lines:
        for line in lines:
            key, _, value = line.partition(":")
            if key.strip() == "model name":
                return value
    return ""


async def _chromium() -> str:
    async with async_playwright() as playwright:
        browser = await launch(playwright.chromium)
        version = browser.version
        await browser.close()
    return version
