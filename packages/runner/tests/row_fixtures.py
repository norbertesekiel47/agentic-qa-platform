"""Fixtures the row texts' tests share (#434): a page of our own that lists
plants to water, whose rows are alike in all but their text, each with a button
that only an icon marks; the rows a test composes from the page's own; the spec
that names a plant; and the script that waters it. Imported by its path, as
pytest names the runner's test modules (TESTING.md §1, Shared egress fixtures)."""

import json
import re
from collections.abc import Sequence
from functools import partial
from pathlib import Path
from typing import Any, Final

import pytest
from aqa_core.compiled import CompiledScript
from aqa_core.config import ProjectConfig
from aqa_core.project import load_spec
from aqa_core.spec import Spec
from aqa_runner.executor import replay

from packages.runner.tests import executor_fixtures as fx

_FILE = Path(__file__).resolve().parents[3] / "tests/fixtures/pages/rows/plants.html"
PAGE: Final = _FILE.read_text()
_LIST = re.search(r'<ul class="plants">(<li .*?</li>).*</ul>', PAGE)
assert _LIST is not None
# The page's first row, whose name and due day a test changes, and its icon.
_ROW: Final = _LIST[1]
[ICON] = re.findall("<svg.*</svg>", _ROW)
BUTTON: Final = f'<button class="icon">{ICON}</button>'

BASIL, THYME, THAI = "Sweet Basil", "Lemon Thyme", "Thai Basil"
WATER: Final = "the button that waters the plant the spec names"
WATERED: Final = "what the page says was watered"
ONE_SECOND: Final = ProjectConfig.model_validate({"budgets": {"resolve_seconds": 1}})
# What a run says of a control no locator finds alone, as it always did.
NOT_ALONE: Final = (
    "no locator of the grammar finds the button element alone for an action"
)


def row(name: str, due: str = "Due today", button: str = BUTTON) -> str:
    """The page's own row, of the plant `name`, due `due`, with `button`."""
    changed = _ROW.replace(BASIL, name).replace("Due today", due)
    return changed.replace(BUTTON, button)


def page(*rows: str, around: str = '<ul class="plants">ROWS</ul>') -> str:
    """The page with `rows` as its list's, put where `around` holds ROWS."""
    assert _LIST is not None
    return PAGE.replace(_LIST[0], around.replace("ROWS", "".join(rows)))


def a_spec(
    path: Path,
    config: ProjectConfig,
    *,
    goal: str = "The plants that are due are cared for.",
    steps: Sequence[str] = ("Water the sweet basil.",),
    expect: str = "The page says which plant was watered",
    start_url: str = "/page/plants",
) -> Spec:
    """The spec at `path`, which tells the reader what to water in `goal`, in
    `steps` or, wrongly, in `expect`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"---\nid: {path.name.removesuffix('.spec.md')}\ngoal: {json.dumps(goal)}\n"
        f"preconditions:\n  start_url: '{start_url}'\n"
        f"steps: {json.dumps(list(steps))}\nexpect:\n  - {json.dumps(expect)}\n---\n"
    )
    return load_spec(path, config)


def in_row(*words: str) -> dict[str, Any]:
    """The locator of the button in the row that holds each of `words`."""
    return {
        "css": "button.icon",
        "scope": {"css": "li.plant", "holds_text": list(words)},
    }


def script(
    *words: str,
    locators: Sequence[dict[str, Any]] = (),
    steps: Sequence[dict[str, Any]] = (),
    targets: dict[str, Any] | None = None,
) -> CompiledScript:
    """`steps`, then a click on the button in the row that holds each of
    `words`, the sweet basil by default, found by `locators` when given, then
    what the page says was watered, read."""
    return fx.compiled(
        [
            *steps,
            {
                "seq": 1,
                "action": "click",
                "target": "water",
                "side_effect": True,
                "side_effect_basis": "network: GET /did/sweet-basil",
            },
        ],
        targets={
            **(targets or {}),
            "water": {
                "semantic": WATER,
                "locators": list(locators) or [in_row(*(words or ("sweet basil",)))],
            },
            "watered": {"semantic": WATERED, "locators": [{"css": "#watered"}]},
        },
        assertions=[
            {
                "id": "a1",
                "expect_index": 0,
                "check": "text_in_target",
                "target": "watered",
                "text": f"{BASIL} watered",
            }
        ],
    )


def replayed(
    app: fx.App,
    tmp_path: Path,
    compiled: CompiledScript,
    html: str = PAGE,
    config: ProjectConfig = ONE_SECOND,
    **says: Any,
) -> fx.Run:
    """`compiled` replayed on `html`, with every locator at every use, for a
    spec that `says` what `a_spec` takes. A click that finds nothing waits out
    `config`'s `resolve_seconds`."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(fx.PAGES, "plants", html)
        patch.setattr(fx, "replay", partial(replay, every_locator=True))
        spec = a_spec(tmp_path / "qa" / "replay.spec.md", config, **says)
        return fx.run(app, tmp_path, compiled, config=config, spec=spec)


def presses(seen: list[tuple[str, str]]) -> list[str]:
    """The plants the app heard were watered, in order."""
    return [path.removeprefix("/did/") for _, path in seen if path.startswith("/did/")]
