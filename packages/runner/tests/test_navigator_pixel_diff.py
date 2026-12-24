"""A `pixel_diff` check in an explore attempt (ADR-0024's #369 amendment):
binding it and `finish` take its target's crop as the confirmation will and
let it go, so the check is `captured`, never a pass, and the navigator reads
that its picture can be taken. `finish` compiles it with a placeholder
baseline, and refuses it, with the capture's own reason, when no crop can be
taken. Real Chromium against the executor's form page."""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from aqa_core.compiled import PixelDiff
from aqa_core.config import ProjectConfig
from aqa_core.coverage_plan import CoveragePlan
from aqa_runner import navigator_tools
from aqa_runner.evaluation import AssertionResult
from aqa_runner.navigator import (
    AssertCheck,
    Finish,
    check_states,
    navigator_prefix,
    navigator_request,
)
from aqa_runner.navigator_tools import Attempt, Finished
from aqa_runner.redaction import NO_SECRETS

from packages.runner.tests.executor_fixtures import PAGES, App, a_spec, serving_app
from packages.runner.tests.navigator_fixtures import SAVE, on_app, ref
from packages.runner.tests.test_navigator import turn
from packages.runner.tests.test_navigator_checks import BY

PICTURE = {"check": "pixel_diff", "target_meaning": SAVE}
ON_FORM = {"check": "url_matches", "pattern": "/page/"}
CAPTURED = (
    "captured: its picture can be taken, which is all this check needs before finish"
)
BELOW = '<button style="position:absolute;top:calc(100vh - 12px)">Save</button>'


def picturing(*checks: dict[str, str]) -> CoveragePlan:
    """A plan that checks the form's save button with `checks`."""
    return CoveragePlan.model_validate(
        {
            "expectations": [
                {
                    "expect_index": 0,
                    "subject": "the form's save button",
                    "claim": "looks as it did",
                    "checks": list(checks),
                }
            ],
            "requires": [],
        }
    )


@pytest.fixture
def app() -> Iterator[App]:
    with serving_app() as served:
        yield served


async def bound_and_finished(attempt: Attempt) -> tuple[str, Finished]:
    """What binding a1 to the page's save button said, and then `finish`."""
    said = await attempt.check(
        AssertCheck(check_id="a1", ref=ref(attempt, "button", "Save"))
    )
    if "a2" in attempt.checks:
        await attempt.check(AssertCheck(check_id="a2", ref=None))
    return said, await attempt.finish(Finish(steps=()), lambda: BY)


def test_a_pixel_diff_binds_by_its_picture_and_compiles_with_a_placeholder(
    app: App, tmp_path: Path
) -> None:
    config = ProjectConfig.model_validate({"pixel_diff": {"pixel_threshold": 3}})

    async def scenario(attempt: Attempt) -> tuple[str, Finished, Attempt]:
        return *await bound_and_finished(attempt), attempt

    said, finished, attempt = on_app(
        app, tmp_path, scenario, plan=picturing(PICTURE, ON_FORM), config=config
    )

    assert said == f"a1 is bound, and on this page it is {CAPTURED}"
    assert attempt.checks == {
        "a1": AssertionResult("a1", "captured", locator_index=0),
        "a2": AssertionResult("a2", "pass"),
    }
    assert finished.text == (
        "finish compiled the path: on this page each pixel_diff check's picture can "
        "be taken, and every other check passes"
    )
    assert finished.script is not None
    assert finished.script.assertions[0] == PixelDiff(
        id="a1",
        expect_index=0,
        check="pixel_diff",
        target="t1",
        baseline="replay/a1-000000000000.png",
        baseline_sha256="sha256:" + "0" * 64,
        max_diff_ratio=0,
        pixel_threshold=3,
    )
    assert [each for each in tmp_path.rglob("*") if each.suffix == ".png"] == []


def test_finish_refuses_a_pixel_diff_no_picture_was_taken_for(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(PAGES, "form", BELOW)
    refused = (
        "not_evaluated: pixel_diff compares only a target wholly inside the viewport"
    )

    said, finished = on_app(app, tmp_path, bound_and_finished, plan=picturing(PICTURE))

    assert said == f"a1 is bound, and on this page it is {refused}"
    assert finished == Finished(
        None,
        NO_SECRETS.redact(f"finish compiled nothing: on this page a1 is {refused}"),
    )


def test_finish_takes_a_captured_check_and_never_a_bound_one(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only explore's confirmation gives `bound` (#370): in an attempt it would
    # mean that nothing judged the check.
    async def bound(*_: object) -> tuple[AssertionResult, ...]:
        return (AssertionResult("a1", "bound", locator_index=0),)

    monkeypatch.setattr(navigator_tools, "evaluate_each", bound)

    _, finished = on_app(app, tmp_path, bound_and_finished, plan=picturing(PICTURE))

    assert finished == Finished(
        None, NO_SECRETS.redact("finish compiled nothing: on this page a1 is bound")
    )


def test_a_captured_checks_state_says_its_picture_is_all_it_needs(
    tmp_path: Path,
) -> None:
    plan = picturing(PICTURE)
    states = check_states(plan, {"a1": AssertionResult("a1", "captured")})
    prefix = navigator_prefix(
        a_spec(tmp_path, ProjectConfig(), start_url="/"), plan, {}, redactor=NO_SECRETS
    )

    sent = navigator_request(
        prefix, replace(turn(), checks=states), redactor=NO_SECRETS
    )

    assert states == {"a1": "captured"}
    assert (
        "<checks>\n"
        "a1: bound; its picture can be taken, which is all it needs before finish\n"
        "</checks>"
    ) in sent[2].content
