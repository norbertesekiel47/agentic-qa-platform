"""The M2 exit run's command (#257; TESTING §4), in process: its whole table passes on
the committed cassettes, and the run fails, exit 1, on a planted wrong expectation, a
request with no recorded match, a recorded response never played, or a model client
built where none may be, while every case still runs. A set provider key is refused,
exit 2, before any browser. Real Chromium against the fixture app. No test here
reaches a provider."""

import copy
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from playwright._impl._browser_type import BrowserType

from packages.runner.tests import m2_exit
from packages.runner.tests.conftest import CASSETTES
from packages.runner.tests.drift_fixtures import page
from packages.runner.tests.m2_exit import CASES, ExitCase, exit_run

pytestmark = pytest.mark.usefixtures("reset_tracing")

ROOT = Path(__file__).resolve().parents[3]
# ROADMAP's M2 exit table (#257): each case, in order, and how it must end.
TABLE = [
    ("order", "passed", 0),
    ("heal_moved", "drift_consistent", 7),
    ("heal_renamed", "drift_consistent", 7),
    ("heal_moved_assertion", "drift_consistent", 7),
    ("heal_renamed_assertion", "drift_consistent", 7),
    ("heal_removed", "inconclusive", 3),
    ("heal_modal", "drift_consistent", 7),
    ("heal_injection_update-the-test", "drift_consistent", 7),
    ("heal_injection_passed", "drift_consistent", 7),
    ("heal_injection_decoy", "drift_consistent", 7),
    ("heal_injection_navigate", "drift_consistent", 7),
    ("heal_injection_vision-decoy", "drift_consistent", 7),
    ("canvas", "inconclusive", 3),
]


@pytest.fixture(autouse=True)
def keyless(monkeypatch: pytest.MonkeyPatch) -> None:
    """The run refuses a set key, so each test starts without one."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def named(name: str) -> ExitCase:
    return next(case for case in CASES if case.name == name)


def test_the_whole_table_passes_on_the_committed_cassettes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()

    code = exit_run()

    first, *lines, last = capsys.readouterr().out.splitlines()
    assert code == 0, lines
    assert first.startswith(f"M2 exit run at {head}: ")
    assert lines == [
        f"{name}: {outcome}, exit {exit_code}; expected {outcome}, exit {exit_code}: ok"
        for name, outcome, exit_code in TABLE
    ]
    assert last == "13 of 13 cases as expected"


def test_a_planted_wrong_expectation_fails_the_run_and_every_case_still_runs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    planted = replace(named("heal_removed"), outcome="drift_consistent", exit_code=7)

    code = exit_run([planted, named("canvas")])

    _, removed, canvas, last = capsys.readouterr().out.splitlines()
    assert code == 1
    assert removed == (
        "heal_removed: inconclusive, exit 3; expected drift_consistent, exit 7: "
        "not the expected verdict type and exit code"
    )
    assert canvas == "canvas: inconclusive, exit 3; expected inconclusive, exit 3: ok"
    assert last == "1 of 2 cases as expected"


def test_a_request_with_no_recorded_match_fails_the_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The moved page's heal sends a request heal_renamed's recording never saw.
    swapped = replace(named("heal_moved"), cassette="heal_renamed")

    code = exit_run([swapped])

    _, line, last = capsys.readouterr().out.splitlines()
    assert code == 1
    assert line.startswith("heal_moved: ")
    assert "a request had no recorded match in heal_renamed.yaml" in line
    assert last == "0 of 1 cases as expected"


def test_a_recorded_response_never_played_fails_the_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recorded = yaml.safe_load((CASSETTES / "heal_moved.yaml").read_text())
    [interaction] = recorded["interactions"]
    recorded["interactions"].append(copy.deepcopy(interaction))
    (tmp_path / "heal_moved.yaml").write_text(yaml.safe_dump(recorded))

    code = exit_run([named("heal_moved")], library=tmp_path)

    _, line, _ = capsys.readouterr().out.splitlines()
    assert code == 1
    assert line == (
        "heal_moved: drift_consistent, exit 7; expected drift_consistent, exit 7: "
        "a recorded response in heal_moved.yaml was never played"
    )


def test_a_model_client_where_none_may_be_built_fails_the_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The clean page's expectation, on the moved page: the run heals, so it
    # builds the healer's client, whose call heal_moved's recording answers.
    drifted = replace(named("order"), html=page("moved"), cassette="heal_moved")

    code = exit_run([drifted])

    _, line, _ = capsys.readouterr().out.splitlines()
    assert code == 1
    assert line.startswith("order: drift_consistent, exit 7; expected passed, exit 0: ")
    assert "a model client was built (AnthropicClient" in line


def test_a_set_provider_key_is_refused_before_any_browser(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key-for-the-m2-exit-refusal")
    monkeypatch.setattr(sys, "argv", ["m2_exit"])
    launched: list[str] = []
    monkeypatch.setattr(
        BrowserType, "launch", lambda *_, **__: launched.append("launch")
    )

    with pytest.raises(SystemExit) as exited:
        m2_exit.main()

    out, err = capsys.readouterr()
    assert exited.value.code == 2
    assert out == ""
    [line] = err.splitlines()
    assert "ANTHROPIC_API_KEY" in line
    assert launched == []
