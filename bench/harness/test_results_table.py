"""Tests for results_table.py: a results file's Markdown, from its JSON alone (#374,
#454).

`document` is a made-up results file, and `repeated` the same with flake figures. Their
numbers measure nothing.

Run: uv run pytest bench/harness/test_results_table.py
"""

import json
import re
import string
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Any, get_args

import manifest
import results
import results_table
from results_table import escaped, render
from run_report import Why

COMMIT = "c" * 40
RATE = {
    "measured": True,
    "count": 1,
    "total": 3,
    "point": 1 / 3,
    "lower": 0.0615,
    "upper": 0.7923,
    "method": "Wilson score",
    "sidedness": "two-sided",
    "level": "95%",
    "assumption": None,
}
COUNT = {"measured": True, "count": 0, "total": 2}
MEDIAN = {
    "measured": True,
    "heals": 3,
    "median": "0.03",
    "lower": "0.01",
    "upper": "0.05",
    "degenerate": False,
    "resamples": 10_000,
    "seed": 374,
    "method": "percentile bootstrap of the median",
    "sidedness": "two-sided",
    "level": "95%",
}


def unmeasured(reason: str) -> dict[str, object]:
    return {"measured": False, "reason": reason}


def figures() -> dict[str, Any]:
    detection = {"detected": RATE, "exact_match": RATE, "invariants_only": COUNT}
    rates = {"heal_accuracy": RATE, "false_positives": RATE, "off_target": COUNT}
    return detection | rates | {"median_heal_cost": MEDIAN}


def run(start: int | None) -> dict[str, Any]:
    healer = {
        "provider": "anthropic",
        "model": "claude-x",
        "effort": None,
        "fallback": None,
    }
    return {
        "commands": ["bench/harness/run.py shop --split test"],
        "machine": {
            "os": "Fake 1.0",
            "architecture": "arm64",
            "chromium": "149.0.1.2",
            "processor": "Fake CPU",
            "logical_processors": 12,
            "memory_gib": 24,
        },
        "models": {"healer": healer},
        "perception": "tree_only",
        "price_map": "abc123",
        "hashes": {"manifest": "sha256:" + "a" * 64},
        "spent_usd": "0.09",
        "source_unchanged": True,
        "stops": [],
        "exit": 0,
        "ended_at": "2026-12-23T10:00:00Z",
        "cases": {"bugs": 3, "benign": 1},
        "specs": 2,
        "stopped_runs": [],
        "start": start,
    }


def miss(case: str | None, spec: str, expected: Any, **given: Any) -> dict[str, Any]:
    found: dict[str, Any] = {"outcome": "passed", "expectations": [], "invariants": []}
    found |= {"every_check_decided": True, "every_page_settled": True}
    place = {"app": "shop", "case": case, "spec": spec, "run": 4}
    return place | {"expected": expected, "given": found | given}


def start(number: int, reason: str | None) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "app": "shop",
        "manifest": "v1",
        "number": number,
        "commit": COMMIT,
        "plan": "sha256:" + "b" * 64,
        "reason": reason,
        "started_at": f"2026-12-2{number}T09:00:00Z",
    }


def document() -> Any:
    """A test-split file with something in every list, no two parts of it one object."""
    return json.loads(json.dumps(_document()))


def _document() -> dict[str, Any]:
    violated = {
        "verdict": "expectation_violated",
        "expectations": [0, 2],
        "invariants": ["js_exceptions"],
    }
    drift = {"verdict": "drift_consistent", "expectations": [], "invariants": []}
    finding = {"outcome": "expectation_violated", "expectations": [1]}
    categories = {
        name: {
            key: unmeasured("There was no bug to detect")
            for key in ("detected", "exact_match", "invariants_only")
        }
        for name in manifest.CATEGORIES
    }
    found = figures()
    categories["functional"] = {name: found[name] for name in categories["functional"]}
    return {
        "schema_version": 1,
        "date": "2026-12-23",
        "split": "test",
        "commit": COMMIT,
        "manifest": {"version": "v1", "hash": "sha256:" + "a" * 64},
        "freeze": {"split": "d" * 64, "content": None},
        "apps": {"given": ["shop"], "missing": []},
        "overlay": None,
        "runs": {"shop": run(2)},
        "starts": [start(1, None), start(2, "Power cut")],
        "figures": {
            "total": figures(),
            "by_app": {"shop": figures()},
            "by_category": categories,
            "flake": unmeasured("No flake yet"),
            "replay_time": unmeasured("No time yet"),
            "strict_replay_cost": unmeasured("No cost yet"),
        },
        "verified": unmeasured("No verified table yet"),
        "pairs": [],
        "misses": {
            "bugs_not_detected": [
                miss(
                    "shop-bug-001",
                    "alpha",
                    violated,
                    outcome="inconclusive",
                    every_check_decided=False,
                    every_page_settled=False,
                )
            ],
            "bugs_not_matched_exactly": [
                miss(
                    "shop-bug-002",
                    "beta",
                    violated,
                    **finding,
                    invariants=["console_errors", "http_5xx"],
                )
            ],
            "changes_not_repaired": [miss("shop-benign-001", "beta", drift)],
            "clean_app_findings": [miss(None, "alpha", None, **finding)],
            "off_target_findings": [miss("shop-bug-001", "beta", None, **finding)],
        },
        "repeated": [
            {
                "app": "shop",
                "case": None,
                "spec": "beta",
                "runs": [2, 3],
                "outcomes": ["unreachable", "passed"],
            }
        ],
        "unanswered": [{"app": "shop", "case": "shop-bug-002", "spec": "alpha"}],
        "model_checked": [{"app": "shop", "case": "shop-bug-001", "spec": "twin"}],
    }


NO_CASE = "| not measured | none | not measured | none | not measured | There was no bug to detect |"
HOW = "Wilson score, two-sided, 95%"
RATED = f"1 of 3 (33.3%) | 6.2% to 79.2% | {HOW} |"
COUNTED = "0 of 2 | none | A plain count, so it has no interval |"
COST = "0.03 USD over 3 attempts | 0.01 to 0.05 USD | percentile bootstrap of the median, two-sided, 95%, 10000 resamples, seed 374 |"
# The whole outline, so a changed word or a lost blank line shows.
WHOLE = f"""# Benchmark results: test split, 2026-12-23

Written by `bench/harness/results.py` from `2026-12-23-cccccccccccc-test.json`. Don't edit this file by hand.

These cases are kept out of all tuning. The test split is meant to be run once for each app and version of the benchmark; *Runs of the test split* below lists every run.

## What was measured

The tool checks a web app against specs: short tests written in plain English. To measure it, known changes were switched on one at a time in a copy of an open-source app, every spec was run each time, and the tool's answers were compared with the right ones, which were written down beforehand.

- **Bug:** a planted fault that makes something a spec expects untrue. The tool should report a problem.
- **Harmless change:** the page changes, but everything the specs expect is still true. The tool should repair its script and pass.
- **Clean app:** nothing is switched on. The tool should report nothing.

| App | Bugs | Harmless changes | Specs |
|---|---|---|---|
| shop | 3 | 1 | 2 |
| All apps | 3 | 1 | 2 |

## Results

An interval shows how far the true rate could plausibly be from the measured one. Few cases make a wide interval.

| What | Apps | Result | Interval | How the interval was computed |
|---|---|---|---|---|
| Bugs detected | All apps | {RATED}
| Bugs detected | shop | {RATED}
| Bugs matched exactly | All apps | {RATED}
| Bugs matched exactly | shop | {RATED}
| Detected bugs found only by a general page check | All apps | {COUNTED}
| Detected bugs found only by a general page check | shop | {COUNTED}
| Harmless changes repaired | All apps | {RATED}
| Harmless changes repaired | shop | {RATED}
| False alarms on the clean app | All apps | {RATED}
| False alarms on the clean app | shop | {RATED}
| Problems reported by other specs | All apps | {COUNTED}
| Problems reported by other specs | shop | {COUNTED}
| Median model cost of a repair attempt | All apps | {COST}
| Median model cost of a repair attempt | shop | {COST}
| Unreliable replays | All apps | not measured | none | No flake yet |
| Time for a 10-step replay | All apps | not measured | none | No time yet |
| Model cost of a plain replay | All apps | not measured | none | No cost yet |

- **Detected:** at least one spec failed on something the bug was known to break.
- **Matched exactly:** in every spec listed for the bug, the tool gave exactly the known answer, and every other check passed.
- **General page check:** an error the page raised, a failed server request or a broken image, not something the spec's text expects.
- **Repaired:** in every spec listed for the change, the tool noticed it, found the element again, and every expectation then passed. Passing without a repair counts as a miss.
- **Problems reported by other specs:** reports by specs that the change wasn't listed under. They may be real effects that nobody listed.
- **Repair attempt:** any run that called a paid model, whether or not the repair worked. A run cut short when its command stopped is left out, because what it spent isn't the cost of a whole attempt.

[bench/README.md](../README.md#what-the-results-must-say) lists the limits to read with these numbers.

## Bugs by category

| Category | Detected | Interval | Matched exactly | Interval | Found only by a general page check | How the intervals were computed |
|---|---|---|---|---|---|---|
| functional | 1 of 3 (33.3%) | 6.2% to 79.2% | 1 of 3 (33.3%) | 6.2% to 79.2% | 0 of 2 | {HOW} |
| visual {NO_CASE}
| backend_5xx {NO_CASE}
| js_error {NO_CASE}
| broken_flow {NO_CASE}
| data_display {NO_CASE}

## Misses

Look a case up by its ID in `bench/manifest.v1.json`. Expectations are numbered from 0, in the spec file's order.

### Bugs not detected
| Case | Spec | Should have been | The tool said |
|---|---|---|---|
| shop-bug-001 | alpha | expectation_violated: expectation 0, 2; js_exceptions | inconclusive; not every check was decided; a page was still loading |

### Bugs detected but not matched exactly
| Case | Spec | Should have been | The tool said |
|---|---|---|---|
| shop-bug-002 | beta | expectation_violated: expectation 0, 2; js_exceptions | expectation_violated: expectation 1; console_errors, http_5xx |

### Harmless changes not repaired
| Case | Spec | Should have been | The tool said |
|---|---|---|---|
| shop-benign-001 | beta | drift_consistent | passed |

### False alarms on the clean app
| Case | Spec | The tool said |
|---|---|---|
| clean app | alpha | expectation_violated: expectation 1 |

### Problems reported by other specs
| Case | Spec | The tool said |
|---|---|---|
| shop-bug-001 | beta | expectation_violated: expectation 1 |

## Listed apart

### Runs repeated because the first gave no answer
The repeat is the one that counts in the figures.

| Case | Spec | First run | Repeat |
|---|---|---|---|
| clean app | beta | unreachable | passed |

### Specs that gave no answer twice, where none was expected
These are in no figure.

- shop-bug-002: alpha

### Checks that a model makes
These are in no figure above. They count only in a table of their own: not measured: No verified table yet.

- shop-bug-001: twin

## How it was run

### shop
- Commit: `{COMMIT}`
- Command: bench\\/harness\\/run\\.py shop \\-\\-split test
- Machine: Fake 1\\.0, arm64, Chromium 149\\.0\\.1\\.2, processor: Fake CPU, logical processors: 12, memory: 24 GiB
- Models: healer: claude\\-x (anthropic), effort none, fallback none
- Perception: tree\\_only
- Price list: abc123
- Spent on models: 0.09 USD
- Stops: none

### Runs of the test split
| App | Run | Started | Commit | In this file | Reason for running again |
|---|---|---|---|---|---|
| shop | 1 | 2026-12-21T09:00:00Z | `{COMMIT}` | no | none |
| shop | 2 | 2026-12-22T09:00:00Z | `{COMMIT}` | yes | Power cut |

### Fingerprints
- Case list (`bench/manifest.v1.json`): `sha256:{"a" * 64}`
- Split: `{"d" * 64}`
- Test cases, their specs and their checks: not frozen yet
- Overlay: none

## What the tool's answers mean
| Answer | Meaning |
|---|---|
| `passed` | Everything the spec expects was true |
| `drift_consistent` | The page had changed. The tool repaired its script, and everything the spec expects was true |
| `expectation_violated` | Something the spec expects was false, or a general page check failed. The tool reports a problem |
| `inconclusive` | The tool couldn't tell |
| `non_resumable` | The run stopped at an action it couldn't safely repeat |
| `no_sandbox`, `reset_unsafe`, `unreachable`, `record_error`, `no_response`, `egress_blocked` | No answer: the run couldn't be started or finished |
| `stopped_while_running` | Not an answer: the command was stopped while the run was under way. It counts as a run that gave no answer |
"""


def rows(text: str, first: str) -> list[list[str]]:
    """The cells of each table row that starts with `first`, split where an unescaped
    pipe is."""
    lines = [line for line in text.splitlines() if line.startswith(f"| {first} |")]
    return [
        [cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]] for line in lines
    ]


class RenderTests(unittest.TestCase):
    def test_the_whole_file_follows_the_outline(self) -> None:
        self.maxDiff = None
        self.assertEqual(render(document()), WHOLE)

    def test_the_text_depends_on_what_the_json_holds_alone(self) -> None:
        found = json.loads(json.dumps(document(), sort_keys=True))
        self.assertEqual(render(found), render(json.loads(json.dumps(found))))

    def test_a_dev_file_says_that_its_numbers_are_development_ones(self) -> None:
        found = document() | {"split": "dev", "starts": None}
        found["apps"]["missing"] = ["conduit"]
        found["runs"]["shop"]["source_unchanged"] = False
        text = render(found)
        opening = text.split("## What was measured")[0].strip().split("\n\n")
        self.assertEqual(
            opening[0], "# Benchmark results: development split, 2026-12-23"
        )
        self.assertEqual(
            opening[2:],
            [
                (
                    "**These are development numbers.** The tool is tuned on these "
                    "cases, so they are not published as results."
                ),
                "**conduit is not in this file.** None of the figures below covers it.",
                (
                    "**The source changed while shop was running,** so its numbers "
                    "can't be tied to the commit."
                ),
            ],
        )
        self.assertNotIn("Runs of the test split", text)

    def test_an_empty_list_prints_none(self) -> None:
        found = document() | {"repeated": [], "unanswered": [], "model_checked": []}
        found["misses"] = {kind: [] for kind in found["misses"]}
        self.assertEqual(render(found).splitlines().count("None."), 8)

    def test_every_interval_is_described_by_its_own_figures_words(self) -> None:
        """A changed word in the JSON changes its own row and no other."""
        rates = {
            "Bugs detected": "detected",
            "Bugs matched exactly": "exact_match",
            "Harmless changes repaired": "heal_accuracy",
            "False alarms on the clean app": "false_positives",
            "Median model cost of a repair attempt": "median_heal_cost",
        }
        before = render(document())
        for title, key in rates.items():
            for word in ("method", "sidedness", "level"):
                with self.subTest(title, word=word):
                    found = document()
                    figure = found["figures"]["by_app"]["shop"][key]
                    self.assertIn(figure[word], rows(before, title)[1][4])
                    figure[word] = "another word"
                    after = render(found)
                    self.assertIn("another word", rows(after, title)[1][4])
                    self.assertEqual(after.count("another word"), 1)

    def test_a_categorys_intervals_are_described_by_their_own_words(self) -> None:
        for key in ("detected", "exact_match"):
            for word in ("method", "sidedness", "level"):
                with self.subTest(key, word=word):
                    found = document()
                    figure = found["figures"]["by_category"]["functional"][key]
                    figure[word] = "another word"
                    how = rows(render(found), "functional")[0][6]
                    self.assertIn("another word", how)
                    self.assertIn(HOW, how)

    def test_a_category_whose_bugs_were_all_missed_says_what_is_not_measured(
        self,
    ) -> None:
        found = document()
        category = found["figures"]["by_category"]["functional"]
        category["invariants_only"] = unmeasured("No bug was detected")
        cells = rows(render(found), "functional")[0]
        self.assertEqual(cells[5:], ["not measured", f"{HOW}; No bug was detected"])

    def test_an_intervals_assumption_is_said_beside_it(self) -> None:
        found = document()
        found["figures"]["total"]["detected"]["assumption"] = "independent replays"
        how = rows(render(found), "Bugs detected")[0][4]
        self.assertEqual(how, f"{HOW}; assumes independent replays")

    def test_a_median_of_equal_costs_has_no_interval(self) -> None:
        found = document()
        found["figures"]["total"]["median_heal_cost"] |= {
            "degenerate": True,
            "lower": None,
            "upper": None,
            "heals": 1,
        }
        self.assertEqual(
            rows(render(found), "Median model cost of a repair attempt")[0][2:],
            [
                "0.03 USD over 1 attempts",
                "none",
                "Every attempt cost the same, so there is no interval",
            ],
        )

    def test_each_command_model_and_stop_of_a_run_is_shown(self) -> None:
        found = document()
        shop = found["runs"]["shop"]
        shop["commands"] += ["again", "and again"]
        shop["models"]["vision"] = {
            "provider": "openai",
            "model": "other",
            "effort": "low",
            "fallback": "third",
        }
        shop["stops"] = [
            {"after_run": 3, "why": "interrupted"},
            {"after_run": 5, "why": "spend_limit"},
        ]
        lines = render(found).splitlines()
        self.assertIn(
            "- Stopped after run 3: someone interrupted it. Resumed with: again", lines
        )
        self.assertIn(
            "- Stopped after run 5: the next run might not have fitted in the spending "
            "limit. Resumed with: and again",
            lines,
        )
        self.assertIn(
            "- Models: healer: claude\\-x (anthropic), effort none, fallback none; "
            "vision: other (openai), effort low, fallback third",
            lines,
        )


class StopTests(unittest.TestCase):
    """What *How it was run* says of a run that stopped and was resumed (#430)."""

    def lines(self, stops: list[tuple[int, str]], cut: list[Any]) -> list[str]:
        """The lines that a run's commands and stops have. The second command and
        those after it are `again 1`, `again 2` and so on."""
        found = document()
        shop = found["runs"]["shop"]
        shop["commands"] += [f"again {n}" for n, _ in enumerate(stops, 1)]
        shop["stops"] = [{"after_run": n, "why": why} for n, why in stops]
        shop["stopped_runs"] = cut
        section = render(found).split("### shop\n")[1].split("\n\n")[0]
        lines = section.splitlines()
        plain = render(document()).split("### shop\n")[1].split("\n\n")[0].splitlines()
        # The command, and all that has nothing to do with a stop, is as it was.
        self.assertEqual(lines[: len(plain) - 1], plain[:-1])
        return lines[len(plain) - 1 :]

    def cut(self, number: int, case: str | None, spec: str, usd: str) -> Any:
        return {"run": number, "case": case, "spec": spec, "spent_usd": usd}

    def test_each_reason_has_its_own_words(self) -> None:
        for why, words in {
            "interrupted": "someone interrupted it",
            "spend_limit": "the next run might not have fitted in the spending limit",
            "switch_failed": "the app couldn't be built or switched",
            "source_changed": "the source had changed, or couldn't be read",
            "unexpected": "an unexpected error",
            "no_report": (
                "the command ended without a report, as after a kill, a closed terminal "
                "or a power cut"
            ),
            "clean_unanswered": "a spec gave no answer twice on the clean app",
        }.items():
            with self.subTest(why):
                self.assertEqual(
                    self.lines([(4, why)], []),
                    [
                        f"- Stopped after run 4: {words}. Resumed with: again 1",
                        "- Runs cut short by a stop: none",
                    ],
                )

    def test_every_reason_a_command_can_stop_for_has_words(self) -> None:
        self.assertEqual(results_table.STOPS.keys(), {*get_args(Why.__value__)})

    def test_a_stop_before_the_first_run(self) -> None:
        self.assertEqual(
            self.lines([(0, "switch_failed"), (0, "interrupted")], []),
            [
                (
                    "- Stopped before run 1: the app couldn't be built or switched. "
                    "Resumed with: again 1"
                ),
                "- Stopped before run 1: someone interrupted it. Resumed with: again 2",
                "- Runs cut short by a stop: none",
            ],
        )

    def test_one_run_cut_short_and_two(self) -> None:
        money = (
            "This money is in the total and not in the median cost of a repair attempt"
        )
        one = self.cut(5, "conduit-bug-001", "alpha", "0.04")
        stops = [(4, "interrupted"), (8, "no_report")]
        self.assertEqual(
            self.lines(stops, [one])[-1],
            "- Runs cut short by a stop: 1. Run 5 (conduit-bug-001: alpha) spent 0.04 "
            f"USD. {money}",
        )
        self.assertEqual(
            self.lines(stops, [one, self.cut(9, None, "beta", "0")])[-1],
            "- Runs cut short by a stop: 2. Run 5 (conduit-bug-001: alpha) spent 0.04 "
            f"USD. Run 9 (clean app: beta) spent 0 USD. {money}",
        )

    def test_a_command_with_markdown_in_it_is_escaped(self) -> None:
        found = document()
        shop = found["runs"]["shop"]
        shop["commands"].append("[x](y)|\n<z> --resume")
        shop["stops"] = [{"after_run": 1, "why": "interrupted"}]
        self.assertIn(
            "- Stopped after run 1: someone interrupted it. Resumed with: "
            "\\[x\\]\\(y\\)\\|\\u000a\\<z\\> \\-\\-resume\n",
            render(found),
        )

    def test_a_stop_that_no_command_followed_is_no_results_file(self) -> None:
        found = document()
        found["runs"]["shop"]["stops"] = [{"after_run": 1, "why": "interrupted"}]
        with self.assertRaises(ValueError):
            render(found)


def upper(count: int, total: int, bound: float) -> dict[str, Any]:
    return {
        "measured": True,
        "count": count,
        "total": total,
        "point": count / total,
        "lower": None,
        "upper": bound,
        "method": "exact (Clopper-Pearson)",
        "sidedness": "one-sided upper",
        "level": "95%",
        "assumption": None,
    }


def samples(*outcomes: str) -> dict[str, Any]:
    passed = outcomes.count("passed")
    return {
        "samples": len(outcomes),
        "passed": passed,
        "outcomes": list(outcomes),
        "seconds": {"measured": True, "median": 3.04, "slowest": 5.0},
        "wall_seconds": {"measured": True, "median": 4.06, "slowest": 6},
    }


def listed(spec: str, *outcomes: str) -> dict[str, Any]:
    """One spec that never passed, or that both passed and failed."""
    return {
        "app": "shop",
        "spec": spec,
        "replays": len(outcomes),
        "passed": outcomes.count("passed"),
        "outcomes": list(outcomes),
    }


def repeated() -> Any:
    """`document`, with what flake reports fill in."""
    found = document()
    good = ("passed",) * 5
    lost = ("passed", "passed", "unreachable", "passed", "inconclusive")
    pooled = upper(3, 60, 0.1238)
    pooled["assumption"] = "replays are conditionally independent"
    found["figures"] |= {
        "flake": {
            "measured": True,
            "pooled": pooled,
            "incidence": upper(1, 3, 0.8647),
            "broken": [listed("gamma", *("inconclusive",) * 20)],
            "flaky": [
                listed(
                    "alpha",
                    *("passed", "unreachable", "inconclusive", "unreachable"),
                    *("passed",) * 16,
                )
            ],
        },
        "replay_time": {
            "measured": True,
            "specs": [
                {
                    "app": "shop",
                    "spec": spec,
                    "steps": steps,
                    "ten_steps": steps >= 10,
                    "cold": samples(*good),
                    "back_to_back": samples(*back),
                }
                for spec, steps, back in (("alpha", 12, lost), ("beta", 9, good))
            ],
        },
        "strict_replay_cost": {
            "measured": True,
            "usd": "0",
            "clients_built": 0,
            "replays": 100,
        },
    }
    found["flake_runs"] = {
        "shop": {
            "commands": ["bench/harness/flake.py shop --out .scratch/x"],
            "machine": found["runs"]["shop"]["machine"],
            "ended_at": "2026-12-24T10:00:00Z",
        }
    }
    return json.loads(json.dumps(found))


SPREAD = "median 3.0 s, slowest 5.0 s | median 4.1 s, slowest 6.0 s"
REPLAYS = f"""## Repeated replays

A flake run replays an app's specs over and over on the clean app. An unreliable replay is one that didn't pass, whatever it ended as, of a spec that passed at least once. Nothing limits how often such a run may be made, so this one may have been made again after an earlier one, and only the report that was given shows.

### Specs that never passed
Each has a broken script, not an unreliable one, and is in neither rate above.

- shop: gamma: 20 of 20 replays didn't pass (20 inconclusive)

### Specs that both passed and failed
- shop: alpha: 3 of 20 replays didn't pass (2 unreachable, 1 inconclusive)

### Replay times
| App | Spec | Steps | Replay | Passed | Time | Wider time | Samples that didn't pass |
|---|---|---|---|---|---|---|---|
| shop | alpha | 12 | cold | 5 of 5 | {SPREAD} | none |
| shop | alpha | 12 | back to back | 3 of 5 | {SPREAD} | sample 3: unreachable; sample 5: inconclusive |
| shop | beta | 9, so not a 10-step time | cold | 5 of 5 | {SPREAD} | none |
| shop | beta | 9, so not a 10-step time | back to back | 5 of 5 | {SPREAD} | none |

- **Time:** the replay's own, as the tool prints it, with the spec's reset. It leaves out starting Python, admitting the spec, starting and stopping Playwright's driver, and writing the run's two documents.
- **Wider time:** adds the driver's start and stop and those two documents. It still isn't the whole process.
- **Cold:** a spec's first replay after the app's containers were recreated, in a new browser. It isn't a cold machine: the disk cache and Docker may be warm.
- **Back to back:** the same spec replayed again at once.
- **A sample that didn't pass** gives no time, and isn't counted as an unreliable replay. None is replaced.

### Flake runs
| App | Command | Machine | Ended |
|---|---|---|---|
| shop | bench\\/harness\\/flake\\.py shop \\-\\-out \\.scratch\\/x | Fake 1\\.0, arm64, Chromium 149\\.0\\.1\\.2, processor: Fake CPU, logical processors: 12, memory: 24 GiB | 2026-12-24T10:00:00Z |

"""
EXACT = "exact (Clopper-Pearson), one-sided upper, 95%"
REPEATED_ROWS = f"""| Unreliable replays | All apps | 3 of 60 (5.0%) | at most 12.4% | {EXACT}; assumes replays are conditionally independent |
| Specs with an unreliable replay | All apps | 1 of 3 (33.3%) | at most 86.5% | {EXACT} |
| Time for a 10-step replay | All apps | see *Replay times*, below | none | There is no single time over several specs |
| Model cost of a plain replay | All apps | 0 USD over 100 replays | none | No replay asked for a model client. It isn't a sum of costs |
"""


class RepeatedTests(unittest.TestCase):
    """What a file with flake figures shows (#454)."""

    def test_the_file_is_the_same_but_for_its_rows_and_its_section(self) -> None:
        self.maxDiff = None
        today = "".join(
            f"| {what} | All apps | not measured | none | No {name} yet |\n"
            for what, name in (
                ("Unreliable replays", "flake"),
                ("Time for a 10-step replay", "time"),
                ("Model cost of a plain replay", "cost"),
            )
        )
        after = "## Bugs by category\n"
        self.assertEqual((WHOLE.count(today), WHOLE.count(after)), (1, 1))
        expected = WHOLE.replace(today, REPEATED_ROWS)
        self.assertEqual(render(repeated()), expected.replace(after, REPLAYS + after))

    def test_each_listed_spec_counts_its_endings_as_they_first_came(self) -> None:
        found = repeated()
        ends = ("no_sandbox", "unreachable", "unreachable")
        found["figures"]["flake"] |= {
            "broken": [listed("gamma", *ends), listed("delta", "unreachable")],
            "flaky": [listed("alpha", "passed", *ends, "passed")],
        }
        text = render(found)
        told = "replays didn't pass (1 no_sandbox, 2 unreachable)\n"
        self.assertIn(
            f"- shop: gamma: 3 of 3 {told}"
            "- shop: delta: 1 of 1 replays didn't pass (1 unreachable)\n",
            text,
        )
        self.assertIn(f"- shop: alpha: 3 of 5 {told}", text)

    def test_a_list_with_no_spec_says_none(self) -> None:
        found = repeated()
        found["figures"]["flake"] |= {"broken": [], "flaky": []}
        text = render(found)
        self.assertIn("is in neither rate above.\n\nNone.\n", text)
        self.assertIn("### Specs that both passed and failed\nNone.\n", text)
        found["figures"]["replay_time"]["specs"] = []
        self.assertIn("### Replay times\nNone.\n", render(found))

    def test_a_rate_or_a_time_that_nothing_passed_for_says_why(self) -> None:
        found = repeated()
        none = unmeasured("No spec passed")
        found["figures"]["flake"] |= {"pooled": none, "incidence": none}
        cold = found["figures"]["replay_time"]["specs"][0]["cold"]
        cold |= samples(*("no_sandbox",) * 5)
        cold |= dict.fromkeys(("seconds", "wall_seconds"), unmeasured("None passed"))
        text = render(found)
        for title in ("Unreliable replays", "Specs with an unreliable replay"):
            self.assertEqual(
                rows(text, title),
                [[title, "All apps", "not measured", "none", "No spec passed"]],
            )
        (cells,) = (
            row for row in rows(text, "shop") if row[1:4] == ["alpha", "12", "cold"]
        )
        self.assertEqual(
            cells[4:7],
            ["0 of 5", "not measured: None passed", "not measured: None passed"],
        )
        self.assertEqual(cells[7].count("no_sandbox"), 5)

    def test_a_command_and_a_machine_with_markdown_in_them_are_escaped(self) -> None:
        typed = "[x](y)|\n<z>"
        found = repeated()
        ours = found["flake_runs"]["shop"]
        ours["commands"] = [typed]
        ours["machine"] = dict.fromkeys(ours["machine"], typed)
        text = render(found)
        self.assertEqual(text.count("\\[x\\]\\(y\\)\\|\\u000a\\<z\\>"), 1 + 6)
        self.assertNotIn(typed, text)

    def test_hardware_that_was_not_read_says_so_on_every_line(self) -> None:
        found = repeated()
        names = ("processor", "logical_processors", "memory_gib")
        for run in (found["runs"]["shop"], found["flake_runs"]["shop"]):
            run["machine"] |= dict.fromkeys(names)
        text = render(found)
        unread = (
            "Fake 1\\.0, arm64, Chromium 149\\.0\\.1\\.2, processor: not read, "
            "logical processors: not read, memory: not read"
        )
        self.assertIn(f"- Machine: {unread}\n", text)
        self.assertIn(f" | {unread} | 2026-12-24T10:00:00Z |\n", text)


class EscapeTests(unittest.TestCase):
    TYPED = (
        "| a | [b](http://c.test) <b>d</b> `e` *f* _g_ # h ![i](j) \\| k & l ~m~",
        "\\",
        "ends with \\",
        "| --- |",
        "<https://c.test>",
        "café, 漢字",
    )

    def read(self, cell: str) -> str:
        """What a reader sees: every ASCII punctuation character has to be escaped."""
        left = re.sub(r"\\[!-/:-@\[-`{-~]", "", cell)
        self.assertFalse(set(left) & set(string.punctuation), left)
        return re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", cell)

    def test_a_reason_shows_as_typed_and_adds_no_cell_link_or_line(self) -> None:
        plain = render(document())
        for typed in self.TYPED:
            with self.subTest(typed):
                found = document()
                found["starts"][1]["reason"] = typed
                text = render(found)
                self.assertEqual(len(text.splitlines()), len(plain.splitlines()))
                line = next(
                    line
                    for line in text.splitlines()
                    if line.startswith("| shop | 2 |")
                )
                cell = line.removesuffix(" |").split(" | yes | ", 1)[1]
                self.assertEqual(self.read(cell), typed)

    def test_every_free_text_is_escaped(self) -> None:
        typed = "[x](y)|\n<z>"
        shown = "\\[x\\]\\(y\\)\\|\\u000a\\<z\\>"
        found = document()
        shop = found["runs"]["shop"]
        shop["commands"] = [typed]
        shop["machine"] = dict.fromkeys(shop["machine"], typed)
        names = ("provider", "model", "effort", "fallback")
        shop["models"] = {typed: dict.fromkeys(names, typed)}
        shop["price_map"] = typed
        text = render(found)
        self.assertEqual(text.count(shown), 1 + 6 + 5 + 1)
        self.assertNotIn(typed, text)

    def test_a_character_that_does_not_print_shows_as_its_code(self) -> None:
        for typed, shown in {
            "\n": "\\u000a",
            "\x1b": "\\u001b",
            "\u00a0": "\\u00a0",
            "\u202e": "\\u202e",
            "\U000e0001": "\\udb40\\udc01",
            "\ud800": "\\ud800",
        }.items():
            with self.subTest(shown):
                self.assertEqual(escaped(typed), shown)


class NameTests(unittest.TestCase):
    def test_the_name_has_the_date_the_commit_and_the_split(self) -> None:
        name = results_table.file_name(document())
        self.assertEqual(name, "2026-12-23-cccccccccccc-test")

    def test_an_ablations_has_its_overlays_name_too(self) -> None:
        """Any name of the right shape, so a file stays readable once an overlay is
        renamed."""
        for name in ("healer-haiku", "x", "one-more-2"):
            found = document() | {"split": "dev", "overlay": {"name": name}}
            wanted = f"2026-12-23-cccccccccccc-dev-{name}"
            self.assertEqual(results_table.file_name(found), wanted)

    def test_a_file_with_a_name_of_another_shape_is_refused(self) -> None:
        """The name is printed as it is, inside a code span, where nothing can be
        escaped (#486)."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "fake.json")
            table = path.with_suffix(".md")
            table.write_text("as it was")

            def written(found: Any) -> tuple[int, str]:
                path.write_text(json.dumps(found))
                shown = StringIO()
                with redirect_stdout(shown), redirect_stderr(shown):
                    code = results.main(["table", str(path)])
                return code, shown.getvalue()

            names = ("a`b", "a\nb", "a\n", "a_b", "-a", "a-", "a--b", "A", "", "a b")
            wrong = {
                "date": ("2026-12-2`", "2026-12-23\n", "26-12-23", "", "٢٠٢٦-12-23"),
                "commit": ("c" * 11, "`" * 40, "C" * 40, f"{'c' * 11}\n", "g" * 40),
                "overlay": [{"name": n, "values": {}, "hash": ""} for n in names],
            }
            for field, values in wrong.items():
                for value in values:
                    with self.subTest(field, value=value):
                        said = f"error: {path}: not a results file\n"
                        found = document() | {field: value}
                        self.assertEqual(written(found), (2, said))
                        self.assertEqual(table.read_text(), "as it was")
            self.assertEqual(written(document())[0], 0)
            self.assertEqual(table.read_text(), WHOLE)
