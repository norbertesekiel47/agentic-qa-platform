"""A `model_verify` check in explore's confirmation (ADR-0024's #370
amendment): with `RunSetup.binding_only`, the executor admits the script as
verified replay admits it, and confirms each `model_verify` check by its
target's binding alone, `bound`, with no verifier, no screenshot and no model
client. `bound` is never a pass: the run passes only when every other check
passes and each `model_verify` check is bound. Real Chromium against the badge
pages."""

from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any, cast

import anthropic
import pytest
from aqa_core.config import ProjectConfig
from aqa_core.project import SpecError, load_config, load_spec
from aqa_core.spec import Spec
from aqa_runner.anthropic_client import AnthropicClient
from aqa_runner.egress import EgressGate
from aqa_runner.evaluation import AssertionResult, Evaluation, Verify
from aqa_runner.executor import RunSetup
from aqa_runner.model_router import ModelRouter
from aqa_runner.redaction import NO_SECRETS
from langchain_anthropic import ChatAnthropic

from packages.runner.tests.executor_fixtures import App, compiled, run
from packages.runner.tests.verified_fixtures import (
    BADGE,
    CHECKED,
    DRIFTED,
    EXPECTATION,
    MODEL_VERIFY,
    badge_spec,
    page,
    serving,
)

# The run's resolve_seconds: a badge no locator finds is a miss in 1 s.
QUICK = ProjectConfig.model_validate({"budgets": {"resolve_seconds": 1}})


@pytest.fixture
def app() -> Iterator[App]:
    with serving(page("green")) as served:
        yield served


@pytest.fixture
def binding_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have `run`'s replays confirm only a `model_verify` check's binding, as
    explore's confirmation does, until the test ends."""
    monkeypatch.setattr(
        "packages.runner.tests.executor_fixtures.RunSetup",
        partial(RunSetup, binding_only=True),
    )


@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each model client's constructor refused from now on; the names of those
    the test then built."""
    names: list[str] = []

    class ModelClientBuiltError(Exception):
        pass

    def refuse(name: str) -> Callable[..., None]:
        def constructor(*_: object, **__: object) -> None:
            names.append(name)
            raise ModelClientBuiltError(name)

        return constructor

    clients: list[type] = [
        ModelRouter,
        AnthropicClient,
        ChatAnthropic,
        anthropic.Anthropic,
        anthropic.AsyncAnthropic,
    ]
    for client in clients:
        monkeypatch.setattr(client, "__init__", refuse(client.__name__))
    for client in clients:
        with pytest.raises(ModelClientBuiltError):
            client()
    names.clear()
    return names


def badge(tmp_path: Path, *, marked: bool = True) -> Spec:
    """The badge spec under `tmp_path`, its expectation marked `visual: model`
    when `marked`."""
    root = tmp_path / "qa"
    path = badge_spec(root) if marked else badge_spec(root, expectation=EXPECTATION)
    return load_spec(path, load_config(root / "config.yaml"))


def files(record: Path) -> list[str]:
    return sorted(str(each.relative_to(record)) for each in record.rglob("*"))


@pytest.mark.usefixtures("binding_only")
def test_a_model_verify_whose_target_resolves_is_bound_with_no_verifier_or_screenshot(
    app: App, tmp_path: Path, built: list[str]
) -> None:
    replayed = run(app, tmp_path, CHECKED, config=QUICK, spec=badge(tmp_path))

    assert replayed.result.assertions == (
        AssertionResult("a1", "bound", locator_index=0),
    )
    assert replayed.result.outcome == "passed"
    assert built == []
    saved = files(replayed.record.path)
    assert not [each for each in saved if each.startswith("verified")]
    assert not [each for each in saved if each.endswith(".png")]


@pytest.mark.usefixtures("binding_only")
def test_a_model_verify_whose_target_doesnt_resolve_is_unresolved_and_fails_the_run(
    app: App, tmp_path: Path, built: list[str]
) -> None:
    replayed = run(app, tmp_path, DRIFTED, config=QUICK, spec=badge(tmp_path))

    [result] = replayed.result.assertions
    assert (result.outcome, result.locator_index) == ("binding_unresolved", None)
    assert result.misses
    assert replayed.result.outcome == "failed"
    assert built == []


@pytest.mark.parametrize(
    ("other", "outcome", "run_outcome"),
    [
        ({"check": "url_matches", "pattern": "/page/badge$"}, "pass", "passed"),
        ({"check": "text_visible", "text": "Not on the page"}, "failed", "failed"),
    ],
    ids=["passes", "fails"],
)
@pytest.mark.usefixtures("binding_only")
def test_a_run_with_a_bound_check_passes_only_when_every_other_check_passes(
    app: App,
    tmp_path: Path,
    other: dict[str, Any],
    outcome: str,
    run_outcome: str,
) -> None:
    script = compiled(
        [],
        targets={"badge": BADGE},
        assertions=[
            {"id": "a1", **MODEL_VERIFY},
            {"id": "a2", "expect_index": 0, **other},
        ],
    )

    replayed = run(app, tmp_path, script, config=QUICK, spec=badge(tmp_path))

    assert [each.outcome for each in replayed.result.assertions] == ["bound", outcome]
    assert replayed.result.outcome == run_outcome


@pytest.mark.usefixtures("binding_only")
def test_a_model_verify_of_an_unmarked_expectation_is_refused_as_verified_admission_refuses_it(
    app: App, tmp_path: Path
) -> None:
    spec = badge(tmp_path, marked=False)

    with pytest.raises(SpecError, match=r"assertions\[0\] \(a1\)"):
        run(app, tmp_path, CHECKED, config=QUICK, spec=spec)


@pytest.mark.usefixtures("binding_only")
def test_a_marked_expectation_no_model_verify_establishes_is_refused(
    app: App, tmp_path: Path
) -> None:
    seen = compiled(
        [],
        assertions=[
            {"id": "a1", "expect_index": 0, "check": "url_matches", "pattern": "/"}
        ],
    )

    with pytest.raises(SpecError, match=r"expect\[0\].*no model_verify"):
        run(app, tmp_path, seen, config=QUICK, spec=badge(tmp_path))


def test_without_the_opt_in_the_executor_refuses_a_visual_model_spec(
    app: App, tmp_path: Path
) -> None:
    with pytest.raises(SpecError, match=r"expect\[0\].*--mode verified"):
        run(app, tmp_path, CHECKED, config=QUICK, spec=badge(tmp_path))


def test_an_evaluation_that_confirms_only_a_binding_takes_no_verifier(
    tmp_path: Path,
) -> None:
    verify = cast(Verify, object())

    with pytest.raises(ValueError, match="no verifier"):
        Evaluation(
            CHECKED.targets,
            badge(tmp_path),
            "http://127.0.0.1:9",
            cast(EgressGate, None),
            1,
            NO_SECRETS,
            binding_only=True,
            verify=verify,
        )
