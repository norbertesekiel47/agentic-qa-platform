"""Fixtures the tests of explore's `pixel_diff` checks share (#369): the order
spec, whose stamp is checked by its picture, the page that shows it, and the
scripted navigator's moves. Imported by its path, as pytest names the CLI's
test modules (TESTING.md §1, Shared egress fixtures)."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from aqa_core.compiled import CompiledScript, PixelDiff
from aqa_core.coverage_plan import CoveragePlan
from aqa_core.project import load_compiled, load_config
from langchain_core.messages import BaseMessage

from packages.runner.tests.explore_graph_fixtures import (
    SAVE,
    Move,
    calling,
    planned,
    ref,
    tool,
)
from packages.runner.tests.test_explore_confirm import RESET

PAGES_HERE = Path(__file__).resolve().parents[3] / "tests/fixtures/pages/pixel_diff"
STAMP = (PAGES_HERE / "stamp.html").read_text()
# The stamp with its seal in another colour.
RESEALED = STAMP.replace("#2e7d32", "#b3261e")
MEANING = "the order's paid stamp"
EXPECTED = "The order is stamped as paid"
# One attempt: no new one starts after a confirmation that failed.
ONCE = "budgets: { attempts: 1 }\n"

PICTURE = {"check": "pixel_diff", "target_meaning": MEANING}
SHOWN = {"check": "text_visible", "text": "Order 42"}
FINISH = calling("finish", {"steps": []})
FINISH_SAVED = calling("finish", {"steps": [1]})
CLICK = tool("click", lambda m: {"ref": ref(m, "button", "Save"), "meaning": SAVE})


def planning(*checks: dict[str, str]) -> Move:
    """The plan call's answer: the spec's one expectation, held by `checks`."""
    return planned(
        CoveragePlan.model_validate(
            {
                "expectations": [
                    {
                        "expect_index": 0,
                        "subject": MEANING,
                        "claim": "is on the order",
                        "checks": list(checks),
                    }
                ],
                "requires": [],
            }
        )
    )


def binding(check_id: str, role: str | None = "img", name: str = "Stamp") -> Move:
    """The move that binds `check_id` to the element with `role` and `name`,
    or to none."""

    def args(messages: Sequence[BaseMessage]) -> dict[str, object]:
        return {
            "check_id": check_id,
            "ref": None if role is None else ref(messages, role, name),
        }

    return tool("assert_check", args)


# The plan of one picture, its binding, and finish.
MOVES = (planning(PICTURE), binding("a1"), FINISH)


def order(
    root: Path, *, preconditions: str = RESET, config: str = "", name: str = "order"
) -> Path:
    """The order spec, with the ID `name`, under the spec root `root`, whose
    `config.yaml` holds `config`; the spec's path."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "config.yaml").write_text(ONCE + config)
    path = root / f"{name}.spec.md"
    path.write_text(
        f"---\nid: {name}\ngoal: A customer sees that their order is paid.\n"
        f"preconditions:\n  start_url: /page/order\n{preconditions}"
        f"expect:\n  - {EXPECTED}\n---\n"
    )
    return path


def script(root: Path) -> CompiledScript:
    """The published script of the order spec, read as replay reads it."""
    config = load_config(root / "config.yaml")
    return load_compiled(root / ".compiled" / "order.json", config)


def pictures(root: Path) -> list[PixelDiff]:
    """The published script's `pixel_diff` checks."""
    return [each for each in script(root).assertions if isinstance(each, PixelDiff)]


def baselines(root: Path) -> dict[str, bytes]:
    """Every file below `.compiled/baselines/`, by its path there."""
    place = root / ".compiled" / "baselines"
    return {
        path.relative_to(place).as_posix(): path.read_bytes()
        for path in place.rglob("*")
        if path.is_file()
    }


def compiled_as_it_is(root: Path) -> dict[str, tuple[bytes, int, int]]:
    """Every file under `.compiled/`, by its path there: its bytes, inode and
    modification time."""
    place = root / ".compiled"
    return {
        path.relative_to(place).as_posix(): (
            path.read_bytes(),
            path.stat().st_ino,
            path.stat().st_mtime_ns,
        )
        for path in place.rglob("*")
        if path.is_file()
    }


def records(root: Path) -> list[Path]:
    """The run records under the spec root `root`, oldest first."""
    return sorted((root / ".aqa" / "runs").iterdir(), key=lambda run: run.name)


def explored(root: Path, run: int = -1) -> dict[str, Any]:
    """The `explore.json` of the `run`-th record under `root`, the last by
    default."""
    document: dict[str, Any] = json.loads(
        (records(root)[run] / "explore.json").read_text()
    )
    return document
