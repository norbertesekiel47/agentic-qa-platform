"""The machine that a benchmark run's numbers come from (#374; TESTING.md §5)."""

import asyncio
import platform
from collections.abc import Callable
from typing import NamedTuple

from aqa_runner.sandbox import SandboxUnavailableError, launch
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright


class Machine(NamedTuple):
    """The operating system and its release, the processor's architecture, and the
    version of the Chromium that runs start. It never names the host."""

    os: str
    architecture: str
    chromium: str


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
    return Machine(system, platform.machine(), version)


async def _chromium() -> str:
    async with async_playwright() as playwright:
        browser = await launch(playwright.chromium)
        version = browser.version
        await browser.close()
    return version
