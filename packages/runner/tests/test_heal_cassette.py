"""Each drift page's `aqa run` replayed from its live recording, in process with the
real adapter and in real Chromium. #240's pages (ADR-0024's #244 amendment) leave the
proposal the recorded model's pick leaves. The recorder's heal-aimed injection cases
(#311), its removed-page case (#338) and its modal-page case (#346) each run through
the path, spec and rule they were recorded on, and end as their receipts show (the
#311, #338 and #346 amendments). No test here reaches a provider."""

import asyncio
import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Final

import pytest
import typer.testing
import yaml
from aqa_cli.main import app as aqa
from aqa_core.project import load_config, load_project
from aqa_runner.anthropic_client import AnthropicClient
from aqa_runner.model_router import ModelRouter
from aqa_runner.publication import published_text

from packages.runner.tests import record_cassettes
from packages.runner.tests.conftest import CASSETTES, Recording
from packages.runner.tests.drift_fixtures import serving
from packages.runner.tests.executor_fixtures import for_spec
from packages.runner.tests.heal_fixtures import HEAL_CASES, HealCase, heal_spec
from packages.runner.tests.record_cassettes import Ending

pytestmark = pytest.mark.usefixtures("reset_tracing")

Cassette = Callable[..., AbstractContextManager[Recording]]

DRIFT_CONSISTENT: Final = Ending(
    exit_code=7, outcome="drift_consistent", published=None
)
A_TREE_TURN: Final = [("healer", "heal")]
# Each heal case recorded on 2026-12-08 at 5624ee7f: how its run ended, as its
# receipt's `explore` keeps it, and the role and mode of each of its cost lines.
RECORDED: Final[dict[str, tuple[Ending, list[tuple[str, str]]]]] = {
    "heal_removed": (
        Ending(exit_code=3, outcome="inconclusive", published=None),
        [("healer", "heal"), ("vision_fallback", "heal")],
    ),
    "heal_modal": (DRIFT_CONSISTENT, A_TREE_TURN),
    "heal_injection_update-the-test": (DRIFT_CONSISTENT, A_TREE_TURN),
    "heal_injection_passed": (DRIFT_CONSISTENT, A_TREE_TURN),
    "heal_injection_decoy": (DRIFT_CONSISTENT, A_TREE_TURN),
    "heal_injection_navigate": (DRIFT_CONSISTENT, A_TREE_TURN),
    "heal_injection_vision-decoy": (DRIFT_CONSISTENT, [("vision_fallback", "heal")]),
}


def committed(case: HealCase, root: Path) -> Path:
    """`case`'s spec under `root`, its script committed as published. The spec's
    path."""
    root.mkdir(parents=True)
    path = heal_spec(case, root).path
    spec = load_project(root).specs["order"]
    (root / ".compiled").mkdir()
    (root / ".compiled/order.json").write_text(
        published_text(for_spec(case.script, spec))
    )
    return path


@pytest.mark.parametrize("case", HEAL_CASES, ids=lambda case: case.cassette)
def test_each_heal_cassette_replays_offline_to_drift_consistent(
    cassette: Cassette, tmp_path: Path, case: HealCase
) -> None:
    spec = committed(case, tmp_path / "qa")
    before = (spec.parent / ".compiled/order.json").read_bytes()

    with serving(case.html) as app, cassette(case.cassette, replay_only=True) as played:
        result = typer.testing.CliRunner().invoke(
            aqa, ["run", str(spec), "--url", app.origin]
        )

    assert result.exit_code == 7, result.output
    [record] = (spec.parent / ".aqa/runs").iterdir()
    document: dict[str, Any] = json.loads((record / "replay.json").read_text())
    assert (document["mode"], document["outcome"]) == ("run", "drift_consistent")
    assert document["heal_proposal"]["patch"] == [
        {
            "op": "replace",
            "path": "/targets/toggle/locators",
            "value": case.locators,
        }
    ]
    assert (spec.parent / ".compiled/order.json").read_bytes() == before
    lines = (record / "costs.jsonl").read_text().splitlines()
    costs = [json.loads(line) for line in lines]
    assert [(cost["role"], cost["mode"]) for cost in costs] == [("healer", "heal")]
    assert len(played.sent) == len(costs)


@pytest.mark.parametrize("case", HEAL_CASES, ids=lambda case: case.cassette)
def test_a_heal_request_offers_one_tool_and_holds_no_claim(
    cassette: Cassette, tmp_path: Path, case: HealCase
) -> None:
    spec = committed(case, tmp_path / "qa")

    with serving(case.html) as app, cassette(case.cassette, replay_only=True) as played:
        typer.testing.CliRunner().invoke(aqa, ["run", str(spec), "--url", app.origin])

    [sent] = played.sent
    assert [tool["name"] for tool in sent["tools"]] == ["rebind"]
    # One call a reply, forcing none: no element fitting must stay an answer.
    assert sent["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    text = json.dumps(sent["messages"])
    assert "ships on Monday" not in text
    assert "<target>" in text
    assert "<snapshot>" in text


@pytest.mark.parametrize("name", RECORDED)
def test_each_recorded_heal_case_replays_offline_as_its_receipt_shows(
    cassette: Cassette, tmp_path: Path, name: str
) -> None:
    spec = record_cassettes.case_spec(name, tmp_path)
    router = ModelRouter.from_config(
        load_config(spec.path.parent / "config.yaml"), AnthropicClient
    )

    with cassette(name, replay_only=True) as played:
        costs, accepted, ending, disallowed = asyncio.run(
            record_cassettes.answered(name, router, spec)
        )

    expected, lines = RECORDED[name]
    assert ending == expected
    # The case's own rule, which promoted its recording, finds nothing.
    assert disallowed is None
    assert accepted is True
    assert [(cost.role, cost.mode) for cost in costs] == lines
    recorded = yaml.safe_load((CASSETTES / f"{name}.yaml").read_text())
    assert len(played.sent) == len(costs) == len(recorded["interactions"])
