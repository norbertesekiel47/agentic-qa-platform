"""Why `pixel_diff`'s default tolerances are 0 and 0 (ADR-0024's #369
amendment; DATA_MODEL §7, Pixel diff): one element, with text, a rounded shape
and a border, captured through the runner's own capture in fresh browsers,
live and after a `fill_secret`, gives the same PNG each time. And two limits,
which never loosen the default: the same element elsewhere on whole pixels,
and half a pixel away. Each test logs its numbers (`--log-cli-level=INFO`).
Real Chromium, launched for each capture."""

import hashlib
import logging
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from aqa_core.compiled import PixelDiff
from aqa_core.project import load_config
from aqa_runner.executor import RunSetup
from aqa_runner.pixel_diff import baseline_pixels, png_size
from aqa_runner.screenshots import Screenshot
from PIL import ImageChops

from packages.runner.tests.executor_fixtures import (
    PAGES,
    App,
    a_spec,
    compiled,
    run,
    serving_app,
)
from packages.runner.tests.screenshot_pages import RED_VALUE
from packages.runner.tests.secret_fixtures import secret_spec
from packages.runner.tests.test_pixel_diff import (
    QUICK,
    RED_BINDING,
    check,
    into_the_field,
)

PAGES_HERE = Path(__file__).resolve().parents[3] / "tests/fixtures/pages/pixel_diff"
# The stamp far into a page larger than the viewport, scrolled to the place
# its query names, with a field to fill that never makes it scroll.
PAGE = f"""{(PAGES_HERE / "stamp.html").read_text()}
    <style>#stamp {{ left: 1200px; top: 1100px; }}</style>
    <div style="width:4000px;height:4000px"></div>
    <input aria-label="Secret" id="f" style="position:fixed;right:0;bottom:0">
    <script>
        const asked = new URLSearchParams(location.search);
        scrollTo(asked.get("x"), asked.get("y"));
        document.querySelector("#stamp").style.transform = asked.get("moved") ?? "";
    </script>"""
STAMPED = {"semantic": "the order's paid stamp", "locators": [{"css": "#stamp"}]}
FIELD = {"semantic": "the secret field", "locators": [{"css": "#f"}]}
SIZE = (240, 160)
# How many fresh browsers capture the stamp, on each path.
BROWSERS = 5
# Where the page is scrolled to: the stamp 40 px in from the viewport's
# corner, and elsewhere in it, on odd pixels, at its middle and at its top.
FIRST = "x=1160&y=1060"
ELSEWHERE = ("x=1147&y=1047", "x=960&y=700", "x=460&y=500", "x=1153&y=1100")

LOG = logging.getLogger(__name__)

type Capture = Callable[[str], bytes]

LIVE, FILLED = "live", "after a fill_secret"
# Live, in a run that binds a secret it never fills: the page is held while
# its text is read with its picture.
HELD = "live and held"


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[App]:
    monkeypatch.setitem(PAGES, "pixel", PAGE)
    with serving_app() as served:
        yield served


@pytest.fixture(params=[LIVE, FILLED])
def path(request: pytest.FixtureRequest) -> str:
    asked: str = request.param
    return asked


@pytest.fixture
def captured(along: Callable[[str], Capture], path: str) -> Capture:
    return along(path)


@pytest.fixture
def along(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[[str], Capture]:
    """By path, the PNG a confirmation takes of the stamp as its first
    baseline, with the page loaded as its query says, in a browser of its
    own."""
    crops: list[Screenshot] = []

    def keep(_check: PixelDiff, crop: Screenshot) -> None:
        crops.append(crop)

    monkeypatch.setattr(
        "packages.runner.tests.executor_fixtures.RunSetup",
        partial(RunSetup, first_crop=keep),
    )
    monkeypatch.setenv("AQA_SECRET_RED", RED_VALUE)

    def capture(path: str, query: str) -> bytes:
        where = f"/page/pixel?{query}"
        steps: list[dict[str, Any]] = []
        if path == LIVE:
            config = QUICK
            spec = a_spec(tmp_path, config, start_url=where)
        else:
            if path == FILLED:
                steps = into_the_field({"action": "fill_secret", "secret": "RED"})
            spec = secret_spec(
                tmp_path,
                RED_BINDING,
                account="{ email: a@example.test, password: { secret: RED } }",
                start_url=where,
            )
            config = load_config(tmp_path / "qa" / "config.yaml")
        targets = {"badge": STAMPED, "field": FIELD}
        script = compiled(steps, targets=targets, assertions=[check()])
        done = run(app, tmp_path, script, config=config, spec=spec)
        assert [each.outcome for each in done.result.assertions] == ["captured"]
        return crops.pop().png

    return lambda path: partial(capture, path)


def differences(first: bytes, other: bytes) -> tuple[int, int]:
    """How many pixels of two crops differ, over the area both have, and by
    how much the most: the largest difference in any channel."""
    width, height = (
        min(sizes) for sizes in zip(png_size(first), png_size(other), strict=True)
    )
    one, two = (
        baseline_pixels(png, png_size(png)).crop((0, 0, width, height))
        for png in (first, other)
    )
    channels = ImageChops.difference(one, two).split()
    largest = channels[0]
    for channel in channels[1:]:
        largest = ImageChops.lighter(largest, channel)
    counts = largest.histogram()
    return sum(counts[1:]), max(value for value, count in enumerate(counts) if count)


def shows_the_stamp(png: bytes) -> bool:
    """Whether the crop holds the seal's, the border's and the ground's own
    colours, and text, which alone is darker than the border."""
    rgba = baseline_pixels(png, SIZE).tobytes()
    shown = {tuple(rgba[at : at + 4]) for at in range(0, len(rgba), 4)}
    seal, border, ground = (46, 125, 50, 255), (51, 51, 51, 255), (238, 238, 238, 255)
    text = any(max(colour[:3]) < border[0] for colour in shown)
    return {seal, border, ground} <= shown and text


def test_one_element_gives_the_same_crop_in_every_fresh_browser(
    captured: Capture, path: str
) -> None:
    first, *others = [captured(FIRST) for _ in range(BROWSERS)]

    found = [differences(first, other) for other in others]
    LOG.info("%s: sha256:%s, %s", path, hashlib.sha256(first).hexdigest(), found)
    assert shows_the_stamp(first)
    assert found == [(0, 0)] * (BROWSERS - 1)
    assert set(others) == {first}


# What strict replay, which holds no page, compares its own crop with.
def test_a_page_held_for_its_text_gives_the_crop_it_gives_running(
    along: Callable[[str], Capture],
) -> None:
    held = {along(HELD)(FIRST) for _ in range(BROWSERS)}

    assert held == {along(LIVE)(FIRST)}


def test_whole_pixels_away_the_element_gives_the_same_pixels(
    captured: Capture, path: str
) -> None:
    first = captured(FIRST)
    others = {query: differences(first, captured(query)) for query in ELSEWHERE}

    LOG.info("%s: %s", path, others)
    assert others == dict.fromkeys(ELSEWHERE, (0, 0))


def test_half_a_pixel_away_the_element_gives_other_pixels_and_another_size(
    captured: Capture, path: str
) -> None:
    # No default could allow for it: a pixel's channels differ by most of
    # their range. The crop, whole pixels all round, also grows by one each
    # way, which replay refuses before it compares anything (P11).
    first, away = captured(FIRST), captured(f"{FIRST}&moved=translate(0.5px,0.5px)")

    count, largest = differences(first, away)

    LOG.info("%s: %s, %d pixels, by up to %d", path, png_size(away), count, largest)
    assert (png_size(first), png_size(away)) == (SIZE, (SIZE[0] + 1, SIZE[1] + 1))
    assert count > 0
