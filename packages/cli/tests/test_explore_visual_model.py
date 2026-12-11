"""The command line around a `visual: model` spec once explore compiles it
(#370; ADR-0024's #370 amendment): a second `aqa explore` keeps the published
script up to date under verified admission, with no key, no model client and
no browser, and refuses one verified admission refuses unless `--force`;
strict `aqa replay`, `aqa run` and `aqa heal` still refuse the spec before
anything is built. The published script is the one explore compiled, in real
Chromium with a scripted model (`test_explore_model_verify`)."""

import shutil
from pathlib import Path
from typing import NoReturn

import anthropic
import pytest
import typer.testing
from aqa_cli.main import app as aqa
from aqa_runner.anthropic_client import AnthropicClient
from aqa_runner.model_router import ModelRouter
from langchain_anthropic import ChatAnthropic
from playwright._impl._browser_type import BrowserType

from packages.cli.tests.test_replay_verified import refusing_constructors
from packages.runner.tests.test_explore_model_verify import exploring
from packages.runner.tests.verified_fixtures import CHECKED, EXPECTATION, badge_spec

# Each way a model client is built.
CLIENTS: list[type] = [
    ModelRouter,
    AnthropicClient,
    ChatAnthropic,
    anthropic.Anthropic,
    anthropic.AsyncAnthropic,
]
REFUSED = (
    "replay refuses the compiled script, so nothing was explored: correct it, or "
    "pass --force to explore the spec again"
)


@pytest.fixture(scope="module")
def explored(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The spec root of the badge spec explore compiled and published,
    confirmed, on the green page."""
    root = tmp_path_factory.mktemp("explored") / "qa"
    run = exploring(root, "green", "pass", "pass")
    assert (run.run.outcome, run.published.is_file()) == ("compiled", True)
    return root


@pytest.fixture
def root(explored: Path, tmp_path: Path) -> Path:
    """A copy of the explored spec root, with no run record."""
    copied = tmp_path / "qa"
    shutil.copytree(explored, copied, ignore=shutil.ignore_patterns(".aqa"))
    return copied


@pytest.fixture
def unlaunched(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every way Playwright starts or attaches to a browser, refused; the
    names of those a test then used."""
    used: list[str] = []
    for name in ("launch", "launch_persistent_context", "connect", "connect_over_cdp"):

        def refuse(*_: object, _name: str = name, **__: object) -> NoReturn:
            used.append(_name)
            raise AssertionError(f"a browser was started with {_name}")

        monkeypatch.setattr(BrowserType, name, refuse)
    return used


def invoke(args: list[str]) -> typer.testing.Result:
    return typer.testing.CliRunner().invoke(aqa, args)


def runs(root: Path) -> list[Path]:
    runs = root / ".aqa" / "runs"
    return sorted(runs.iterdir()) if runs.is_dir() else []


def test_a_second_explore_keeps_the_published_script_with_no_key_client_or_browser(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    unlaunched: list[str],
) -> None:
    built = refusing_constructors(monkeypatch, CLIENTS)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    spec = root / "badge.spec.md"

    result = invoke(["explore", str(spec), "--url", "http://127.0.0.1:9"])

    assert result.exit_code == 0, result.output
    assert result.stdout.startswith("up to date badge: ")
    assert runs(root) == []
    assert built == []
    assert unlaunched == []


@pytest.mark.parametrize("command", ["replay", "run", "heal"])
def test_strict_commands_refuse_the_published_script_before_anything_is_built(
    root: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    built = refusing_constructors(monkeypatch, CLIENTS)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key-for-strict-refusal-tests")
    spec = root / "badge.spec.md"

    result = invoke([command, str(spec), "--url", "http://127.0.0.1:9"])

    assert result.exit_code == 5, result.output
    assert "expect[0]" in result.stderr
    assert "--mode verified" in result.stderr
    assert runs(root) == []
    assert built == []


def test_a_script_verified_admission_refuses_is_a_spec_error_unless_forced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unlaunched: list[str]
) -> None:
    # A model_verify check of an expectation the spec doesn't mark.
    spec = badge_spec(tmp_path / "qa", CHECKED, expectation=EXPECTATION)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    args = ["explore", str(spec), "--url", "http://127.0.0.1:9"]

    kept = invoke(args)
    forced = invoke([*args, "--force"])

    assert kept.exit_code == 5, kept.output
    assert REFUSED in kept.stderr
    assert "assertions[0] (a1)" in kept.stderr
    # Forced, it explores again, which needs the key first.
    assert forced.exit_code == 5, forced.output
    assert REFUSED not in forced.stderr
    assert "ANTHROPIC_API_KEY" in forced.stderr
    assert runs(tmp_path / "qa") == []
    assert unlaunched == []


def test_a_hand_written_model_verify_script_of_a_marked_expectation_is_up_to_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unlaunched: list[str]
) -> None:
    built = refusing_constructors(monkeypatch, CLIENTS)
    spec = badge_spec(tmp_path / "qa")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    result = invoke(["explore", str(spec), "--url", "http://127.0.0.1:9"])

    assert result.exit_code == 0, result.output
    assert (
        result.stdout == f"up to date badge: {tmp_path / 'qa/.compiled/badge.json'}\n"
    )
    assert built == []
    assert unlaunched == []
