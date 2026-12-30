"""Tests for overlays.py and for all that an overlay reaches: `run.py --overlay`, its
plan, its healers, `--resume`, the test split and the results file (#393; ADR-0007's
2026-12-24 amendment on overlays).

Docker, git, the runs and the model client are faked as in test_run.py, and every
command runs in a throwaway repository with overlay files of its own. `MatrixTests`
alone reads the committed ones, with both apps' configs, and it runs nothing.

Run: uv run pytest bench/harness/test_overlays.py
"""

import json
import os
import tempfile
import threading
import unittest
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import flags
import manifest
import overlays
import results
import run
import run_inputs
import run_report
import scoring
import starts
from aqa_core.config import Effort, ModelRole, ModelRoleName
from aqa_core.model_costs import Usage
from aqa_core.model_roles import RoutedModel, resolve_roles
from aqa_core.price_map import vendored
from aqa_core.project import Project, load_config, load_project
from aqa_runner.chat_client import ChatClient, Reply
from aqa_runner.heal import Healing
from aqa_runner.model_turns import Spending
from aqa_runner.redaction import Redactor
from aqa_runner.strict_replay import Replayed, StrictRun
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.tools import BaseTool
from pydantic import BaseModel
from results_table import render
from test_flake import FlakeTestCase
from test_pilot import FlagDocker, FlagServer, case
from test_pilot_replay import COMPILED
from test_results import ResultsTestCase, resigned
from test_results_table import document
from test_resume import RefusalTestCase as ResumeRefusalTestCase
from test_run import (
    BENIGN,
    HEALED,
    End,
    FakeRuns,
    KeyedDocker,
    RunTestCase,
    ScriptedClient,
    picks,
)
from test_run_test_split import GuardTestCase, StoppedTestCase
from test_starts import Repo

FOLDER = Path("bench/overlays")
# Each overlay's one value (ADR-0007's 2026-12-10 amendment, D4).
MATRIX = {
    "tree-only": ("heal.perception", "tree_only"),
    "vision-only": ("heal.perception", "vision_only"),
    "healer-haiku": ("roles.healer.model", "claude-haiku-4-5"),
    "healer-opus": ("roles.healer.model", "claude-opus-5-5"),
    "vision-fallback-haiku": ("roles.vision_fallback.model", "claude-haiku-4-5"),
    "vision-fallback-opus": ("roles.vision_fallback.model", "claude-opus-5-5"),
}
# The verifier's two, which `verified.py` alone takes (#485).
VERIFIERS = {
    "verifier-haiku": ("roles.verifier.model", "claude-haiku-4-5"),
    "verifier-opus": ("roles.verifier.model", "claude-opus-5-5"),
}
UNKNOWN = (
    "--overlay: not one of healer-haiku, healer-opus, tree-only, verifier-haiku, "
    "verifier-opus, vision-fallback-haiku, vision-fallback-opus, vision-only"
)
UNREAD = "can't be read as a plain file"
UNFIT = (
    "not an overlay: it sets one or more of heal.perception, roles.healer.model, "
    "roles.vision_fallback.model and roles.verifier.model, each to a value the config "
    "takes, and nothing else"
)
UNUSABLE = "not a model that this role can use"
UNCHANGED = "the app's config has this already, so it changes nothing"
UNCALLED = "no heal calls this role under the run's heal.perception"
UNVERIFIED = "a verified replay calls the verifier alone, so this changes nothing"
DEV_ONLY = "only for the dev split"
# The four refusals of the test split, each in words of its own.
GUARDED = "--split test: --overlay: the test split runs on the committed config alone"
UNRECORDED = (
    "overlay: a run of the test split has none, so no start record is this plan's"
)
UNPUBLISHED = "overlay: a run of the test split has none"
UNSTARTED = (
    "kind: a verified run is of the dev split alone, so no start record is this plan's"
)
AT = "at the report's commit"
HEALER, VISION = "roles.healer.model", "roles.vision_fallback.model"
VERIFIER = "roles.verifier.model"
HAIKU, OPUS, SONNET = "claude-haiku-4-5", "claude-opus-5-5", "claude-sonnet-5-5"


def piece(key: str, value: object) -> Any:
    """The piece of a config that sets `key`, nested as the config nests it."""
    for name in reversed(key.split(".")):
        value = {name: value}
    return value


def lay(root: Path) -> None:
    """Every overlay's file below `root`, each with text that no refusal may show."""
    (root / FOLDER).mkdir(parents=True)
    for name, (key, value) in (MATRIX | VERIFIERS).items():
        text = f"# fake-comment\n{json.dumps(piece(key, value))}\n"
        (root / FOLDER / f"{name}.yaml").write_text(text)


def recorded(root: Path, name: str) -> dict[str, Any]:
    """The overlay `name` as a plan has it."""
    key, value = (MATRIX | VERIFIERS)[name]
    digest = sha256((root / FOLDER / f"{name}.yaml").read_bytes()).hexdigest()
    return {"name": name, "values": {key: value}, "hash": f"sha256:{digest}"}


@contextmanager
def told() -> Iterator[list[str]]:
    """What the block, and each process that it starts, writes to the real stderr."""
    said: list[str] = []
    with tempfile.TemporaryFile() as file:
        kept = os.dup(2)
        os.dup2(file.fileno(), 2)
        try:
            yield said
        finally:
            os.dup2(kept, 2)
            os.close(kept)
        file.seek(0)
        said.append(file.read().decode())


class NotingClient(ScriptedClient):
    """Notes each model that the router builds a client for."""

    def __init__(self, *moves: Any) -> None:
        super().__init__(*moves)
        self.models: list[str] = []

    def __call__(self, _model: RoutedModel, _effort: Effort | None) -> ChatClient:
        self.models.append(_model.name)
        return super().__call__(_model, _effort)


class LongClient(NotingClient):
    """Each answer has 1,000 output tokens too."""

    async def call(
        self,
        messages: Sequence[BaseMessage],
        _tools: Sequence[BaseTool],
        _schema: type[BaseModel] | None,
    ) -> Reply:
        reply = await super().call(messages, _tools, _schema)
        given = reply.usage.input_tokens
        usage = Usage(input_tokens=given, cached_input_tokens=0, output_tokens=1000)
        return replace(reply, usage=usage)


class WatchedRuns(FakeRuns):
    """Fake runs that keep the healer each was given, and call each role it may call."""

    healings: list[Healing]

    async def __call__(
        self, strict: StrictRun, scan: Redactor, heal: run.HealFactory
    ) -> Replayed:
        built: list[tuple[Healing, Spending]] = []

        def noting(spending: Spending) -> Healing:
            built.append((heal(spending), spending))
            return built[0][0]

        ended = await super().__call__(strict, scan, noting)
        ((healing, spending),) = built
        for role in healing.roles:
            asked = [HumanMessage("fake-request")]
            await healing.router.call(role, "heal", asked, spend=spending.spend())
        self.healings.append(healing)
        return ended


class MatrixTests(unittest.TestCase):
    """The committed files, over both apps' committed configs."""

    def test_the_six_files_are_the_matrix_and_each_changes_one_value(self) -> None:
        root, every = manifest.REPO_ROOT, MATRIX | VERIFIERS
        found = {path.name for path in (root / FOLDER).iterdir()}
        self.assertEqual(found, {f"{name}.yaml" for name in every})
        self.assertEqual(overlays.NAMES, tuple(sorted(every)))
        for app in ("conduit", "medusa"):
            config = load_config(root / manifest.APPS / app / "qa" / "config.yaml")
            for name, (key, value) in every.items():
                with self.subTest(app, overlay=name):
                    overlay = overlays.read(root, name)
                    self.assertEqual(overlay._asdict(), recorded(root, name))
                    mode: scoring.Mode = "verified" if name in VERIFIERS else "run"
                    laid = overlays.laid(config, overlay, "dev", mode)
                    wanted = config.model_dump()
                    if key == "heal.perception":
                        wanted["heal"]["perception"] = value
                    else:
                        role = cast(ModelRoleName, key.split(".")[1])
                        plain = ModelRole(model=value).model_dump()
                        self.assertNotIn(role, wanted["roles"])
                        wanted["roles"][role] = plain
                        model = resolve_roles(laid, vendored())[role].model
                        self.assertEqual(
                            (model.name, model.info.source), (value, "map")
                        )
                    self.assertEqual(laid.model_dump(), wanted)
                    self.assertNotEqual(laid, config)


class OverlaidTestCase(RunTestCase):
    """A `Bench` with every overlay. Without `models`, each model has the map's price."""

    client: NotingClient

    def setUp(self) -> None:
        super().setUp()
        self.root = self.bench.root
        lay(self.root)
        del self.bench.config["models"]

    def fresh(self, name: str) -> None:
        super().fresh(name)
        self.client = NotingClient()
        self.runs = FakeRuns(self.docker, self.client, self.out)

    def write(self, name: str, content: str | bytes) -> None:
        """The file of the overlay `name`: bytes as they are, and text with a comment."""
        text = f"{content}\n# fake-comment\n" if isinstance(content, str) else ""
        raw = content if isinstance(content, bytes) else text.encode()
        (self.root / FOLDER / f"{name}.yaml").write_bytes(raw)


class ConfigTests(OverlaidTestCase):
    """The one config that a plan and every run's healer are made from."""

    def selected(self, overlay: str | None = None) -> run_inputs.Selection:
        self.bench.save()
        return run_inputs.select(self.root, "conduit", "dev", (), (), overlay=overlay)

    def test_a_role_keeps_all_that_the_overlay_does_not_name(self) -> None:
        self.bench.config |= {
            "roles": {
                "healer": {"effort": "low", "fallback": SONNET},
                "navigator": {"model": HAIKU},
            },
            "budgets": {"heal_model_usd": 0.2},
            "heal": {"perception": "tree_only"},
        }
        wanted = self.selected().project.config.model_dump()
        wanted["roles"]["healer"]["model"] = OPUS
        self.assertEqual(
            self.selected("healer-opus").project.config.model_dump(), wanted
        )

    def test_every_runs_healer_is_the_plans(self) -> None:
        """The healer that each run was given, not only its config: its perception, the
        roles it may call, and the model that the router asks the factory for."""
        self.bench.config["roles"] = {"healer": {"effort": "low", "fallback": SONNET}}
        for name in (None, *MATRIX):
            with self.subTest(name):
                self.fresh(name or "none")
                watched = WatchedRuns(self.docker, self.client, self.out)
                watched.healings = []
                self.runs = watched
                code, _ = self.ended(*(() if name is None else ("--overlay", name)))
                plan = self.document("plan.json")
                self.assertEqual((code, len(watched.healings)), (0, 8))
                for healing in watched.healings:
                    self.assertEqual(healing.perception, plan["perception"])
                    called = {role: routed(healing, role) for role in healing.roles}
                    self.assertEqual(called, plan["models"])
                asked = [each["model"] for each in plan["models"].values()]
                self.assertEqual(self.client.models, asked * 8)
                if name is not None:
                    key, value = MATRIX[name]
                    held = {
                        f"roles.{role}.model": each["model"]
                        for role, each in plan["models"].items()
                    }
                    held["heal.perception"] = plan["perception"]
                    self.assertEqual(held[key], value)

    def test_a_config_that_changes_after_the_selection_reaches_no_run(self) -> None:
        self.bench.save()
        chosen = run_inputs.select(self.root, "conduit", "dev", (), ())
        config = self.bench.qa() / "config.yaml"
        other = self.bench.config | {"heal": {"perception": "tree_only"}}
        config.write_text(json.dumps(other))
        self.assertEqual(load_config(config).heal.perception, "tree_only")
        runs = run_inputs.strict_runs(chosen, flags.stack_for("conduit"))
        self.assertEqual([each.config for each in runs], [chosen.project.config] * 2)
        self.assertEqual({each.config.heal.perception for each in runs}, {"hybrid"})

    def test_a_whole_command_loads_the_project_once(self) -> None:
        loaded: list[Path] = []

        def noting(root: Path) -> Project:
            loaded.append(root)
            return load_project(root)

        with (
            patch("run_inputs.load_project", noting),
            patch("pilot_inputs.load_project", noting),
        ):
            code, _ = self.ended("--overlay", "tree-only")
        self.assertEqual((code, loaded), (0, [self.bench.qa()]))


def routed(healing: Healing, role: ModelRoleName) -> dict[str, object]:
    """What `healing`'s router calls for `role`, as a plan has it."""
    found = healing.router.roles[role]
    return {
        "provider": found.model.provider,
        "model": found.model.name,
        "effort": found.effort,
        "fallback": None if found.fallback is None else found.fallback.name,
    }


class RecordTests(OverlaidTestCase):
    def made(self, *extra: str) -> Any:
        """The plan of a command that completes, once its report has all of it."""
        self.fresh("-".join(("out", *extra)))
        code, report = self.ended(*extra)
        plan = self.document("plan.json")
        self.assertEqual((code, run_report.plan_of(report)), (0, plan))
        return plan

    def test_the_plan_and_the_report_name_the_overlay_and_the_perception(self) -> None:
        plain = self.made()
        self.assertEqual((plain["overlay"], plain["perception"]), (None, "hybrid"))
        for name, changed in {
            "healer-haiku": {"models", "overlay"},
            "vision-only": {"models", "overlay", "perception"},
        }.items():
            with self.subTest(name):
                plan = self.made("--overlay", name)
                self.assertEqual(plan["overlay"], recorded(self.root, name))
                self.assertEqual(plan.keys(), plain.keys())
                differ = {key for key in plan if plan[key] != plain[key]}
                self.assertEqual(differ, changed)
        self.assertEqual(plan["perception"], "vision_only")

    def test_the_first_line_names_the_overlay(self) -> None:
        for option, said in (
            ((), "conduit, dev split, partial: 2 planned runs, "),
            (
                ("--overlay", "healer-haiku"),
                "conduit, dev split, overlay healer-haiku, partial: 2 planned runs, ",
            ),
        ):
            with self.subTest(option):
                self.fresh("-".join(("out", *option)))
                narrowed = ("--case", BENIGN, "--spec", "alpha")
                code, shown = self.command(*narrowed, *option)
                self.assertEqual((code, shown[: len(said)]), (0, said))


class RefusalTests(OverlaidTestCase):
    """Each bad input, with exactly what is said of it."""

    def refused(self, name: str, said: str) -> None:
        code, shown = self.command("--overlay", name)
        self.assertEqual((code, shown), (2, f"error: {said}\n"))
        self.assertEqual((self.docker.calls, self.runs.seen), ([], []))
        self.assertFalse(self.out.exists())
        with self.assertRaises(ValueError) as raised:
            run_inputs.select(self.root, "conduit", "dev", (), (), overlay=name)
        self.assertEqual(str(raised.exception), said)
        self.assertIsNone(raised.exception.__cause__)
        self.assertIsNone(raised.exception.__context__)

    def refuses(self, name: str, said: str) -> None:
        """What is said of the file of the overlay `name`."""
        self.refused(name, f"{FOLDER}/{name}.yaml: {said}")

    def test_a_name_that_is_not_one_of_the_six(self) -> None:
        """No path is made of one, so not even a file of its name is taken."""
        self.write("fake-other", (self.root / FOLDER / "tree-only.yaml").read_bytes())
        there = str(self.root / FOLDER / "tree-only")
        names = ("fake-other", "", "Tree-Only", "tree-only.yaml", "../tree-only")
        with patch("overlays.read_below", side_effect=AssertionError):
            for name in (*names, "./tree-only", "tree-only ", there, f"{there}.yaml"):
                with self.subTest(name):
                    self.refused(name, UNKNOWN)

    def test_a_file_that_is_no_plain_file(self) -> None:
        folder = self.root / FOLDER
        path, aside = folder / "tree-only.yaml", self.root / "aside"

        def link() -> None:
            path.rename(aside)
            path.symlink_to(aside)

        def linked_folder() -> None:
            folder.rename(aside)
            folder.symlink_to(aside)

        def directory() -> None:
            path.rename(aside)
            path.mkdir()

        def pipe() -> None:
            path.rename(aside)
            os.mkfifo(path)

        def back() -> None:
            path.unlink()
            aside.rename(path)

        def folder_back() -> None:
            folder.unlink()
            aside.rename(folder)

        def directory_back() -> None:
            path.rmdir()
            aside.rename(path)

        ways: dict[str, tuple[Callable[[], object], Callable[[], object]]] = {
            "missing": (lambda: path.rename(aside), lambda: aside.rename(path)),
            "a link": (link, back),
            "behind a linked folder": (linked_folder, folder_back),
            "a folder": (directory, directory_back),
            "a pipe": (pipe, back),
            "unreadable": (lambda: path.chmod(0), lambda: path.chmod(0o644)),
        }
        for name, (change, undo) in ways.items():
            with self.subTest(name):
                change()
                self.refuses("tree-only", UNREAD)
                undo()
        self.assertEqual(self.command("--overlay", "tree-only")[0], 0)

    def test_a_file_that_is_no_overlay(self) -> None:
        good = "heal: { perception: tree_only }"
        wrong: dict[str, str | bytes] = {
            "not UTF-8": good.encode() + b" # \xff fake-text",
            "a key twice": f"{good}\nheal: {{ perception: fake-value }}",
            "a deeper key twice": "heal: { perception: tree_only, perception: hybrid }",
            "an alias": "heal: &fake-a { perception: tree_only }\nroles: *fake-a",
            "a tag": "heal: { perception: !fake-tag tree_only }",
            "two documents": f"{good}\n---\nfake-key: 1",
            "no YAML": "heal: [fake-value",
            "a list": "[fake-value]",
            "a word": "fake-value",
            "nothing": b"",
            "a comment": "# fake-text",
            "an empty mapping": "{}",
            "an empty section": "heal: {}",
            "no section": "heal:",
            "another key": f"{good}\nfake-key: 1",
            "another key below": "heal: { perception: tree_only, fake-key: 1 }",
            "a key below a value": "heal: { perception: { fake-key: tree_only } }",
            "a flat key": "heal.perception: tree_only",
            "a half flat key": f"roles: {{ healer.model: {HAIKU} }}",
            "another part of the config": f"{good}\nbudgets: {{ heal_model_usd: 9 }}",
            "a declared model": f"{good}\nmodels: {{ fake-model: {{}} }}",
            "a provider": "roles: { healer: { provider: fake-provider } }",
            "a fallback": f"roles: {{ healer: {{ model: {HAIKU}, fallback: {OPUS} }} }}",
            "an effort": f"roles: {{ healer: {{ model: {HAIKU}, effort: low }} }}",
            "the navigator": f"roles: {{ navigator: {{ model: {HAIKU} }} }}",
            "null": "heal: { perception: null }",
            "a null model": "roles: { healer: { model: } }",
            "an empty model": 'roles: { healer: { model: "" } }',
            "a number": "roles: { healer: { model: 45 } }",
            "true": "roles: { healer: { model: true } }",
            "a list of models": f"roles: {{ healer: {{ model: [{HAIKU}] }} }}",
            "no perception": "heal: { perception: fake-perception }",
            "a perception in capitals": "heal: { perception: Tree_Only }",
        }
        for name, content in wrong.items():
            with self.subTest(name):
                self.write("tree-only", content)
                self.refuses("tree-only", UNFIT)

    def test_a_model_that_the_role_cannot_use(self) -> None:
        self.bench.config["models"] = {
            "fake-blind": {
                "capabilities": ["tools", "structured_output"],
                "input_usd_per_mtok": 1,
                "output_usd_per_mtok": 1,
            }
        }
        self.assertEqual(vendored().models["gpt-4o"].provider, "openai")
        for model in ("fake-unpriced", "gpt-4o", "fake-blind"):
            for key in (HEALER, VISION):
                with self.subTest(model, key=key):
                    self.write("tree-only", json.dumps(piece(key, model)))
                    self.refuses("tree-only", f"{key}: {UNUSABLE}")

    def test_a_value_that_the_config_has_already(self) -> None:
        self.write("vision-only", "heal: { perception: hybrid }")
        self.refuses("vision-only", f"heal.perception: {UNCHANGED}")
        for key in (HEALER, VISION):
            self.write("tree-only", json.dumps(piece(key, SONNET)))
            self.refuses("tree-only", f"{key}: {UNCHANGED}")
        self.bench.config["roles"] = {"healer": {"model": HAIKU}}
        self.refuses("healer-haiku", f"{HEALER}: {UNCHANGED}")
        self.bench.config["heal"] = {"perception": "vision_only"}
        self.write("vision-only", "heal: { perception: vision_only }")
        self.refuses("vision-only", f"heal.perception: {UNCHANGED}")

    def test_a_role_that_no_heal_calls(self) -> None:
        self.bench.config["heal"] = {"perception": "tree_only"}
        self.refuses("vision-fallback-opus", f"{VISION}: {UNCALLED}")
        self.bench.config["heal"] = {"perception": "vision_only"}
        self.refuses("healer-opus", f"{HEALER}: {UNCALLED}")
        # No heal calls the verifier under any.
        for perception in overlays.ROLES:
            self.bench.config["heal"] = {"perception": perception}
            for name in VERIFIERS:
                self.refuses(name, f"{VERIFIER}: {UNCALLED}")
        self.bench.config["heal"] = {"perception": "vision_only"}
        # The run's perception decides, which can be the overlay's own.
        text = (
            f"heal: {{ perception: hybrid }}\nroles: {{ healer: {{ model: {OPUS} }} }}"
        )
        self.write("healer-opus", text)
        self.assertEqual(self.command("--overlay", "healer-opus")[0], 0)

    def test_a_verified_run_takes_the_verifiers_overlays_alone(self) -> None:
        self.bench.save()
        config = load_config(self.bench.qa() / "config.yaml")

        def refused(name: str, said: str) -> None:
            overlay = overlays.read(self.root, name)
            with self.subTest(name), self.assertRaises(ValueError) as raised:
                overlays.laid(config, overlay, "dev", "verified")
            self.assertEqual(str(raised.exception), f"{FOLDER}/{name}.yaml: {said}")

        for name, (key, _) in MATRIX.items():
            refused(name, f"{key}: {UNVERIFIED}")
        for name, (key, value) in VERIFIERS.items():
            laid = overlays.laid(
                config, overlays.read(self.root, name), "dev", "verified"
            )
            self.assertEqual(laid.roles, {"verifier": ModelRole(model=value)})
            self.write(name, json.dumps(piece(key, SONNET)))
            refused(name, f"{key}: {UNCHANGED}")
            self.write(name, json.dumps(piece(key, "gpt-4o")))
            refused(name, f"{key}: {UNUSABLE}")
            both = piece(key, HAIKU) | piece("heal.perception", "tree_only")
            self.write(name, json.dumps(both))
            refused(name, f"heal.perception: {UNVERIFIED}")

    def test_each_value_of_a_file_has_to_count_and_the_first_fault_is_said(
        self,
    ) -> None:
        def both(perception: str, role: str, model: str) -> str:
            heal = piece("heal.perception", perception)
            return json.dumps(heal | piece(f"roles.{role}.model", model))

        for text, said in (
            (both("tree_only", "healer", SONNET), f"{HEALER}: {UNCHANGED}"),
            (both("hybrid", "healer", OPUS), f"heal.perception: {UNCHANGED}"),
            (both("tree_only", "vision_fallback", OPUS), f"{VISION}: {UNCALLED}"),
            (both("tree_only", "healer", "gpt-4o"), f"{HEALER}: {UNUSABLE}"),
            # A model that no role can use comes before a value that changes nothing,
            # and that before a role that no heal calls.
            (both("hybrid", "healer", "gpt-4o"), f"{HEALER}: {UNUSABLE}"),
            (both("tree_only", "vision_fallback", SONNET), f"{VISION}: {UNCHANGED}"),
        ):
            with self.subTest(text):
                self.write("tree-only", text)
                self.refuses("tree-only", said)

    def test_it_comes_after_the_project_and_before_the_cases_and_specs(self) -> None:
        named = ("--overlay", "nosuch", "--case", "nosuch", "--spec", "nosuch")
        self.assertEqual(self.command(*named), (2, f"error: {UNKNOWN}\n"))
        self.bench.save()
        (self.bench.qa() / "config.yaml").write_text("fake-key: 1")
        with self.assertRaisesRegex(ValueError, "a QA project that doesn't load"):
            run_inputs.select(self.root, "conduit", "dev", (), (), overlay="nosuch")


class MoneyTests(OverlaidTestCase):
    """A run's budget is the committed one, and its price the overlaid model's."""

    client: LongClient

    def fresh(self, name: str) -> None:
        super().fresh(name)
        self.client = LongClient()
        self.runs = FakeRuns(self.docker, self.client, self.out)
        # One call of 10,000 input and 1,000 output tokens, in the first run.
        self.runs.ends = {("", "alpha"): [End(spends=("0.01",))]}

    def test_a_response_costs_what_the_overlaid_model_costs(self) -> None:
        moneys = []
        for option, cost, stops in (
            ((), "0.03", []),
            (("--overlay", "healer-haiku"), "0.015", []),
            (
                ("--overlay", "healer-opus"),
                "0.06",
                [{"after_run": 1, "why": "spend_limit"}],
            ),
        ):
            with self.subTest(option):
                self.fresh("-".join(("out", *option)))
                code, report = self.ended(*option, limit="0.35")
                (call,) = self.receipts()[0]["calls"]
                self.assertEqual((call["cost_usd"], report["spent_usd"]), (cost, cost))
                self.assertEqual((code, report["stops"]), (3 if stops else 0, stops))
                moneys.append(report["money"])
        self.assertEqual(moneys[0]["heal_model_usd"], "0.3")
        self.assertEqual(moneys, [moneys[0]] * 3)

    def test_a_limit_below_the_committed_budget_is_refused_as_without(self) -> None:
        code, shown = self.command("--overlay", "healer-haiku", limit="0.29")
        self.assertEqual((code, self.docker.calls), (2, []))
        self.assertIn("--max-usd: less than heal_model_usd", shown)


class RealRunTests(OverlaidTestCase):
    def test_a_real_runs_record_names_the_overlaid_model_and_its_price(self) -> None:
        """`aqa run`'s own path in Chromium, as in test_run.py's `AqaRunTests`."""
        server = FlagServer()
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        os.environ["CONDUIT_BENCH_PORT"] = str(server.server_address[1])
        targets = json.loads(COMPILED)["targets"]
        # With no locator left that finds the button, the runner takes no pick.
        targets["send"]["locators"].append({"css": "form > button"})
        self.bench.script["targets"] = targets
        self.bench.config["budgets"] = {"resolve_seconds": 5}
        self.bench.cases = {BENIGN: case("benign", "ben1", spec="alpha")}
        self.client.moves = [picks("Post")]
        self.docker = cast(KeyedDocker, FlagDocker(server))
        with patch.object(self, "runs", run.aqa_run):
            code, report = self.ended("--spec", "alpha", "--overlay", "healer-opus")
        self.assertEqual((code, report["stops"]), (0, []), report)
        healed = self.receipts()[1]
        self.assertEqual(healed["outcome"], "drift_consistent")
        (call,) = healed["calls"]
        self.assertEqual(
            (call["model"], call["price_source"], call["applied_prices"]),
            (
                OPUS,
                "map",
                {
                    "input_usd_per_mtok": "4",
                    "output_usd_per_mtok": "20",
                    "cached_input_usd_per_mtok": "0.2",
                },
            ),
        )
        self.assertEqual(self.client.models, [OPUS])
        record = self.bench.qa() / ".aqa" / "runs" / healed["run_id"] / "run.json"
        models = json.loads(record.read_text())["models"]
        self.assertEqual(models, self.document("plan.json")["models"])
        self.assertEqual(models["healer"]["model"], OPUS)


class ResumeTests(ResumeRefusalTestCase):
    def setUp(self) -> None:
        super().setUp()
        lay(self.bench.root)
        self.cut_at(3, "a Ctrl-C", "--overlay", "healer-haiku")

    def test_a_run_goes_on_only_with_its_own_overlay(self) -> None:
        plan = self.out / "plan.json"
        for option, fields in (
            ((), "models, overlay"),
            (("--overlay", "healer-opus"), "models, overlay"),
            (("--overlay", "tree-only"), "models, overlay, perception"),
        ):
            with self.subTest(option):
                self.assertEqual(
                    self.refuses(*option),
                    f"{plan}: {fields}: not what this command would run",
                )
        report = self.resumed("--overlay", "healer-haiku")
        self.assertEqual(report["overlay"], recorded(self.bench.root, "healer-haiku"))
        self.assertEqual(len(report["commands"]), 2)

    def test_a_file_that_was_edited_since_is_another_overlay(self) -> None:
        """Its values are the same, and its hash isn't."""
        path = self.bench.root / FOLDER / "healer-haiku.yaml"
        kept = path.read_bytes()
        path.write_bytes(kept + b"\n# fake-comment\n")
        said = self.refuses("--overlay", "healer-haiku")
        self.assertRegex(said, r"/plan\.json: overlay: ")
        path.write_bytes(kept)
        self.resumed("--overlay", "healer-haiku")

    def test_each_bad_input_leaves_the_output_as_it_was(self) -> None:
        folder = self.bench.root / FOLDER
        faults: dict[str, tuple[str, str]] = {
            UNREAD: ("tree-only", ""),
            UNFIT: ("vision-only", "fake-value"),
            f"{HEALER}: {UNUSABLE}": (
                "healer-opus",
                json.dumps(piece(HEALER, "fake-unpriced")),
            ),
            f"{VISION}: {UNCHANGED}": (
                "vision-fallback-opus",
                json.dumps(piece(VISION, SONNET)),
            ),
            f"{VISION}: {UNCALLED}": (
                "vision-fallback-haiku",
                json.dumps(
                    piece("heal.perception", "tree_only") | piece(VISION, HAIKU)
                ),
            ),
        }
        self.assertEqual(self.refuses("--overlay", "nosuch"), UNKNOWN)
        self.assertEqual(self.refuses("--overlay", ""), UNKNOWN)
        for said, (name, text) in faults.items():
            with self.subTest(said):
                (folder / f"{name}.yaml").write_text(text)
                if not text:
                    (folder / f"{name}.yaml").unlink()
                found = self.refuses("--overlay", name)
                self.assertEqual(found, f"{FOLDER}/{name}.yaml: {said}")


class DevTests(GuardTestCase):
    """With real Git: the overlays are committed, as the tree has to be clean."""

    def setUp(self) -> None:
        super().setUp()
        lay(self.root)
        self.repo.commit()

    def test_an_overlaid_run_completes_and_changes_no_config(self) -> None:
        configs = [self.bench.qa(app) / "config.yaml" for app in ("conduit", "shop")]
        before = [path.read_bytes() for path in configs]
        self.runs.ends = {("ben1", "alpha"): [HEALED]}
        code, shown = self.command("--overlay", "healer-haiku", split="dev")
        self.assertEqual(code, 0, shown)
        self.assertIn("conduit, dev split, overlay healer-haiku: 8 planned", shown)
        report = json.loads((self.out / "report.json").read_text())
        self.assertTrue(report["source_unchanged"])
        self.assertEqual(report["overlay"], recorded(self.root, "healer-haiku"))
        models = [each["model"] for run in report["runs"] for each in run["calls"]]
        self.assertEqual(models, [HAIKU])
        self.assertEqual([path.read_bytes() for path in configs], before)
        self.assertEqual(self.repo.git("status", "--porcelain"), "")


class TestSplitTests(GuardTestCase):
    """The test split refuses an overlay in four places. Each test here is of one of
    them, by words that no other has, so it fails without that one alone. `gathered`'s
    is in `PublishedTestSplitTests`, and the guard's for a resume in `StoppedTests`."""

    def setUp(self) -> None:
        super().setUp()
        lay(self.root)
        self.repo.commit()

    def test_the_guard_refuses_the_option_whatever_it_says(self) -> None:
        notes = self.root / "notes.txt"
        for name in ("tree-only", "healer-opus", "", "nosuch", "../tree-only"):
            with self.subTest(name):
                self.assertEqual(self.refused("--overlay", name), GUARDED)
                notes.write_text("a dirty tree")
                self.assertEqual(self.refused("--overlay", name), GUARDED)
                notes.unlink()
        report = self.ran()
        self.assertEqual((report["overlay"], report["perception"]), (None, "hybrid"))

    def test_a_verifiers_is_refused_on_the_test_split_in_either_mode(self) -> None:
        config = load_config(self.bench.qa() / "config.yaml")
        modes: tuple[scoring.Mode, ...] = ("run", "verified")
        for name in VERIFIERS:
            overlay = overlays.read(self.root, name)
            for mode in modes:
                for split in ("test", "Dev", ""):
                    with (
                        self.subTest(name, mode=mode, split=split),
                        self.assertRaises(ValueError) as raised,
                    ):
                        overlays.laid(config, overlay, split, mode)
                    said = f"{FOLDER}/{name}.yaml: {DEV_ONLY}"
                    self.assertEqual(str(raised.exception), said)

    def test_the_function_that_lays_one_refuses_any_split_but_dev(self) -> None:
        config = load_config(self.bench.qa() / "config.yaml")
        for name in MATRIX:
            said = f"{FOLDER}/{name}.yaml: {DEV_ONLY}"
            with self.subTest(name):
                overlay = overlays.read(self.root, name)
                for split in ("test", "Dev", ""):
                    with self.assertRaises(ValueError) as raised:
                        overlays.laid(config, overlay, split)
                    self.assertEqual(str(raised.exception), said)
                with self.assertRaises(ValueError) as raised:
                    run_inputs.select(
                        self.root, "conduit", "test", (), (), overlay=name
                    )
                self.assertEqual(str(raised.exception), said)
                self.assertNotEqual(overlays.laid(config, overlay, "dev"), config)

    def test_no_start_record_is_made_or_found_for_a_plan_with_one(self) -> None:
        self.ran()
        (first,) = starts.records(self.root)
        plain, when = self.plan(), datetime.now(UTC)
        plan = plain | {"overlay": recorded(self.root, "healer-haiku")}
        # The record that such a plan would have, in place as the app's newest.
        own = {"number": 2, "reason": "Power cut", "plan": run_report.plan_hash(plan)}
        record = first.model_copy(update=own)
        starts.claim(self.root, record)
        self.assertEqual(starts.records(self.root), (first, record))
        ways: dict[str, Callable[[], object]] = {
            "next_record": lambda: starts.next_record(plan, (), when),
            "resumed": lambda: starts.resumed(self.root, plan),
            "record_of": lambda: starts.record_of(plan, (first, record)),
        }
        for name, asked in ways.items():
            with self.subTest(name), self.assertRaises(ValueError) as raised:
                asked()
            self.assertEqual(str(raised.exception), UNRECORDED)
        self.assertEqual(starts.record_of(plain, (first, record)), first)
        self.assertEqual(starts.next_record(plain, (), when).plan, first.plan)

    def test_no_start_record_is_made_or_found_for_a_verified_plan(self) -> None:
        """With a verifier's overlay or without one (#486)."""
        self.ran()
        plain = self.plan()

        def refused(plan: Any) -> None:
            # The record that it would have, in place as the app's newest.
            earlier = starts.records(self.root)
            own = {"number": len(earlier) + 1, "reason": "Power cut"}
            own |= {"plan": run_report.plan_hash(plan)}
            starts.claim(self.root, earlier[0].model_copy(update=own))
            found, kept = starts.records(self.root), self.records()
            self.assertEqual(len(found), len(earlier) + 1)
            ways: dict[str, Callable[[], object]] = {
                "next_record": lambda: starts.next_record(plan, (), datetime.now(UTC)),
                "resumed": lambda: starts.resumed(self.root, plan),
                "record_of": lambda: starts.record_of(plan, found),
            }
            for name, asked in ways.items():
                with self.subTest(name, overlay=plan["overlay"] is not None):
                    with self.assertRaises(ValueError) as raised:
                        asked()
                    self.assertEqual(str(raised.exception), UNSTARTED)
            self.assertEqual(self.records(), kept)

        for overlay in (None, recorded(self.root, "verifier-haiku")):
            refused(plain | {"kind": "verified", "overlay": overlay})


class StoppedTests(StoppedTestCase):
    def stopped(self, *extra: str) -> None:
        if not (self.root / FOLDER).exists():
            lay(self.root)
            self.repo.commit()
        super().stopped(*extra)

    def test_the_guard_refuses_the_option_with_a_resume_too(self) -> None:
        notes = self.root / "notes.txt"
        for name in ("tree-only", "", "nosuch"):
            with self.subTest(name):
                self.assertEqual(self.not_resumed("--overlay", name), GUARDED)
                notes.write_text("a dirty tree")
                self.assertEqual(self.not_resumed("--overlay", name), GUARDED)
                notes.unlink()
        self.assertIsNone(self.ran("--resume")["overlay"])


class FlakeTests(FlakeTestCase):
    def test_the_flake_command_has_no_such_option(self) -> None:
        """Its report goes into a test-split results file too."""
        lay(self.bench.root)
        code, shown = self.command("--overlay", "tree-only")
        self.assertEqual((code, self.docker.calls, self.replays.seen), (2, [], []))
        self.assertFalse(self.out.exists())
        self.assertIn("unrecognized arguments: --overlay tree-only", shown)
        self.assertEqual(self.command()[0], 0)


class AblationTestCase(ResultsTestCase):
    """Finished dev runs under the overlay `named`, or without one."""

    named: str | None = None

    def setUp(self) -> None:
        super().setUp()
        lay(self.root)
        self.repo.commit()

    def command(
        self, *extra: str, app: str = "conduit", split: str = "test"
    ) -> tuple[int, str]:
        option = () if self.named is None else ("--overlay", self.named)
        return super().command(*option, *extra, app=app, split=split)

    def both(self, name: str | None) -> tuple[Path, Path]:
        """The folder of each app's run under the overlay `name`."""
        self.named = name
        return self.finish(ends={("ben1", "alpha"): [HEALED]}), self.finish("shop")

    def opening(self, table: Path) -> list[str]:
        text = table.read_text()
        return text.split("## What was measured")[0].strip().split("\n\n")


class PublishedTests(AblationTestCase):
    """What a results file says of the overlay that its runs had."""

    def test_an_ablation_names_its_overlay_in_all_that_it_writes(self) -> None:
        found = self.written(*self.both("healer-haiku"))
        name = f"{found['date']}-{found['commit'][:12]}-dev-healer-haiku"
        file, table = self.files()
        self.assertEqual((file.name, table.name), (f"{name}.json", f"{name}.md"))
        overlay = recorded(self.root, "healer-haiku")
        self.assertEqual((found["schema_version"], found["overlay"]), (1, overlay))
        for app in ("conduit", "shop"):
            self.assertEqual(found["runs"][app]["perception"], "hybrid")
            self.assertEqual(found["runs"][app]["models"]["healer"]["model"], HAIKU)
        opening = self.opening(table)
        self.assertRegex(opening[2], r"^\*\*These are development numbers\.\*\*")
        self.assertEqual(
            opening[3],
            "**This is an ablation, not the baseline.** Its benchmark runs were made on "
            r"the development split with the overlay healer\-haiku, which sets "
            r"roles\.healer\.model to claude\-haiku\-4\-5.",
        )
        lines = table.read_text().splitlines()
        digest = overlay["hash"].removeprefix("sha256:")
        self.assertIn(
            rf"- Overlay (bench\/overlays\/healer\-haiku\.yaml): sha256\:{digest}",
            lines,
        )
        self.assertEqual(lines.count("- Perception: hybrid"), 2)
        kept = table.read_bytes()
        table.unlink()
        self.assertEqual(self.main("table", str(file))[0], 0)
        self.assertEqual(table.read_bytes(), kept)

    def test_a_baseline_says_that_it_is_one(self) -> None:
        found = self.written(*self.both(None))
        self.assertIsNone(found["overlay"])
        self.assertEqual(
            {app: each["perception"] for app, each in found["runs"].items()},
            {"conduit": "hybrid", "shop": "hybrid"},
        )
        file, table = self.files()
        self.assertEqual(file.stem, f"{found['date']}-{found['commit'][:12]}-dev")
        lines = table.read_text().splitlines()
        self.assertEqual(lines.count("- Perception: hybrid"), 2)
        self.assertIn("- Overlay: none", lines)
        self.assertEqual(len(self.opening(table)), 3)
        self.assertNotIn("ablation", table.read_text().lower())

    def test_a_baseline_and_an_ablation_of_one_commit_are_both_written(self) -> None:
        # All of them first: a results file is a change that Git sees.
        made = [self.both(name) for name in (None, "healer-haiku", "tree-only")]
        for folders in made:
            code, shown = self.write(*folders)
            self.assertEqual(code, 0, shown)
        self.assertEqual(len(self.files()), 6)

    def test_an_inherited_git_dir_is_ignored(self) -> None:
        """It would outrank the root, and the overlay come from another repository."""
        folders, other = self.both("healer-haiku"), Repo(self)
        with patch.dict(os.environ, {"GIT_DIR": str(other.root / ".git")}):
            found = self.written(*folders)
        self.assertEqual(found["overlay"], recorded(self.root, "healer-haiku"))

    def test_flake_reports_go_into_an_ablation_as_into_a_baseline(self) -> None:
        folders = self.both("vision-only")
        found = self.written(*folders, flakes=[self.flaked(), self.flaked("shop")])
        self.assertTrue(found["figures"]["flake"]["measured"])
        self.assertEqual(found["overlay"]["name"], "vision-only")

    def test_each_value_of_the_overlay_is_escaped(self) -> None:
        typed, shown = "[x](y)|\n<z>", "\\[x\\]\\(y\\)\\|\\u000a\\<z\\>"
        found = document() | {"split": "dev", "starts": None}
        values = {typed: typed, "heal.perception": "hybrid"}
        found["overlay"] = {"name": "a-b", "values": values, "hash": typed}
        found["runs"]["shop"]["perception"] = typed
        text = render(found)
        self.assertEqual((text.count(shown), text.count("a\\-b")), (2 + 1 + 1, 2))
        self.assertNotIn(typed, text)
        self.assertIn(f"sets {shown} to {shown} and heal\\.perception to hybrid.", text)

    def test_the_verified_table_waits_for_a_report_of_its_own(self) -> None:
        self.assertEqual(
            results.NO_VERIFIED,
            "No verified report was given",
        )


class PublishedRefusalTests(AblationTestCase):
    """Each report that `write` refuses for its overlay, with neither file written."""

    def setUp(self) -> None:
        super().setUp()
        self.ours, self.theirs = self.both("healer-haiku")

    def refuses(self, said: str, *folders: Path) -> None:
        """`said` of the last of `folders`."""
        code, shown = self.write(*folders)
        path = folders[-1] / "report.json"
        self.assertEqual((code, shown), (2, f"error: {path}: {said}\n"))
        self.assertEqual(self.files(), [])

    def holding(self, folder: Path, **fields: object) -> Path:
        """A copy of the run in `folder` whose report says `fields`."""
        return self.edited(folder, lambda report: report.update(fields))

    def test_a_report_without_the_keys_or_with_another_shape(self) -> None:
        unfit = "not what a full run that completed has"
        overlay = recorded(self.root, "healer-haiku")
        wrong: dict[str, object] = {
            "a word": "healer-haiku",
            "nothing in it": {},
            "no name": {key: overlay[key] for key in ("values", "hash")},
            "no hash": {key: overlay[key] for key in ("name", "values")},
            "a name that is no name": overlay | {"name": "Healer/Haiku"},
            "another key beside": overlay | {"fake-key": 1},
            "no value": overlay | {"values": {}},
            "an unlisted key": overlay | {"values": {HEALER: HAIKU, "fake-key": 1}},
            "the verifier": overlay | {"values": {"roles.verifier.model": HAIKU}},
            "a null value": overlay | {"values": {HEALER: None}},
            "an empty value": overlay | {"values": {HEALER: ""}},
            "no perception": overlay | {"values": {"heal.perception": "fake-one"}},
            "half a hash": overlay | {"hash": "sha256:12"},
        }
        for name, value in wrong.items():
            with self.subTest(name):
                self.refuses(
                    f"overlay: {unfit}", self.holding(self.ours, overlay=value)
                )
        for perception in ("fake-one", None, "Hybrid"):
            with self.subTest(perception=perception):
                folder = self.holding(self.ours, perception=perception)
                self.refuses(f"perception: {unfit}", folder)

        def without_overlay(report: Any) -> None:
            del report["overlay"]

        def without_perception(report: Any) -> None:
            del report["perception"]

        self.refuses(f"overlay: {unfit}", self.edited(self.ours, without_overlay))
        self.refuses(f"perception: {unfit}", self.edited(self.ours, without_perception))

    def test_reports_with_two_overlays(self) -> None:
        first = self.ours / "report.json"
        overlay = recorded(self.root, "healer-haiku")
        for name, other in {
            "name": overlay | {"name": "healer-opus"},
            "values": overlay | {"values": {HEALER: OPUS}},
            "hash": overlay | {"hash": f"sha256:{'0' * 64}"},
            "none": None,
        }.items():
            with self.subTest(name):
                folder = self.holding(self.theirs, overlay=other)
                self.refuses(f"overlay: not that of {first}", self.ours, folder)
        self.named = None
        plain = self.finish()
        said = f"overlay: not that of {plain / 'report.json'}"
        self.refuses(said, plain, self.theirs)

    def test_an_overlay_that_the_reports_own_account_contradicts(self) -> None:
        said = "overlay, perception, models: they don't agree"

        def other_model(report: Any) -> None:
            report["models"]["healer"]["model"] = OPUS

        def uncalled(report: Any) -> None:
            del report["models"]["healer"]

        def other_perception(report: Any) -> None:
            report["overlay"]["values"] = {"heal.perception": "tree_only"}

        def one_more(report: Any) -> None:
            report["overlay"]["values"][VISION] = OPUS

        for change in (other_model, uncalled, other_perception, one_more):
            with self.subTest(change.__name__):
                self.refuses(said, self.edited(self.ours, change))
        self.assertEqual(self.write(self.ours, self.theirs)[0], 0)

    def test_a_report_relabelled_as_another_configuration(self) -> None:
        """Its overlay is the committed one, and its models are still those of a hybrid
        run (#509)."""
        self.named = None
        plain = self.finish(ends={("ben1", "alpha"): [HEALED]})

        def looked(report: Any) -> None:
            (call,) = report["runs"][2]["calls"]
            resigned(report["runs"][2], calls=[call | {"role": "vision_fallback"}])

        said = "perception, models: they don't agree"
        for name in ("tree-only", "vision-only"):
            overlay = recorded(self.root, name)
            seen = {"perception": overlay["values"]["heal.perception"]}
            for made in (plain, self.edited(plain, looked)):
                with self.subTest(name, looked=made != plain):
                    self.refuses(said, self.holding(made, overlay=overlay, **seen))
        self.refuses(said, self.holding(plain, perception="tree_only"))

        def matched(report: Any) -> None:
            del report["models"]["vision_fallback"]

        # What still passes: `models` was edited too, and no run called that role.
        overlay = recorded(self.root, "tree-only")
        folder = self.holding(plain, overlay=overlay, perception="tree_only")
        code, shown = self.write(self.edited(folder, matched))
        self.assertEqual(code, 0, shown)

    def test_an_overlay_that_is_not_its_own_file_as_committed(self) -> None:
        """Its values and its calls agree with the report's models each time (#486)."""
        ours, other = (recorded(self.root, f"healer-{n}") for n in ("haiku", "opus"))
        for name, overlay in {
            "a name over another's values": ours | {"name": "healer-opus"},
            "another's hash": ours | {"hash": other["hash"]},
            "a key more": ours
            | {"values": ours["values"] | {"heal.perception": "hybrid"}},
        }.items():
            with self.subTest(name):
                self.refuses(
                    f"overlay: not {FOLDER}/{overlay['name']}.yaml as Git has it {AT}",
                    self.holding(self.ours, overlay=overlay),
                )

    def test_an_overlay_of_another_name_than_the_eight(self) -> None:
        """No path is made of it, though a file of that name was committed."""
        kept = (self.root / FOLDER / "healer-haiku.yaml").read_bytes()
        (self.root / FOLDER / "fake-other.yaml").write_bytes(kept)
        self.repo.commit()
        renamed = recorded(self.root, "healer-haiku") | {"name": "fake-other"}
        folder = self.holding(self.finish(), overlay=renamed)
        with patch("subprocess.run", side_effect=AssertionError):
            self.refuses(f"overlay: not one of {', '.join(overlays.NAMES)}", folder)

    def test_a_commit_that_the_repository_does_not_have(self) -> None:
        folder = self.holding(self.ours, commit="0" * 40)
        with told() as said:
            code, shown = self.write(folder)
        self.assertEqual(
            (code, shown),
            (2, f"error: {FOLDER}/healer-haiku.yaml: Git has no such file {AT}\n"),
        )
        # Git names the commit in its own words.
        self.assertEqual((said, self.files()), ([""], []))

    def test_an_overlay_that_git_was_told_not_to_show(self) -> None:
        """The run was made with Opus under the name of Haiku, and its report says so
        in all but the name."""
        path = self.root / FOLDER / "healer-haiku.yaml"
        self.repo.git("update-index", "--skip-worktree", "--", str(path))
        path.write_text(json.dumps(piece(HEALER, OPUS)))
        folder = self.finish(ends={("ben1", "alpha"): [HEALED]})
        report = json.loads((folder / "report.json").read_text())
        self.assertTrue(report["source_unchanged"])
        self.assertEqual(report["overlay"]["values"], {HEALER: OPUS})
        self.assertEqual(report["models"]["healer"]["model"], OPUS)
        said = f"overlay: not {FOLDER}/healer-haiku.yaml as Git has it {AT}"
        self.refuses(said, folder)

    def test_calls_that_the_reports_models_do_not_make(self) -> None:
        """The digests cover the calls, so models that were edited don't fit them."""

        def swapped(report: Any) -> None:
            report["overlay"] = recorded(self.root, "healer-opus")
            report["models"]["healer"]["model"] = OPUS

        def answered(report: Any) -> None:
            swapped(report)
            report["models"]["healer"]["fallback"] = HAIKU

        said = "runs.2: calls, models: they don't agree"
        self.refuses(said, self.edited(self.ours, swapped))
        # The real model as the fallback, which nothing here was refused for.
        self.refuses(said, self.edited(self.ours, answered))

        def calling(**changes: str) -> Path:
            def change(report: Any) -> None:
                (call,) = report["runs"][2]["calls"]
                resigned(report["runs"][2], calls=[call | changes])

            return self.edited(self.ours, change)

        for name, value in {
            "mode": "verified",
            "role": "verifier",
            "provider": "fake-provider",
            "model": SONNET,
        }.items():
            with self.subTest(name):
                self.refuses(said, calling(**{name: value}))
        self.refuses(said, calling(role="vision_fallback"))
        self.assertEqual(self.write(calling())[0], 0)

    def test_a_baselines_calls_are_held_to_its_models_too(self) -> None:
        self.named = None
        plain = self.finish(ends={("ben1", "alpha"): [HEALED]})

        def modelled(**changes: str) -> Path:
            return self.edited(
                plain, lambda report: report["models"]["healer"].update(changes)
            )

        said = "runs.2: calls, models: they don't agree"
        self.refuses(said, modelled(model=OPUS))
        self.refuses(said, modelled(model=OPUS, fallback=SONNET))
        # Git isn't read for a baseline.
        with patch("subprocess.run", side_effect=AssertionError):
            code, shown = self.write(modelled(fallback=OPUS))
        self.assertEqual(code, 0, shown)

    def test_a_fallbacks_call_comes_right_after_its_own_roles_refusal(self) -> None:
        """The one way that `ModelRouter.call` makes one."""
        self.named = None
        plain = self.finish(ends={("ben1", "alpha"): [HEALED]})

        def called(*changes: dict[str, str]) -> Path:
            def change(report: Any) -> None:
                report["models"]["healer"]["fallback"] = OPUS
                (call,) = report["runs"][2]["calls"]
                resigned(report["runs"][2], calls=[call | each for each in changes])
                cost = Decimal(call["cost_usd"]) * len(changes)
                report["spent_usd"] = str(cost)

            return self.edited(plain, change)

        refusal, answer = {"status": "refusal"}, {"model": OPUS}
        for name, calls in {
            "the first call": (answer,),
            "after an answer": ({}, answer),
            "after half an answer": ({"status": "invalid"}, answer),
            "after another role's": (refusal | {"role": "vision_fallback"}, answer),
            "after the fallback's": (refusal, answer | refusal, answer),
            "by a third model": (refusal, {"model": HAIKU}),
        }.items():
            with self.subTest(name):
                self.refuses("runs.2: calls, models: they don't agree", called(*calls))
        code, shown = self.write(called(refusal, answer, {}, refusal, answer))
        self.assertEqual(code, 0, shown)


class PublishedTestSplitTests(AblationTestCase):
    """The last of the test split's four refusals (`TestSplitTests`)."""

    def test_a_test_split_report_with_an_overlay_is_not_published(self) -> None:
        ours = self.finish(split="test")
        theirs = self.finish("shop", split="test")

        def ablated(report: Any) -> None:
            report["overlay"] = recorded(self.root, "healer-haiku")
            report["models"]["healer"]["model"] = HAIKU

        folders = [self.edited(each, ablated) for each in (ours, theirs)]
        code, shown = self.write(*folders)
        path = folders[0] / "report.json"
        self.assertEqual((code, shown), (2, f"error: {path}: {UNPUBLISHED}\n"))
        self.assertEqual(self.files(), [])
        found = self.written(ours, theirs)
        self.assertEqual((found["split"], found["overlay"]), ("test", None))
