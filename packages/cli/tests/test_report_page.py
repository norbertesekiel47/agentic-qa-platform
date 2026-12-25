"""What `aqa report` shows of a run (UX_SPEC §3.5; API.md §7; #249), from real
runs on #240's drift pages: one report per outcome it pins, and what a damaged or
hostile record shows instead. A record is untrusted input, so each test edits a
copy of a real one as a person could. `test_report_browser.py` holds what a
browser does with the page."""

import difflib
import json
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path
from typing import Any, Final

import pytest
from aqa_core.compiled import CompiledScript
from aqa_core.heal_patch import proposal_id
from aqa_runner.heal_proposal import diff
from aqa_runner.publication import published_text

from packages.cli.tests.report_fixtures import (
    GOAL,
    IN_SIGHT,
    LOOKED_AT,
    MISCITED,
    RATIONALES,
    Element,
    Ran,
    copied,
    having,
    healed,
    looked_at,
    replayed,
    replayed_with_a_secret,
    reported,
    tagged,
    tree,
    unhealed,
)
from packages.runner.tests.drift_fixtures import (
    BUTTON,
    DETAILS,
    DISMISSED_PATCH,
    IN_VIEW,
    NO_THANKS,
    SHIPPING,
    dismissed,
    page,
)

PRIVATE = (
    "Private. This report is part of the private run record under .aqa/runs/ and "
    "may hold page text"
)
NOT_ONE = "The proposal isn't one aqa run writes, so no diff is shown."
# What a link planted in a record leads to: none of it may reach the page.
OUTSIDE = "outside-the-record-4u49"
TOGGLE = '{"role": "button", "name": "Show details"}'
# The navigation every run starts with, as its timeline entry reads.
STEP_0 = (
    'Step 0 ✓ passed Action: {"action": "navigate", "url": "/page/order"} '
    "Target: none Locator: none"
)


@pytest.fixture(scope="module")
def passed(tmp_path_factory: pytest.TempPathFactory) -> Ran:
    return replayed(
        tmp_path_factory.mktemp("passed") / "qa", page("order"), DETAILS, SHIPPING
    )


@pytest.fixture(scope="module")
def inconclusive(tmp_path_factory: pytest.TempPathFactory) -> Ran:
    return replayed(
        tmp_path_factory.mktemp("inconclusive") / "qa", page("moved"), DETAILS, SHIPPING
    )


@pytest.fixture(scope="module")
def violated(tmp_path_factory: pytest.TempPathFactory) -> Ran:
    return replayed(
        tmp_path_factory.mktemp("violated") / "qa", page("modal"), BUTTON, IN_VIEW
    )


@pytest.fixture(scope="module")
def drift(tmp_path_factory: pytest.TempPathFactory) -> Ran:
    return healed(tmp_path_factory.mktemp("drift") / "qa")


@pytest.fixture(scope="module")
def withheld(tmp_path_factory: pytest.TempPathFactory) -> Ran:
    return replayed_with_a_secret(
        tmp_path_factory.mktemp("withheld") / "qa", DETAILS, SHIPPING
    )


@pytest.fixture(scope="module")
def gave_up(tmp_path_factory: pytest.TempPathFactory) -> Ran:
    return unhealed(tmp_path_factory.mktemp("gave-up") / "qa")


@pytest.fixture(scope="module")
def verified(tmp_path_factory: pytest.TempPathFactory) -> Ran:
    return looked_at(tmp_path_factory.mktemp("verified") / "qa")


def report_of(
    ran: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    edit: Callable[[Ran], object] | None = None,
) -> tuple[str, Element]:
    """`aqa report` of a copy of `ran`'s record, edited by `edit` first: the page,
    as written and as a tree. The command exits 0 and says where it wrote it."""
    copy = copied(ran, tmp_path)
    if edit is not None:
        edit(copy)
    result = reported(copy, monkeypatch)
    written = copy.record / "report.html"
    assert result.exit_code == 0, result.output
    assert result.stdout == f"report {copy.record.name}: {written}\n"
    assert result.stderr == ""
    html = written.read_text()
    return html, tree(html)


def facts(page_tree: Element) -> dict[str, str]:
    """The header's facts, by name."""
    terms = page_tree.all(tagged("dt"))
    values = page_tree.all(tagged("dd"))
    return {term.text: value.text for term, value in zip(terms, values, strict=True)}


def steps(page_tree: Element) -> list[str]:
    """Each timeline entry's text."""
    return [entry.text for entry in page_tree.all(having("role", "option"))]


def panel(page_tree: Element) -> str:
    return page_tree.one(having("aria-labelledby", "verdict-title")).text


def block(page_tree: Element, tab: str, step: int) -> Element:
    """What tab `tab` shows for the timeline's entry `step`."""
    shown = page_tree.one(having("id", f"panel-{tab}"))
    return shown.one(having("data-step", str(step)))


def assert_header(
    page_tree: Element, ran: Ran, chip: str, mode: str, models: str
) -> None:
    assert page_tree.one(tagged("h1")).text == GOAL
    found = facts(page_tree)
    assert found["Verdict"] == chip
    assert found["Mode"].startswith(f"{mode} ")
    assert found["Duration"] == ran.seconds
    assert found["Cost"] == ran.cost
    assert found["Model config"] == models
    assert PRIVATE in page_tree.text


def test_a_passed_replay_shows_what_passed(
    passed: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    html, shown = report_of(passed, tmp_path, monkeypatch)

    assert_header(
        shown, passed, "✓ passed", "strict", "none: strict replay calls no model"
    )
    assert steps(shown) == [
        STEP_0,
        (
            'Step 1 ✓ passed Action: {"action": "click", "target": "toggle"} '
            "Target: toggle, the button that shows the order's details "
            f"Locator: {TOGGLE}"
        ),
    ]
    assert panel(shown) == (
        "Why aqa decided this Classification: ✓ passed What passed "
        f"a1: {SHIPPING} a2: {SHIPPING} console_errors: held js_exceptions: held "
        "http_5xx: held broken_images: held"
    )
    assert "intentional" not in html.lower()


def test_an_inconclusive_replay_shows_its_drift_and_misses(
    inconclusive: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    html, shown = report_of(inconclusive, tmp_path, monkeypatch)

    assert_header(
        shown,
        inconclusive,
        "? inconclusive",
        "strict",
        "none: strict replay calls no model",
    )
    reason = "drift: strict replay doesn't heal (not unanimous, no match)"
    assert steps(shown) == [
        STEP_0,
        (
            'Step 1 ? inconclusive Action: {"action": "click", "target": "toggle"} '
            "Target: toggle, the button that shows the order's details Locator: none "
            f"{reason} Misses: not unanimous, no match"
        ),
    ]
    assert (
        f"Verdicts that didn't pass Step 1 ? inconclusive {reason} Misses: not "
        "unanimous, no match Evidence: evidence/1/a11y_snapshot.yaml "
        "evidence/1/console_log.json evidence/1/network_log.json"
    ) in panel(shown)
    assert "intentional" not in html.lower()


def test_an_expectation_violated_replay_shows_its_finding_and_evidence(
    violated: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    html, shown = report_of(violated, tmp_path, monkeypatch)

    assert_header(
        shown,
        violated,
        "✗ expectation violated",
        "strict",
        "none: strict replay calls no model",
    )
    assert steps(shown) == [
        STEP_0,
    ]
    assert panel(shown) == (
        "Why aqa decided this Classification: ✗ expectation violated "
        "Verdicts that didn't pass Assertion a1 ✗ expectation violated "
        f"Finding: visual {IN_VIEW} Evidence: evidence/0/a11y_snapshot.yaml "
        "evidence/0/console_log.json evidence/0/network_log.json"
    )
    assert "intentional" not in html.lower()


def locator_lines(text: str) -> range:
    """The lines of the published compiled file `text` that hold the toggle's
    locators, their brackets aside."""
    lines = text.splitlines()
    start = lines.index('      "locators": [', lines.index('    "toggle": {'))
    end = lines.index("      ]", start)
    return range(start + 1, end)


# A role's model as `aqa run`'s default config resolves it (TECH_STACK §3).
SONNET = "anthropic claude-sonnet-5-5, effort the provider's default, fallback none"


def test_a_run_that_healed_shows_its_classification_binding_and_diff(
    drift: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    html, shown = report_of(drift, tmp_path, monkeypatch)

    assert_header(
        shown,
        drift,
        "⇄ heal proposed: UI drift, expectations hold",
        "run",
        f"healer: {SONNET}; vision_fallback: {SONNET}",
    )
    assert steps(shown) == [
        STEP_0,
        (
            'Step 1 ⇄ UI drift, expectations hold Action: {"action": "click", '
            '"target": "toggle"} Target: toggle, the button that shows the order\'s '
            f"details Locator: {TOGGLE}"
        ),
    ]
    proposal = drift.replay_json()["heal_proposal"]
    said = panel(shown)
    assert "Classification: ⇄ UI drift, expectations hold" in said
    assert (
        f"Assertions that passed after the repair a1: {SHIPPING} a2: {SHIPPING}" in said
    )
    assert (
        'What the healer bound Step 1: bound to button "Show details", the page\'s '
        "own role and name; confidence 0.9 (model-reported, uncalibrated)"
    ) in said
    assert f"Heal proposal {proposal['id']}" in said
    shown_diff = shown.one(having("class", "diff")).raw_text.split("\n")
    assert shown_diff == drift.diff
    assert said.endswith(
        f"To accept it, run aqa heal apply {proposal['id']} in this project: it "
        "writes the proposal to the compiled script and commits nothing, so review "
        "git diff, then commit it."
    )
    # The evidence says which step it shows: the drifted one, as the page opens.
    # A live region, so a screen reader hears the selection move.
    labels = shown.one(having("aria-live", "polite")).all(having("class", "for-step"))
    assert [(label.text, "hidden" in label.attrs) for label in labels] == [
        ("Evidence of step 0 ✓ passed", True),
        ("Evidence of step 1 ⇄ UI drift, expectations hold", False),
    ]
    assert "intentional" not in html.lower()


def test_the_heal_diff_touches_only_the_rebound_locators(
    drift: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(drift, tmp_path, monkeypatch)

    kept = json.loads((drift.record / "run.json").read_text())
    recorded = CompiledScript.model_validate_json(json.dumps(kept["script"]))
    patched = kept["script"]
    [change] = drift.replay_json()["heal_proposal"]["patch"]
    patched["targets"]["toggle"]["locators"] = change["value"]
    after = CompiledScript.model_validate_json(json.dumps(patched))
    before_text, after_text = published_text(recorded), published_text(after)
    shown_diff = shown.one(having("class", "diff")).raw_text.split("\n")
    assert shown_diff == diff("order", recorded, after)
    changed = difflib.SequenceMatcher(
        None, before_text.splitlines(), after_text.splitlines()
    ).get_opcodes()
    for tag, i1, i2, j1, j2 in changed:
        if tag != "equal":
            assert set(range(i1, i2)) <= set(locator_lines(before_text))
            assert set(range(j1, j2)) <= set(locator_lines(after_text))


def with_patch(
    patch: list[dict[str, Any]], *, same_id: bool = False
) -> Callable[[Ran], object]:
    """An edit that gives the record's proposal `patch`, with the id of its new
    content unless `same_id`, so only the validator can refuse it."""

    def edit(ran: Ran) -> None:
        def changed(document: dict[str, Any]) -> None:
            held = document["heal_proposal"]
            held["patch"] = patch
            if not same_id:
                held["id"] = proposal_id("order", held["base"]["blob_sha"], patch)

        ran.edit_replay_json(changed)

    return edit


def test_a_proposal_that_adds_a_target_and_a_click_on_it_shows_its_diff(
    drift: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The patch a run that dismissed the modal proposes (#325), with the id of
    its content: the validator allows it, so the diff shows it."""
    _, shown = report_of(drift, tmp_path, monkeypatch, with_patch(DISMISSED_PATCH))

    kept = json.loads((drift.record / "run.json").read_text())
    recorded = CompiledScript.model_validate_json(json.dumps(kept["script"]))
    shown_diff = shown.one(having("class", "diff")).raw_text.split("\n")
    assert shown_diff == diff("order", recorded, dismissed(recorded))
    added = [line for line in shown_diff if line.startswith("+")]
    assert any('"no_thanks"' in line for line in added)
    assert any('"seq": 2' in line for line in added)
    blob = drift.replay_json()["heal_proposal"]["base"]["blob_sha"]
    proposal = proposal_id("order", blob, DISMISSED_PATCH)
    assert f"To accept it, run aqa heal apply {proposal} in this project" in panel(
        shown
    )


def another_id(ran: Ran) -> None:
    ran.edit_replay_json(lambda d: d["heal_proposal"].update(id="ah_000000000000"))


@pytest.mark.parametrize(
    "edit",
    [
        pytest.param(
            with_patch([{"op": "replace", "path": "/assertions/0/text", "value": "x"}]),
            id="an-assertion",
        ),
        pytest.param(
            with_patch(
                [{"op": "replace", "path": "/targets/toggle/semantic", "value": "x"}]
            ),
            id="a-meaning",
        ),
        pytest.param(
            with_patch(
                [
                    {
                        "op": "add",
                        "path": "/assertions/-",
                        "value": {
                            "id": "a9",
                            "expect_index": 0,
                            "check": "text_visible",
                            "text": "anything",
                        },
                    }
                ]
            ),
            id="an-added-assertion",
        ),
        pytest.param(
            with_patch(
                [{"op": "add", "path": "/targets/no_thanks", "value": NO_THANKS}]
            ),
            id="an-added-target-no-step-uses",
        ),
        pytest.param(
            with_patch(
                [
                    {
                        "op": "replace",
                        "path": "/targets/toggle/locators",
                        "value": [{"css": "#decoy"}],
                    }
                ],
                same_id=True,
            ),
            id="edited-under-its-id",
        ),
        pytest.param(another_id, id="another-id"),
        pytest.param(
            lambda ran: ran.edit_replay_json(
                lambda d: d["heal_proposal"].update(compiled="../../x.json")
            ),
            id="another-file",
        ),
        pytest.param(
            lambda ran: ran.edit_replay_json(
                lambda d: d.update(heal_proposal="ah_000000000000")
            ),
            id="not-a-proposal",
        ),
    ],
)
def test_a_proposal_aqa_run_doesnt_write_gets_no_diff(
    drift: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    edit: Callable[[Ran], object],
) -> None:
    _, shown = report_of(drift, tmp_path, monkeypatch, edit)

    assert shown.all(having("class", "diff")) == []
    assert NOT_ONE in panel(shown)
    # `heal apply` would refuse it, so nothing says to apply it.
    assert "aqa heal apply" not in panel(shown)


def assert_links_stay_in(record: Path, page_tree: Element) -> None:
    hrefs = [e.attrs["href"] or "" for e in page_tree.all(having("href"))]
    assert hrefs
    for href in hrefs:
        if href.startswith("#"):
            continue
        assert not href.startswith("/")
        assert ":" not in href
        target = record / href
        assert target.resolve().is_relative_to(record.resolve())
        assert target.is_file()
        parts = Path(href).parts
        assert not any(
            (record.joinpath(*parts[: n + 1])).is_symlink() for n in range(len(parts))
        )


@pytest.mark.parametrize(
    "outcome", ["passed", "inconclusive", "violated", "drift", "gave_up", "verified"]
)
def test_every_link_is_a_file_inside_the_record(
    outcome: str,
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: Ran = request.getfixturevalue(outcome)
    copy = copied(ran, tmp_path)
    result = reported(copy, monkeypatch)

    assert result.exit_code == 0, result.output
    shown = tree((copy.record / "report.html").read_text())
    if outcome != "passed":
        assert_links_stay_in(copy.record, shown)
    else:
        assert shown.all(having("href")) == []


def planted(ran: Ran, name: str) -> str:
    """A link at `name` in `ran`'s record, to a file outside it; its name."""
    outside = ran.root.parent / "outside.txt"
    outside.write_text(f"{OUTSIDE}\n")
    (ran.record / name).symlink_to(outside)
    return name


@pytest.mark.parametrize(
    "path",
    ["javascript:alert(1)", "/etc/passwd", "../../x", "evidence/1/../../x", "link"],
)
@pytest.mark.parametrize("field", ["evidence", "repair"])
def test_a_path_outside_the_record_gets_no_link(
    drift: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    field: str,
) -> None:
    def edit(ran: Ran) -> None:
        given = path
        if path == "link" and field == "evidence":
            (ran.record / "evidence" / "9").symlink_to(ran.record / "evidence" / "1")
            given = "evidence/9"
        elif path == "link":
            given = planted(ran, "repairs/7.json")

        def changed(document: dict[str, Any]) -> None:
            [step] = [v for v in document["verdicts"] if v.get("step") == 1]
            if field == "evidence":
                step["evidence"]["path"] = given
            else:
                step["heal"]["repair"] = given

        ran.edit_replay_json(changed)

    html, shown = report_of(drift, tmp_path, monkeypatch, edit)

    [step] = shown.one(having("aria-labelledby", "verdict-title")).all(tagged("li"))[:1]
    assert "evidence not found" in step.text
    hrefs = [e.attrs["href"] for e in shown.all(having("href"))]
    assert path not in hrefs
    if field == "evidence":
        assert not any((h or "").startswith("evidence/1/") for h in hrefs)
    else:
        assert "repairs/1.json" not in hrefs
    assert OUTSIDE not in html
    assert_links_stay_in(tmp_path / "qa" / ".aqa" / "runs" / drift.record.name, shown)


def deleted(name: str) -> Callable[[Ran], object]:
    return lambda ran: (ran.record / name).unlink()


def garbage(name: str) -> Callable[[Ran], object]:
    return lambda ran: (ran.record / name).write_bytes(b"\xff\xfe\x00{not json")


def linked(name: str) -> Callable[[Ran], object]:
    def edit(ran: Ran) -> None:
        (ran.record / name).unlink()
        planted(ran, name)

    return edit


def ways(name: str) -> list[Any]:
    return [
        pytest.param(deleted(name), id=f"{name}-deleted"),
        pytest.param(garbage(name), id=f"{name}-garbage"),
        pytest.param(linked(name), id=f"{name}-linked"),
    ]


@pytest.mark.parametrize(
    ("roles", "shown"),
    [
        pytest.param(["healer"], f"healer: {SONNET}", id="tree_only"),
        pytest.param(
            ["vision_fallback"], f"vision_fallback: {SONNET}", id="vision_only"
        ),
    ],
)
def test_the_model_config_shows_each_model_the_run_may_call(
    drift: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    roles: list[str],
    shown: str,
) -> None:
    """A run's `models` names the roles its `heal.perception` may call
    (ADR-0002's #315 amendment): the healer's alone under `tree_only`, as a
    record made before #315 does, and the vision fallback's alone under
    `vision_only`. The page shows each it names."""

    def named(ran: Ran) -> None:
        run_json = ran.record / "run.json"
        kept = json.loads(run_json.read_text())
        kept["models"] = {role: kept["models"][role] for role in roles}
        run_json.write_text(json.dumps(kept))

    _, page_tree = report_of(drift, tmp_path, monkeypatch, named)

    assert facts(page_tree)["Model config"] == shown


@pytest.mark.parametrize("edit", ways("run.json"))
def test_without_a_usable_run_json_its_fields_are_not_recorded(
    drift: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    edit: Callable[[Ran], object],
) -> None:
    html, shown = report_of(drift, tmp_path, monkeypatch, edit)

    assert shown.one(tagged("h1")).text == "Goal: not recorded"
    found = facts(shown)
    assert (found["Duration"], found["Model config"]) == (
        "not recorded",
        "not recorded",
    )
    assert found["Cost"] == drift.cost
    assert "Expectations not recorded" in shown.text
    assert steps(shown)[1].endswith("Target: toggle Locator: not recorded")
    assert "The heal diff: not recorded." in panel(shown)
    # `heal apply` reads the proposal, not `run.json`, so it still applies.
    proposal = drift.replay_json()["heal_proposal"]["id"]
    assert f"To accept it, run aqa heal apply {proposal} in this project" in panel(
        shown
    )
    assert "a1: not recorded" in panel(shown)
    assert OUTSIDE not in html


@pytest.mark.parametrize("edit", ways("steps.jsonl"))
def test_without_a_usable_journal_actions_come_from_run_json(
    drift: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    edit: Callable[[Ran], object],
) -> None:
    html, shown = report_of(drift, tmp_path, monkeypatch, edit)

    first, second = steps(shown)
    assert first == "Step 0 ✓ passed Action: not recorded Target: none Locator: none"
    assert second.startswith(
        'Step 1 ⇄ UI drift, expectations hold Action: {"action": "click", '
        '"target": "toggle"} Target: toggle'
    )
    assert OUTSIDE not in html


def costing(cost_usd: str) -> Callable[[Ran], object]:
    """An edit that gives the record's one cost line `cost_usd`, which a
    `CostRecord` still reads."""

    def edit(ran: Ran) -> None:
        [line] = (ran.record / "costs.jsonl").read_text().splitlines()
        call = json.loads(line) | {"cost_usd": cost_usd}
        (ran.record / "costs.jsonl").write_text(json.dumps(call) + "\n")

    return edit


@pytest.mark.parametrize(
    ("edit", "cost"),
    [
        (deleted("costs.jsonl"), "$0"),
        (garbage("costs.jsonl"), "couldn't be read"),
        (linked("costs.jsonl"), "couldn't be read"),
        (
            lambda ran: (ran.record / "costs.jsonl").write_text("{}\n"),
            "couldn't be read",
        ),
        # A finite Decimal, which no sum in the default context can hold.
        (costing("1e999999999"), "couldn't be read"),
    ],
    ids=["deleted", "garbage", "linked", "not-a-cost-record", "past-any-sum"],
)
def test_a_cost_record_that_cant_be_read_says_so(
    drift: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    edit: Callable[[Ran], object],
    cost: str,
) -> None:
    html, shown = report_of(drift, tmp_path, monkeypatch, edit)

    assert facts(shown)["Cost"] == cost
    assert OUTSIDE not in html


@dataclass(frozen=True)
class Shown:
    """An evidence file, its tab, and what the tab shows without it and with
    one that can't be read."""

    name: str
    tab: str
    absent: str
    broken: str


@pytest.mark.parametrize(
    "shown",
    [
        Shown(
            "evidence/1/a11y_snapshot.yaml",
            "a11y",
            "Not recorded for this step.",
            "The snapshot couldn't be read.",
        ),
        Shown(
            "evidence/1/console_log.json",
            "console",
            "No console messages.",
            "The console log couldn't be read.",
        ),
        Shown(
            "evidence/1/network_log.json",
            "network",
            "No requests.",
            "The network log couldn't be read.",
        ),
    ],
    ids=["snapshot", "console", "network"],
)
@pytest.mark.parametrize("way", ["deleted", "garbage", "linked"])
def test_evidence_that_cant_be_read_gives_its_tab_a_fixed_state(
    drift: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    shown: Shown,
    way: str,
) -> None:
    edit = {"deleted": deleted, "garbage": garbage, "linked": linked}[way](shown.name)

    html, page_tree = report_of(drift, tmp_path, monkeypatch, edit)

    expected = shown.absent if way == "deleted" else shown.broken
    assert block(page_tree, shown.tab, 1).text == expected
    assert OUTSIDE not in html


@pytest.mark.parametrize(
    ("way", "said"),
    [
        ("deleted", ("not recorded", "evidence not found")),
        ("garbage", ("couldn't be read", "repairs/1.json")),
        ("linked", ("couldn't be read", "evidence not found")),
    ],
)
def test_a_repair_that_cant_be_read_shows_no_locator(
    drift: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    way: str,
    said: tuple[str, str],
) -> None:
    edit = {"deleted": deleted, "garbage": garbage, "linked": linked}[way]
    locator, link = said

    html, shown = report_of(drift, tmp_path, monkeypatch, edit("repairs/1.json"))

    assert steps(shown)[1].endswith(f"Locator: {locator}")
    assert link in panel(shown)
    assert OUTSIDE not in html


def test_an_outcome_outside_the_four_is_errored_with_its_reasons(
    passed: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def blocked(ran: Ran) -> None:
        ran.edit_replay_json(
            lambda d: d.update(
                outcome="egress_blocked",
                exit_code=6,
                error_code="egress_blocked",
                reasons=["the page asked for a host it may not reach", 7],
                verdicts=[],
            )
        )

    _, shown = report_of(passed, tmp_path, monkeypatch, blocked)

    assert facts(shown)["Verdict"] == "⊘ errored egress_blocked"
    assert panel(shown) == (
        "Why aqa decided this Classification: ⊘ errored egress_blocked "
        "The run ended egress_blocked. the page asked for a host it may not reach "
        "a reason that couldn't be read"
    )
    assert "No step has a verdict in this record." in shown.text


def test_malformed_verdicts_get_a_fixed_state_and_the_rest_render(
    drift: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(ran: Ran) -> None:
        def changed(document: dict[str, Any]) -> None:
            step = document["verdicts"][1]
            step |= {
                "verdict": "won",
                "reason": 7,
                "misses": "no match",
                "locator_index": -1,
                "heal": {"repair": None, "model_reported": "high"},
            }
            document["verdicts"].insert(0, "not a verdict")
            document["verdicts"].append({"step": 2, "locator_index": 99})

        ran.edit_replay_json(changed)

    _, shown = report_of(drift, tmp_path, monkeypatch, broken)

    entries = steps(shown)
    assert len(entries) == 3
    assert entries[1].startswith("Step 1 ⊘ verdict couldn't be read")
    assert entries[1].endswith("Locator: none")
    assert entries[2] == (
        "Step 2 ⊘ verdict couldn't be read Action: not recorded Target: none "
        "Locator: none"
    )
    assert "An entry that couldn't be read" in panel(shown)
    assert block(shown, "reasoning", 1).text == (
        "The heal bound no element for this step. Confidence: no confidence "
        "reported No rationale reported."
    )


def test_each_tab_shows_the_selected_steps_evidence(
    drift: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def louder(ran: Ran) -> None:
        network = ran.record / "evidence" / "0" / "network_log.json"
        log = json.loads(network.read_text())
        log["entries"].append(
            {"method": "POST", "url": "http://127.0.0.1:9/save", "status": 503}
        )
        log["entries"].append("not an entry")
        log["total"] = 5
        network.write_text(json.dumps(log))
        console = ran.record / "evidence" / "0" / "console_log.json"
        console.write_text(
            json.dumps(
                {
                    "entries": [{"type": "error", "text": "the save failed"}, 7],
                    "total": 2,
                }
            )
        )

    _, shown = report_of(drift, tmp_path, monkeypatch, louder)

    assert 'button "Show details"' in block(shown, "a11y", 1).text
    assert block(shown, "a11y", 1).one(tagged("pre")).attrs["tabindex"] == "0"
    requests = block(shown, "network", 0).text
    assert "Showing the first 3 of 5 requests" in requests
    assert "GET http://127.0.0.1:" in requests
    assert "/page/order · status 200" in requests
    assert "POST http://127.0.0.1:9/save · status 503 ! server error (5xx)" in requests
    assert "This entry couldn't be read." in requests
    assert block(shown, "network", 1).text == "No requests."
    assert block(shown, "console", 0).text == (
        "The page's console messages during this step, in its own words error the "
        "save failed This entry couldn't be read."
    )
    assert block(shown, "console", 1).text == "No console messages."
    assert block(shown, "reasoning", 0).text == "No model ran for this step."
    assert block(shown, "reasoning", 1).text == (
        'Bound to button "Show details", the page\'s own role and name. '
        "Confidence: 0.9 (model-reported, uncalibrated) The model's rationale, in "
        "its own words (model-reported, uncalibrated) it fits"
    )


@pytest.mark.parametrize(
    "confidence",
    [10**400, "0.9", True, None],
    ids=["past-a-float", "text", "a-boolean", "null"],
)
def test_a_confidence_that_isnt_a_number_is_not_reported(
    drift: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    confidence: object,
) -> None:
    def edit(ran: Ran) -> None:
        ran.edit_replay_json(
            lambda d: d["verdicts"][1]["heal"]["model_reported"].update(
                confidence=confidence
            )
        )

    _, shown = report_of(drift, tmp_path, monkeypatch, edit)

    assert "Confidence: no confidence reported" in block(shown, "reasoning", 1).text
    assert "confidence no confidence reported" in panel(shown)


def test_a_strict_replay_says_no_model_ran(
    passed: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(passed, tmp_path, monkeypatch)

    assert block(shown, "reasoning", 0).text == "Strict replay calls no model."


def test_a_snapshot_left_empty_is_not_recorded(
    drift: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def emptied(ran: Ran) -> None:
        (ran.record / "evidence" / "1" / "a11y_snapshot.yaml").write_text("")
        (ran.record / "evidence" / "1" / "network_log.json").write_text("")

    _, shown = report_of(drift, tmp_path, monkeypatch, emptied)

    assert block(shown, "a11y", 1).text == "Not recorded for this step."
    assert block(shown, "network", 1).text == "No requests."


def test_a_run_binding_a_test_secret_shows_its_evidence_withheld(
    withheld: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert withheld.replay_json()["withheld"] is True

    html, shown = report_of(withheld, tmp_path, monkeypatch)

    requests = block(shown, "network", 0).text
    assert requests.startswith(
        "The URLs and methods were withheld, because the run bound a test secret."
    )
    assert "Status 200" in requests
    assert "/page/order" not in requests
    assert block(shown, "console", 0).text.startswith(
        "The console text was withheld, because the run bound a test secret."
    )
    assert "fake-api-token-for-49" not in html


# The Screenshot tab (#313): the screenshots #310 saves for step 1 of a run on the
# moved page, the page at its heal's first look and as the step left it.
HEAL_SHOT: Final = "heals/1/screenshot.png"
STEP_SHOT: Final = "evidence/1/screenshot.png"
FIRST_LOOK: Final = "The page at the heal's first look"
LEFT_IT: Final = "The page as the step left it"
SWIPE: Final = "Swipe between the heal's first look and the page as the step left it"
# What the tab says of step 1, the toggle's click, as its timeline entry does.
CLICKED: Final = (
    'Action: {"action": "click", "target": "toggle"} · Target: toggle, the button '
    "that shows the order's details"
)
ALT: Final = re.compile(
    r"Step [0-9]+: the page (at the heal's first look|as the step left it)"
)


def images(shown: Element) -> list[str | None]:
    return [image.attrs["src"] for image in shown.all(tagged("img"))]


def links(shown: Element) -> list[str | None]:
    return [link.attrs["href"] for link in shown.all(having("href"))]


def test_the_screenshot_tab_comes_first_and_accessibility_opens_selected(
    drift: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(drift, tmp_path, monkeypatch)

    tabs = shown.all(having("role", "tab"))
    assert [(tab.attrs["id"], tab.text) for tab in tabs] == [
        ("tab-screenshot", "Screenshot"),
        ("tab-a11y", "Accessibility"),
        ("tab-network", "Network"),
        ("tab-console", "Console"),
        ("tab-reasoning", "Agent reasoning"),
    ]
    assert [(tab.attrs["aria-selected"], tab.attrs["tabindex"]) for tab in tabs] == [
        ("false", "-1"),
        ("true", "0"),
        ("false", "-1"),
        ("false", "-1"),
        ("false", "-1"),
    ]
    panels = shown.all(having("role", "tabpanel"))
    assert [(each.attrs["id"], "hidden" in each.attrs) for each in panels] == [
        ("panel-screenshot", True),
        ("panel-a11y", False),
        ("panel-network", True),
        ("panel-console", True),
        ("panel-reasoning", True),
    ]
    blocks = shown.one(having("id", "panel-screenshot")).all(having("data-step"))
    assert [(each.attrs["data-step"], "hidden" in each.attrs) for each in blocks] == [
        ("0", True),
        ("1", False),
    ]


def test_a_heal_that_rebound_shows_its_first_look_alone(
    drift: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(drift, tmp_path, monkeypatch)

    found = block(shown, "screenshot", 1)
    assert images(found) == [HEAL_SHOT]
    assert links(found) == [HEAL_SHOT]
    assert [caption.text for caption in found.all(tagged("figcaption"))] == [FIRST_LOOK]
    assert found.all(tagged("input")) == []
    assert found.text == f"{CLICKED} {FIRST_LOOK} {HEAL_SHOT}"


def test_a_strict_replay_shows_the_page_as_the_step_left_it(
    inconclusive: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(inconclusive, tmp_path, monkeypatch)

    found = block(shown, "screenshot", 1)
    assert images(found) == [STEP_SHOT]
    assert links(found) == [STEP_SHOT]
    assert found.all(tagged("input")) == []
    assert found.text == f"{CLICKED} {LEFT_IT} {STEP_SHOT}"


def test_a_heal_that_gave_up_gets_a_swipe_between_its_two_images(
    gave_up: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(gave_up, tmp_path, monkeypatch)

    found = block(shown, "screenshot", 1)
    assert images(found) == [HEAL_SHOT, STEP_SHOT]
    [swipe] = found.all(tagged("input"))
    shape = ("type", "min", "max", "step", "value", "aria-valuetext")
    assert {name: swipe.attrs[name] for name in shape} == {
        "type": "range",
        "min": "0",
        "max": "100",
        "step": "1",
        "value": "50",
        "aria-valuetext": "50% heal's first look, 50% as the step left it",
    }
    [label] = found.all(tagged("label"))
    assert label.attrs["for"] == swipe.attrs["id"]
    assert label.text == SWIPE
    # Each image is a link too, so it is reached without the swipe.
    assert links(found) == [HEAL_SHOT, STEP_SHOT]
    assert found.text == (
        f"{CLICKED} Heal's first look As the step left it {SWIPE} {HEAL_SHOT} "
        f"{STEP_SHOT}"
    )
    # The verdict panel's links stay as they were.
    assert "screenshot.png" not in panel(shown)


def cited(side: str, value: object) -> Callable[[Ran], None]:
    """An edit that gives step 1's verdict, on `side` (its evidence or its
    heal), the screenshot `value`."""

    def edit(ran: Ran) -> None:
        def changed(document: dict[str, Any]) -> None:
            [step] = [v for v in document["verdicts"] if v.get("step") == 1]
            step["evidence" if side == "evidence" else "heal"]["screenshot"] = value

        ran.edit_replay_json(changed)

    return edit


def test_a_withheld_screenshot_shows_its_reason(
    inconclusive: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reason = "a DevTools call or the render failed"
    edit = cited("evidence", {"path": None, "withheld": reason})

    _, shown = report_of(inconclusive, tmp_path, monkeypatch, edit)

    found = block(shown, "screenshot", 1)
    assert images(found) == []
    assert found.text == f"{CLICKED} {LEFT_IT} Withheld: {reason}."


def test_a_withheld_first_look_leaves_the_steps_image_with_no_swipe(
    gave_up: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reason = "the page was off the run's allowed origins"
    edit = cited("heal", {"path": None, "withheld": reason})

    _, shown = report_of(gave_up, tmp_path, monkeypatch, edit)

    found = block(shown, "screenshot", 1)
    assert images(found) == [STEP_SHOT]
    assert found.all(tagged("input")) == []
    assert found.text == (
        f"{CLICKED} {FIRST_LOOK} Withheld: {reason}. {LEFT_IT} {STEP_SHOT}"
    )


@pytest.mark.parametrize(
    "outcome", ["passed", "inconclusive", "violated", "drift", "withheld", "gave_up"]
)
def test_a_step_with_no_screenshot_says_so(
    outcome: str,
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: Ran = request.getfixturevalue(outcome)

    _, shown = report_of(ran, tmp_path, monkeypatch)

    assert block(shown, "screenshot", 0).text == "Not recorded for this step."
    if outcome in ("passed", "withheld"):
        assert block(shown, "screenshot", 1).text == "Not recorded for this step."


# Each side's own folder in the gave-up run, and the other side's.
FOLDERS: Final = {
    "evidence": ("evidence/1", "heals/1"),
    "heal": ("heals/1", "evidence/1"),
}


def moved_out(ran: Ran, folder: str) -> None:
    """`folder` of `ran`'s record moved out of it, with a link to it left in its
    place."""
    outside = ran.root.parent / "outside-folder"
    shutil.move(ran.record / folder, outside)
    (ran.record / folder).symlink_to(outside, target_is_directory=True)


def wrongly(side: str, case: str) -> Callable[[Ran], None]:
    """An edit that leaves step 1's screenshot on `side` one the record doesn't
    hold, in the way `case` names."""
    own, other = FOLDERS[side]
    shot = f"{own}/screenshot.png"
    # Another step's folder: `evidence/0` or `heals/0`.
    another = f"{own.split('/')[0]}/0"
    paths = {
        "javascript": "javascript:alert(1)",
        "absolute": "/etc/passwd",
        "up": "../../x.png",
        "up-through-its-folder": f"{own}/../../x.png",
        "the-other-sides": f"{other}/screenshot.png",
        "another-steps": f"{another}/screenshot.png",
        "not-a-screenshot": f"{own}/a11y_snapshot.yaml",
    }
    values: dict[str, object] = {
        "both-set": {"path": shot, "withheld": "a DevTools call or the render failed"},
        "neither-set": {"path": None, "withheld": None},
        "a-path-not-text": {"path": 7, "withheld": None},
        "a-reason-not-text": {"path": None, "withheld": 7},
        "not-an-object": shot,
    }

    def edit(ran: Ran) -> None:
        record = ran.record
        if case in paths:
            # So each path it may cite in the record is a regular file.
            (record / another).mkdir(exist_ok=True)
            shutil.copy(record / shot, record / another / "screenshot.png")
            cited(side, {"path": paths[case], "withheld": None})(ran)
        elif case in values:
            cited(side, values[case])(ran)
        elif case == "deleted":
            (record / shot).unlink()
        elif case == "a-folder":
            (record / shot).unlink()
            (record / shot).mkdir()
        elif case == "linked":
            (record / shot).unlink()
            planted(ran, shot)
        else:
            moved_out(ran, own)

    return edit


@pytest.mark.parametrize(
    "case",
    [
        "javascript",
        "absolute",
        "up",
        "up-through-its-folder",
        "the-other-sides",
        "another-steps",
        "not-a-screenshot",
        "both-set",
        "neither-set",
        "a-path-not-text",
        "a-reason-not-text",
        "not-an-object",
        "deleted",
        "a-folder",
        "linked",
        "in-a-linked-folder",
    ],
)
@pytest.mark.parametrize("side", ["evidence", "heal"])
def test_a_screenshot_the_record_doesnt_hold_is_not_recorded(
    gave_up: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    side: str,
    case: str,
) -> None:
    html, shown = report_of(gave_up, tmp_path, monkeypatch, wrongly(side, case))

    found = block(shown, "screenshot", 1)
    assert found.all(tagged("input")) == []
    if side == "evidence":
        assert images(found) == [HEAL_SHOT]
        assert found.text == (
            f"{CLICKED} {FIRST_LOOK} {HEAL_SHOT} {LEFT_IT} not recorded"
        )
    else:
        assert images(found) == [STEP_SHOT]
        assert found.text == (
            f"{CLICKED} {FIRST_LOOK} not recorded {LEFT_IT} {STEP_SHOT}"
        )
    [gap] = found.all(having("class", "gap"))
    assert gap.text == "not recorded"
    assert OUTSIDE not in html
    assert_links_stay_in(tmp_path / "qa" / ".aqa" / "runs" / gave_up.record.name, shown)


@pytest.mark.parametrize("outcome", ["drift", "gave_up"])
def test_each_image_has_fixed_alt_text_and_a_description_of_its_step(
    outcome: str,
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: Ran = request.getfixturevalue(outcome)

    _, shown = report_of(ran, tmp_path, monkeypatch)

    found = block(shown, "screenshot", 1)
    alts = {
        image.attrs["src"]: image.attrs["alt"] for image in found.all(tagged("img"))
    }
    step_shot = {STEP_SHOT: "Step 1: the page as the step left it"}
    assert alts == {
        HEAL_SHOT: "Step 1: the page at the heal's first look",
        **(step_shot if outcome == "gave_up" else {}),
    }
    for image in shown.all(tagged("img")):
        assert ALT.fullmatch(image.attrs["alt"] or "")
        described = found.one(having("id", image.attrs["aria-describedby"]))
        assert described.text == CLICKED


def test_no_attribute_holds_the_records_text(
    gave_up: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mark = "said-by-the-record-4u49"

    def marked(ran: Ran) -> None:
        run_json = ran.record / "run.json"
        kept = json.loads(run_json.read_text())
        kept["script"]["targets"]["toggle"]["semantic"] = mark
        run_json.write_text(json.dumps(kept))

    _, shown = report_of(gave_up, tmp_path, monkeypatch, marked)

    [image, *_] = block(shown, "screenshot", 1).all(tagged("img"))
    described = shown.one(having("id", image.attrs["aria-describedby"]))
    assert described.text.endswith(f"Target: toggle, {mark}")
    every = shown.all(lambda _: True)
    assert all(mark not in (v or "") for each in every for v in each.attrs.values())


def test_the_screenshot_tab_never_says_before_or_after(
    gave_up: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(gave_up, tmp_path, monkeypatch)

    found = shown.one(having("id", "panel-screenshot"))
    said = [
        found.text,
        *(
            f"{n} {v or ''}"
            for each in found.all(lambda _: True)
            for n, v in each.attrs.items()
        ),
    ]
    assert all(re.search("before|after", each, re.IGNORECASE) is None for each in said)


def test_the_report_writes_no_image(
    gave_up: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = copied(gave_up, tmp_path)

    def pngs() -> list[tuple[str, bytes]]:
        return sorted(
            (str(png.relative_to(copy.record)), png.read_bytes())
            for png in copy.record.rglob("*.png")
        )

    held = pngs()
    result = reported(copy, monkeypatch)

    assert result.exit_code == 0, result.output
    assert pngs() == held
    assert [name for name, _ in held] == [STEP_SHOT, HEAL_SHOT]


# A verified replay (#395): its header, and the section that holds a card for each
# check for the verifier.
FOR_THE_CALLS: Final = (
    "for all the verifier's calls. The replay itself calls no model, so it costs "
    "nothing."
)


def test_a_verified_reports_header_says_what_the_mode_does_and_names_the_verifier(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    html, shown = report_of(verified, tmp_path, monkeypatch)

    header = shown.one(tagged("header"))
    assert facts(header) == {
        "Verdict": "✗ expectation violated",
        "Mode": "verified replays as strict does, and asks a model, the verifier, "
        "about the checks that need a look at the page",
        "Duration": verified.seconds,
        "Cost": f"verified $0.009 {FOR_THE_CALLS}",
        "Model config": f"verifier: {SONNET}",
    }
    [link] = header.all(tagged("a"))
    assert (link.attrs, link.text) == (
        {"href": "#verifier"},
        "the checks that need a look at the page",
    )
    assert "intentional" not in html.lower()


def test_a_strict_record_that_names_a_verifier_isnt_one_aqa_writes(
    passed: Ran, verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only a verified replay asks one, so a strict record's run.json that names
    # one is no more read than it was.
    def edited(ran: Ran) -> None:
        run_json = ran.record / "run.json"
        kept = json.loads(run_json.read_text())
        named = json.loads((verified.record / "run.json").read_text())["models"]
        run_json.write_text(json.dumps(kept | {"models": named}))

    _, shown = report_of(passed, tmp_path, monkeypatch, edited)

    assert facts(shown)["Model config"] == "not recorded"


def test_a_verified_reports_cost_is_the_figure_the_runs_line_gave(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(verified, tmp_path, monkeypatch)

    assert verified.cost == "verified $0.009"
    assert facts(shown)["Cost"] == f"{verified.cost} {FOR_THE_CALLS}"


def test_a_verified_reports_cost_is_never_added_up_from_the_cost_lines(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The record's one edited figure is the page's, and its cost lines, which
    # still add up to the run's, or are gone, change nothing.
    def edited(ran: Ran) -> None:
        ran.edit_replay_json(lambda d: d.update(verified_cost_usd="0.0420"))

    _, changed = report_of(verified, tmp_path / "edited", monkeypatch, edited)
    _, lineless = report_of(
        verified, tmp_path / "lineless", monkeypatch, deleted("costs.jsonl")
    )

    assert facts(changed)["Cost"] == f"verified $0.042 {FOR_THE_CALLS}"
    assert facts(lineless)["Cost"] == f"verified $0.009 {FOR_THE_CALLS}"


@pytest.mark.parametrize("nothing", ["0", "0.000", "-0"])
def test_a_verified_cost_of_nothing_reads_as_the_runs_line_gives_it(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, nothing: str
) -> None:
    def edited(ran: Ran) -> None:
        ran.edit_replay_json(lambda d: d.update(verified_cost_usd=nothing))

    _, shown = report_of(verified, tmp_path, monkeypatch, edited)

    assert facts(shown)["Cost"] == f"verified $0 {FOR_THE_CALLS}"


def without_a_cost(document: dict[str, Any]) -> None:
    del document["verified_cost_usd"]


@pytest.mark.parametrize(
    ("edit", "said"),
    [
        pytest.param(without_a_cost, "not recorded", id="absent"),
        *(
            pytest.param(
                lambda document, given=given: document.update(verified_cost_usd=given),
                "not recorded" if given is None else "couldn't be read",
                id=repr(given),
            )
            for given in (
                None,
                "-1",
                "NaN",
                "Infinity",
                "x",
                "",
                0.009,
                9,
                True,
                "1e999999999",
            )
        ),
    ],
)
def test_a_verified_cost_that_isnt_one_says_so_and_shows_no_figure(
    verified: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    edit: Callable[[dict[str, Any]], object],
    said: str,
) -> None:
    _, shown = report_of(
        verified, tmp_path, monkeypatch, lambda ran: ran.edit_replay_json(edit)
    )

    # Neither a `$` nor a number.
    assert facts(shown)["Cost"] == said


INTRO: Final = (
    "These checks need a look at the page, so they go to a model, the verifier, "
    "unless something stops them first. aqa gives each verdict: an answer counts only "
    "when it cites exactly the screenshot and the element aqa gave the verifier. What "
    "the verifier said is in a dashed box."
)
NONE_CHECKED: Final = "This run recorded no verdict on a check for the verifier."
SPENT: Final = "the verified budget ran out, so the verifier wasn't called"
OTHER_REFS: Final = (
    "the verifier's reply didn't cite exactly the screenshot and the target's "
    "element ref, so it decides nothing"
)


def section(page_tree: Element) -> str:
    """What the section that holds the checks for the verifier says, if any."""
    return " ".join(each.text for each in page_tree.all(having("id", "verifier")))


def cards(page_tree: Element) -> list[Element]:
    """The card of each verdict on a check for the verifier, in order."""
    return page_tree.all(having("class", "check"))


def checked(name: str, **fields: object) -> Callable[[Ran], object]:
    """An edit that gives `name`'s verdict `fields`."""

    def edit(ran: Ran) -> None:
        def changed(document: dict[str, Any]) -> None:
            [found] = [v for v in document["verdicts"] if v.get("assertion") == name]
            found |= fields

        ran.edit_replay_json(changed)

    return edit


def test_the_checks_for_the_verifier_come_after_the_verdict_panel(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(verified, tmp_path, monkeypatch)

    titles = [each.text for each in shown.one(tagged("main")).all(tagged("h2"))]
    assert titles == [
        "Steps",
        "Evidence for the selected step",
        "Why aqa decided this",
        "Checks for the verifier, a model",
    ]
    assert section(shown).startswith(f"Checks for the verifier, a model {INTRO}")


def test_each_check_for_the_verifier_has_a_card_with_aqas_verdict_first(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(verified, tmp_path, monkeypatch)

    # `a5` is a strict check, so it has none.
    starts = [
        f"a1 {LOOKED_AT[0]} aqa decided: ✗ expectation violated",
        f"a2 {LOOKED_AT[1]} aqa decided: ✓ passed",
        f"a3 {LOOKED_AT[2]} aqa decided: ? inconclusive Why: {OTHER_REFS}",
        f"a4 {LOOKED_AT[3]} aqa decided: ? inconclusive Why: {SPENT}",
    ]
    said = [each.text for each in cards(shown)]
    assert [
        each[: len(start)] for each, start in zip_longest(said, starts, fillvalue="")
    ] == starts
    assert [
        (each.attrs["id"], each.attrs["tabindex"], each.one(tagged("h3")).text)
        for each in cards(shown)
    ] == [(f"check-{n}", "-1", f"a{n} {text}") for n, text in enumerate(LOOKED_AT, 1)]


def test_a_checks_row_links_to_its_card(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `a1`, `a3` and `a4` are listed as not passed; in a run that passed, each is
    # listed under what passed. The strict `a5` gets no link.
    def all_passed(ran: Ran) -> None:
        def changed(document: dict[str, Any]) -> None:
            document["outcome"] = "passed"
            for verdict in document["verdicts"]:
                verdict["verdict"] = "pass"

        ran.edit_replay_json(changed)

    _, failed = report_of(verified, tmp_path / "failed", monkeypatch)
    _, passing = report_of(verified, tmp_path / "passed", monkeypatch, all_passed)

    def rows(page_tree: Element) -> dict[str, str]:
        """Each link in the panel to a card, by its text, and the row it is in."""
        shown = page_tree.one(having("aria-labelledby", "verdict-title"))
        return {
            f"{link.attrs['href']} {link.text}": row.text.partition(" See how")[0]
            for row in shown.all(tagged("li"))
            for link in row.all(tagged("a"))
            if (link.attrs["href"] or "").startswith("#")
        }

    assert {link: row[:12] for link, row in rows(failed).items()} == {
        "#check-1 See how check a1 was decided": "Assertion a1",
        "#check-3 See how check a3 was decided": "Assertion a3",
        "#check-4 See how check a4 was decided": "Assertion a4",
    }
    assert rows(passing) == {
        f"#check-{n} See how check a{n} was decided": f"a{n}: {text}"
        for n, text in enumerate(LOOKED_AT, 1)
    }
    assert f"a5: {IN_SIGHT} console_errors: held" in panel(passing)


def test_a_repeated_id_still_leads_to_its_own_card(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def repeated(ran: Ran) -> None:
        def changed(document: dict[str, Any]) -> None:
            [first] = [v for v in document["verdicts"] if v.get("assertion") == "a1"]
            document["verdicts"].append(first | {"reason": "the second a1"})

        ran.edit_replay_json(changed)

    _, shown = report_of(verified, tmp_path, monkeypatch, repeated)

    decided = shown.one(having("aria-labelledby", "verdict-title"))
    rows = [row for row in decided.all(tagged("li")) if "Assertion a1" in row.text]
    targets = [
        shown.one(having("id", (link.attrs["href"] or "").removeprefix("#")))
        for row in rows
        for link in row.all(tagged("a"))
        if (link.attrs["href"] or "").startswith("#")
    ]
    assert ["the second a1" in row.text for row in rows] == [False, True]
    assert ["the second a1" in card.text for card in targets] == [False, True]
    assert targets == [cards(shown)[0], cards(shown)[4]]


def only_strict_checks(ran: Ran) -> None:
    ran.edit_replay_json(
        lambda d: d.update(
            verdicts=[v for v in d["verdicts"] if v.get("assertion") in (None, "a5")]
        )
    )


def test_a_verified_run_with_no_check_for_the_verifier_says_so(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(verified, tmp_path, monkeypatch, only_strict_checks)

    assert section(shown) == f"Checks for the verifier, a model {NONE_CHECKED}"


@pytest.mark.parametrize("edit", ways("run.json"))
def test_without_a_usable_run_json_a_check_is_known_by_what_its_verdict_holds(
    verified: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    edit: Callable[[Ran], object],
) -> None:
    # `a2` keeps only the folder of its look, and `a3` only what its verifier
    # said. Nothing but the script says that `a4`, which the budget stopped, is
    # such a check, so it keeps its row and has no card.
    def edited(ran: Ran) -> None:
        edit(ran)
        checked("a2", verifier=None)(ran)
        checked("a3", evidence=None)(ran)

    html, shown = report_of(verified, tmp_path, monkeypatch, edited)

    assert [each.one(tagged("h3")).text for each in cards(shown)] == [
        "a1 not recorded",
        "a2 not recorded",
        "a3 not recorded",
    ]
    assert f"Assertion a4 ? inconclusive {SPENT}" in panel(shown)
    assert "See how check a4 was decided" not in shown.text
    assert OUTSIDE not in html


def test_only_an_assertions_verdict_is_a_check_for_the_verifier(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An edited step or invariant that holds a verifier's words, or cites a
    # check's folder, is no check: a step's folder is `evidence/<n>` alone.
    def edited(ran: Ran) -> None:
        def changed(document: dict[str, Any]) -> None:
            [first] = [v for v in document["verdicts"] if v.get("assertion") == "a1"]
            for verdict in document["verdicts"]:
                if "assertion" not in verdict:
                    verdict |= {
                        "verdict": "inconclusive",
                        "verifier": first["verifier"],
                        "evidence": first["evidence"],
                    }

        ran.edit_replay_json(changed)

    _, shown = report_of(verified, tmp_path, monkeypatch, edited)

    assert len(cards(shown)) == 4
    decided = shown.one(having("aria-labelledby", "verdict-title"))
    rows = [row.text for row in decided.all(tagged("li"))]
    others = [row for row in rows if not row.startswith("Assertion")]
    assert len(others) == 6
    assert all(row.endswith("evidence not found") for row in others)
    assert block(shown, "screenshot", 0).text.endswith("not recorded")


CAPTURED: Final = "The page as aqa captured it for this check"
NO_LOOK: Final = "No look at the page is recorded for this check."


def beside(card: Element) -> list[Element]:
    """The parts `card` lays side by side: the picture, then the verifier's."""
    return [
        part
        for both in card.all(having("class", "both"))
        for part in both.children
        if isinstance(part, Element)
    ]


def picture(card: Element) -> Element:
    """What `card` shows of the picture; an empty element for nothing."""
    return next(iter(beside(card)), Element("none", {}))


def a_look(index: int) -> str:
    return f"verified/assertion-{index}"


def evidence_of(folder: str) -> str:
    """The links a verdict that cites `folder` lists, as text."""
    names = ("a11y_snapshot.yaml", "console_log.json", "network_log.json")
    return f"Evidence: {' '.join(f'{folder}/{name}' for name in names)}"


def test_a_checks_card_shows_the_picture_and_links_its_folders_files(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A fail, a pass and an inconclusive: the picture is there whatever aqa decided.
    _, shown = report_of(verified, tmp_path, monkeypatch)

    looked = cards(shown)[:3]
    assert [picture(card).text for card in looked] == [
        f"{CAPTURED} {a_look(index)}/screenshot.png" for index in range(3)
    ]
    assert [images(card) for card in looked] == [
        [f"{a_look(index)}/screenshot.png"] for index in range(3)
    ]
    assert [links(card)[0] for card in looked] == [
        f"{a_look(index)}/screenshot.png" for index in range(3)
    ]
    assert [card.text.partition(" Evidence: ")[2] for card in looked] == [
        evidence_of(a_look(index)).removeprefix("Evidence: ") for index in range(3)
    ]
    for card in looked:
        [image] = card.all(tagged("img"))
        assert image.attrs["alt"] == CAPTURED
        described = card.one(having("id", image.attrs["aria-describedby"]))
        assert described.tag == "h3"


def test_a_check_with_no_look_never_shows_a_steps_picture(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The budget stopped `a4` before its look, so it cites the last step's folder,
    # which here holds that step's own picture.
    step_shot = "evidence/1/screenshot.png"

    def edited(ran: Ran) -> None:
        shutil.copy(ran.record / a_look(0) / "screenshot.png", ran.record / step_shot)
        cited_there = {"path": step_shot, "withheld": None}
        checked("a4", evidence={"path": "evidence/1", "screenshot": cited_there})(ran)

    _, shown = report_of(verified, tmp_path, monkeypatch, edited)

    card = cards(shown)[3]
    assert picture(card).text == NO_LOOK
    assert images(card) == []
    assert card.text.endswith(evidence_of("evidence/1"))
    assert step_shot not in links(card)


def test_a_withheld_picture_of_a_check_shows_its_reason(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reason = "a DevTools call or the render failed"
    held = {"path": a_look(1), "screenshot": {"path": None, "withheld": reason}}

    _, shown = report_of(
        verified, tmp_path, monkeypatch, checked("a2", evidence=held, verifier=None)
    )

    card = cards(shown)[1]
    assert picture(card).text == f"{CAPTURED} Withheld: {reason}."
    assert images(card) == []
    assert card.text.endswith(evidence_of(a_look(1)))


def not_its_own(case: str) -> Callable[[Ran], None]:
    """An edit that leaves `a2`'s picture one its own folder doesn't hold, in the
    way `case` names."""
    own, shot = a_look(1), f"{a_look(1)}/screenshot.png"
    paths = {
        "javascript": "javascript:alert(1)",
        "absolute": "/etc/passwd",
        "up": "../../x.png",
        "up-through-its-folder": f"{own}/../assertion-0/screenshot.png",
        "another-checks": f"{a_look(0)}/screenshot.png",
        "a-steps": "evidence/1/screenshot.png",
        "not-a-screenshot": f"{own}/a11y_snapshot.yaml",
    }
    values: dict[str, object] = {
        "both-set": {"path": shot, "withheld": "a DevTools call or the render failed"},
        "neither-set": {"path": None, "withheld": None},
        "a-path-not-text": {"path": 7, "withheld": None},
        "a-reason-not-text": {"path": None, "withheld": 7},
        "not-an-object": shot,
        "null": None,
    }

    def edit(ran: Ran) -> None:
        # So each path it may cite in the record is a regular file.
        shutil.copy(ran.record / shot, ran.record / "evidence/1/screenshot.png")
        if case in paths:
            cited_there: object = {"path": paths[case], "withheld": None}
        else:
            cited_there = values.get(case, {"path": shot, "withheld": None})
        checked("a2", evidence={"path": own, "screenshot": cited_there})(ran)
        if case in ("deleted", "a-folder", "linked"):
            (ran.record / shot).unlink()
        if case == "a-folder":
            (ran.record / shot).mkdir()
        elif case == "linked":
            planted(ran, shot)
        elif case == "in-a-linked-folder":
            moved_out(ran, own)

    return edit


@pytest.mark.parametrize(
    "case",
    [
        "javascript",
        "absolute",
        "up",
        "up-through-its-folder",
        "another-checks",
        "a-steps",
        "not-a-screenshot",
        "both-set",
        "neither-set",
        "a-path-not-text",
        "a-reason-not-text",
        "not-an-object",
        "null",
        "deleted",
        "a-folder",
        "linked",
        "in-a-linked-folder",
    ],
)
def test_a_picture_a_checks_own_folder_doesnt_hold_is_not_recorded(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    html, shown = report_of(verified, tmp_path, monkeypatch, not_its_own(case))

    card = cards(shown)[1]
    assert picture(card).text == f"{CAPTURED} not recorded"
    assert images(card) == []
    assert not any((href or "").endswith(".png") for href in links(card))
    # A linked folder holds no file of the record's.
    if case == "in-a-linked-folder":
        assert card.text.endswith("Evidence: evidence not found")
    # The other checks' pictures stay.
    assert images(shown) == [
        f"{a_look(0)}/screenshot.png",
        f"{a_look(2)}/screenshot.png",
    ]
    assert OUTSIDE not in html
    assert_links_stay_in(
        tmp_path / "qa" / ".aqa" / "runs" / verified.record.name, shown
    )


@pytest.mark.parametrize(
    "folder",
    [
        "javascript:alert(1)",
        "/etc/passwd",
        "../../x",
        "verified/assertion-1/../../x",
        "verified/assertion-1/",
        "verified/assertion-",
        "verified/a2-1",
        "heals/1",
        7,
        None,
    ],
    ids=str,
)
def test_a_check_that_cites_another_folder_has_no_look_and_no_link(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: object
) -> None:
    # `verified/<check id>-<k>` is a look an explore run saves, which isn't this
    # run's.
    shot = {"path": f"{folder}/screenshot.png", "withheld": None}

    _, shown = report_of(
        verified,
        tmp_path,
        monkeypatch,
        checked("a2", evidence={"path": folder, "screenshot": shot}),
    )

    card = cards(shown)[1]
    assert picture(card).text == NO_LOOK
    assert links(card) == []
    assert card.text.endswith("Evidence: evidence not found") is (folder is not None)


@pytest.mark.parametrize("mode", ["strict", "run"])
def test_a_verifiers_folder_and_words_count_only_in_a_verified_record(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    _, shown = report_of(
        verified,
        tmp_path,
        monkeypatch,
        lambda ran: ran.edit_replay_json(lambda d: d.update(mode=mode)),
    )

    assert "Assertion a1 ✗ expectation violated Finding: visual" in panel(shown)
    assert panel(shown).count("evidence not found") == 2
    assert images(shown) == []
    assert not any("verified/" in (href or "") for href in links(shown))
    assert (section(shown), cards(shown)) == ("", [])


@pytest.mark.parametrize(
    "outcome", ["passed", "inconclusive", "violated", "drift", "withheld", "gave_up"]
)
def test_a_strict_or_run_report_holds_nothing_of_a_verified_ones(
    outcome: str,
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: Ran = request.getfixturevalue(outcome)

    _, shown = report_of(ran, tmp_path, monkeypatch)

    assert (section(shown), cards(shown)) == ("", [])
    assert shown.all(having("class", "said")) == []
    body = shown.one(tagged("body")).raw_text.lower()
    assert [word for word in ("verifier", "verified", "dashed") if word in body] == []


CALLED: Final = "The verifier, a model, said"
UNCALIBRATED: Final = "(model-reported, uncalibrated)"
NO_ANSWER: Final = "No answer from the verifier is recorded for this check."
UNREAD: Final = "What the verifier said couldn't be read."


def answered(card: Element) -> Element:
    """What `card` shows of the verifier's answer; an empty element for nothing."""
    return next(iter(beside(card)[1:]), Element("none", {}))


def fields(card: Element) -> dict[str, str]:
    """What the box in `card` says the verifier said, by its label."""
    return facts(answered(card))


def boxes(page_tree: Element) -> list[Element]:
    """Each box that holds what the verifier said."""
    return page_tree.all(having("class", "said"))


def words_of(ran: Ran, name: str) -> dict[str, Any]:
    """What `ran`'s record holds of the verifier's answer on `name`."""
    [held] = [
        v["verifier"]
        for v in ran.replay_json()["verdicts"]
        if v.get("assertion") == name
    ]
    assert isinstance(held, dict)
    return held


def test_the_box_holds_what_the_verifier_said_whatever_aqa_decided(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A fail, a pass, and a `pass` aqa found inconclusive, as it was given.
    _, shown = report_of(verified, tmp_path, monkeypatch)

    cites = [
        " ".join(words_of(verified, name)["evidence_refs"]) for name in ("a1", "a2")
    ]
    assert re.fullmatch(rf"{a_look(0)}/screenshot\.png e[0-9]+", cites[0])
    assert [fields(card) for card in cards(shown)[:3]] == [
        {
            "Its answer": answer,
            "Its rationale, in its own words": rationale,
            "Its confidence": f"0.9 {UNCALIBRATED}",
            "What it cited, as text": refs,
        }
        for answer, rationale, refs in zip(
            ("expectation_violated", "pass", "pass"),
            RATIONALES,
            [*cites, " ".join(MISCITED)],
            strict=True,
        )
    ]
    for box in boxes(shown):
        assert box.tag == "figure"
        assert box.one(tagged("figcaption")).text == CALLED
        assert box.one(tagged("blockquote")).text in RATIONALES


def test_a_pass_aqa_found_inconclusive_is_never_drawn_as_aqas(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(verified, tmp_path, monkeypatch)

    card = cards(shown)[2]
    assert [box.one(tagged("figcaption")).text for box in boxes(card)] == [CALLED]
    [box] = boxes(card)
    # aqa's verdict is the card's one status, and the verifier's answer is text.
    [chip] = [e for e in card.all(having("class")) if "chip" in str(e.attrs["class"])]
    assert chip.text == "? inconclusive"
    assert fields(card)["Its answer"] == "pass"
    outside = card.text.replace(box.text, "")
    assert re.search(r"\bpass(ed)?\b", outside) is None
    # The box holds no chip, status colour, status icon or link.
    classes = " ".join(str(e.attrs["class"]) for e in box.all(having("class")))
    assert re.search(r"chip|\bs-", classes) is None
    assert box.all(having("href")) == []
    assert box.all(having("aria-hidden")) == []
    assert [icon for icon in "✓✗?⇄⊘" if icon in box.text] == []
    # aqa's account, then the picture, then the model's words, in the markup.
    [image] = card.all(tagged("img"))
    order = card.all(lambda e: e in (chip, image, box))
    assert order == [chip, image, box]


def test_the_page_never_calls_the_verifiers_answer_a_verdict(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    html, shown = report_of(verified, tmp_path, monkeypatch)

    assert [box.text.count("verdict") for box in boxes(shown)] == [0, 0, 0]
    # Nor does the section speak of a before or an after, whose pictures it
    # doesn't show, or of an intention.
    assert re.search("before|after", section(shown), re.IGNORECASE) is None
    assert "intentional" not in html.lower()


def verifier_absent(ran: Ran) -> None:
    def changed(document: dict[str, Any]) -> None:
        [found] = [v for v in document["verdicts"] if v.get("assertion") == "a2"]
        del found["verifier"]

    ran.edit_replay_json(changed)


NOTHING_SAID: Final[dict[str, object]] = {
    "verdict": " ",
    "evidence_refs": [],
    "model_reported": {"confidence": None, "rationale": ""},
}


@pytest.mark.parametrize(
    ("edit", "said"),
    [
        pytest.param(checked("a2", verifier=None), NO_ANSWER, id="null"),
        pytest.param(verifier_absent, NO_ANSWER, id="absent"),
        # An object that holds nothing the verifier said is no answer either.
        pytest.param(checked("a2", verifier={}), NO_ANSWER, id="empty"),
        pytest.param(checked("a2", verifier=NOTHING_SAID), NO_ANSWER, id="blank"),
        *(
            pytest.param(checked("a2", verifier=given), UNREAD, id=repr(given))
            for given in ("pass", ["pass"], 7, False)
        ),
    ],
)
def test_with_no_answer_aqas_own_words_stand_outside_any_box(
    verified: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    edit: Callable[[Ran], object],
    said: str,
) -> None:
    _, shown = report_of(verified, tmp_path, monkeypatch, edit)

    card = cards(shown)[1]
    assert answered(card).text == said
    assert boxes(card) == []
    # aqa's verdict and the picture stay.
    assert f"aqa decided: ✓ passed {CAPTURED}" in card.text
    assert images(card) == [f"{a_look(1)}/screenshot.png"]


def test_a_check_the_budget_stopped_shows_neither_a_picture_nor_an_answer(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, shown = report_of(verified, tmp_path, monkeypatch)

    assert cards(shown)[3].text == (
        f"a4 {LOOKED_AT[3]} aqa decided: ? inconclusive Why: {SPENT} {NO_LOOK} "
        f"{NO_ANSWER} {evidence_of('evidence/1')}"
    )


def test_a_withheld_picture_and_no_answer_both_show(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    why = "the screenshot was withheld, so the verifier wasn't called"
    reason = "a DevTools call or the render failed"
    held = {"path": a_look(1), "screenshot": {"path": None, "withheld": reason}}
    edit = checked(
        "a2", verdict="inconclusive", reason=why, evidence=held, verifier=None
    )

    _, shown = report_of(verified, tmp_path, monkeypatch, edit)

    assert cards(shown)[1].text == (
        f"a2 {LOOKED_AT[1]} aqa decided: ? inconclusive Why: {why} {CAPTURED} "
        f"Withheld: {reason}. {NO_ANSWER} {evidence_of(a_look(1))}"
    )


# Each field of an answer, what a record may hold in its place, and what the box
# says instead.
ANSWER: Final = "Its answer"
RATIONALE: Final = "Its rationale, in its own words"
CONFIDENCE: Final = "Its confidence"
REFERENCES: Final = "What it cited, as text"
UNREAD_REFERENCE: Final = "a reference that couldn't be read"
NO_REFERENCES: Final[tuple[object, ...]] = ([], None, "e3", {"e3": 1})


def reporting(**given: object) -> Callable[[dict[str, Any]], object]:
    return lambda said: said["model_reported"].update(given)


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        *(
            pytest.param(
                lambda said, given=given: said.update(verdict=given),
                {ANSWER: "no answer reported"},
                id=f"answer-{given!r}",
            )
            for given in ("", " \n", "\u200b", None, 7)
        ),
        *(
            pytest.param(
                reporting(rationale=given),
                {RATIONALE: "No rationale reported."},
                id=f"rationale-{given!r}",
            )
            for given in ("", "  ", None, ["so"])
        ),
        *(
            pytest.param(
                reporting(confidence=given),
                {CONFIDENCE: "no confidence reported"},
                id=f"confidence-{given!r:.9}",
            )
            for given in (None, "0.9", True, 10**400)
        ),
        *(
            pytest.param(
                lambda said, given=given: said.update(evidence_refs=given),
                {REFERENCES: "none reported"},
                id=f"references-{given!r}",
            )
            for given in NO_REFERENCES
        ),
        pytest.param(
            lambda said: said.update(evidence_refs=["e3", 7, " "]),
            {REFERENCES: f"e3 {UNREAD_REFERENCE} {UNREAD_REFERENCE}"},
            id="references-two-bad",
        ),
        pytest.param(
            lambda said: said.update(model_reported="high"),
            {
                RATIONALE: "No rationale reported.",
                CONFIDENCE: "no confidence reported",
            },
            id="report-not-an-object",
        ),
        pytest.param(
            lambda said: said.update(verdict="a verdict of its own"),
            {ANSWER: "a verdict of its own"},
            id="answer-not-one-of-the-three",
        ),
    ],
)
def test_each_malformed_field_of_an_answer_leaves_the_rest(
    verified: Ran,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    edit: Callable[[dict[str, Any]], object],
    expected: dict[str, str],
) -> None:
    def edited(ran: Ran) -> None:
        def changed(document: dict[str, Any]) -> None:
            [found] = [v for v in document["verdicts"] if v.get("assertion") == "a3"]
            edit(found["verifier"])

        ran.edit_replay_json(changed)

    _, shown = report_of(verified, tmp_path, monkeypatch, edited)

    card = cards(shown)[2]
    assert (
        fields(card)
        == {
            ANSWER: "pass",
            RATIONALE: RATIONALES[2],
            CONFIDENCE: f"0.9 {UNCALIBRATED}",
            REFERENCES: " ".join(MISCITED),
        }
        | expected
    )
    # aqa's own verdict, its reason and the picture are what they were.
    assert card.text.startswith(
        f"a3 {LOOKED_AT[2]} aqa decided: ? inconclusive Why: {OTHER_REFS} {CAPTURED}"
    )


def test_a_long_reply_is_whole_and_comes_after_all_aqa_says(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    long = "the badge is green, " * 500 + "at last"
    said = words_of(verified, "a3") | {
        "model_reported": {"confidence": 0.9, "rationale": long}
    }

    _, shown = report_of(verified, tmp_path, monkeypatch, checked("a3", verifier=said))

    card = cards(shown)[2]
    assert fields(card)[RATIONALE] == long
    assert card.text.index(OTHER_REFS) < card.text.index(CALLED)


def test_a_run_that_binds_a_test_secret_shows_the_scanned_words(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As `replay_result` writes them: each text scanned, its markers in place.
    marked = "the page says [SECRET:TEST_PASSWORD]"
    said = {
        "verdict": "inconclusive",
        "evidence_refs": ["[SECRET:TEST_PASSWORD]", "e3"],
        "model_reported": {"confidence": 0.5, "rationale": marked},
    }

    def edited(ran: Ran) -> None:
        checked("a3", verifier=said)(ran)
        ran.edit_replay_json(lambda d: d.update(withheld=True))

    _, shown = report_of(verified, tmp_path, monkeypatch, edited)

    assert fields(cards(shown)[2]) == {
        ANSWER: "inconclusive",
        RATIONALE: marked,
        CONFIDENCE: f"0.5 {UNCALIBRATED}",
        REFERENCES: "[SECRET:TEST_PASSWORD] e3",
    }


def test_what_the_verifier_cited_is_never_a_link_or_an_image(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Not even a path the record holds.
    refs = [f"{a_look(0)}/screenshot.png", "evidence/1/a11y_snapshot.yaml", "e3"]
    said = words_of(verified, "a3") | {"evidence_refs": refs}

    _, shown = report_of(verified, tmp_path, monkeypatch, checked("a3", verifier=said))

    card = cards(shown)[2]
    assert fields(card)[REFERENCES] == " ".join(refs)
    assert images(card) == [f"{a_look(2)}/screenshot.png"]
    assert all((href or "").startswith(f"{a_look(2)}/") for href in links(card))


def test_no_attribute_holds_what_the_verifier_said_or_why_a_picture_was_withheld(
    verified: Ran, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mark = "said-by-the-record-4u49"
    said = {
        "verdict": mark,
        "evidence_refs": [mark],
        "model_reported": {"confidence": 0.5, "rationale": mark},
    }
    held = {"path": a_look(2), "screenshot": {"path": None, "withheld": mark}}

    _, shown = report_of(
        verified, tmp_path, monkeypatch, checked("a3", verifier=said, evidence=held)
    )

    card = cards(shown)[2]
    assert card.text.count(mark) == 4
    every = shown.all(lambda _: True)
    assert all(mark not in (v or "") for each in every for v in each.attrs.values())
    # Each of the verifier's texts is alone in its block, so right-to-left letters
    # in one can't reorder our words.
    [box] = boxes(card)
    blocks = box.all(lambda e: e.tag in ("dd", "li", "blockquote") and e.text == mark)
    assert [each.tag for each in blocks] == ["dd", "dd", "blockquote", "dd", "li"]
