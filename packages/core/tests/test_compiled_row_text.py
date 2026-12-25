"""A css scope by the words its row holds (ADR-0025's #434 amendment): the
field the compiled format reads, the targets the loader never lets have it, and
what a heal may not do with it."""

import json
import typing
from pathlib import Path
from typing import Any

import pytest
from aqa_core.compiled import Assertion, ByCss, CompiledScript
from aqa_core.heal_patch import heal_patch_problems
from aqa_core.project import SpecError, parse_compiled

from packages.core.tests.test_compiled import data_models_example, errors
from packages.core.tests.test_load_compiled import DECLARES_TEST_PASSWORD

# Runs of words no problem may quote, and a target no check of the example reads.
WORDS = ["classic hoodie", "in the sale"]
FREE = "sign_in"
SCOPED: dict[str, Any] = {
    "css": "button.icon",
    "scope": {"css": "li.line", "holds_text": WORDS},
}
DEEPER: dict[str, Any] = {
    "testid": "remove",
    "scope": {"testid": "actions", "scope": SCOPED["scope"]},
}


def example(**locators: list[dict[str, Any]]) -> dict[str, Any]:
    """DATA_MODEL §7's example, each target named here found by its `locators`."""
    data: dict[str, Any] = json.loads(data_models_example())
    for name, given in locators.items():
        data["targets"][name]["locators"] = given
    return data


def quoted(problems: list[str]) -> list[str]:
    """The runs of `WORDS` that `problems` quote."""
    return [run for run in WORDS if run in "".join(problems)]


def read(data: dict[str, Any]) -> CompiledScript:
    return parse_compiled(
        json.dumps(data), DECLARES_TEST_PASSWORD, source=Path("script.json")
    )


def refused(data: dict[str, Any]) -> list[str]:
    """The problems the loader gives `data`."""
    with pytest.raises(SpecError) as caught:
        read(data)
    return [each.removeprefix("script.json: ") for each in caught.value.problems]


@pytest.mark.parametrize(
    "words",
    [
        ["classic hoodie"],
        WORDS,
        ["a" * 100, "100 g", "Basilic"],
        [f"word {number}" for number in range(64)],
    ],
    ids=["one run", "two", "at a run's bound", "at the list's bound"],
)
def test_a_css_locator_may_hold_its_rows_words(words: list[str]) -> None:
    scope = {"css": "li.line", "holds_text": words}

    script = read(example(sign_in=[{"css": "button.icon", "scope": scope}]))

    [locator] = script.targets[FREE].locators
    assert locator.scope == ByCss(css="li.line", holds_text=tuple(words))
    assert locator.model_dump(mode="json", exclude_none=True)["scope"] == scope


def test_a_script_without_it_is_written_as_it_was() -> None:
    script = read(example())

    # In full too: a hash of the whole dump is how a benchmark's patch names
    # the script it is for, and one more key, null or not, would make it stale.
    assert "holds_text" not in script.model_dump_json()
    assert "holds_text" not in script.model_dump_json(exclude_none=True)
    assert script.schema_version == 1


def test_a_script_with_it_is_written_with_it_and_reads_back() -> None:
    script = read(example(sign_in=[SCOPED]))

    written = script.model_dump(mode="json")

    [locator] = written["targets"][FREE]["locators"]
    assert locator["scope"]["holds_text"] == WORDS
    assert "holds_text" not in locator
    assert read(written) == script


@pytest.mark.parametrize(
    ("locator", "kind"),
    [
        # One form in the file: a list, also of one run, and none of no run.
        ({"css": "li", "holds_text": "classic"}, "tuple_type"),
        ({"css": "li", "holds_text": []}, "value_error"),
        ({"css": "li", "holds_text": ["word"] * 65}, "too_long"),
        ({"css": "li", "holds_text": {"step": 2, "value": "x"}}, "tuple_type"),
        # Each run is held to its own rules, not only the first.
        ({"css": "li", "holds_text": ["classic", ""]}, "string_too_short"),
        ({"css": "li", "holds_text": ["classic", " \xa0"]}, "value_error"),
        ({"css": "li", "holds_text": ["classic", "wool  socks"]}, "value_error"),
        ({"css": "li", "holds_text": ["classic", " wool"]}, "value_error"),
        ({"css": "li", "holds_text": ["classic", "wo\xadol"]}, "value_error"),
        ({"css": "li", "holds_text": ["classic", "a" * 101]}, "string_too_long"),
        ({"css": "li", "holds_text": ["classic", 7]}, "string_type"),
        ({"role": "listitem", "holds_text": WORDS}, "extra_forbidden"),
        ({"label": "Line", "holds_text": WORDS}, "extra_forbidden"),
        ({"placeholder": "Line", "holds_text": WORDS}, "extra_forbidden"),
        ({"testid": "line", "holds_text": WORDS}, "extra_forbidden"),
    ],
)
def test_malformed_row_text_is_rejected(locator: dict[str, Any], kind: str) -> None:
    [(location, found, _)] = errors(
        example(sign_in=[{"css": "button.icon", "scope": locator}])
    )

    assert location[:4] == ("targets", FREE, "locators", 0)
    assert found == kind


# A replay looks for a row's css from its control outwards, by the DOM's own
# `closest`, which has no element for these to start at (#434).
@pytest.mark.parametrize(
    "css",
    [
        "> li.line",
        "+ li",
        "li.line, ~ li",
        "li:not(> b)",
        "li:is( > b)",
        ":scope > li",
        "li:has(:SCOPE > b)",
        # Valid css, but a comma in `:has()` is read as any other.
        "li:has(b, > i)",
        "/* one */ > li",
    ],
)
def test_a_rows_css_starts_at_the_row(css: str) -> None:
    [(location, found, message)] = errors(
        example(sign_in=[{"css": "b", "scope": {"css": css, "holds_text": WORDS}}])
    )

    assert location[:4] == ("targets", FREE, "locators", 0)
    assert found == "value_error"
    assert "a row's css names the row itself" in message
    assert "after a comma, one in :has() included" in message
    # Without a row's words it is found from the top, as before.
    read(example(sign_in=[{"css": "b", "scope": {"css": css}}]))


@pytest.mark.parametrize(
    "css",
    [
        "ul.lines > li",
        "li + li, li ~ li",
        "li:has(> button)",
        "li:is(:has(b), :has(> i))",
        "li:not(.sum):is(.line)",
        'li[title="> :scope"]',
        "li[class~=line]",
        r"li.\>x",
    ],
)
def test_a_rows_css_may_be_any_other_css(css: str) -> None:
    read(example(sign_in=[{"css": "b", "scope": {"css": css, "holds_text": WORDS}}]))


# Each check the format has that names a target, its own fields filled in.
CHECKS: dict[str, dict[str, Any]] = {
    "text_in_target": {"text": "Total"},
    "not_visible": {},
    "visible_unoccluded": {"min_size_px": [1, 1], "in_viewport": True},
    "contrast_min": {"min_ratio": 4.5},
    "pixel_diff": {
        "baseline": "checkout/line.png",
        "baseline_sha256": "sha256:" + "0" * 64,
        "max_diff_ratio": 0,
        "pixel_threshold": 0,
    },
    "model_verify": {},
}


def checking(name: str, target: str) -> dict[str, Any]:
    return {
        "id": "a7",
        "expect_index": 4,
        "check": name,
        "target": target,
        **CHECKS[name],
    }


def test_every_check_that_names_a_target_is_one_of_these() -> None:
    members = typing.get_args(typing.get_args(Assertion)[0])

    naming = [each for each in members if "target" in each.model_fields]

    names = [typing.get_args(each.model_fields["check"].annotation) for each in naming]
    assert sorted(name for [name] in names) == sorted(CHECKS)


@pytest.mark.parametrize("check", CHECKS)
@pytest.mark.parametrize(
    ("locator", "key"),
    [
        (SCOPED, "scope.holds_text"),
        (DEEPER, "scope.scope.holds_text"),
        ({"css": "li", "holds_text": WORDS, "scope": {"css": "ul"}}, "holds_text"),
    ],
    ids=["a scope", "a scope's scope", "the locator itself"],
)
def test_no_check_reads_a_target_found_by_its_rows_text(
    check: str, locator: dict[str, Any], key: str
) -> None:
    data = example(sign_in=[{"css": "#x", "scope": {"css": "ul"}}, locator])
    data["assertions"].append(checking(check, FREE))

    problems = refused(data)

    reads = "assertions[6] (a7) reads this target"
    assert problems == [
        f"targets.{FREE}.locators[1].{key}[{run}]: {reads}, and only a step's "
        "target may be found by its row's text"
        for run in (0, 1)
    ]
    assert quoted(problems) == []


def test_no_target_shares_a_text_checked_meaning_and_its_rows_text() -> None:
    # Another target of the meaning a4 checks the text of, which a step clicks.
    data = example()
    data["targets"]["a_line"] = {
        "semantic": data["targets"]["cart_items"]["semantic"],
        "locators": [SCOPED],
    }
    data["steps"][3]["target"] = "a_line"

    problems = refused(data)

    text = "targets.a_line.locators[0].scope.holds_text"
    checks = "assertions[3] (a4) checks the text of this target's meaning"
    assert problems == [
        f"{text}[{run}]: {checks}, so it isn't found by its row's text"
        for run in (0, 1)
    ]
    assert quoted(problems) == []


def test_a_target_may_share_a_meaning_no_check_reads_the_text_of() -> None:
    data = example()
    data["targets"]["a_line"] = {
        "semantic": data["targets"]["pay_button"]["semantic"],
        "locators": [SCOPED],
    }
    data["steps"][3]["target"] = "a_line"

    assert read(data).targets["a_line"].locators[0].scope == ByCss(
        css="li.line", holds_text=tuple(WORDS)
    )


HEALED = "a heal finds no element by its row's text"
KEPT = "a heal never changes the locators of a target found by its row's text"


@pytest.mark.parametrize(
    ("locator", "where"),
    [
        (SCOPED, "scope/holds_text"),
        (DEEPER, "scope/scope/holds_text"),
        ({"css": "li", "holds_text": WORDS}, "holds_text"),
    ],
    ids=["a scope", "a scope's scope", "the locator itself"],
)
def test_a_heal_writes_no_row_text(locator: dict[str, Any], where: str) -> None:
    committed = read(example())

    rebound = read(example(sign_in=[{"css": "#x"}, locator]))

    assert heal_patch_problems(committed, rebound) == [
        f"/targets/{FREE}/locators/1/{where}: {HEALED}"
    ]


def test_a_heal_adds_no_target_found_by_its_rows_text() -> None:
    data = example()
    data["targets"]["line"] = {"semantic": "a line's button", "locators": [SCOPED]}
    data["steps"].insert(
        3, {"seq": 10, "action": "click", "target": "line", "side_effect": False}
    )

    assert heal_patch_problems(read(example()), read(data)) == [
        f"/targets/line/locators/0/scope/holds_text: {HEALED}"
    ]


def holding(*words: str) -> dict[str, Any]:
    return {**SCOPED, "scope": {"css": "li.line", "holds_text": list(words)}}


@pytest.mark.parametrize(
    ("locators", "written"),
    [
        ([{"css": "button.icon"}], []),
        ([{"css": "#x"}], []),
        ([SCOPED, {"css": "#x"}], []),
        ([], []),
        *(
            ([other, {"css": "#y"}], [f"locators/0/scope/holds_text: {HEALED}"])
            for other in (
                holding("wool socks", WORDS[1]),
                holding(WORDS[0], "in the attic"),
                holding(WORDS[0]),
                holding(*WORDS, "wool socks"),
            )
        ),
    ],
    ids=[
        "its scope gone",
        "found another way",
        "one more",
        "one less",
        "other words",
        "other words later in the list",
        "a run less",
        "a run more",
    ],
)
def test_a_heal_keeps_a_row_targets_locators(
    locators: list[dict[str, Any]], written: list[str]
) -> None:
    committed = [SCOPED, {"css": "#y"}]
    healed = locators or committed[:1]

    assert heal_patch_problems(
        read(example(sign_in=committed)), read(example(sign_in=healed))
    ) == [
        f"/targets/{FREE}/locators: {KEPT}",
        *(f"/targets/{FREE}/{each}" for each in written),
    ]


def test_a_heal_of_another_target_leaves_a_row_target_as_it_is() -> None:
    committed = read(example(sign_in=[SCOPED]))

    healed = read(example(sign_in=[SCOPED], email_input=[{"css": "#mail"}]))

    assert heal_patch_problems(committed, healed) == []
