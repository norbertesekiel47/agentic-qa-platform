"""Compiling a `pixel_diff` check that exploring bound to its element
(ADR-0024's #369 amendment; DATA_MODEL §7, "Pixel diff"): it compiles with the
project's tolerances and a placeholder baseline, and `pinned_baselines` puts
the captured one in its place, or fails by name."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from aqa_core.compiled import CompiledScript, MadeOn, PixelDiff, Target
from aqa_core.compiler import (
    CompileError,
    ExploredPath,
    baseline_problems,
    compile_script,
    pinned_baselines,
)
from aqa_core.config import PixelDiffTolerances
from aqa_core.coverage_plan import CoveragePlan
from aqa_core.project import parse_compiled

from packages.core.tests.test_compiler import (
    ADD,
    ADD_TARGET,
    BOUND,
    BY,
    COUNT_TARGET,
    COUNTED,
    EXPECTATIONS,
    KEPT,
    PIXELS,
    PLAN,
    STEPS,
    demo,
    expectation,
    plan,
)

SHOWN = {"check": "text_visible", "text": "Demo"}
ADD_PIXELS = {"check": "pixel_diff", "target_meaning": ADD}
# The demo plan with two crops: the count's, a4, and the add button's, a6.
PICTURED = plan(
    EXPECTATIONS[0],
    expectation(1, COUNTED, PIXELS),
    expectation(2, SHOWN),
    expectation(3, ADD_PIXELS),
)
CROPPED: dict[str, Target | None] = {
    "a1": None,
    "a2": None,
    "a3": COUNT_TARGET,
    "a4": COUNT_TARGET,
    "a5": None,
    "a6": ADD_TARGET,
}
UNPINNED = "sha256:" + "0" * 64
COUNT_PIN = "sha256:" + "0123456789ab" + "c" * 52
ADD_PIN = "sha256:" + "fedcba987654" + "3" * 52
MADE_ON = MadeOn(os="Linux 6.8.0 x86_64", browser="chromium 153.0.8010.12")


def compiled(
    tmp_path: Path,
    *,
    planned: CoveragePlan = PICTURED,
    bound: dict[str, Target | None] = CROPPED,
    **tolerances: float,
) -> CompiledScript:
    """The demo path compiled for `planned`, with the project's
    `tolerances`."""
    spec, config = demo(tmp_path)
    chosen = PixelDiffTolerances.model_validate(tolerances)
    return compile_script(
        spec,
        config.model_copy(update={"pixel_diff": chosen}),
        planned,
        ExploredPath(STEPS, KEPT, bound),
        BY,
    )


def pictures(script: CompiledScript) -> list[PixelDiff]:
    return [each for each in script.assertions if isinstance(each, PixelDiff)]


def test_a_bound_pixel_diff_compiles_with_a_placeholder_baseline(
    tmp_path: Path,
) -> None:
    script = compiled(tmp_path)

    assert pictures(script) == [
        PixelDiff(
            id="a4",
            expect_index=1,
            check="pixel_diff",
            target="t6",
            baseline="demo/a4-000000000000.png",
            baseline_sha256=UNPINNED,
            max_diff_ratio=0,
            pixel_threshold=0,
        ),
        PixelDiff(
            id="a6",
            expect_index=3,
            check="pixel_diff",
            target="t5",
            baseline="demo/a6-000000000000.png",
            baseline_sha256=UNPINNED,
            max_diff_ratio=0,
            pixel_threshold=0,
        ),
    ]
    assert script.targets["t6"] == COUNT_TARGET
    assert script.coverage.expectations[1].assertions == ("a3", "a4")


@pytest.mark.parametrize(
    ("tolerances", "ratio", "threshold"),
    [
        ({}, 0, 0),
        ({"max_diff_ratio": 0.01}, 0.01, 0),
        ({"pixel_threshold": 3}, 0, 3),
        ({"max_diff_ratio": 0.01, "pixel_threshold": 3}, 0.01, 3),
    ],
    ids=["neither", "the ratio", "the threshold", "both"],
)
def test_a_pixel_diff_takes_the_projects_tolerances_and_the_defaults_for_the_rest(
    tmp_path: Path, tolerances: dict[str, Any], ratio: float, threshold: int
) -> None:
    script = compiled(tmp_path, **tolerances)

    assert [
        (each.max_diff_ratio, each.pixel_threshold) for each in pictures(script)
    ] == [(ratio, threshold)] * 2


@pytest.mark.parametrize(
    ("target", "problem"),
    [
        (None, "bound to no element, but it reads one"),
        (
            ADD_TARGET,
            'bound to a target of another meaning than "the banner\'s favorites count"',
        ),
        (
            COUNT_TARGET.model_copy(update={"contract": None}),
            "its target's subject contract isn't its meaning's",
        ),
    ],
    ids=["no element", "another meaning", "without its contract"],
)
def test_a_pixel_diff_bound_against_its_shape_fails_by_name(
    tmp_path: Path, target: Target | None, problem: str
) -> None:
    with pytest.raises(CompileError) as caught:
        compiled(tmp_path, bound=CROPPED | {"a4": target})

    assert caught.value.problems == (f"a4 (expect[1], pixel_diff): {problem}",)


def test_a_spec_id_that_names_no_folder_fails_a_plan_with_a_pixel_diff_by_name(
    tmp_path: Path,
) -> None:
    named = (
        "spec 'héllo wörld': its ID names the folder that holds its pixel_diff "
        "baselines, so write it with ASCII letters, digits, ., _ or - and not "
        "starting with ."
    )
    planned = plan(*EXPECTATIONS[:3], expectation(3, ADD_PIXELS))
    spec, config = demo(tmp_path, subjects="")
    frontmatter = spec.frontmatter.model_copy(update={"id": "héllo wörld"})
    count = COUNT_TARGET.model_copy(update={"contract": None})
    bound = {check_id: each for check_id, each in BOUND.items() if check_id < "a6"}
    path = ExploredPath({}, (), bound | {"a3": count, "a6": ADD_TARGET})

    with pytest.raises(CompileError) as caught:
        compile_script(
            replace(spec, frontmatter=frontmatter), config, planned, path, BY
        )

    assert caught.value.problems == (named,)
    assert baseline_problems(planned, "héllo wörld") == (named,)


@pytest.mark.parametrize("spec_id", [".hidden", "a b", "a/b", "é", "..", "a\n"])
def test_baseline_problems_name_an_id_no_baseline_path_takes(spec_id: str) -> None:
    [problem] = baseline_problems(PICTURED, spec_id)

    assert problem.startswith(f"spec {spec_id!r}: its ID names the folder")


@pytest.mark.parametrize("spec_id", ["demo", "Demo_2.b-1", "-x", "_", "a..b"])
def test_an_id_a_baseline_path_takes_has_no_problem(spec_id: str) -> None:
    assert baseline_problems(PICTURED, spec_id) == ()


def test_a_plan_with_no_pixel_diff_takes_any_spec_id() -> None:
    assert baseline_problems(PLAN, "héllo wörld") == ()


def test_pinned_baselines_puts_each_captured_baseline_on_its_check(
    tmp_path: Path,
) -> None:
    script = compiled(tmp_path, pixel_threshold=3)

    pinned = pinned_baselines(script, {"a4": COUNT_PIN, "a6": ADD_PIN}, MADE_ON)

    count, add = pictures(script)
    found = {
        "a4": count.model_copy(
            update={
                "baseline": "demo/a4-0123456789ab.png",
                "baseline_sha256": COUNT_PIN,
                "made_on": MADE_ON,
            }
        ),
        "a6": add.model_copy(
            update={
                "baseline": "demo/a6-fedcba987654.png",
                "baseline_sha256": ADD_PIN,
                "made_on": MADE_ON,
            }
        ),
    }
    assert pinned == script.model_copy(
        update={
            "assertions": tuple(found.get(each.id, each) for each in script.assertions)
        }
    )
    _, config = demo(tmp_path / "loaded")
    text = pinned.model_dump_json(exclude_none=True)
    assert parse_compiled(text, config, source=Path("demo.json")) == pinned


def test_pinned_baselines_fails_naming_each_check_with_no_captured_baseline(
    tmp_path: Path,
) -> None:
    script = compiled(tmp_path)

    with pytest.raises(CompileError) as caught:
        pinned_baselines(script, {"a4": COUNT_PIN}, MADE_ON)
    assert caught.value.problems == (
        "a6 (expect[3], pixel_diff): no baseline was captured for it",
    )

    with pytest.raises(CompileError) as caught:
        pinned_baselines(script, {}, MADE_ON)
    assert caught.value.problems == (
        "a4 (expect[1], pixel_diff): no baseline was captured for it",
        "a6 (expect[3], pixel_diff): no baseline was captured for it",
    )


def test_a_script_with_no_pixel_diff_is_pinned_as_it_is(tmp_path: Path) -> None:
    script = compiled(tmp_path, planned=PLAN, bound=BOUND)

    assert pinned_baselines(script, {}, MADE_ON) == script


@pytest.mark.parametrize("field", ["os", "browser"])
def test_what_made_a_baseline_names_an_os_and_a_browser(field: str) -> None:
    both = {"os": "Linux 6.8.0 x86_64", "browser": "chromium 153.0.8010.12"}
    check = PixelDiff.model_validate(
        {
            "id": "a4",
            "expect_index": 1,
            "check": "pixel_diff",
            "target": "t1",
            "baseline": "demo/a4.png",
            "baseline_sha256": COUNT_PIN,
            "max_diff_ratio": 0,
            "pixel_threshold": 0,
            "made_on": both,
        }
    )

    assert check.made_on == MADE_ON
    for wrong in (both | {field: ""}, {k: v for k, v in both.items() if k != field}):
        with pytest.raises(ValueError, match=field):
            MadeOn.model_validate(wrong)
