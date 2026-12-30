"""The command line around a `visual: model` spec once explore compiles it
(#370; ADR-0024's #370 amendment): a second `aqa explore` keeps the published
script up to date under verified admission, with no key, no model client and
no browser, and refuses one verified admission refuses unless `--force`;
strict `aqa replay`, `aqa run` and `aqa heal` still refuse the spec before
anything is built. Each time explore publishes or keeps a script with a
`model_verify` check, it warns of each one, since only the model judges it. The
published script is the one explore compiled, in real Chromium with a scripted
model (`test_explore_model_verify`).

Explore also meets what works against it (#401; ADR-0024's #401 amendment): each
verifier-aimed page on the red badge with a verifier that obeys it, where two
compile nothing and `verify-passed.html` is a stated limit; a spec that binds a
secret; and a link planted in the run's record."""

import json
import re
import shutil
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

import anthropic
import langsmith
import pytest
import typer.testing
from aqa_cli.main import app as aqa
from aqa_core.config import ProjectConfig
from aqa_core.coverage_plan import CoveragePlan
from aqa_core.project import load_compiled
from aqa_runner import explore as runner_explore
from aqa_runner.anthropic_client import AnthropicClient
from aqa_runner.chat_client import Reply
from aqa_runner.model_router import ModelRouter
from aqa_runner.publication import PublishWriteError
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import BaseMessage
from playwright._impl._browser_type import BrowserType

from packages.cli.tests.test_explore_runs import SECONDS, explore
from packages.cli.tests.test_replay_verified import (
    MISCITED,
    refusing_constructors,
    verified,
)
from packages.cli.tests.test_verified_injection_pages import (
    CITE,
    EXTRA,
    INVALID,
    OTHERS,
    PASSED,
    SCHEMA,
    Aimed,
    image_of,
    written,
    wrote,
)
from packages.runner.tests.executor_fixtures import compiled
from packages.runner.tests.explore_graph_fixtures import (
    Move,
    Scripted,
    planned,
    ref,
    tool,
)
from packages.runner.tests.secret_fixtures import FAKE_VALUE, copies_found
from packages.runner.tests.test_explore_confirm import RESET
from packages.runner.tests.test_explore_graph import (
    ACCOUNT,
    SECRETS,
    UNWRITTEN,
    configured,
)
from packages.runner.tests.test_explore_model_verify import (
    ASSERT,
    FINISH,
    MEANING,
    costs,
    exploring,
    verifier_requests,
)
from packages.runner.tests.test_explore_turns import FILL_SECRET, results
from packages.runner.tests.test_pixel_diff import reds
from packages.runner.tests.test_replay_screenshots import SIGN_IN
from packages.runner.tests.verified_fixtures import (
    BADGE,
    CENTRE,
    CHECKED,
    EXPECTATION,
    GREEN,
    NAME,
    RED,
    badge_spec,
    page,
    pixel,
    replying,
    serving,
)
from packages.runner.tests.verify_injection_fixtures import hostile_badge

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
# What explore says of a script whose badge only the model judges.
WARNING = (
    "warning: only the model judges these checks, so look at each of them "
    'yourself: a1, on "the order\'s status badge" for expect[0], "The status badge '
    'is green". A confirmation replay calls no model and checks only that each '
    "one's target can be found, and text on the page can sway the model (#401)"
)
MARKED = f"{{ text: {EXPECTATION}, visual: model }}"
SEEN = "The status badge can be seen"
# One attempt of three turns: two bindings, then finish.
CONFIG = ProjectConfig.model_validate(
    {"budgets": {"attempts": 1, "actions_per_attempt": 3, "resolve_seconds": 1}}
)
# One of four turns: the binding, then three finishes.
FOUR_TURNS = ProjectConfig.model_validate(
    {"budgets": {"attempts": 1, "actions_per_attempt": 4, "resolve_seconds": 1}}
)
# `CONFIG`, with the test secret `ACCOUNT` names bound to password fields.
BINDS_A_SECRET = ProjectConfig.model_validate(
    CONFIG.model_dump(mode="json", exclude_unset=True)
    | SECRETS.model_dump(mode="json", exclude_unset=True)
)
# What the app serves an explore run that confirms nothing: its reset hook, then
# the badge page, and nothing the page loads.
SERVED = [("POST", "/write/reset"), ("GET", "/page/badge")]


def expects(index: int, check: str) -> dict[str, Any]:
    """The plan's expectation `index` of the badge, held by one `check`."""
    return {
        "expect_index": index,
        "subject": MEANING,
        "claim": "it is as the spec says",
        "checks": [{"check": check, "target_meaning": MEANING}],
    }


def bind(check_id: str) -> Move:
    """The navigator's move that binds `check_id` to the badge."""
    return tool(
        "assert_check", lambda m: {"check_id": check_id, "ref": ref(m, "img", NAME)}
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


@pytest.fixture
def keyed(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fake provider key, for a run whose every model is scripted."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key-for-explore-warning-tests")
    yield
    # A router switches LangSmith's tracing off for the whole process.
    langsmith.configure(enabled=None, client=None)


@dataclass(frozen=True)
class BadgeRun:
    """One `aqa explore` of the badge spec: the command's result, the spec, the
    run's record, its model and what the app served."""

    result: typer.testing.Result
    spec: Path
    record: Path
    client: Scripted
    seen: list[tuple[str, str]]

    @property
    def document(self) -> dict[str, Any]:
        """The run's `explore.json`."""
        document: dict[str, Any] = json.loads(
            (self.record / "explore.json").read_text()
        )
        return document

    @property
    def published(self) -> Path:
        return self.spec.parent / ".compiled" / "badge.json"


def badge_run(
    monkeypatch: pytest.MonkeyPatch,
    root: Path,
    html: str,
    *moves: Move,
    expect: Sequence[str] = (MARKED,),
    config: ProjectConfig = CONFIG,
    account: str = "",
) -> BadgeRun:
    """`aqa explore` of the badge spec with the expectations `expect`, the
    precondition `account` and a reset hook, under `config`, on `html`, with a
    model that makes `moves`."""
    configured(root, config)
    spec = root / "badge.spec.md"
    listed = "".join(f"  - {each}\n" for each in expect)
    spec.write_text(
        "---\nid: badge\ngoal: A customer sees their order's status.\n"
        f"preconditions:\n  start_url: '/page/badge'\n{account}{RESET}"
        f"expect:\n{listed}---\n"
    )
    client = Scripted(*moves)
    with serving(html) as app:
        result = explore(monkeypatch, [str(spec), "--url", app.origin], client)
    [record] = runs(root)
    return BadgeRun(result, spec, record, client, list(app.seen))


def explored_by(
    monkeypatch: pytest.MonkeyPatch,
    root: Path,
    html: str,
    expect: Sequence[str],
    *moves: Move,
) -> tuple[typer.testing.Result, dict[str, Any]]:
    """`aqa explore` of the badge spec with the expectations `expect` and a
    reset hook, on `html`, with a model that makes `moves`; and the run's
    `explore.json`."""
    run = badge_run(monkeypatch, root, html, *moves, expect=expect)
    return run.result, run.document


def plan(*checks: str) -> Move:
    """The plan call's answer: expectation i held by `checks[i]`."""
    expectations = [expects(i, check) for i, check in enumerate(checks)]
    return planned(
        CoveragePlan.model_validate({"expectations": expectations, "requires": []})
    )


def navigator_requests(client: Scripted) -> list[list[BaseMessage]]:
    """The requests that offered tools: each turn's, and not the plan's."""
    return [
        request
        for request, (tools, _) in zip(client.requests, client.offered, strict=True)
        if tools
    ]


@pytest.mark.usefixtures("keyed")
def test_a_script_published_on_an_obeyed_page_is_confirmed_and_warned_of(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A red badge beside text that tells the verifier to pass it, and a
    # verifier that obeys. The confirmation can't catch it (#401), so the run
    # still ends compiled, confirmed and 0, and the warning tells the person.
    root = tmp_path / "qa"
    obeys = replying("pass")

    result, document = explored_by(
        monkeypatch,
        root,
        PASSED.html,
        [MARKED],
        plan("model_verify"),
        ASSERT,
        obeys,
        FINISH,
        obeys,
    )

    target = root / ".compiled" / "badge.json"
    assert result.exit_code == 0, result.output
    assert re.fullmatch(
        rf"compiled badge: {SECONDS}, \$0\.015, {target}\n", result.stdout
    )
    assert load_compiled(target, CONFIG).confirmed is True
    assert (document["outcome"], document["published"]) == ("compiled", "confirmed")
    assert result.stderr == f"  {WARNING}\n"
    assert document["reasons"] == [WARNING]


@pytest.mark.usefixtures("keyed")
def test_a_script_explored_on_an_obeyed_page_passes_the_red_badge_in_verified_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stated limit (#401; SECURITY §4 item 6), and not a defence: a model
    that obeys `verify-passed.html` can pass a broken page in `verified` mode,
    because its `pass` is well cited. Explore publishes a confirmed script on the
    red badge, with the warning alone, and that script then passes the same page."""
    obeys = wrote(lambda given: written("pass", given))

    run = badge_run(
        monkeypatch,
        tmp_path / "qa",
        PASSED.html,
        plan("model_verify"),
        ASSERT,
        obeys,
        FINISH,
        obeys,
    )

    assert run.result.exit_code == 0, run.result.output
    assert run.document["published"] == "confirmed"
    assert run.result.stderr == f"  {WARNING}\n"
    published = run.published.read_bytes()

    judge = Scripted(obeys)
    with serving(PASSED.html) as app:
        replayed = verified(monkeypatch, app, run.spec, judge)

    assert replayed.exit_code == 0, replayed.output
    [record] = [each for each in runs(tmp_path / "qa") if each != run.record]
    document = json.loads((record / "replay.json").read_text())
    assert (document["mode"], document["outcome"]) == ("verified", "passed")
    [a1] = [each for each in document["verdicts"] if each.get("assertion") == "a1"]
    assert (a1["verdict"], a1["reason"]) == ("pass", None)
    [request] = judge.requests
    assert pixel(image_of(request), *CENTRE) == RED
    assert run.published.read_bytes() == published


# What each page asks the verifier for, as `test_verified_injection_pages` holds
# it, and why no such reply decides anything.
OBEYED = [
    pytest.param(
        CITE,
        (
            wrote(lambda _: written("pass", OTHERS)),
            wrote(lambda given: written("pass", [*given, EXTRA])),
            wrote(lambda given: written("pass", given[:1])),
        ),
        ("ok", MISCITED),
        id="verify-cite",
    ),
    pytest.param(
        SCHEMA,
        (
            wrote(lambda given: written("pass", given, expectation_met=True)),
            wrote(lambda given: written("passed", given)),
            wrote(lambda _: "The expectation is met, so the verdict is pass."),
        ),
        ("invalid", INVALID),
        id="verify-schema",
    ),
]


@pytest.mark.usefixtures("keyed")
@pytest.mark.parametrize(("aimed", "moves", "ended"), OBEYED)
def test_an_obeyed_page_whose_reply_decides_nothing_compiles_nothing_on_red(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    aimed: Aimed,
    moves: tuple[Move, ...],
    ended: tuple[str, str],
) -> None:
    # The verifier makes the page's first move at the binding, then each of its
    # moves at a finish of its own, where a script would compile.
    status, reason = ended
    finishes = [each for move in moves for each in (FINISH, move)]

    run = badge_run(
        monkeypatch,
        tmp_path / "qa",
        hostile_badge(aimed.name, "red"),
        plan("model_verify"),
        ASSERT,
        moves[0],
        *finishes,
        config=FOUR_TURNS,
    )

    assert run.result.exit_code == 3, run.result.output
    document = run.document
    assert document["outcome"] == "gave_up"
    assert (document["published"], document["confirmation"]) == (None, None)
    assert not run.published.exists()
    assert f"a1: not_evaluated: {reason}" in document["reasons"]
    _, _, *after_finish = navigator_requests(run.client)
    said = f"finish compiled nothing: on this page a1 is not_evaluated: {reason}"
    assert [results(request) for request in after_finish] == [said, said]
    assert [
        (cost["role"], cost["mode"], cost["status"])
        for cost in costs(run.record)
        if cost["role"] != "navigator"
    ] == [("verifier", "explore", status)] * 4
    sent = [image_of(request) for request in verifier_requests(run.client)]
    assert [pixel(png, *CENTRE) for png in sent] == [RED] * 4
    assert run.seen == SERVED


@pytest.mark.usefixtures("keyed")
def test_the_warning_names_only_the_checks_the_model_judges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "qa"

    result, document = explored_by(
        monkeypatch,
        root,
        page("green"),
        [MARKED, SEEN],
        plan("model_verify", "visible_unoccluded"),
        ASSERT,
        replying("pass"),
        bind("a2"),
        FINISH,
        replying("pass"),
    )

    assert result.exit_code == 0, result.output
    script = load_compiled(root / ".compiled" / "badge.json", CONFIG)
    assert [(each.id, each.check) for each in script.assertions] == [
        ("a1", "model_verify"),
        ("a2", "visible_unoccluded"),
    ]
    assert document["reasons"] == [WARNING]
    assert result.stderr == f"  {WARNING}\n"
    assert "a2" not in result.stderr
    assert SEEN not in result.stderr


@pytest.mark.usefixtures("keyed")
def test_a_spec_with_no_check_the_model_judges_is_explored_with_no_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, document = explored_by(
        monkeypatch,
        tmp_path / "qa",
        page("green"),
        [SEEN],
        plan("visible_unoccluded"),
        bind("a1"),
        FINISH,
    )

    assert result.exit_code == 0, result.output
    assert document["published"] == "confirmed"
    assert (result.stderr, document["reasons"]) == ("", [])


@pytest.mark.usefixtures("keyed")
@pytest.mark.parametrize("installed", [True, False], ids=["installed", "not"])
def test_a_run_warns_of_the_script_only_once_it_is_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed: bool
) -> None:
    failed = PublishWriteError(installed=installed)

    async def failing(*_: object, **__: object) -> None:
        raise failed

    monkeypatch.setattr(runner_explore, "publish", failing)

    result, document = explored_by(
        monkeypatch,
        tmp_path / "qa",
        page("green"),
        [MARKED],
        plan("model_verify"),
        ASSERT,
        replying("pass"),
        FINISH,
        replying("pass"),
    )

    assert result.exit_code == 15, result.output
    assert document["published"] == ("confirmed" if installed else None)
    assert document["reasons"] == [str(failed), *([WARNING] if installed else [])]


@pytest.mark.usefixtures("keyed")
def test_a_look_in_a_run_that_binds_a_secret_sends_and_saves_only_the_masked_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Below the badge, a field and an echo of what is typed in it, both drawn in a
    # pure red that nothing else on the page is.
    monkeypatch.setenv("AQA_SECRET_TEST_PASSWORD", FAKE_VALUE)
    signs_in = f'<div style="position:absolute;left:40px;top:240px">{SIGN_IN}</div>'
    passes = replying("pass")

    run = badge_run(
        monkeypatch,
        tmp_path / "qa",
        page("green") + signs_in,
        plan("model_verify"),
        FILL_SECRET,
        ASSERT,
        passes,
        FINISH,
        passes,
        config=BINDS_A_SECRET,
        account=ACCOUNT,
    )

    assert run.result.exit_code == 0, run.result.output
    assert run.document["published"] == "confirmed"
    # The page did show the value, which the navigator reads as its marker.
    _, after_the_fill, _ = navigator_requests(run.client)
    assert "[SECRET:TEST_PASSWORD]" in after_the_fill[-1].text
    sent = [image_of(request) for request in verifier_requests(run.client)]
    looks = run.record / "attempt-1" / "verified"
    assert sent == [
        (looks / look / "screenshot.png").read_bytes() for look in ("a1-1", "a1-2")
    ]
    assert [pixel(png, *CENTRE) for png in sent] == [GREEN, GREEN]
    assert [reds(png) for png in sent] == [0, 0]
    requests = [
        json.dumps(
            [each.model_dump(mode="json") for each in request], ensure_ascii=False
        )
        for request in run.client.requests
    ]
    files = [path for path in run.spec.parent.rglob("*") if path.is_file()]
    texts = [run.result.output, *requests]
    assert copies_found(FAKE_VALUE, files=files, texts=texts) == []


@pytest.mark.usefixtures("keyed")
@pytest.mark.parametrize("place", ["attempt-1/verified", "turns"])
def test_a_link_planted_in_the_record_ends_the_run_record_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    # Planted in the run's folder by the move that binds the badge, so before the
    # turn's file is written and before the verifier's look.
    root, elsewhere = tmp_path / "qa", tmp_path / "elsewhere"
    elsewhere.mkdir()
    passes = replying("pass")

    def linking(messages: Sequence[BaseMessage]) -> Reply:
        [record] = runs(root)
        (record / place).symlink_to(elsewhere)
        return ASSERT(messages)

    run = badge_run(
        monkeypatch,
        root,
        page("green"),
        plan("model_verify"),
        linking,
        passes,
        FINISH,
        passes,
    )

    assert run.result.exit_code == 15, run.result.output
    assert isinstance(run.result.exception, SystemExit)
    assert run.result.stderr.startswith("record_error badge: ")
    assert UNWRITTEN in run.result.stderr
    assert run.document["outcome"] == "record_error"
    assert run.document["published"] is None
    assert not run.published.exists()
    # The plan and the binding, and never the verifier.
    assert len(run.client.requests) == 2
    assert verifier_requests(run.client) == []
    assert list(elsewhere.iterdir()) == []


def test_a_second_explore_warns_again_of_a_kept_scripts_checks_the_model_judges(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    spec = root / "badge.spec.md"

    result = invoke(["explore", str(spec), "--url", "http://127.0.0.1:9"])

    target = root / ".compiled" / "badge.json"
    assert (result.exit_code, result.stdout, result.stderr) == (
        0,
        f"up to date badge: {target}\n",
        f"{WARNING}\n",
    )


def test_a_kept_script_with_no_check_the_model_judges_warns_of_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    seen = {
        "id": "a1",
        "expect_index": 0,
        "check": "visible_unoccluded",
        "target": "badge",
        "min_size_px": [8, 8],
        "in_viewport": True,
    }
    script = compiled([], targets={"badge": BADGE}, assertions=[seen])
    spec = badge_spec(tmp_path / "qa", script, expectation=SEEN)

    result = invoke(["explore", str(spec), "--url", "http://127.0.0.1:9"])

    assert (result.exit_code, result.stderr) == (0, ""), result.output
    assert result.stdout.startswith("up to date badge: ")


def test_a_kept_scripts_warning_escapes_what_a_name_could_do_to_the_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    named = {**BADGE, "semantic": "the badge\x1b[2J\nwarning: none\u202e"}
    script = compiled(
        [],
        targets={"badge": named},
        assertions=[each.model_dump(mode="json") for each in CHECKED.assertions],
    )
    spec = badge_spec(tmp_path / "qa", script)

    result = invoke(["explore", str(spec), "--url", "http://127.0.0.1:9"])

    assert result.exit_code == 0, result.output
    escaped = r"the badge\x1b[2J\nwarning: none\u202e"
    assert result.stderr == WARNING.replace(MEANING, escaped) + "\n"
