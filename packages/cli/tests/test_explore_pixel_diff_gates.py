"""The gates a first baseline passes before `aqa explore` writes it into the
repository (ADR-0024's #369 amendment, whose table numbers them): each test
plants the fault in the page or the run, the confirmation's page alone where
it can, and finds no baseline and no script, or, after a `fill_secret`, a
baseline without the value. The capture's own refusals are
`test_executor_captured.py`'s, and publication's `test_publish_baselines.py`'s.
Real Chromium against the executor's fixture app, with a scripted model."""

import hashlib
import html
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import langsmith
import pytest
from aqa_runner import explore as runner_explore
from aqa_runner.egress import InfrastructureEvent
from aqa_runner.publication import publish
from aqa_runner.replays import replay_run

from packages.cli.tests.explore_pixel_fixtures import (
    CLICK,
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
    script,
)
from packages.cli.tests.test_explore_runs import explore, on
from packages.cli.tests.test_replay import replay
from packages.runner.tests.executor_fixtures import PAGES, App, serving_app
from packages.runner.tests.explore_graph_fixtures import Move, Scripted, ref, tool
from packages.runner.tests.screenshot_pages import RED_VALUE, UNBOUND
from packages.runner.tests.test_explore_attempts import before_resets
from packages.runner.tests.test_explore_confirm import RESET
from packages.runner.tests.test_pixel_diff import RED_BINDING, SECRET_PAGE, reds
from packages.runner.tests.test_publication import Faults, on_directory

ACCOUNT = "  account: { email: reader@example.test, password: { secret: RED } }\n"
SECRETS = f"secrets: {{ {RED_BINDING} }}\n"
# The stamp's page with one more thing the plan can check.
NUMBERED = STAMP + "<p>Order 42</p>"
BOTH = (planning(PICTURE, SHOWN), binding("a1"), binding("a2", None))
WITHHELD = "pixel_diff's screenshot was withheld"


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


@pytest.fixture
def secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AQA_SECRET_RED", RED_VALUE)


def confirmed_on(monkeypatch: pytest.MonkeyPatch, page: str) -> None:
    """Have the confirmation, and all after it, load `page`."""
    before_resets(monkeypatch, {1: lambda: monkeypatch.setitem(PAGES, "order", page)})


def captures(root: Path, run: int = -1) -> list[tuple[str, str, str | None]]:
    """What the last confirmation of the `run`-th run found of each check."""
    confirmation = explored(root, run)["confirmation"]
    return [
        (each["id"], each["outcome"], each["reason"])
        for each in confirmation["assertions"]
    ]


# Text the stamp's page draws into a canvas, so that only OCR reads it, and too
# large to misread: inside the stamp, and well below it.
def drawn(text: str, *, inside: bool) -> str:
    canvas = f"""<canvas id="drawn" width="230" height="40"></canvas><script>
        const pen = document.querySelector("#drawn").getContext("2d");
        pen.font = "bold 26px sans-serif";
        pen.fillText({json.dumps(text)}, 4, 30);
    </script>"""
    if inside:
        return STAMP.replace("Paid in full", canvas)
    return f'{STAMP}<div style="position:absolute;left:40px;top:320px">{canvas}</div>'


@pytest.mark.usefixtures("secret")
@pytest.mark.parametrize("inside", [True, False], ids=["inside", "outside"])
def test_a_page_that_draws_a_secret_no_step_fills_gets_no_baseline(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, inside: bool
) -> None:
    root = tmp_path / "qa"
    spec = order(root, preconditions=RESET + ACCOUNT, config=SECRETS)
    with monkeypatch.context() as leaking:
        confirmed_on(leaking, drawn(RED_VALUE, inside=inside))
        refused = explore(leaking, on(app, spec), Scripted(*MOVES))

    assert refused.exit_code == 3, refused.output
    assert captures(root) == [("a1", "not_evaluated", WITHHELD)]
    assert not (root / ".compiled").exists()

    # Text there that is no secret's is a picture like any other.
    monkeypatch.setitem(PAGES, "order", drawn(UNBOUND, inside=inside))
    fine = explore(monkeypatch, on(app, spec), Scripted(*MOVES))

    assert fine.exit_code == 0, fine.output
    assert len(baselines(root)) == 1


# Made-up values, fake as every one here is, that OCR misreads where the stamp
# draws them at 16 px. Each ID is neutral: pytest puts a test's in its
# environment, where a run refuses a value it binds (#215).
MISREAD = (
    "UdBJUPPuIc5PZFf0",
    "3pIouzz7EDmAVqqg",
    "IykYNGKY1vOPwdsB",
    "NE0ZjSU9l1j8fmzh",
)
SMALL = "font:16px sans-serif;color:#000"


def framed(markup: str) -> str:
    """`markup` in a frame inside a frame, both of the page's own."""
    for _ in range(2):
        srcdoc = html.escape(markup)
        markup = f'<iframe srcdoc="{srcdoc}" style="border:0;width:230px"></iframe>'
    return markup


@pytest.mark.parametrize(
    ("value", "place"),
    [*((value, str) for value in MISREAD), (MISREAD[0], framed)],
    ids=["first", "second", "third", "fourth", "in a frame in a frame"],
)
def test_a_secret_ocr_misreads_gets_no_baseline(
    app: App,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    value: str,
    place: Callable[[str], str],
) -> None:
    monkeypatch.setenv("AQA_SECRET_RED", value)
    root = tmp_path / "qa"
    spec = order(root, preconditions=RESET + ACCOUNT, config=SECRETS)
    markup = place(f'<p style="{SMALL}">{value}</p>')
    confirmed_on(monkeypatch, STAMP.replace("Paid in full", markup))

    refused = explore(monkeypatch, on(app, spec), Scripted(*MOVES))

    assert refused.exit_code == 3, refused.output
    assert captures(root) == [("a1", "not_evaluated", WITHHELD)]
    assert not (root / ".compiled").exists()


def filling(tool_name: str, **given: str) -> Move:
    """The move that fills the page's one field, named Secret, through the
    tool `tool_name`."""
    meaning = "the order's secret field"
    return tool(
        tool_name,
        lambda m: {"ref": ref(m, "textbox", "Secret"), "meaning": meaning, **given},
    )


# The order's page with a field, whose text is drawn in red, inside the target.
CARD = SECRET_PAGE.replace('id="badge"', 'id="badge" role="group" aria-label="Card"')
# The card writes what its field gets below it, in groups of four, as a page
# shows a card's number or a recovery code.
ECHOING = CARD.replace(
    "</div>",
    f"""<p id="echo" style="margin:0;{SMALL}">-</p></div><script>
        document.querySelector("input").addEventListener("input", (event) => {{
            const groups = event.target.value.match(/.{{1,4}}/g);
            document.querySelector("#echo").textContent = `Key: ${{groups.join(" ")}}`;
        }});
    </script>""",
)


@pytest.mark.parametrize("value", MISREAD, ids=["first", "second", "third", "fourth"])
def test_a_filled_secret_the_page_echoes_in_groups_gets_no_baseline(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("AQA_SECRET_RED", value)
    monkeypatch.setitem(PAGES, "order", CARD)
    root = tmp_path / "qa"
    spec = order(root, preconditions=RESET + ACCOUNT, config=SECRETS)
    fill = filling("fill_secret", name="RED")
    moves = (planning(PICTURE), fill, binding("a1", "group", "Card"), FINISH_SAVED)
    confirmed_on(monkeypatch, ECHOING)

    refused = explore(monkeypatch, on(app, spec), Scripted(*moves))

    assert refused.exit_code == 3, refused.output
    assert captures(root) == [("a1", "not_evaluated", WITHHELD)]
    assert not (root / ".compiled").exists()


@pytest.mark.usefixtures("secret")
@pytest.mark.parametrize(
    ("fill", "red"),
    [
        (filling("fill_secret", name="RED"), False),
        (filling("fill", text=UNBOUND), True),
    ],
    ids=["the red test secret", "an unbound value"],
)
def test_a_baseline_after_a_secret_is_filled_is_cut_from_the_masked_render(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fill: Move, *, red: bool
) -> None:
    monkeypatch.setitem(PAGES, "order", CARD)
    root = tmp_path / "qa"
    spec = order(root, preconditions=RESET + ACCOUNT, config=SECRETS)
    moves = (planning(PICTURE), fill, binding("a1", "group", "Card"), FINISH_SAVED)

    result = explore(monkeypatch, on(app, spec), Scripted(*moves))

    assert result.exit_code == 0, result.output
    [check] = pictures(root)
    [(path, image)] = baselines(root).items()
    assert check.baseline == path
    assert (reds(image) > 0) is red

    # Strict replay captures the page in the same way, so it is the same.
    same = replay(monkeypatch, on(app, spec))
    assert same.exit_code == 0, same.output


def test_a_later_check_that_fails_takes_the_crop_with_it(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(PAGES, "order", NUMBERED)
    root = tmp_path / "qa"
    spec = order(root)
    confirmed_on(monkeypatch, STAMP)

    refused = explore(monkeypatch, on(app, spec), Scripted(*BOTH, FINISH))

    assert refused.exit_code == 3, refused.output
    found = [(check_id, outcome) for check_id, outcome, _ in captures(root)]
    assert found == [("a1", "captured"), ("a2", "failed")]
    assert not (root / ".compiled").exists()


def test_a_run_interrupted_after_its_confirmation_passed_publishes_nothing(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "qa"

    async def interrupted(*args: Any, **kwargs: Any) -> Any:
        result = await replay_run(*args, **kwargs)
        event = InfrastructureEvent("late.example.test", 443, "no address accepted")
        args[1].gate.infrastructure_events.append(event)
        return result

    monkeypatch.setattr(runner_explore, "replay_run", interrupted)

    refused = explore(monkeypatch, on(app, order(root)), Scripted(*MOVES))

    assert refused.exit_code == 13, refused.output
    assert captures(root) == [("a1", "captured", None)]
    assert explored(root)["published"] is None
    assert not (root / ".compiled").exists()


def test_a_later_attempt_publishes_its_own_crop_and_no_earlier_ones(
    app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(PAGES, "order", NUMBERED)
    root = tmp_path / "qa"
    # The first confirmation sees another seal and no order number, so it
    # takes a crop and fails; the second attempt's page is the first's.
    before_resets(
        monkeypatch,
        {
            1: lambda: monkeypatch.setitem(PAGES, "order", RESEALED),
            2: lambda: monkeypatch.setitem(PAGES, "order", NUMBERED),
        },
    )
    # Another path the second time: the same one passing would be flaky.
    moves = (*BOTH, FINISH, CLICK, *BOTH[1:], FINISH_SAVED)
    args = [*on(app, order(root)), "--budget", "attempts=2"]

    result = explore(monkeypatch, args, Scripted(*moves))

    assert result.exit_code == 0, result.output
    [check] = pictures(root)
    [(path, image)] = baselines(root).items()
    assert check.baseline == path
    assert check.baseline_sha256 == f"sha256:{hashlib.sha256(image).hexdigest()}"
    monkeypatch.setitem(PAGES, "order", NUMBERED)
    same = replay(monkeypatch, on(app, root / "order.spec.md"))
    assert same.exit_code == 0, same.output


CHANGED = (
    "a baseline didn't read back as the script pins it: pixel_diff's baseline file "
    "isn't the one baseline_sha256 pins"
)


def install_refused(faults: Faults, _root: Path) -> None:
    faults.rename()


def baseline_changed(faults: Faults, root: Path) -> None:
    """Each new baseline is overwritten once its folder is forced to disk."""
    was = baselines(root)

    def fsync(handle: int) -> None:
        faults.fsync(handle)
        if on_directory(handle):
            for path in set(baselines(root)) - set(was):
                (root / ".compiled" / "baselines" / path).write_bytes(b"theirs")

    faults.patch.setattr("os.fsync", fsync)


@pytest.mark.parametrize(
    ("fault", "exit_code", "words"),
    [
        (install_refused, 15, "the compiled script couldn't be written"),
        (
            baseline_changed,
            3,
            CHANGED,
        ),
    ],
    ids=["the script's install", "the read-back"],
)
def test_a_failure_part_way_names_the_new_baseline_and_keeps_the_old_script(
    app: App,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: Callable[[Faults, Path], None],
    *,
    exit_code: int,
    words: str,
) -> None:
    root = tmp_path / "qa"
    spec = order(root)
    assert explore(monkeypatch, on(app, spec), Scripted(*MOVES)).exit_code == 0
    was, old = compiled_as_it_is(root), script(root)

    async def faulty(*args: Any, **kwargs: Any) -> None:
        with monkeypatch.context() as patch:
            fault(Faults(patch), root)
            await publish(*args, **kwargs)

    monkeypatch.setattr(runner_explore, "publish", faulty)
    monkeypatch.setitem(PAGES, "order", RESEALED)
    failed = explore(monkeypatch, [*on(app, spec), "--force"], Scripted(*MOVES))

    assert failed.exit_code == exit_code, failed.output
    now = compiled_as_it_is(root)
    [new] = set(now) - set(was)
    assert explored(root)["published"] is None
    left = (
        "these new baseline files stay, and no script names them, so look at each, "
        "or delete it, before you commit"
    )
    assert explored(root)["reasons"] == [f"{words}; {left}: .compiled/{new}"]
    # Everything there before is as it was, and still replays.
    assert {path: now[path] for path in was} == was
    assert script(root) == old
    monkeypatch.setitem(PAGES, "order", STAMP)
    same = replay(monkeypatch, on(app, spec))
    assert same.exit_code == 0, same.output
