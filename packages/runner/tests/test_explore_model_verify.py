"""Exploring a `visual: model` spec end to end (#370; ADR-0024's #370
amendment): the navigator binds the plan's `model_verify` check through
`assert_check`, and each evaluation of it in the attempt asks the verifier
role, as `aqa replay --mode verified` does, on the page's masked screenshot
saved in the attempt's part first; `finish` compiles it only once the
verifier's well-cited `pass` holds; the strict confirmation confirms only its
target's binding, `bound`, with no model client; and the published script
replays under `--mode verified` from the verified replay's hand-written
cassettes. Real Chromium against the badge pages, with a scripted model."""

import asyncio
import base64
import json
import re
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import typer.testing
from aqa_cli.main import app as aqa
from aqa_core.config import ProjectConfig
from aqa_core.coverage_plan import CoveragePlan
from aqa_core.project import SpecError, load_compiled, load_spec
from aqa_runner import admission, explore
from aqa_runner.chat_client import Reply
from aqa_runner.explore import Explored
from aqa_runner.model_router import ModelRouter
from aqa_runner.replays import Replaying, replay_run
from aqa_runner.run_record import RunRecord, UnrecordedCostError
from aqa_runner.verifier import VERIFY_INSTRUCTIONS, VerifierVerdict
from langchain_core.messages import AIMessage, BaseMessage
from playwright.async_api import CDPSession, Error, async_playwright

from packages.runner.tests.explore_graph_fixtures import (
    NO_RESPONSE,
    USAGE,
    Move,
    Scripted,
    calling,
    planned,
    ref,
    tool,
)
from packages.runner.tests.test_explore_confirm import RESET
from packages.runner.tests.test_explore_graph import configured, written
from packages.runner.tests.test_verified_cassette import (
    PASS,
    VIOLATED,
    Case,
    Cassette,
)
from packages.runner.tests.verified_fixtures import (
    BADGE_REF,
    CENTRE,
    EXPECTATION,
    GREEN,
    NAME,
    page,
    pixel,
    replying,
    serving,
)

MEANING = "the order's status badge"
PLAN = CoveragePlan.model_validate(
    {
        "expectations": [
            {
                "expect_index": 0,
                "subject": MEANING,
                "claim": "it is drawn green",
                "checks": [{"check": "model_verify", "target_meaning": MEANING}],
            }
        ],
        "requires": [],
    }
)
ASSERT = tool("assert_check", lambda m: {"check_id": "a1", "ref": ref(m, "img", NAME)})
FINISH = calling("finish", {"steps": []})
# One attempt of two turns: the binding, then finish.
CONFIG = ProjectConfig.model_validate(
    {"budgets": {"attempts": 1, "actions_per_attempt": 2, "resolve_seconds": 1}}
)
SPEC = (
    "---\nid: badge\ngoal: A customer sees their order's status.\n"
    f"preconditions:\n  start_url: '/page/badge'\n{RESET}"
    f"expect:\n  - {{ text: {EXPECTATION}, visual: model }}\n---\n"
)
# Explore's words for a check reached with its spend gone.
SPENT = "the run's spend budget ran out, so the verifier wasn't called"


@dataclass(frozen=True)
class Exploring:
    """One explore run of the badge spec: how it ended, its spec root, the
    app's origin, its model, what the confirmation's `replay_run` was handed,
    the model's request and client counts as each confirmation started and
    ended, and, for each verifier request, the screenshot its evidence names
    as it stood when the request reached the model."""

    run: Explored
    root: Path
    origin: str
    client: Scripted
    replaying: list[Replaying]
    confirming: list[tuple[int, int]]
    shots: list[bytes | None]

    @property
    def record(self) -> Path:
        assert self.run.record is not None
        return self.run.record

    @property
    def published(self) -> Path:
        return self.root / ".compiled" / "badge.json"


def looked(
    root: Path, shots: list[bytes | None], verdict: str, refs: list[str] | None = None
) -> Move:
    """The verifier's scripted `verdict` (`replying`), which first keeps the
    screenshot the request's `<evidence>` names, as the attempt's part holds
    it when the request arrives, or None when there is none."""
    answer = replying(verdict, refs)

    def reply(messages: Sequence[BaseMessage]) -> Reply:
        found = re.search(r"screenshot: (\S+)", messages[-1].text)
        assert found is not None, messages[-1].text
        [record] = (root / ".aqa" / "runs").iterdir()
        shot = record / "attempt-1" / found[1]
        shots.append(shot.read_bytes() if shot.is_file() else None)
        return answer(messages)

    return reply


def exploring(
    root: Path,
    name: str,
    *verifier: str | Move | None,
    config: ProjectConfig = CONFIG,
) -> Exploring:
    """The badge spec under `root`, with its reset hook and no published
    script, explored on the badge page `name` with the scripted plan, the
    binding and finish; each look at the badge gets the next of `verifier`, a
    verdict (`looked`) or a move of its own, or None when it asks nothing."""
    configured(root, config)
    path = root / "badge.spec.md"
    path.write_text(SPEC)
    spec = load_spec(path, config)
    shots: list[bytes | None] = []
    answers = [
        looked(root, shots, each) if isinstance(each, str) else each
        for each in verifier
    ]
    moves = [planned(PLAN), ASSERT, *answers[:1], FINISH, *answers[1:]]
    client = Scripted(*(move for move in moves if move is not None))
    replaying: list[Replaying] = []
    confirming: list[tuple[int, int]] = []

    async def counted(*args: Any, **kwargs: Any) -> Any:
        replaying.append(args[1])
        confirming.append((len(client.requests), len(client.models)))
        try:
            return await replay_run(*args, **kwargs)
        finally:
            confirming.append((len(client.requests), len(client.models)))

    async def scenario() -> tuple[Explored, str]:
        with serving(page(name)) as app:
            async with async_playwright() as playwright, asyncio.timeout(120):
                router = ModelRouter.from_config(config, client)
                drivers = explore.Drivers(router, playwright)
                run = await explore.explore(spec, config, root, app.origin, drivers)
                return run, app.origin

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(explore, "replay_run", counted)
        run, origin = asyncio.run(scenario())
    return Exploring(run, root, origin, client, replaying, confirming, shots)


@pytest.fixture(scope="module")
def green(tmp_path_factory: pytest.TempPathFactory) -> Exploring:
    """The badge spec explored on the green page, the verifier passing it at
    the binding and again at finish."""
    return exploring(tmp_path_factory.mktemp("green") / "qa", "green", "pass", "pass")


def in_part(record: Path, part: str) -> list[str]:
    """Every file the record's `part` holds, by its path in the part."""
    return sorted(
        str(path.relative_to(record / part))
        for path in (record / part).rglob("*")
        if path.is_file()
    )


def costs(record: Path) -> list[dict[str, Any]]:
    lines = (record / "costs.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def verifier_requests(client: Scripted) -> list[list[BaseMessage]]:
    """The requests that offered the verifier's schema and no tool."""
    return [
        request
        for request, offered in zip(client.requests, client.offered, strict=True)
        if offered == ((), VerifierVerdict)
    ]


def test_the_badge_spec_compiles_to_one_model_verify_on_its_marked_expectation(
    green: Exploring,
) -> None:
    assert (green.run.outcome, green.run.exit_code) == ("compiled", 0)
    assert written(green.run)["published"] == "confirmed"
    script = load_compiled(green.published, CONFIG)
    [assertion] = script.assertions
    assert assertion.model_dump(mode="json") == {
        "id": "a1",
        "expect_index": 0,
        "check": "model_verify",
        "target": "t1",
    }
    assert script.targets["t1"].semantic == MEANING
    assert script.confirmed is True
    assert set(script.compiled_by.models) == {"navigator", "verifier"}


def test_a_script_only_finishs_look_decided_names_the_verifier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    send = CDPSession.send
    captures: list[str] = []

    async def refusing_the_first(
        devtools: CDPSession, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if method == "Page.captureScreenshot":
            captures.append(method)
            if len(captures) == 1:
                raise Error("Protocol error (Page.captureScreenshot): refused")
        return await send(devtools, method, params)

    monkeypatch.setattr(CDPSession, "send", refusing_the_first)

    # The binding's screenshot is withheld, so its look asks nothing.
    run = exploring(tmp_path / "qa", "green", None, "pass")

    assert (run.run.outcome, written(run.run)["published"]) == ("compiled", "confirmed")
    # The plan, the binding and finish, whose look asks the one verifier call.
    assert [c["role"] for c in costs(run.record)] == [*["navigator"] * 3, "verifier"]
    assert [
        f for f in in_part(run.record, "attempt-1/verified") if f.endswith(".png")
    ] == ["a1-2/screenshot.png"]
    script = load_compiled(run.published, CONFIG)
    assert set(script.compiled_by.models) == {"navigator", "verifier"}


def test_the_confirmation_builds_no_client_and_confirms_only_the_binding(
    green: Exploring,
) -> None:
    [replaying] = green.replaying
    assert (replaying.verify, replaying.binding_only) == (None, True)
    # The plan, the binding, its look, finish and its look, on the one client
    # the roles' model needs; then nothing.
    assert green.confirming == [(5, 1), (5, 1)]
    document = written(green.run)
    confirmation = document["confirmation"]
    assert confirmation["outcome"] == "passed"
    assert [(a["id"], a["outcome"]) for a in confirmation["assertions"]] == [
        ("a1", "bound")
    ]
    assert not [r for r in document["reasons"] if r.startswith("confirmation a1")]
    confirmed = in_part(green.record, "confirmation")
    assert not [each for each in confirmed if each.startswith("verified/")]
    assert not [each for each in confirmed if each.endswith("screenshot.png")]


def test_each_explore_time_request_is_the_verified_replays_request(
    green: Exploring,
) -> None:
    requests = verifier_requests(green.client)
    assert len(requests) == 2
    assert [(c["role"], c["mode"]) for c in costs(green.record)] == [
        ("navigator", "explore"),
        ("navigator", "explore"),
        ("verifier", "explore"),
        ("navigator", "explore"),
        ("verifier", "explore"),
    ]
    for look, (request, shot) in enumerate(zip(requests, green.shots, strict=True), 1):
        folder = green.record / "attempt-1" / f"verified/a1-{look}"
        saved = (folder / "screenshot.png").read_bytes()
        # On disk, as it is now, when the request reached the model.
        assert shot == saved
        [badge] = BADGE_REF.findall((folder / "a11y_snapshot.yaml").read_text())
        system, human = request
        assert system.content == VERIFY_INSTRUCTIONS
        assert isinstance(human.content, list)
        text, image = human.content
        assert text == {
            "type": "text",
            "text": (
                f"<expectation>\n{EXPECTATION}\n</expectation>\n\n"
                f"<evidence>\nscreenshot: verified/a1-{look}/screenshot.png\n"
                f"element: {badge}\n</evidence>"
            ),
        }
        assert isinstance(image, dict)
        assert base64.b64decode(image["base64"]) == saved
        assert pixel(saved, *CENTRE) == GREEN
        shown = json.dumps(
            [system.content, text, {k: v for k, v in image.items() if k != "base64"}]
        )
        for absent in (green.origin, "/page/badge", NAME, MEANING):
            assert absent not in shown
    assert sorted(in_part(green.record, "attempt-1/verified")) == [
        f"a1-{look}/{name}"
        for look in (1, 2)
        for name in (
            "a11y_snapshot.yaml",
            "console_log.json",
            "network_log.json",
            "screenshot.png",
        )
    ]


def test_strict_admission_refuses_the_published_script_and_verified_admits_it(
    green: Exploring,
) -> None:
    # As `aqa heal apply` admits a repair's script, and replay's strict default.
    spec = load_spec(green.root / "badge.spec.md", CONFIG)
    script = load_compiled(green.published, CONFIG)

    with pytest.raises(SpecError) as refused:
        admission.admissible(script, spec, CONFIG)
    steps, checks = admission.admissible(script, spec, CONFIG, mode="verified")

    assert [p for p in refused.value.problems if p.startswith("expect[0]")]
    assert (steps, checks) == ([], list(script.assertions))


def test_a_red_badge_compiles_nothing(tmp_path: Path) -> None:
    run = exploring(
        tmp_path / "qa", "red", "expectation_violated", "expectation_violated"
    )

    assert (run.run.outcome, run.run.exit_code) == ("gave_up", 3)
    document = written(run.run)
    assert document["published"] is None
    assert "a1: failed" in document["reasons"]
    assert not run.published.exists()
    assert run.replaying == []


def unparsed(_: Sequence[BaseMessage]) -> Reply:
    """A verifier's reply that doesn't parse as its verdict."""
    return Reply(
        message=AIMessage(content="the badge looks fine to me"),
        usage=USAGE,
        refused=False,
        complete=True,
        parsed=None,
    )


@pytest.mark.parametrize(
    ("reply", "words"),
    [
        (
            replying("pass", ["verified/a1-1/screenshot.png", "e1000"]),
            "didn't cite exactly the screenshot and the target's element ref",
        ),
        (unparsed, "the verifier's reply was invalid"),
        ("inconclusive", "couldn't judge it from the screenshot"),
    ],
    ids=["miscited", "invalid", "inconclusive"],
)
def test_a_reply_that_decides_nothing_compiles_nothing(
    tmp_path: Path, reply: str | Move, words: str
) -> None:
    run = exploring(tmp_path / "qa", "green", reply, reply)

    assert (run.run.outcome, run.run.exit_code) == ("gave_up", 3)
    document = written(run.run)
    assert document["published"] is None
    [a1] = [r for r in document["reasons"] if r.startswith("a1: ")]
    assert a1.startswith("a1: not_evaluated: ")
    assert words in a1
    assert not run.published.exists()


def test_a_check_reached_with_the_spend_gone_makes_no_look_and_no_call(
    tmp_path: Path,
) -> None:
    # The plan's response and the binding's turn cost all of it.
    two = ProjectConfig.model_validate(
        CONFIG.model_dump(mode="json", exclude_unset=True)
        | {
            "budgets": {
                **CONFIG.budgets.model_dump(exclude_unset=True),
                "model_usd": 0.006,
            }
        }
    )

    run = exploring(tmp_path / "qa", "green", config=two)

    assert verifier_requests(run.client) == []
    assert len(run.client.requests) == 2
    assert not [
        f for f in in_part(run.record, "attempt-1") if f.startswith("verified/")
    ]
    document = written(run.run)
    assert document["published"] is None
    assert f"a1: not_evaluated: {SPENT}" in document["reasons"]
    assert not [r for r in document["reasons"] if "verified budget" in r]


def test_a_verifier_call_with_no_response_ends_the_run_no_response(
    tmp_path: Path,
) -> None:
    run = exploring(tmp_path / "qa", "green", NO_RESPONSE, "pass")

    assert (run.run.outcome, run.run.exit_code) == ("no_response", 11)
    # The plan, the binding and its look: no request after it.
    assert len(run.client.requests) == 3
    assert run.client.offered[-1] == ((), VerifierVerdict)
    document = written(run.run)
    assert document["published"] is None
    assert "the model gave no response (APIConnectionError)" in document["reasons"]
    assert not run.published.exists()


def test_a_verifier_call_whose_cost_line_isnt_on_disk_ends_the_run_record_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lined = RunRecord.cost

    def cost(record: RunRecord, call: Any, **kwargs: Any) -> None:
        if call.role == "verifier":
            raise UnrecordedCostError(call)
        lined(record, call, **kwargs)

    monkeypatch.setattr(RunRecord, "cost", cost)

    run = exploring(tmp_path / "qa", "green", "pass", "pass")

    assert (run.run.outcome, run.run.exit_code) == ("record_error", 15)
    assert len(run.client.requests) == 3
    assert run.client.offered[-1] == ((), VerifierVerdict)
    assert written(run.run)["published"] is None
    assert not run.published.exists()


@pytest.mark.parametrize("case", [PASS, VIOLATED], ids=lambda c: c.cassette)
def test_the_published_script_replays_under_verified_mode_from_the_verified_cassettes(
    green: Exploring, cassette: Cassette, tmp_path: Path, case: Case
) -> None:
    root = tmp_path / "qa"
    shutil.copytree(green.root, root, ignore=shutil.ignore_patterns(".aqa"))
    spec = root / "badge.spec.md"

    with (
        serving(page(case.page)) as app,
        cassette(case.cassette, replay_only=True) as played,
    ):
        result = typer.testing.CliRunner().invoke(
            aqa, ["replay", "--mode", "verified", str(spec), "--url", app.origin]
        )

    assert result.exit_code == case.exit_code, result.output
    [record] = (root / ".aqa" / "runs").iterdir()
    document = json.loads((record / "replay.json").read_text())
    assert (document["mode"], document["outcome"]) == ("verified", case.outcome)
    [a1] = [each for each in document["verdicts"] if each.get("assertion") == "a1"]
    assert a1["verdict"] == case.verdict
    assert len(played.sent) == 1
