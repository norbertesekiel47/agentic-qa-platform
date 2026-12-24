"""A `pixel_diff` check in explore's confirmation (ADR-0024's #369 amendment):
with `RunSetup.first_crop`, the target's crop is taken as strict replay takes
it, handed over and compared with nothing, so the check is `captured`, never a
pass, and no image is saved. A crop the capture refuses is handed to nobody:
its reason is strict replay's, P1 to P6 in the same order. Real Chromium
against the badge page `test_pixel_diff` compares."""

from collections.abc import Iterator
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from aqa_core.compiled import PixelDiff, Target
from aqa_core.project import load_config
from aqa_core.spec import Spec
from aqa_runner import evaluation, ocr
from aqa_runner.browser_session import BrowserSession
from aqa_runner.evaluation import AssertionResult, Evaluation
from aqa_runner.evidence import Held, text_checked_screenshot
from aqa_runner.executor import RunSetup
from aqa_runner.locators import Resolved, Use
from aqa_runner.redaction import NO_SECRETS
from aqa_runner.screenshots import Screenshot

from packages.runner.tests.egress_fixtures import gate
from packages.runner.tests.executor_fixtures import (
    PAGES,
    App,
    Run,
    a_spec,
    compiled,
    run,
    serving_app,
)
from packages.runner.tests.screenshot_pages import RED_VALUE
from packages.runner.tests.secret_fixtures import secret_spec
from packages.runner.tests.test_pixel_diff import (
    AFTER,
    BLUE,
    PAGE,
    QUICK,
    RED_BINDING,
    SECRET_PAGE,
    SIZE,
    TARGETS,
    check,
    colours,
    committed,
    into_the_field,
    png,
    reds,
    refused_with,
)

type Kept = list[tuple[str, Screenshot]]


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[App]:
    monkeypatch.setitem(PAGES, "pixel", PAGE)
    with serving_app() as served:
        yield served


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch) -> Kept:
    """Have `run`'s replays take each `pixel_diff` check's crop as a first
    baseline, as explore's confirmation does, until the test ends: each crop
    handed over, with its check's ID."""
    crops: Kept = []

    def keep(compared: PixelDiff, crop: Screenshot) -> None:
        crops.append((compared.id, crop))

    monkeypatch.setattr(
        "packages.runner.tests.executor_fixtures.RunSetup",
        partial(RunSetup, first_crop=keep),
    )
    return crops


def captured(
    app: App, tmp_path: Path, state: str, after: dict[str, Any] = AFTER
) -> Run:
    """A replay of the badge's check then `after`, on the page in `state`."""
    return run(
        app,
        tmp_path,
        compiled([], targets=TARGETS, assertions=[check(), after]),
        config=QUICK,
        spec=a_spec(tmp_path, QUICK, start_url=f"/page/pixel?state={state}"),
    )


def images(done: Run) -> list[Path]:
    return [each for each in done.record.path.rglob("*") if each.suffix == ".png"]


def test_a_target_with_no_baseline_is_captured_and_its_crop_saved_nowhere(
    app: App, tmp_path: Path, kept: Kept
) -> None:
    done = captured(app, tmp_path, "clear")

    assert done.result.assertions == (
        AssertionResult("badge", "captured", locator_index=0),
        AssertionResult("after", "pass"),
    )
    assert done.result.outcome == "passed"
    [(name, crop)] = kept
    assert name == "badge"
    assert colours(crop.png) == ("PNG", SIZE, [(40 * 24, BLUE)])
    assert crop.redactor is done.record.redactor
    assert images(done) == []


def test_a_captured_check_passes_no_run_whose_other_check_fails(
    app: App, tmp_path: Path, kept: Kept
) -> None:
    after = AFTER | {"check": "url_matches", "pattern": "/elsewhere"}

    done = captured(app, tmp_path, "clear", after)

    assert [a.outcome for a in done.result.assertions] == ["captured", "failed"]
    assert done.result.outcome == "failed"
    assert len(kept) == 1


def test_a_target_no_locator_finds_is_drift_and_keeps_no_crop(
    app: App, tmp_path: Path, kept: Kept
) -> None:
    done = captured(app, tmp_path, "missing")

    first = done.result.assertions[0]
    assert (first.outcome, first.locator_index) == ("binding_unresolved", None)
    assert first.misses
    assert done.result.outcome == "failed"
    assert kept == []


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        ("hidden", "pixel_diff's target has no box to compare"),
        ("no-width", "pixel_diff's target has no box to compare"),
        ("below", "pixel_diff compares only a target wholly inside the viewport"),
    ],
)
def test_a_target_not_wholly_shown_keeps_no_crop(
    app: App, tmp_path: Path, kept: Kept, state: str, reason: str
) -> None:
    refused_with(captured(app, tmp_path, state), reason)
    assert kept == []


def test_a_target_in_a_frame_keeps_no_crop(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kept: Kept
) -> None:
    async def in_frame(session: BrowserSession, _target: Target, _use: Use) -> Resolved:
        [frame] = session.page.main_frame.child_frames
        element = await frame.query_selector("button")
        assert element is not None
        return Resolved(0, element)

    monkeypatch.setattr(BrowserSession, "resolve", in_frame)
    monkeypatch.setitem(PAGES, "pixel", '<iframe src="/page/form"></iframe>')

    done = captured(app, tmp_path, "clear")

    refused_with(done, "pixel_diff does not support elements inside frames")
    assert kept == []


def test_a_withheld_screenshot_keeps_no_crop(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kept: Kept
) -> None:
    async def withheld(_session: BrowserSession) -> Held:
        return "the image's text spells a bound value"

    monkeypatch.setattr(evaluation, "text_checked_screenshot", withheld)

    done = captured(app, tmp_path, "clear")

    refused_with(done, "pixel_diff's screenshot was withheld")
    assert kept == []


def test_a_target_that_moves_while_the_page_is_captured_keeps_no_crop(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kept: Kept
) -> None:
    async def moving(session: BrowserSession) -> Held:
        held = await text_checked_screenshot(session)
        await session.page.evaluate(
            "document.querySelector('#badge').style.left = '11px'"
        )
        return held

    monkeypatch.setattr(evaluation, "text_checked_screenshot", moving)

    done = captured(app, tmp_path, "clear")

    refused_with(done, "pixel_diff's target moved while the page was captured")
    assert kept == []


def test_a_screenshot_not_at_the_viewports_size_keeps_no_crop(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kept: Kept
) -> None:
    resolve = BrowserSession.resolve

    async def widening(session: BrowserSession, target: Target, use: Use) -> object:
        # The page stays 1280 px wide, and its capture too; the session now
        # says its viewport is 1281.
        session.settings = session.settings.model_copy(update={"viewport": (1281, 800)})
        return await resolve(session, target, use)

    monkeypatch.setattr(BrowserSession, "resolve", widening)

    done = captured(app, tmp_path, "clear")

    refused_with(
        done, "pixel_diff could not read the page's screenshot at the viewport's size"
    )
    assert kept == []


@pytest.mark.parametrize(
    ("step", "red"),
    [
        ({"action": "fill_secret", "secret": "RED"}, False),
        ({"action": "fill", "value": "Plain Unbound"}, True),
    ],
    ids=["the red test secret", "an unbound value"],
)
def test_a_crop_after_a_secret_is_filled_is_the_masked_render(
    app: App,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kept: Kept,
    *,
    step: dict[str, Any],
    red: bool,
) -> None:
    monkeypatch.setenv("AQA_SECRET_RED", RED_VALUE)
    monkeypatch.setitem(PAGES, "secret-field", SECRET_PAGE)
    spec: Spec = secret_spec(
        tmp_path,
        RED_BINDING,
        account="{ email: reader@example.test, password: { secret: RED } }",
        start_url="/page/secret-field",
    )
    field = {"semantic": "the secret field", "locators": [{"css": "#f"}]}

    done = run(
        app,
        tmp_path,
        compiled(
            into_the_field(step),
            targets=TARGETS | {"field": field},
            assertions=[check()],
        ),
        config=load_config(tmp_path / "qa" / "config.yaml"),
        spec=spec,
    )

    assert done.result.assertions == (
        AssertionResult("badge", "captured", locator_index=0),
    )
    [(_, crop)] = kept
    assert (reds(crop.png) > 0) is red


# The badge with the red test secret's value beside it, drawn by the app before
# any step fills it, where OCR reads nothing.
def beside(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, badge: dict[str, Any]
) -> Run:
    monkeypatch.setenv("AQA_SECRET_RED", RED_VALUE)
    monkeypatch.setitem(PAGES, "beside", f"{PAGE}<p>{RED_VALUE}</p>")
    monkeypatch.setattr(ocr, "spells_a_value", lambda _png, _redactor: False)
    spec = secret_spec(
        tmp_path,
        RED_BINDING,
        account="{ email: reader@example.test, password: { secret: RED } }",
        start_url="/page/beside?state=clear",
    )
    return run(
        app,
        tmp_path,
        compiled([], targets=TARGETS, assertions=[badge, AFTER]),
        config=load_config(tmp_path / "qa" / "config.yaml"),
        spec=spec,
    )


def test_a_page_whose_text_holds_a_bound_value_ocr_misreads_keeps_no_crop(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kept: Kept
) -> None:
    done = beside(app, tmp_path, monkeypatch, check())

    refused_with(done, "pixel_diff's screenshot was withheld")
    assert kept == []


# Strict replay compares the crop of the very same page with its baseline as it
# did, and saves nothing: the text is checked only where a baseline is made.
def test_strict_replay_still_compares_a_page_whose_text_holds_a_bound_value(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    committed(tmp_path, png(BLUE))
    monkeypatch.setattr(
        "packages.runner.tests.executor_fixtures.RunSetup",
        partial(RunSetup, spec_root=tmp_path),
    )

    done = beside(app, tmp_path, monkeypatch, check())

    assert [a.outcome for a in done.result.assertions] == ["pass", "pass"]


def test_an_evaluation_takes_first_crops_or_reads_baselines_never_both(
    tmp_path: Path,
) -> None:
    origin = "http://127.0.0.1:9"
    spec = a_spec(tmp_path, QUICK, start_url="/")
    captures = Evaluation(
        {},
        spec,
        origin,
        gate(allowed=(origin,)),
        1,
        NO_SECRETS,
        first_crop=lambda _check, _crop: None,
    )

    with pytest.raises(ValueError, match="takes first baselines reads none"):
        replace(captures, spec_root=tmp_path)
