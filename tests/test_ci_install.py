"""CI skips a slow package mirror before it installs the browser (#472).

apt moves to its next mirror when one fails, not when one is slow. So a step of
the `tests` job reads apt's package lists, downloads one package under a time
limit, and takes the nearest mirror off the runner's list when that doesn't work
(ADR-0029's 2026-12-24 amendment). These tests run the step's own command with a
fake `sudo`.
"""

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
SKIP = "Skip the nearest package mirror when it is slow"
INSTALL = "Install Playwright's headless shell"
MIRRORS = "/etc/apt/apt-mirrors.txt"

# Records its arguments, one a line and a blank line after each call, and exits
# as the test says that command ends.
FAKE_SUDO = """#!/bin/sh
{ printf '%s\\n' "$@"; echo; } >> "$SUDO_CALLS"
case "$1" in
  apt-cache) exit "$LISTS_EXIT" ;;
  timeout) exit "$FETCH_EXIT" ;;
  sed) exit "$SED_EXIT" ;;
  *) exit 64 ;;
esac
"""


def shard_job() -> dict[str, Any]:
    workflow = yaml.safe_load((REPO / ".github/workflows/ci.yml").read_text())
    job: dict[str, Any] = workflow["jobs"]["tests"]
    return job


def step_names() -> list[str | None]:
    return [step.get("name") for step in shard_job()["steps"]]


def step(name: str) -> dict[str, Any]:
    assert name in step_names(), f"ci.yml's tests job has no step named {name!r}"
    found: dict[str, Any] = shard_job()["steps"][step_names().index(name)]
    return found


def run_skip(
    tmp_path: Path, fetch: int = 0, sed: int = 0, lists: int = 0
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    """The step's command as a runner runs it, and the arguments of each `sudo`
    call. The read of apt's package lists exits with `lists`, the fetch with
    `fetch`, and the edit of the mirror list with `sed`."""
    command = step(SKIP)["run"]
    sudo = tmp_path / "sudo"
    sudo.write_text(FAKE_SUDO)
    sudo.chmod(0o755)
    calls = tmp_path / "calls"
    result = subprocess.run(
        ["bash", "-e", "-c", command],
        capture_output=True,
        text=True,
        env={
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "SUDO_CALLS": str(calls),
            "LISTS_EXIT": str(lists),
            "FETCH_EXIT": str(fetch),
            "SED_EXIT": str(sed),
        },
        timeout=30,
        check=False,
    )
    return result, [call.splitlines() for call in calls.read_text().split("\n\n")[:-1]]


def test_a_fast_mirror_is_kept(tmp_path: Path) -> None:
    result, calls = run_skip(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "::warning::" not in result.stdout
    # Reading the lists from a cold disk can take 10 seconds, so the limit starts
    # after it and times the mirror alone. Stopping a download can't interrupt
    # dpkg; stopping an install could.
    fetch = "apt-get install -y --download-only fonts-wqy-zenhei"
    assert calls == [["apt-cache", "gencaches"], ["timeout", "10", *fetch.split()]]


@pytest.mark.parametrize("fetch", [124, 100], ids=["too-slow", "apt-fails"])
def test_a_slow_or_failing_mirror_is_skipped_with_a_warning(
    tmp_path: Path, fetch: int
) -> None:
    result, calls = run_skip(tmp_path, fetch)

    assert result.returncode == 0, result.stderr
    assert result.stdout.count("::warning::") == 1
    assert [call[0] for call in calls] == ["apt-cache", "timeout", "sed"]
    assert calls[-1][-1] == MIRRORS


def test_lists_apt_cannot_read_skip_the_mirror_too(tmp_path: Path) -> None:
    result, calls = run_skip(tmp_path, lists=100)

    assert result.returncode == 0, result.stderr
    assert result.stdout.count("::warning::") == 1
    assert [call[0] for call in calls] == ["apt-cache", "sed"]


def test_the_step_fails_when_the_mirror_cannot_be_skipped(tmp_path: Path) -> None:
    result, _ = run_skip(tmp_path, fetch=124, sed=2)

    assert result.returncode != 0


@pytest.mark.parametrize(
    "nearest",
    [
        "http://azure.archive.ubuntu.com/ubuntu/",
        "http://us-west-2.ec2.archive.ubuntu.com/ubuntu/",
    ],
    ids=["azure", "aws"],
)
def test_only_the_nearest_mirror_leaves_the_list(tmp_path: Path, nearest: str) -> None:
    others = (
        "https://archive.ubuntu.com/ubuntu/\tpriority:2\n"
        "https://security.ubuntu.com/ubuntu/\tpriority:3\n"
    )
    _, calls = run_skip(tmp_path, fetch=124)
    (expression,) = [
        argument
        for argument in calls[-1][1:]
        if argument != MIRRORS and not argument.startswith("-")
    ]

    edited = subprocess.run(
        ["sed", expression],
        input=f"{nearest}\tpriority:1\n{others}",
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )

    assert edited.stdout == others


def test_the_mirror_is_tried_before_a_time_limited_install() -> None:
    names = step_names()
    limit = step(INSTALL)["timeout-minutes"]

    assert SKIP in names
    assert names.index(SKIP) < names.index(INSTALL)
    assert limit == 3
    assert limit < shard_job()["timeout-minutes"]
