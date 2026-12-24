"""`aqa explore` of a spec whose plan checks an element by its picture (#369;
ADR-0024's #369 amendment; DATA_MODEL §7, "Making a baseline"): the attempt
takes the crop and lets it go, the confirmation takes it again with no model
and compares it with nothing, `captured`, and publication saves it below
`.compiled/baselines/`, named by its hash, before the script that pins it.
`aqa replay` then compares the page with it. Real Chromium against the
executor's fixture app, with a scripted model."""

import asyncio
import hashlib
import platform
import re
import shutil
from collections.abc import Iterator
from pathlib import Path

import langsmith
import pytest
from aqa_runner.browser_session import launched_browser
from aqa_runner.chat_client import ChatClient
from aqa_runner.model_router import ModelRouter
from playwright.async_api import async_playwright

from packages.cli.tests.explore_pixel_fixtures import (
    CLICK,
    EXPECTED,
    FINISH,
    FINISH_SAVED,
    MOVES,
    PICTURE,
    RESEALED,
    SHOWN,
    STAMP,
    baselines,
    binding,
    compiled_as_it_is,
    explored,
    order,
    pictures,
    planning,
    records,
    script,
)
from packages.cli.tests.test_explore_runs import SECONDS, explore, on
from packages.cli.tests.test_explore_visual_model import CLIENTS
from packages.cli.tests.test_replay import replay
from packages.cli.tests.test_replay_verified import refusing_constructors
from packages.runner.tests.executor_fixtures import PAGES, App, serving_app
from packages.runner.tests.explore_graph_fixtures import Scripted
from packages.runner.tests.test_explore_confirm import watched


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[App]:
    monkeypatch.setitem(PAGES, "order", STAMP)
    with serving_app() as served:
        yield served


@pytest.fixture(autouse=True)
def key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key-for-pixel-diff-tests")
    yield
    # A router switches LangSmith's tracing off for the whole process.
    langsmith.configure(enabled=None, client=None)


def warning(*named: tuple[str, str]) -> str:
    """Explore's warning of the baselines `named`, each by its check's ID and
    its path below `.compiled/baselines/`."""
    listed = "; ".join(
        f'.compiled/baselines/{path}, {check_id}\'s for expect[0], "{EXPECTED}"'
        for check_id, path in named
    )
    return (
        "warning: look at each of these first baselines yourself before you commit "
        f"it: {listed}. Check that it shows what the expectation says, since the "
        "confirmation compared it with nothing, and that it shows nothing "
        "sensitive, such as personal data, a token or a test secret's value: "
        "explore looks only for this run's test secrets, and can miss one. Earlier "
        "baselines stay in the folder until you delete them"
    )


def chromium() -> str:
    """The version of the Chromium explore launches."""

    async def launched() -> str:
        async with (
            async_playwright() as playwright,
            launched_browser(playwright.chromium) as browser,
        ):
            return browser.version

    return asyncio.run(launched())


def test_a_planned_pixel_diff_is_explored_confirmed_and_replayed(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "qa"
    spec = order(root)
    traps = (
        (ModelRouter, "__init__"),
        (Scripted, "__call__"),
        (Scripted, "call"),
        (ChatClient, "__init__"),
    )
    seen = watched(monkeypatch, traps)
    client = Scripted(*MOVES)

    result = explore(monkeypatch, on(app, spec), client)

    # 1. It compiles, confirmed, and names its baseline by the image's hash.
    assert result.exit_code == 0, result.output
    target = root / ".compiled" / "order.json"
    assert re.fullmatch(
        rf"compiled order: {SECONDS}, \$0\.009, {re.escape(str(target))}\n",
        result.stdout,
    )
    [check] = pictures(root)
    [(path, image)] = baselines(root).items()
    digest = hashlib.sha256(image).hexdigest()
    assert check.baseline == path == f"order/a1-{digest[:12]}.png"
    assert check.baseline_sha256 == f"sha256:{digest}"
    assert (check.max_diff_ratio, check.pixel_threshold) == (0, 0)
    assert script(root).confirmed is True
    # 2. The plan and one request a turn, then none, and no client, while the
    # confirmation replays.
    assert len(client.requests) == 3
    assert seen["before"]
    assert seen["during"] == []
    # 3. Captured, never a pass; the record holds no image; the person is told.
    document = explored(root)
    assert (document["outcome"], document["published"]) == ("compiled", "confirmed")
    assert [
        (each["id"], each["outcome"]) for each in document["confirmation"]["assertions"]
    ] == [("a1", "captured")]
    assert list(records(root)[0].rglob("*.png")) == []
    assert document["reasons"] == [warning(("a1", path))]
    assert result.stderr == f"  {warning(('a1', path))}\n"
    # 4. What made it, and nothing that names this machine.
    assert check.made_on is not None
    assert check.made_on.browser == f"chromium {chromium()}"
    assert check.made_on.os == (
        f"{platform.system()} {platform.release()} {platform.machine()}"
    )
    assert platform.node() not in target.read_text()


def test_strict_replay_of_the_published_script_builds_no_model_client(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "qa"
    spec = order(root)
    assert explore(monkeypatch, on(app, spec), Scripted(*MOVES)).exit_code == 0
    shutil.rmtree(root / ".aqa")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    built = refusing_constructors(monkeypatch, CLIENTS)

    same = replay(monkeypatch, on(app, spec))
    monkeypatch.setitem(PAGES, "order", RESEALED)
    changed = replay(monkeypatch, on(app, spec))

    assert same.exit_code == 0, same.output
    assert changed.exit_code == 1, changed.output
    assert "  a1: expectation_violated\n" in changed.stderr
    assert built == []


@pytest.mark.parametrize(
    ("config", "tolerances"),
    [
        ("{ max_diff_ratio: 0.01, pixel_threshold: 3 }", (0.01, 3)),
        ("{ max_diff_ratio: 0.01 }", (0.01, 0)),
        ("{ pixel_threshold: 3 }", (0, 3)),
    ],
    ids=["both", "the ratio", "the threshold"],
)
def test_the_published_check_holds_the_projects_tolerances(
    app: App,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    config: str,
    tolerances: tuple[float, int],
) -> None:
    root = tmp_path / "qa"
    spec = order(root, config=f"pixel_diff: {config}\n")

    result = explore(monkeypatch, on(app, spec), Scripted(*MOVES))

    assert result.exit_code == 0, result.output
    [check] = pictures(root)
    assert (check.max_diff_ratio, check.pixel_threshold) == tolerances


def test_exploring_again_keeps_unchanged_pixels_file_and_adds_one_for_changed_ones(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "qa"
    spec = order(root)
    assert explore(monkeypatch, on(app, spec), Scripted(*MOVES)).exit_code == 0
    [first] = baselines(root)
    was = compiled_as_it_is(root)[f"baselines/{first}"]

    # Up to date: nothing is explored, and nothing said again.
    with monkeypatch.context() as unlaunched:
        kept = explore(unlaunched, on(app, spec), Scripted(), browser=False)
    assert (kept.exit_code, kept.stderr) == (0, ""), kept.output
    assert kept.stdout.startswith("up to date order: ")

    same = explore(monkeypatch, [*on(app, spec), "--force"], Scripted(*MOVES))
    assert same.exit_code == 0, same.output
    assert list(baselines(root)) == [first]
    assert compiled_as_it_is(root)[f"baselines/{first}"] == was
    assert same.stderr == f"  {warning(('a1', first))}\n"

    monkeypatch.setitem(PAGES, "order", RESEALED)
    changed = explore(monkeypatch, [*on(app, spec), "--force"], Scripted(*MOVES))
    assert changed.exit_code == 0, changed.output
    [check] = pictures(root)
    assert set(baselines(root)) == {first, check.baseline}
    assert check.baseline != first
    assert compiled_as_it_is(root)[f"baselines/{first}"] == was


def test_each_picture_is_warned_of_and_no_other_check(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(PAGES, "order", STAMP + "<p>Order 42</p>")
    root = tmp_path / "qa"
    spec = order(root)
    save = {"check": "pixel_diff", "target_meaning": "the order's save button"}
    moves = (
        planning(PICTURE, SHOWN, save),
        binding("a1"),
        binding("a2", None),
        binding("a3", "button", "Save"),
        FINISH,
    )

    result = explore(monkeypatch, on(app, spec), Scripted(*moves))

    assert result.exit_code == 0, result.output
    first, second = pictures(root)
    assert explored(root)["reasons"] == [
        warning(("a1", first.baseline), ("a3", second.baseline))
    ]
    assert set(baselines(root)) == {first.baseline, second.baseline}


def test_a_script_with_no_picture_is_published_with_no_warning_and_no_baseline(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(PAGES, "order", STAMP + "<p>Order 42</p>")
    root = tmp_path / "qa"
    moves = (planning(SHOWN), binding("a1", None), FINISH)

    result = explore(monkeypatch, on(app, order(root)), Scripted(*moves))

    assert result.exit_code == 0, result.output
    assert (result.stderr, explored(root)["reasons"]) == ("", [])
    assert list(compiled_as_it_is(root)) == ["order.json"]


UNCONFIRMED = (
    "the path may change the app, and with no reset hook and no --confirm-repeat "
    "left, no confirmation may repeat it, so no baseline was captured for a1 "
    "(expect[0], pixel_diff) and nothing was published: declare a reset hook, or "
    "explore again with --confirm-repeat"
)


def test_a_picture_whose_path_cant_be_confirmed_publishes_nothing(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "qa"
    spec = order(root, preconditions="")
    saving = (planning(PICTURE), CLICK, binding("a1"), FINISH_SAVED)

    refused = explore(monkeypatch, on(app, spec), Scripted(*saving))

    assert refused.exit_code == 3, refused.output
    document = explored(root)
    assert (document["outcome"], document["published"]) == ("gave_up", None)
    assert document["reasons"] == [UNCONFIRMED]
    assert f"  {UNCONFIRMED}\n" in refused.stderr
    assert document["confirmation"] is None
    assert not (root / ".compiled").exists()

    # The person lets one confirmation repeat the save.
    args = [*on(app, spec), "--confirm-repeat"]
    repeated = explore(monkeypatch, args, Scripted(*saving))
    assert repeated.exit_code == 0, repeated.output
    assert script(root).confirmed is True
    was = compiled_as_it_is(root)
    assert len(was) == 2

    # And without it again, what it published stays as it was.
    again = explore(monkeypatch, [*on(app, spec), "--force"], Scripted(*saving))
    assert again.exit_code == 3, again.output
    assert explored(root)["reasons"] == [UNCONFIRMED]
    assert compiled_as_it_is(root) == was


UNFIT = (
    "spec 'héllo wörld': its ID names the folder that holds its pixel_diff "
    "baselines, so write it with ASCII letters, digits, ., _ or - and not starting "
    "with ."
)


@pytest.mark.parametrize("fault", ["the spec's ID", "a link"])
def test_a_picture_with_no_place_for_its_baseline_is_a_spec_error_before_the_browser(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    root = tmp_path / "qa"
    if fault == "a link":
        spec, name = order(root), "order"
        outside = tmp_path / "outside"
        outside.mkdir()
        place = root / ".compiled" / "baselines"
        place.parent.mkdir()
        place.symlink_to(outside)
        problem = f"{place}: a link, and explore writes only in {root}"
    else:
        name = "héllo wörld"
        spec, problem = order(root, name=name), UNFIT

    with monkeypatch.context() as unlaunched:
        refused = explore(unlaunched, on(app, spec), Scripted(*MOVES), browser=False)

    assert refused.exit_code == 5, refused.output
    assert problem in refused.stderr
    assert app.paths() == []

    # With no picture in the plan, it is explored as ever.
    monkeypatch.setitem(PAGES, "order", STAMP + "<p>Order 42</p>")
    moves = (planning(SHOWN), binding("a1", None), FINISH)
    fine = explore(monkeypatch, on(app, spec), Scripted(*moves))

    assert fine.exit_code == 0, fine.output
    assert (root / ".compiled" / f"{name}.json").is_file()
