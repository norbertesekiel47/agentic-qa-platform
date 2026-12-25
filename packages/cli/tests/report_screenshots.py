"""Screenshots of the run viewer for its pull requests (#249, #313, #395; UX_SPEC
§9): the `drift_consistent` report of a fixture run on #240's moved page, the
Screenshot tab of a run there whose heal gave up, and the report of a verified replay
on #256's red badge page, whole and on the check that failed, at 390 and 1440 px
wide, in the dark and the light theme. Never a real app's record: run records hold
page text (TESTING §5). From the repository root:

    uv run python -m packages.cli.tests.report_screenshots docs/media/report
"""

import asyncio
import os
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

import typer.testing
from aqa_cli.main import app as aqa
from aqa_runner.sandbox import launch
from playwright.async_api import async_playwright

from packages.cli.tests.report_fixtures import Ran, healed, looked_at, unhealed

# Each width and the height of its viewport, as the browser tests size them.
SIZES: Final = {390: 844, 1440: 900}
SCHEMES: Final[tuple[Literal["dark", "light"], ...]] = ("dark", "light")


@dataclass(frozen=True)
class Shot:
    """What a screenshot shows of a report: its name, what is clicked first, if
    anything, and whether it holds the whole page or the one screen that shows."""

    name: str
    click: str | None = None
    full_page: bool = True


async def shoot(report: Path, out: Path, shot: Shot) -> list[Path]:
    """`shot` of the report at `report`, one per size and scheme, in `out` as
    `<name>-<width>-<scheme>.png`, in a Chromium launched as every run's is."""
    shots = []
    async with async_playwright() as playwright:
        browser = await launch(playwright.chromium)
        try:
            for width, height in SIZES.items():
                for scheme in SCHEMES:
                    context = await browser.new_context(
                        viewport={"width": width, "height": height},
                        color_scheme=scheme,
                    )
                    page = await context.new_page()
                    await page.goto(report.as_uri())
                    if shot.click is not None:
                        await page.click(shot.click)
                    path = out / f"{shot.name}-{width}-{scheme}.png"
                    await page.screenshot(path=path, full_page=shot.full_page)
                    await context.close()
                    shots.append(path)
        finally:
            await browser.close()
    return shots


# Each fixture run and its shots: the Screenshot tab opens on the drifted step, the
# first that didn't pass, and the failed check's row links to its card.
SHOTS: Final[tuple[tuple[Callable[[Path], Ran], tuple[Shot, ...]], ...]] = (
    (healed, (Shot("drift-consistent"),)),
    (unhealed, (Shot("screenshot-tab", click="#tab-screenshot"),)),
    (
        looked_at,
        (
            Shot("verified"),
            Shot("verified-check", click='a[href="#check-1"]', full_page=False),
        ),
    ),
)


def main(out: Path) -> list[Path]:
    """Run the fixtures, report them, and write their screenshots to `out`."""
    out = out.absolute()
    out.mkdir(parents=True, exist_ok=True)
    started = Path.cwd()
    shots = []
    with tempfile.TemporaryDirectory() as scratch:
        for run, wanted in SHOTS:
            ran = run(Path(scratch) / run.__name__ / "qa")
            os.chdir(ran.root)
            try:
                result = typer.testing.CliRunner().invoke(
                    aqa, ["report", ran.record.name]
                )
            finally:
                os.chdir(started)
            if result.exit_code != 0:
                raise SystemExit(result.output)
            report = ran.record / "report.html"
            for shot in wanted:
                shots.extend(asyncio.run(shoot(report, out, shot)))
    return shots


if __name__ == "__main__":
    main(Path(sys.argv[1]))
