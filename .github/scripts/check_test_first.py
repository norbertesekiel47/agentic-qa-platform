"""Fail unless every line and branch of each test-first module ran.

MODULES maps the entries of TESTING.md §2 to the files that stand for them, and is
the one list of them. This holds each file that doesn't wait at 100%, whole, since
coverage is per file. It reads the coverage data in the working directory, the
shards' combined data in CI's `python` job, and runs no test. What never ran is
counted, never a percentage, so nothing is rounded (ADR-0028's 2027-01-01 amendment).

Run: uv run python .github/scripts/check_test_first.py
"""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, NamedTuple


class Module(NamedTuple):
    path: str  # from the repository root
    entries: tuple[str, ...]  # the TESTING.md §2 entries it stands for, in its words
    tests: tuple[str, ...]  # the test files that judge it, from the repository root
    waits: str = ""  # "" when held at 100%, else "#NNN: why it isn't held yet"


# These §2 entries have no code yet and join with it: lease fencing, RLS policies and
# `set_config` context, token/OIDC/webhook verification, domain verification, API-key
# hashing, runner startup hygiene.
#
# These files have a part in an entry and are left out, under the overall floor alone:
# - browser_session.py calls the secret and document checks, whose rules are in
#   secret_fields.py and document_origins.py, but is mostly other things.
# - repairs.py, heal.py, healer.py and heal_proposal.py are a heal's turns. §2 names
#   only the verdict and the validator.
# - loopback_server.py is the sockets under the egress proxy. sandbox.py isn't in §2
#   and has lines that only macOS runs.
MODULES: tuple[Module, ...] = (
    Module(
        "packages/runner/src/aqa_runner/admission.py",
        ("replay engine",),
        (
            "packages/runner/tests/test_executor_steps.py",
            "packages/runner/tests/test_executor_secrets.py",
            "packages/runner/tests/test_executor_bound.py",
            "packages/runner/tests/test_invisible_splits.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/executor.py",
        ("replay engine",),
        (
            "packages/runner/tests/test_executor_steps.py",
            "packages/runner/tests/test_executor_runs.py",
            "packages/runner/tests/test_executor_assertions.py",
            "packages/runner/tests/test_executor_checks.py",
            "packages/runner/tests/test_executor_bound.py",
            "packages/runner/tests/test_executor_bindings.py",
            "packages/runner/tests/test_executor_captured.py",
            "packages/runner/tests/test_executor_secrets.py",
            "packages/runner/tests/test_every_locator_replay.py",
            "packages/runner/tests/test_replay_phases.py",
            "packages/runner/tests/test_replay_repairs.py",
            "packages/runner/tests/test_replay_repair_gate.py",
            "packages/runner/tests/test_replay_assertion_repairs.py",
            "packages/runner/tests/test_replay_inserted_steps.py",
            "packages/runner/tests/test_replay_inserted_targets.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/evaluation.py",
        ("replay engine", "deterministic visual checks"),
        (
            "packages/runner/tests/test_evaluate.py",
            "packages/runner/tests/test_executor_assertions.py",
            "packages/runner/tests/test_executor_checks.py",
            "packages/runner/tests/test_executor_bindings.py",
            "packages/runner/tests/test_executor_bound.py",
            "packages/runner/tests/test_executor_captured.py",
            "packages/runner/tests/test_visible_unoccluded.py",
            "packages/runner/tests/test_pixel_diff.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/settling.py",
        ("replay engine", "`side_effect` inference"),
        (
            "packages/runner/tests/test_settling.py",
            "packages/runner/tests/test_session_writes.py",
            "packages/runner/tests/test_traffic_redaction.py",
            "packages/runner/tests/test_navigator_side_effects.py",
            "packages/runner/tests/test_explore_side_effects.py",
        ),
        "#550: one branch re-raises a timeout that can't get there",
    ),
    Module(
        "packages/runner/src/aqa_runner/invariants.py",
        ("replay engine",),
        (
            "packages/runner/tests/test_invariants.py",
            "packages/runner/tests/test_replay_result.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/network.py",
        ("replay engine",),
        (
            "packages/runner/tests/test_network.py",
            "packages/runner/tests/test_traffic_redaction.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/probes.py",
        ("replay engine",),
        (
            "packages/runner/tests/test_probes.py",
            "packages/runner/tests/test_executor_checks.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/replays.py",
        ("replay engine",),
        (
            "packages/runner/tests/test_replays.py",
            "packages/runner/tests/test_replay_phases.py",
            "packages/runner/tests/test_replay_repairs.py",
            "packages/runner/tests/test_replay_repair_gate.py",
            "packages/runner/tests/test_replay_inserted_targets.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/strict_replay.py",
        ("replay engine",),
        (
            "packages/runner/tests/test_replay_screenshots.py",
            "packages/runner/tests/test_replay_before_screenshots.py",
            "packages/cli/tests/test_replay.py",
            "packages/cli/tests/test_replay_before_screenshots.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/locator_generation.py",
        ("locator generation and resolution",),
        (
            "packages/runner/tests/test_locator_generation.py",
            "packages/runner/tests/test_dropped_locators.py",
            "packages/runner/tests/test_row_text.py",
            "packages/runner/tests/test_row_text_shapes.py",
            "packages/runner/tests/test_label_for.py",
            "packages/runner/tests/test_label_for_paths.py",
            "packages/runner/tests/test_link_paths.py",
            "packages/runner/tests/test_dotted_names.py",
            "packages/runner/tests/test_covered_fields.py",
            "packages/runner/tests/test_use_ids.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/locators.py",
        ("locator generation and resolution", "deterministic visual checks"),
        (
            "packages/runner/tests/test_locators.py",
            "packages/runner/tests/test_every_locator.py",
            "packages/runner/tests/test_label_clicks.py",
            "packages/runner/tests/test_covered_fields.py",
            "packages/runner/tests/test_row_text.py",
            "packages/runner/tests/test_visible_unoccluded.py",
        ),
        "#550: a locator of no known kind gives None instead of failing",
    ),
    Module(
        "packages/runner/src/aqa_runner/contrast.py",
        ("deterministic visual checks",),
        (
            "packages/runner/tests/test_contrast.py",
            "packages/runner/tests/test_contrast_ratio.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/pixel_diff.py",
        ("deterministic visual checks",),
        (
            "packages/runner/tests/test_pixel_diff.py",
            "packages/runner/tests/test_pixel_diff_compare.py",
        ),
    ),
    Module(
        "packages/core/src/aqa_core/text.py",
        ("text matching",),
        ("packages/core/tests/test_text.py",),
    ),
    Module(
        "packages/runner/src/aqa_runner/text_search.py",
        ("text matching",),
        (
            "packages/runner/tests/test_text_search.py",
            "packages/runner/tests/test_text_reads.py",
        ),
    ),
    Module(
        "packages/core/src/aqa_core/compiler.py",
        ("expectation-coverage compiler rules", "`side_effect` inference"),
        (
            "packages/core/tests/test_compiler.py",
            "packages/core/tests/test_compiler_conditions.py",
            "packages/core/tests/test_compiler_probes.py",
            "packages/core/tests/test_compiler_side_effect.py",
            "packages/core/tests/test_compile_pixel_diff.py",
        ),
    ),
    Module(
        "packages/core/src/aqa_core/coverage_plan.py",
        ("expectation-coverage compiler rules",),
        ("packages/core/tests/test_coverage_plan.py",),
    ),
    Module(
        "packages/runner/src/aqa_runner/replay_result.py",
        ("heal-verdict schema",),
        (
            "packages/runner/tests/test_replay_result.py",
            "packages/runner/tests/test_replay_result_heals.py",
            "packages/runner/tests/test_heal_verdicts.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/verifier.py",
        ("verifier-verdict schema",),
        ("packages/runner/tests/test_verifier.py",),
    ),
    Module(
        "packages/core/src/aqa_core/heal_patch.py",
        ("heal-patch validator",),
        (
            "packages/core/tests/test_heal_patch.py",
            "packages/core/tests/test_compiled_row_text.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/run_record.py",
        ("step intents",),
        (
            "packages/runner/tests/test_run_record.py",
            "packages/runner/tests/test_executor_runs.py",
            "packages/runner/tests/test_evidence.py",
        ),
        "#550: its loop over the record's directories ends only at the break",
    ),
    Module(
        "packages/runner/src/aqa_runner/redaction.py",
        ("secret redaction and origin binding",),
        (
            "packages/runner/tests/test_redaction.py",
            "packages/runner/tests/test_error_text.py",
            "packages/runner/tests/test_one_line.py",
            "packages/runner/tests/test_invisible_splits.py",
            "packages/runner/tests/test_traffic_redaction.py",
            "packages/runner/tests/test_result_redaction.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/secret_fields.py",
        ("secret redaction and origin binding",),
        ("packages/runner/tests/test_fill_secret.py",),
    ),
    Module(
        "packages/runner/src/aqa_runner/bound_secrets.py",
        ("secret redaction and origin binding",),
        ("packages/runner/tests/test_bound_secrets.py",),
    ),
    Module(
        "packages/runner/src/aqa_runner/egress.py",
        ("egress enforcement",),
        ("packages/runner/tests/test_egress.py",),
    ),
    Module(
        "packages/runner/src/aqa_runner/egress_proxy.py",
        ("egress enforcement",),
        (
            "packages/runner/tests/test_egress_proxy.py",
            "packages/runner/tests/test_egress_phases.py",
            "packages/runner/tests/test_egress_shutdown.py",
            "packages/runner/tests/test_egress_sessions.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/egress_peers.py",
        ("egress enforcement",),
        (
            "packages/runner/tests/test_egress_proxy.py",
            "packages/runner/tests/test_egress_phases.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/routing.py",
        ("egress enforcement",),
        ("packages/runner/tests/test_routing.py",),
    ),
    Module(
        "packages/runner/src/aqa_runner/document_origins.py",
        ("egress enforcement",),
        (
            "packages/runner/tests/test_document_origins.py",
            "packages/runner/tests/test_document_actions.py",
        ),
    ),
    Module(
        "packages/runner/src/aqa_runner/runner_requests.py",
        ("egress enforcement",),
        ("packages/runner/tests/test_runner_requests.py",),
    ),
    Module(
        "bench/harness/metrics.py",
        ("the benchmark's metrics",),
        ("bench/harness/test_metrics.py",),
    ),
    Module(
        "bench/harness/scoring.py",
        ("scoring",),
        ("bench/harness/test_scoring.py",),
    ),
    Module(
        "bench/harness/freeze.py",
        ("content hash",),
        ("bench/harness/test_freeze.py",),
    ),
    Module(
        "bench/harness/starts.py",
        ("test-split guard",),
        ("bench/harness/test_starts.py", "bench/harness/test_run_test_split.py"),
    ),
    Module(
        "bench/harness/resume.py",
        ("resuming",),
        ("bench/harness/test_resume.py",),
    ),
    Module(
        "bench/harness/overlays.py",
        ("ablation overlays",),
        ("bench/harness/test_overlays.py",),
    ),
    Module(
        "bench/harness/results.py",
        ("results files",),
        ("bench/harness/test_results.py", "bench/harness/test_results_verified.py"),
    ),
    Module(
        "bench/harness/results_table.py",
        ("results files", "the comparison of a dev baseline with its ablations"),
        (
            "bench/harness/test_results_table.py",
            "bench/harness/test_results.py",
            "bench/harness/test_results_verified.py",
            "bench/harness/test_comparison.py",
        ),
    ),
    Module(
        "bench/harness/comparison.py",
        ("the comparison of a dev baseline with its ablations",),
        ("bench/harness/test_comparison.py",),
    ),
    Module(
        "bench/harness/flake_report.py",
        ("flake and replay time figures",),
        ("bench/harness/test_flake_report.py",),
    ),
    Module(
        "bench/harness/verified_report.py",
        ("a verified run's money, stops and table",),
        ("bench/harness/test_verified_report.py",),
    ),
)


def problem(path: str, files: dict[str, Any]) -> str | None:
    """What keeps the file at `path` from 100% in `files`, a coverage report's."""
    if not Path(path).is_file():
        return f"{path}: no such file"
    if path not in files:
        return f"{path}: not in the coverage data"
    missing = [str(line) for line in files[path]["missing_lines"]]
    # Coverage gives a branch that leaves the function a negative end.
    missing += [
        f"{start}->{end if end > 0 else 'exit'}"
        for start, end in files[path]["missing_branches"]
    ]
    return f"{path}: never run: {', '.join(missing)}" if missing else None


def main() -> int:
    report = subprocess.run(
        [sys.executable, "-m", "coverage", "json", "--fail-under=0", "-q", "-o", "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    if report.returncode:
        sys.exit(report.stdout + report.stderr)
    files = json.loads(report.stdout)["files"]
    held = [module.path for module in MODULES if not module.waits]
    if found := [said for path in held if (said := problem(path, files))]:
        sys.exit("\n".join(found))
    waiting = len(MODULES) - len(held)
    sys.stdout.write(
        f"test-first modules at 100% line and branch: {len(held)} held, {waiting} waiting\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
