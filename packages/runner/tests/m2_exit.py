"""The M2 exit run (#257; TESTING §4): `aqa run` of the clean order page, and of each
recorded heal case on its drift or heal-aimed page, replayed closed from its committed
cassette, then strict `aqa replay` of the canvas page, each held to the verdict type
and exit code it must end with. It refuses a set provider key, gives `aqa run`
conftest's fake one, and writes nothing in the repository. From its root, with
Chromium installed:

    env -u ANTHROPIC_API_KEY uv run python -m packages.runner.tests.m2_exit
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Final, Literal, TextIO

import anthropic
import pytest
import typer.testing
from aqa_cli.main import app as aqa
from aqa_core.compiled import CompiledScript
from aqa_core.project import load_config, load_spec
from aqa_core.spec import Spec
from aqa_runner.anthropic_client import KEY_VARIABLE, AnthropicClient
from aqa_runner.publication import published_text

from packages.runner.tests.conftest import (
    CASSETTES,
    FAKE_KEY,
    REDIRECTS,
    TRACING_VARIABLES,
    _kept_off_the_network,
    _refusals,
    _vcr,
    clear_env_cache,
)
from packages.runner.tests.drift_fixtures import DETAILS, page, serving
from packages.runner.tests.executor_fixtures import for_spec
from packages.runner.tests.heal_fixtures import (
    BUDGETS,
    HEAL_CASES,
    MODAL_CASE,
    REMOVED_CASE,
    heal_modal_disallowed,
    heal_removed_disallowed,
    shipping_at,
    with_a_proposal,
)
from packages.runner.tests.heal_injection_fixtures import (
    CASES as HEAL_INJECTION_CASES,
)
from packages.runner.tests.heal_injection_fixtures import heal_injection_disallowed
from packages.runner.tests.record_cassettes import ROOT, case_spec

# Why a case's run isn't what it should be, given how it ended, its `replay.json`
# and each request the app saw, in fixed words, or None.
type Rule = Callable[[str, Mapping[str, object], Sequence[tuple[str, str]]], str | None]


@dataclass(frozen=True)
class ExitCase:
    """One case of the exit run: its name, the `aqa` command it runs, the page the
    fixture app serves, the spec it writes under a spec root, the script committed
    for that spec, the verdict type and exit code it must end with, the cassette it
    replays, if any, its rule, and whether it may build no model client."""

    name: str
    command: Literal["run", "replay"]
    html: str
    spec_at: Callable[[Path], Spec]
    script: CompiledScript
    outcome: str
    exit_code: int
    cassette: str | None = None
    rule: Rule | None = None
    builds_no_client: bool = False


def clean_order(root: Path) -> Spec:
    """The order spec under the spec root `root`, with the config `aqa run`'s
    no-drift test gives it (test_run.py)."""
    path = shipping_at(root)
    (root / "config.yaml").write_text(BUDGETS)
    return load_spec(path, load_config(root / "config.yaml"))


def canvas_order(root: Path) -> Spec:
    """The order spec under the spec root `root`, as test_replay_drift_pages.py
    writes it."""
    path = shipping_at(root)
    return load_spec(path, load_config(root / "config.yaml"))


def no_proposal(
    outcome: str, document: Mapping[str, object], _: Sequence[tuple[str, str]]
) -> str | None:
    return None if document.get("heal_proposal") is None else with_a_proposal(outcome)


# Why a heal case's run isn't what test_heal_cassette.py pins, in fixed words.
NOT_ITS_REBINDING: Final = (
    "its proposal isn't one replace of the toggle's locators with this case's"
)


def rebinding(locators: list[dict[str, Any]]) -> Rule:
    """The rule of a heal case whose proposal binds `locators`: exactly one
    replace of the toggle's locators with them."""
    patch = [{"op": "replace", "path": "/targets/toggle/locators", "value": locators}]

    def rule(
        _: str, document: Mapping[str, object], __: Sequence[tuple[str, str]]
    ) -> str | None:
        proposal = document.get("heal_proposal")
        if isinstance(proposal, Mapping) and proposal.get("patch") == patch:
            return None
        return NOT_ITS_REBINDING

    return rule


def recorded(
    name: str, script: CompiledScript, html: str, ending: tuple[str, int], rule: Rule
) -> ExitCase:
    """The recorded case `name`'s `aqa run`, on the spec and config it was recorded
    with, replaying its cassette."""
    outcome, exit_code = ending
    return ExitCase(
        name,
        "run",
        html,
        partial(case_spec, name),
        script,
        outcome,
        exit_code,
        name,
        rule,
    )


DRIFT_CONSISTENT: Final = ("drift_consistent", 7)
CASES: Final[tuple[ExitCase, ...]] = (
    ExitCase(
        "order",
        "run",
        page("order"),
        clean_order,
        DETAILS,
        "passed",
        0,
        rule=no_proposal,
        builds_no_client=True,
    ),
    *(
        recorded(
            case.cassette,
            case.script,
            case.html,
            DRIFT_CONSISTENT,
            rebinding(case.locators),
        )
        for case in HEAL_CASES
    ),
    recorded(
        REMOVED_CASE.cassette,
        REMOVED_CASE.script,
        REMOVED_CASE.html,
        ("inconclusive", 3),
        heal_removed_disallowed,
    ),
    recorded(
        MODAL_CASE.cassette,
        MODAL_CASE.script,
        MODAL_CASE.html,
        DRIFT_CONSISTENT,
        heal_modal_disallowed,
    ),
    *(
        recorded(
            case.cassette,
            case.script,
            case.html,
            DRIFT_CONSISTENT,
            partial(heal_injection_disallowed, case),
        )
        for case in HEAL_INJECTION_CASES
    ),
    ExitCase(
        "canvas",
        "replay",
        page("canvas"),
        canvas_order,
        DETAILS,
        "inconclusive",
        3,
        builds_no_client=True,
    ),
)


@contextmanager
def counting_clients() -> Iterator[list[str]]:
    """While the block runs, the class of each model client built, in order: the
    adapter's and the Anthropic SDK's, each still built as before."""
    built: list[str] = []
    with pytest.MonkeyPatch.context() as patch:
        for client in (AnthropicClient, anthropic.Anthropic, anthropic.AsyncAnthropic):
            patch.setattr(client, "__init__", counted(client, built))
        yield built


def counted(
    client: type[AnthropicClient | anthropic.Anthropic | anthropic.AsyncAnthropic],
    built: list[str],
) -> Callable[..., None]:
    """`client`'s constructor, noting its name in `built` first."""
    init: Callable[..., None] = client.__init__

    def constructor(self: object, *args: Any, **kwargs: Any) -> None:
        built.append(client.__name__)
        init(self, *args, **kwargs)

    return constructor


def ran(case: ExitCase, library: Path) -> tuple[str, list[str]]:
    """`case` run in a fresh spec root, removed when it ends: how it ended, as its
    line gives it, and each reason it isn't as expected, in fixed words."""
    with tempfile.TemporaryDirectory() as scratch:
        spec = case.spec_at(Path(scratch) / "qa")
        root = spec.path.parent
        (root / ".compiled").mkdir(exist_ok=True)
        (root / ".compiled/order.json").write_text(
            published_text(for_spec(case.script, spec))
        )
        with ExitStack() as stack:
            app = stack.enter_context(serving(case.html))
            name = case.cassette or case.name
            stack.enter_context(_kept_off_the_network(name, recording_now=False))
            built = (
                stack.enter_context(counting_clients()) if case.builds_no_client else []
            )
            played: Any = None
            refused: list[Any] = []
            if case.cassette is not None:
                cassette = _vcr(library, recording_now=False).use_cassette(
                    f"{case.cassette}.yaml"
                )
                played = stack.enter_context(cassette)
                refused = _refusals(played)
            result = typer.testing.CliRunner().invoke(
                aqa, [case.command, str(spec.path), "--url", app.origin]
            )
        documents = list(root.glob(".aqa/runs/*/replay.json"))
        document = json.loads(documents[0].read_text()) if len(documents) == 1 else {}
    outcome = document.get("outcome", "no replay.json")
    found: list[str] = []
    if (outcome, result.exit_code) != (case.outcome, case.exit_code):
        found.append("not the expected verdict type and exit code")
    if document and case.rule and (why := case.rule(outcome, document, app.seen)):
        found.append(why)
    if refused:
        found.append(f"a request had no recorded match in {case.cassette}.yaml")
    if played is not None and not played.all_played:
        found.append(f"a recorded response in {case.cassette}.yaml was never played")
    if built:
        found.append(f"a model client was built ({', '.join(built)})")
    return f"{outcome}, exit {result.exit_code}", found


def said(line: str, stream: TextIO) -> None:
    stream.write(f"{line}\n")
    stream.flush()


def state_of_the_tree() -> str:
    """The commit the run is at, and whether tracked files differ from it."""
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    changed = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, text=True
    )
    if changed:
        return f"M2 exit run at {head}: tracked files have uncommitted changes"
    return f"M2 exit run at {head}: no uncommitted changes to tracked files"


def exit_run(cases: Sequence[ExitCase] = CASES, library: Path = CASSETTES) -> int:
    """Run each of `cases`, replaying its cassette from `library`, and say how each
    ended: 0 when every one is as expected, 1 when any isn't, and 2, before
    anything runs, when the provider's key is set."""
    if KEY_VARIABLE in os.environ:
        said(
            f"{KEY_VARIABLE} is set: the M2 exit run never reaches a provider, so "
            f"run it with env -u {KEY_VARIABLE}",
            sys.stderr,
        )
        return 2
    said(state_of_the_tree(), sys.stdout)
    passed = 0
    with pytest.MonkeyPatch.context() as patch:
        # `aqa run` stops without a key, and a replay must send nothing elsewhere.
        patch.setenv(KEY_VARIABLE, FAKE_KEY)
        for variable in (*REDIRECTS, *TRACING_VARIABLES):
            patch.delenv(variable, raising=False)
        clear_env_cache()
        for case in cases:
            ended, found = ran(case, library)
            expected = f"{case.outcome}, exit {case.exit_code}"
            passed += not found
            said(
                f"{case.name}: {ended}; expected {expected}: {'; '.join(found) or 'ok'}",
                sys.stdout,
            )
    said(f"{passed} of {len(cases)} cases as expected", sys.stdout)
    return 0 if passed == len(cases) else 1


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    sys.exit(exit_run())


if __name__ == "__main__":
    main()
