"""A throwaway probe for #447, removed by the next commit: it fails on purpose.

It prints the steps in which a child's CPU clocks move on the CI runner, with and
without the soft `ulimit -t` that the guard's linear-time test runs its children under.
"""

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import pytest

CHILD = r"""
import json, resource, statistics, sys, time
read = {
    "process_time": time.process_time,
    "thread_time": time.thread_time,
    "getrusage": lambda: sum(resource.getrusage(resource.RUSAGE_SELF)[:2]),
}[sys.argv[1]]
stop = time.perf_counter() + 0.3
last, steps, reads = read(), [], 0
while time.perf_counter() < stop:
    now = read()
    reads += 1
    if now != last:
        steps.append(now - last)
        last = now
print(json.dumps([reads, len(steps), min(steps), statistics.median(steps), max(steps)]))
"""
LIMITED = ["/bin/sh", "-c", 'ulimit -S -t "$0" && exec "$@"', "6"]


def kernel_config() -> str:
    """What the kernel's own configuration says about its tick, if it can be read."""
    path = Path(f"/boot/config-{platform.release()}")
    try:
        lines = path.read_text().splitlines()
    except OSError as error:
        return f"{path} can't be read: {error}"
    return "\n".join(
        line
        for line in lines
        if any(word in line for word in ("CONFIG_HZ", "NO_HZ", "CPU_ACCOUNTING"))
    )


def test_the_runner_shows_its_cpu_clocks() -> None:
    # Coverage's tracing would slow each reading, so the children run without it.
    env = {k: v for k, v in os.environ.items() if not k.startswith("COV")}
    rows = [
        "the probe's table, not a failure of the code (#447)",
        f"{platform.platform()} Python {platform.python_version()} cores {os.cpu_count()}",
        platform.version(),
        kernel_config(),
        (
            f"{'clock':<14}{'limit':<18}{'reads':>8}{'changes':>9}"
            f"{'least':>12}{'median':>12}{'most':>12}  (steps in us)"
        ),
    ]
    for _ in range(3):
        for clock in ("process_time", "thread_time", "getrusage"):
            for label, shell in (("none", []), ("ulimit -S -t 6", LIMITED)):
                done = subprocess.run(
                    [*shell, sys.executable, "-c", CHILD, clock],
                    capture_output=True,
                    text=True,
                    check=True,
                    env=env,
                )
                reads, changes, *steps = json.loads(done.stdout)
                rows.append(
                    f"{clock:<14}{label:<18}{reads:>8}{changes:>9}"
                    + "".join(f"{step * 1e6:>12.2f}" for step in steps)
                )
    pytest.fail("\n".join(rows), pytrace=False)
