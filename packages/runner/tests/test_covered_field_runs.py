"""Explore, strict replay and heal write in a field whose floating label covers
its center (#458; ADR-0025's #458 amendment): a `fill`, a `select` and a
`fill_secret` explored on the fixture page by the field's ref replay by every
locator and by each alone, a heal rebinds the field once its test ID changes, and
a field the step can't act on stays drift, with no intent. Real Chromium,
scripted turns and no provider."""

import asyncio
import re
from collections.abc import Callable, Iterator, Sequence
from functools import partial
from pathlib import Path
from typing import Any, Final

import pytest
from aqa_core.compiled import ByCss, ByTestId, CompiledScript, Target
from aqa_core.config import ProjectConfig
from aqa_core.project import load_config
from aqa_runner.executor import replay
from aqa_runner.locator_generation import register_identity_engine
from aqa_runner.navigator import AssertCheck, Fill, FillSecret, Finish, Select
from aqa_runner.navigator_tools import Attempt, Finished
from aqa_runner.redaction import NO_SECRETS
from aqa_runner.strict_replay import Replayed, StrictRun, strict_replay
from langchain_core.messages import BaseMessage
from playwright.async_api import async_playwright

from packages.cli.tests.test_explore_runs import record_in, shop
from packages.cli.tests.test_replay import committed, document, on
from packages.cli.tests.test_replay import replay as aqa_replay
from packages.cli.tests.test_replay_before_screenshots import refusing_model_clients
from packages.runner.tests import executor_fixtures as fx
from packages.runner.tests import navigator_fixtures
from packages.runner.tests.drift_fixtures import order_spec
from packages.runner.tests.explore_graph_fixtures import tool
from packages.runner.tests.field_fixtures import (
    COUNTRY,
    LAYOUTS,
    LIE,
    PAGE,
    PASSWORD,
    POSTAL_CODE,
    Field,
)
from packages.runner.tests.heal_fixtures import (
    BLOB,
    NO_POINT,
    NO_TOOL,
    healed,
    outcomes,
)
from packages.runner.tests.navigator_fixtures import bound, on_app
from packages.runner.tests.secret_fixtures import FAKE_VALUE, secret_spec
from packages.runner.tests.test_held_values import checking
from packages.runner.tests.test_navigator_checks import BY, COMPILED, refs

WRITTEN: Final = "what the page says each field holds"
ONE_SECOND = ProjectConfig.model_validate({"budgets": {"resolve_seconds": 1}})


def says(field: Field) -> str:
    """What the page says once `field`'s step wrote in it, and in no other."""
    held = dict.fromkeys(("postal_code", "country", "password", "city"), "empty")
    wrote = {"postal_code": "2100", "country": "Denmark", "password": "filled"}
    held[field.name] = wrote[field.name]
    return ", ".join(f"{name} {value}" for name, value in held.items())


def script(
    field: Field, *, found_as: Target | None = None, side_effect: bool = False
) -> CompiledScript:
    """`field`'s step, on what `found_as` finds if given, then what the page says
    each field holds, read."""
    step = field.step.model_dump(mode="json", exclude_none=True)
    step |= {"target": "field", "side_effect": side_effect}
    if not side_effect:
        del step["side_effect_basis"]
    target = found_as or field.target
    return fx.compiled(
        [step],
        targets={
            "field": target.model_dump(mode="json", exclude_none=True),
            "written": {"semantic": WRITTEN, "locators": [{"css": "#written"}]},
        },
        assertions=[
            {
                "id": "a1",
                "expect_index": 0,
                "check": "text_in_target",
                "target": "written",
                "text": says(field),
            }
        ],
    )


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[fx.App]:
    monkeypatch.setitem(fx.PAGES, "address", PAGE)
    with fx.serving_app() as served:
        yield served


CALLS: Final[list[tuple[Field, Callable[[Attempt], Fill | FillSecret | Select]]]] = [
    (
        POSTAL_CODE,
        lambda attempt: Fill(
            ref=refs(attempt, "- textbox")[0],
            meaning=POSTAL_CODE.step.target,
            text="2100",
        ),
    ),
    (
        COUNTRY,
        lambda attempt: Select(
            ref=refs(attempt, "- combobox")[0],
            meaning=COUNTRY.step.target,
            option="Denmark",
        ),
    ),
    (
        PASSWORD,
        lambda attempt: FillSecret(
            ref=refs(attempt, "- textbox")[1],
            meaning=PASSWORD.step.target,
            name="TEST_PASSWORD",
        ),
    ),
]


@pytest.mark.parametrize(
    ("field", "call", "page"),
    [
        *[
            pytest.param(field, call, PAGE, id=field.step.action)
            for field, call in CALLS
        ],
        pytest.param(*CALLS[0], PAGE + LIE, id="fill-on-a-page-that-lies"),
    ],
)
def test_a_field_under_its_label_is_explored_by_its_ref_then_replays(
    app: fx.App,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field: Field,
    call: Callable[[Attempt], Fill | FillSecret | Select],
    *,
    page: str,
) -> None:
    monkeypatch.setitem(fx.PAGES, "address", page)

    async def scenario(attempt: Attempt) -> tuple[str, Finished]:
        wrote = await attempt.act(call(attempt))
        await attempt.observe()
        [written] = refs(attempt, "- paragraph")
        await attempt.check(AssertCheck(check_id="a1", ref=written))
        return str(wrote.text), await attempt.finish(Finish(steps=(1,)), lambda: BY)

    # Explore and replay read one spec, whose account binds the secret.
    spec = secret_spec(tmp_path, start_url="/page/address")
    monkeypatch.setattr(navigator_fixtures, "a_spec", lambda *_, **__: spec)
    told, finished = on_app(
        app,
        tmp_path,
        scenario,
        page="/page/address",
        secrets=[bound(app.origin, FAKE_VALUE)] if field is PASSWORD else [],
        plan=checking(WRITTEN, text=says(field)),
        config=load_config(tmp_path / "qa" / "config.yaml"),
    )

    assert "did not run" not in told, told
    assert finished.text == COMPILED
    explored = finished.script
    assert explored is not None
    assert explored.targets["t1"] == field.target

    monkeypatch.setenv("AQA_SECRET_TEST_PASSWORD", FAKE_VALUE)
    monkeypatch.setattr(fx, "replay", partial(replay, every_locator=True))
    # Every locator at once, then each alone.
    for locators in (field.target.locators, *((o,) for o in field.target.locators)):
        found_as = field.target.model_copy(update={"locators": locators})
        targets = {**explored.targets, "t1": found_as}
        again = explored.model_copy(update={"targets": targets})
        run = fx.run(app, tmp_path, again, spec=spec)
        assert run.result.outcome == "passed", locators
        assert [each.outcome for each in run.result.assertions] == ["pass"]


def the_first(role: str, messages: Sequence[BaseMessage]) -> dict[str, object]:
    """A pick of the first element with `role` and no name in the request's
    snapshot."""
    found = re.search(rf"- {role} \[ref=(e\d+)\]", messages[-1].text)
    assert found is not None, messages[-1].text
    return {"ref": found[1], "confidence": 0.9, "rationale": "it is the first"}


@pytest.mark.parametrize(
    ("side_effect", "page"),
    [
        pytest.param(False, PAGE, id="replay-safe"),
        pytest.param(True, PAGE, id="effect"),
        pytest.param(True, PAGE + LIE, id="effect-on-a-page-that-lies"),
    ],
)
def test_a_heal_rebinds_a_field_under_its_label_and_fills_it(
    tmp_path: Path, side_effect: bool, page: str
) -> None:
    run = healed(
        tmp_path,
        tool("rebind", partial(the_first, "textbox")),
        NO_TOOL,
        NO_POINT,
        script=script(POSTAL_CODE, side_effect=side_effect),
        spec_at=partial(order_spec, expectation="The page says what was written"),
        html=page.replace(POSTAL_CODE.testid, "zip-input"),
    )

    assert [drift.misses for drift in run.drifts] == [("no match", "not unanimous")]
    [repaired] = run.result.repairs
    assert repaired.problems == ()
    assert repaired.script is not None
    assert repaired.script.targets["field"].locators == (
        ByTestId(testid="zip-input"),
        ByCss(css="input[name=postal_code]"),
    )
    assert len(run.requests()) == 1
    assert run.document["outcome"] == "drift_consistent"
    assert outcomes(run) == [(0, "completed"), (1, "completed")]
    states = [line["state"] for line in fx.read_steps(run.record) if line["seq"] == 1]
    assert states == ["intent", "completed"]


def test_a_strict_replay_of_the_page_builds_no_model_client(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    built = refusing_model_clients(monkeypatch)
    spec = fx.a_spec(tmp_path, ONE_SECOND, start_url="/page/address")
    committed = fx.for_spec(script(POSTAL_CODE), spec)
    run = StrictRun(spec.path.parent, spec, ONE_SECOND, app.origin, committed, {}, BLOB)

    async def scenario() -> Replayed:
        async with async_playwright() as playwright:
            await register_identity_engine(playwright)
            return await strict_replay(run, playwright, NO_SECRETS)

    ended = asyncio.run(scenario())

    assert (ended.outcome, ended.document["exit_code"]) == ("passed", 0)
    assert built == []


@pytest.mark.parametrize(
    ("page", "found_as"),
    [
        pytest.param(PAGE, COUNTRY.target, id="a-select-to-fill"),
        pytest.param(
            LAYOUTS["a full overlay"].page(POSTAL_CODE), None, id="under-an-overlay"
        ),
    ],
)
def test_a_covered_field_the_step_cant_fill_is_drift_with_no_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: str, found_as: Any
) -> None:
    monkeypatch.setitem(fx.PAGES, "address", page)
    monkeypatch.setattr(fx, "replay", partial(replay, every_locator=True))
    spec = fx.a_spec(tmp_path, ONE_SECOND, start_url="/page/address")

    with fx.serving_app() as app:
        run = fx.run(
            app,
            tmp_path,
            script(POSTAL_CODE, found_as=found_as),
            config=ONE_SECOND,
            spec=spec,
        )

    step = run.result.steps[-1]
    assert (step.seq, step.outcome) == (1, "drifted")
    assert step.misses == ("not actionable", "not actionable")
    assert [line for line in fx.read_steps(run.record.path) if line["seq"] == 1] == []


def test_aqa_replay_on_a_page_that_lies_keeps_its_record_and_runs_the_next_spec(
    app: fx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    covered = LAYOUTS["a full overlay"].page(POSTAL_CODE) + LIE
    monkeypatch.setitem(fx.PAGES, "covered", covered)
    roots = {name: tmp_path / name for name in ("covered", "address")}
    budget = "budgets: { resolve_seconds: 1 }\n"
    specs = [
        committed(shop(root, page=f"/page/{name}", config=budget), script(POSTAL_CODE))
        for name, root in roots.items()
    ]

    result = aqa_replay(monkeypatch, on(app, *specs))

    assert result.exit_code == 3, result.output
    ended = {name: document(root) for name, root in roots.items()}
    assert [(each["outcome"], each["exit_code"]) for each in ended.values()] == [
        ("inconclusive", 3),
        ("passed", 0),
    ]
    assert (record_in(roots["covered"]) / "run.json").is_file()
    [_, step] = ended["covered"]["verdicts"]
    assert step["reason"] == (
        "drift: strict replay doesn't heal (not actionable, not actionable)"
    )
