"""What `test_report_page.py` and `test_report_browser.py` share (#249): real runs
on #240's drift pages, one per outcome the report pins, one that binds a test
secret and one whose heal gave up (#313), and a verified replay on #256's red badge
page, its verifier scripted (#395), each made once per module and copied for a test,
which may edit its copy as a person could; `aqa report` of a copy; and the page read
back as a tree."""

import json
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import langsmith
import pytest
import typer.testing
from aqa_cli import replay as replay_module
from aqa_cli import run as run_module
from aqa_cli.main import app as aqa
from aqa_core.compiled import CompiledScript

from packages.cli.tests.test_replay import committed
from packages.cli.tests.test_run import KEY, order_at
from packages.runner.tests.drift_fixtures import order_spec, page, serving
from packages.runner.tests.executor_fixtures import compiled
from packages.runner.tests.explore_graph_fixtures import Scripted
from packages.runner.tests.heal_fixtures import NO_POINT, NO_TOOL, rebinding
from packages.runner.tests.secret_fixtures import BOUND_AT_START, OTHER_FAKE_VALUE
from packages.runner.tests.verified_fixtures import BADGE, badge_spec, replying
from packages.runner.tests.verified_fixtures import page as badge_page
from packages.runner.tests.verified_fixtures import serving as serving_badge

# The goal every drift page's spec has.
GOAL = "A customer finds out when their order ships."
# How a run's line gives its outcome, time and cost.
_LINE = re.compile(
    r"(?P<outcome>\S+) (order|badge): (?P<seconds>\d+\.\ds), "
    r"(?P<cost>(verified )?\$[0-9.]+)"
)


@dataclass(frozen=True)
class Ran:
    """A finished run: its spec root, its record, and what it printed."""

    root: Path
    record: Path
    stdout: str
    stderr: str

    @property
    def seconds(self) -> str:
        """The time its line gave, as `<s>s`."""
        return self._line()["seconds"]

    @property
    def cost(self) -> str:
        """The cost its line gave, as `$<cost>`, or `verified $<cost>`."""
        return self._line()["cost"]

    @property
    def diff(self) -> list[str]:
        """The heal proposal's diff it printed, as `test_run.printed_diff` reads
        it."""
        lines = [line.removeprefix("  ") for line in self.stderr.splitlines()]
        return lines[lines.index("--- a/.compiled/order.json") :]

    def _line(self) -> dict[str, str]:
        found = _LINE.match(self.stdout or self.stderr)
        assert found is not None, self.stdout + self.stderr
        return found.groupdict()

    def replay_json(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads((self.record / "replay.json").read_text())
        return loaded

    def edit_replay_json(self, edit: Callable[[dict[str, Any]], object]) -> None:
        document = self.replay_json()
        edit(document)
        (self.record / "replay.json").write_text(json.dumps(document, indent=2))


def _the_record(root: Path) -> Path:
    [record] = (root / ".aqa" / "runs").iterdir()
    return record


def replayed(root: Path, html: str, script: CompiledScript, expectation: str) -> Ran:
    """`aqa replay` of the order spec under `root`, expecting `expectation`, with
    `script` committed, against the drift page `html`."""
    spec = committed(order_spec(root, expectation), script)
    with serving(html) as app:
        result = typer.testing.CliRunner().invoke(
            aqa, ["replay", str(spec), "--url", app.origin]
        )
    return Ran(root, _the_record(root), result.stdout, result.stderr)


def replayed_with_a_secret(root: Path, script: CompiledScript, expectation: str) -> Ran:
    """`replayed` of the clean order page, with the spec binding a test secret, so
    its evidence takes the withheld form (ADR-0026's #47 amendment)."""
    spec = order_spec(root, expectation)
    account = "{ email: reader@example.test, password: { secret: TEST_PASSWORD } }"
    spec.write_text(
        spec.read_text().replace(
            "preconditions:\n", f"preconditions:\n  account: {account}\n"
        )
    )
    config = root / "config.yaml"
    config.write_text(f"{config.read_text()}secrets: {{ {BOUND_AT_START} }}\n")
    committed(spec, script)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("AQA_SECRET_TEST_PASSWORD", OTHER_FAKE_VALUE)
        with serving(page("order")) as app:
            result = typer.testing.CliRunner().invoke(
                aqa, ["replay", str(spec), "--url", app.origin]
            )
    return Ran(root, _the_record(root), result.stdout, result.stderr)


def _healing(root: Path, client: Scripted) -> Ran:
    """`aqa run` of the order spec under `root` on the moved page, with `client`
    as the healer's model."""
    spec = order_at(root)
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("ANTHROPIC_API_KEY", KEY)
            patch.setattr(run_module, "AnthropicClient", client)
            with serving(page("moved")) as app:
                result = typer.testing.CliRunner().invoke(
                    aqa, ["run", str(spec), "--url", app.origin]
                )
    finally:
        # A router switches LangSmith's tracing off for the whole process.
        langsmith.configure(enabled=None, client=None)
    return Ran(root, _the_record(root), result.stdout, result.stderr)


def healed(root: Path) -> Ran:
    """`aqa run` of the order spec under `root` on the moved page, whose scripted
    healer rebinds the toggle: a run that ends `drift_consistent`."""
    return _healing(root, Scripted(rebinding("button", "Show details")))


def unhealed(root: Path) -> Ran:
    """`aqa run` of the order spec under `root` on the moved page, whose scripted
    healer calls no tool, nor does its vision fallback (#252): its heal gives up,
    so step 1 keeps a screenshot of its own beside the heal's first look (#313)."""
    return _healing(root, Scripted(NO_TOOL, NO_POINT))


# What the verified run's spec expects of the badge: a check for the verifier on
# each of the first four, and a strict one on the last.
LOOKED_AT = (
    "The status badge is green",
    "The status badge has square corners",
    "The status badge shows no text",
    "The status badge fills no more than half the page",
)
IN_SIGHT = "The status badge is in view"
# What its scripted verifier says of the first three, and what it cites of the
# third, which aqa didn't give it.
RATIONALES = (
    "The badge in the screenshot is a solid red rectangle, not green.",
    "All four corners of the badge are drawn square.",
    "The badge is a plain block of colour with no text on it.",
)
MISCITED = ["verified/approved/screenshot.png", "e404"]


def _badge_script() -> CompiledScript:
    """The badge spec's script: `a1` to `a4` for the verifier, and `a5` strict, one
    for each expectation."""
    script = compiled(
        [{"seq": 1, "action": "navigate", "url": "/page/badge", "side_effect": False}],
        targets={"badge": BADGE},
        assertions=[
            *(
                {
                    "id": f"a{index + 1}",
                    "expect_index": index,
                    "check": "model_verify",
                    "target": "badge",
                }
                for index in range(len(LOOKED_AT))
            ),
            {
                "id": "a5",
                "expect_index": len(LOOKED_AT),
                "check": "visible_unoccluded",
                "target": "badge",
                "min_size_px": [1, 1],
                "in_viewport": True,
            },
        ],
    )
    # `compiled` covers the first expectation alone.
    document = script.model_dump(mode="json", exclude_none=True)
    document["coverage"]["expectations"] = [
        {
            "expect_index": check["expect_index"],
            "subject": "the badge",
            "claim": "is as expected",
            "assertions": [check["id"]],
        }
        for check in document["assertions"]
    ]
    return CompiledScript.model_validate_json(json.dumps(document))


def looked_at(root: Path) -> Ran:
    """`aqa replay --mode verified` of the badge spec under `root` on the red badge
    page (#395), its verifier scripted. In one record: `a1` fails, `a2` passes, `a3`
    is a `pass` that cites other references, so inconclusive, `a4` is stopped by the
    budget, which three replies at $0.003 pass, and `a5`, a strict check, passes."""
    expected = [f"{{ text: {text}, visual: model }}" for text in LOOKED_AT]
    spec = badge_spec(
        root,
        _badge_script(),
        expectation="\n  - ".join([*expected, IN_SIGHT]),
        config="budgets: { resolve_seconds: 2, verified_model_usd: 0.008 }\n",
    )
    green, square, bare = RATIONALES
    client = Scripted(
        replying("expectation_violated", rationale=green),
        replying("pass", rationale=square),
        replying("pass", MISCITED, rationale=bare),
    )
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("ANTHROPIC_API_KEY", KEY)
            patch.setattr(replay_module, "AnthropicClient", client)
            with serving_badge(badge_page("red")) as app:
                result = typer.testing.CliRunner().invoke(
                    aqa,
                    ["replay", "--mode", "verified", str(spec), "--url", app.origin],
                )
    finally:
        # A router switches LangSmith's tracing off for the whole process.
        langsmith.configure(enabled=None, client=None)
    return Ran(root, _the_record(root), result.stdout, result.stderr)


def copied(ran: Ran, to: Path) -> Ran:
    """`ran`'s spec root copied under `to`, links as they are."""
    root = shutil.copytree(ran.root, to / "qa", symlinks=True)
    return Ran(root, root / ".aqa" / "runs" / ran.record.name, ran.stdout, ran.stderr)


def reported(ran: Ran, monkeypatch: pytest.MonkeyPatch) -> typer.testing.Result:
    """`aqa report <id>` of `ran`'s record, from its spec root."""
    monkeypatch.chdir(ran.root)
    return typer.testing.CliRunner().invoke(aqa, ["report", ran.record.name])


@dataclass
class Element:
    """An element of a page, its attributes, and what it holds."""

    tag: str
    attrs: dict[str, str | None]
    children: list[Element | str] = field(default_factory=list)

    @property
    def text(self) -> str:
        """The text it holds, its descendants' included, as a browser lays it
        out: a block apart from what is around it, spaces collapsed."""
        parts = [
            c if isinstance(c, str) else f" {c.text} " if c.tag in _BLOCKS else c.text
            for c in self.children
        ]
        return " ".join("".join(parts).split())

    @property
    def raw_text(self) -> str:
        """The text it holds, as it is."""
        return "".join(c if isinstance(c, str) else c.raw_text for c in self.children)

    def all(self, test: Callable[[Element], bool]) -> list[Element]:
        """Every element below it that `test` takes, in document order."""
        found = []
        for child in self.children:
            if isinstance(child, Element):
                if test(child):
                    found.append(child)
                found.extend(child.all(test))
        return found

    def one(self, test: Callable[[Element], bool]) -> Element:
        [found] = self.all(test)
        return found


def having(name: str, value: str | None = None) -> Callable[[Element], bool]:
    """A test for an element with the attribute `name`, of `value` when given."""
    return lambda e: name in e.attrs and (value is None or e.attrs[name] == value)


def tagged(tag: str) -> Callable[[Element], bool]:
    return lambda e: e.tag == tag


_VOID = frozenset({"meta", "br", "hr", "img", "input", "link", "wbr", "source"})
# The elements the page lays out as blocks, its flex and grid items included.
_BLOCKS = frozenset(
    {
        "blockquote",
        "button",
        "dd",
        "div",
        "dl",
        "dt",
        "figcaption",
        "figure",
        "h1",
        "h2",
        "h3",
        "header",
        "li",
        "main",
        "ol",
        "p",
        "pre",
        "section",
        "ul",
    }
)


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Element("#document", {})
        self.open = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        element = Element(tag, dict(attrs))
        self.open[-1].children.append(element)
        if tag not in _VOID:
            self.open.append(element)

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID:
            return
        while self.open[-1].tag != tag:
            self.open.pop()
        self.open.pop()

    def handle_data(self, data: str) -> None:
        self.open[-1].children.append(data)


def tree(html: str) -> Element:
    """`html` as a tree of elements."""
    builder = _Builder()
    builder.feed(html)
    builder.close()
    return builder.root
