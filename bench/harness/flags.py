"""Switch a benchmark app to one case's flag, or to the clean app (ADR-0022).

A switch recreates the app's containers with BENCH_FLAGS set, which also
reseeds the database. It then checks from outside the app that every tier got
exactly that flag set: the backend container's environment, the environment of
the server that renders the pages where the app has one (Medusa's storefront),
and the flag list in the served page. Flags are never readable or writable
over HTTP. Switching doesn't rebuild images: after changing app code, or
Medusa's port, run `docker compose build` in the app's directory first.

Run:
  uv run python bench/harness/flags.py set conduit-bug-001
  uv run python bench/harness/flags.py clean conduit
  uv run python bench/harness/flags.py show conduit
  uv run python bench/harness/flags.py selftest conduit --cycles 10
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import manifest

SELFTEST = manifest.SELFTEST_FLAG
FLAG_ELEMENT = re.compile(
    r'<script id="app-flags" type="application/json">(.*?)</script>', re.DOTALL
)
# Compose's rule for a project name, which Compose itself would quietly
# rewrite rather than refuse, and a port in ASCII digits with no leading zero:
# int() alone also reads a sign, spaces, underscores and other scripts' digits.
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]*")
PORT = re.compile(r"[1-9][0-9]{0,4}")


@dataclass(frozen=True)
class Renderer:
    """A server that renders the app's pages, and the flag list in them, from
    its own BENCH_FLAGS. Its image is built for one origin, which the
    container's ``origin_variable`` holds."""

    service: str
    origin_variable: str


@dataclass(frozen=True)
class StackConfig:
    """An app's Compose stack as compose.yaml declares it (`stack_for`).

    ``project_variable`` and ``port_variable`` name the environment variables
    compose.yaml reads for the Compose project and the frontend's host port.
    Unset or empty, they mean ``default_project`` and ``default_port``.
    ``services`` are all of the stack's containers.
    """

    backend: str
    frontend: str
    frontend_port: int
    internal_url: str
    password_arg: str
    project_variable: str
    port_variable: str
    default_project: str
    default_port: int
    services: tuple[str, ...] = ("backend", "frontend")
    renderer: Renderer | None = None


@dataclass(frozen=True)
class Stack:
    """An app's Compose stack on the project and port the environment names.
    The backend reads BENCH_FLAGS; the frontend, the service whose port is
    published, serves it. A switch recreates all of ``services``.

    ``network`` and ``internal_url`` are where the toggle checks reach the app
    from a container, and ``password_arg`` names the build argument in
    compose.yaml that holds the seeded accounts' public fixture password.
    ``host_origin`` is where compose.yaml publishes the frontend on the host,
    the only origin a pilot may start at or reach (ADR-0023).
    ``default_origin`` is where it publishes it with the variables unset, the
    origin the QA project's committed base_url must name. ``compose_env`` pins
    every harness Compose call to the project and port, over the caller's
    environment and any `.env` file.
    """

    backend: str
    frontend: str
    frontend_port: int
    network: str
    internal_url: str
    password_arg: str
    host_origin: str
    default_origin: str
    compose_env: Mapping[str, str]
    services: tuple[str, ...]
    renderer: Renderer | None


STACKS = {
    "conduit": StackConfig(
        backend="backend",
        frontend="frontend",
        frontend_port=80,
        internal_url="http://frontend",
        password_arg="CONDUIT_SEED_PASSWORD",
        project_variable="CONDUIT_BENCH_PROJECT",
        port_variable="CONDUIT_BENCH_PORT",
        default_project="conduit-bench",
        default_port=4100,
    ),
    "medusa": StackConfig(
        backend="backend",
        frontend="gateway",
        frontend_port=80,
        internal_url="http://gateway",
        password_arg="MEDUSA_SEED_PASSWORD",
        project_variable="MEDUSA_BENCH_PROJECT",
        port_variable="MEDUSA_BENCH_PORT",
        default_project="medusa-bench",
        default_port=4200,
        services=("postgres", "backend", "storefront", "gateway"),
        renderer=Renderer("storefront", "NEXT_PUBLIC_MEDUSA_BACKEND_URL"),
    ),
}


class FlagError(Exception):
    pass


class StackVariableError(FlagError):
    """A stack variable that breaks its rule. The message names the variable
    and the rule, never the value, so any command may print it."""


class Docker(Protocol):
    def compose(
        self, app_dir: Path, args: Sequence[str], env: Mapping[str, str] | None = None
    ) -> str: ...

    def fetch(self, url: str) -> str: ...


class LocalDocker:
    """The docker CLI, and plain HTTP to the app's published port."""

    def compose(
        self, app_dir: Path, args: Sequence[str], env: Mapping[str, str] | None = None
    ) -> str:
        result = subprocess.run(
            ["docker", "compose", *args],
            cwd=app_dir,
            env={**os.environ, **(env or {})},
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            command = " ".join(args)
            raise FlagError(
                f"docker compose {command} failed:\n{result.stderr.strip()}"
            )
        return result.stdout

    def fetch(self, url: str) -> str:
        with urllib.request.urlopen(url, timeout=10) as response:
            body: bytes = response.read()
        return body.decode()


@dataclass(frozen=True)
class Switch:
    app: str
    flags: tuple[str, ...]
    seconds: float


def served_flags(html: str) -> tuple[str, ...]:
    """The flag ids in a served index.html, which must hold exactly one flag element."""
    found = FLAG_ELEMENT.findall(html)
    if len(found) != 1:
        raise FlagError(f"found {len(found)} flag elements in the served page, want 1")
    try:
        ids = json.loads(found[0])
    except json.JSONDecodeError as exc:
        raise FlagError(f"the served flag list is not JSON: {exc}") from exc
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise FlagError(f"the served flag list is not a list of ids: {found[0]}")
    return tuple(ids)


def stack_for(app: str) -> Stack:
    """``app``'s stack on the Compose project and host port the environment
    names at this call, both checked before any Docker call."""
    config = STACKS.get(app)
    if config is None:
        raise FlagError(f"no stack for app '{app}'")
    project = os.environ.get(config.project_variable) or config.default_project
    if not PROJECT.fullmatch(project):
        raise StackVariableError(
            f"{config.project_variable} must be a Compose project name: lowercase "
            "ASCII letters, digits, '-' and '_', starting with a letter or digit"
        )
    text = os.environ.get(config.port_variable) or str(config.default_port)
    if not PORT.fullmatch(text) or int(text) > 65535:
        raise StackVariableError(
            f"{config.port_variable} must be a port from 1 to 65535 in ASCII "
            "digits, with no sign, space or leading zero"
        )
    port = int(text)
    return Stack(
        backend=config.backend,
        frontend=config.frontend,
        frontend_port=config.frontend_port,
        network=f"{project}_default",
        internal_url=config.internal_url,
        password_arg=config.password_arg,
        host_origin=f"http://127.0.0.1:{port}",
        default_origin=f"http://127.0.0.1:{config.default_port}",
        compose_env={"COMPOSE_PROJECT_NAME": project, config.port_variable: str(port)},
        services=config.services,
        renderer=config.renderer,
    )


def _container_ids(app_dir: Path, stack: Stack, docker: Docker) -> dict[str, str]:
    return {
        service: docker.compose(
            app_dir, ["ps", "-q", service], stack.compose_env
        ).strip()
        for service in stack.services
    }


def _container_env(
    app_dir: Path, stack: Stack, docker: Docker, service: str, variable: str
) -> str:
    args = ["exec", "-T", service, "printenv", variable]
    return docker.compose(app_dir, args, stack.compose_env).strip()


def _backend_env(app_dir: Path, stack: Stack, docker: Docker) -> str:
    return _container_env(app_dir, stack, docker, stack.backend, "BENCH_FLAGS")


def _frontend_url(app_dir: Path, stack: Stack, docker: Docker) -> str:
    port_args = ["port", stack.frontend, str(stack.frontend_port)]
    address = docker.compose(app_dir, port_args, stack.compose_env).strip()
    return f"http://{address}/"


def _frontend_flags(app_dir: Path, stack: Stack, docker: Docker) -> tuple[str, ...]:
    return served_flags(docker.fetch(_frontend_url(app_dir, stack, docker)))


def _flag_list(value: str) -> tuple[str, ...]:
    return tuple(f for f in value.split(",") if f)


def _check_origin(
    app_dir: Path, stack: Stack, renderer: Renderer, docker: Docker
) -> None:
    """Refuse an image built for another origin: its pages would call that one."""
    built_for = _container_env(
        app_dir, stack, docker, renderer.service, renderer.origin_variable
    )
    if built_for != stack.host_origin:
        variables = " ".join(f"{k}={v}" for k, v in stack.compose_env.items())
        raise FlagError(
            f"the {renderer.service} image was built for {built_for}, but this stack "
            f"is at {stack.host_origin}: run `{variables} docker compose build` in "
            f"{manifest.APPS / app_dir.name}"
        )


def _readings(
    app_dir: Path, stack: Stack, renderer: Renderer, docker: Docker
) -> dict[str, tuple[str, ...]]:
    """The flag list as each of the three places that must agree on it has it."""
    backend = _backend_env(app_dir, stack, docker)
    rendering = _container_env(app_dir, stack, docker, renderer.service, "BENCH_FLAGS")
    url = _frontend_url(app_dir, stack, docker)
    try:
        served = served_flags(docker.fetch(url))
    except (OSError, http.client.HTTPException, ValueError, FlagError) as exc:
        raise FlagError(f"can't read the page at {url}: {exc}") from exc
    return {
        stack.backend: _flag_list(backend),
        renderer.service: _flag_list(rendering),
        "the page": served,
    }


def _told(readings: Mapping[str, tuple[str, ...]]) -> str:
    return ", ".join(f"{place} has {found}" for place, found in readings.items())


def build(root: Path, app: str, docker: Docker) -> None:
    """Build ``app``'s images from the working tree (quick when nothing changed)."""
    stack = stack_for(app)
    docker.compose(root / manifest.APPS / app, ["build", "--quiet"], stack.compose_env)


def switch(root: Path, app: str, flag_ids: Sequence[str], docker: Docker) -> Switch:
    """Recreate ``app`` with exactly ``flag_ids`` on, and verify every tier."""
    stack = stack_for(app)
    for flag in flag_ids:
        if not manifest.FLAG.fullmatch(flag):
            raise FlagError(f"invalid flag id '{flag}'")
    wanted = tuple(flag_ids)
    value = ",".join(wanted)
    app_dir = root / manifest.APPS / app

    before = _container_ids(app_dir, stack, docker)
    start = time.monotonic()
    up = ["up", "-d", "--wait", "--force-recreate"]
    docker.compose(app_dir, up, env={**stack.compose_env, "BENCH_FLAGS": value})
    seconds = time.monotonic() - start

    after = _container_ids(app_dir, stack, docker)
    for service, container in after.items():
        if container == before[service]:
            raise FlagError(
                f"{service} container was not recreated, so the database was not reseeded"
            )
    _check_switched(app_dir, stack, wanted, docker)
    return Switch(app, wanted, seconds)


def _check_switched(
    app_dir: Path, stack: Stack, wanted: tuple[str, ...], docker: Docker
) -> None:
    if stack.renderer is not None:
        _check_origin(app_dir, stack, stack.renderer, docker)
        readings = _readings(app_dir, stack, stack.renderer, docker)
        if set(readings.values()) != {wanted}:
            raise FlagError(f"{_told(readings)}; want {wanted}")
        return
    value = ",".join(wanted)
    backend = _backend_env(app_dir, stack, docker)
    if backend != value:
        raise FlagError(f"backend has BENCH_FLAGS='{backend}', want '{value}'")
    served = _frontend_flags(app_dir, stack, docker)
    if served != wanted:
        raise FlagError(f"frontend serves {served}, want {wanted}")


def set_case(root: Path, case_id: str, docker: Docker) -> Switch:
    """Switch the case's app to that case's flag alone."""
    case = manifest.load(root).cases.get(case_id)
    if case is None:
        raise FlagError(f"no case '{case_id}' in {manifest.MANIFEST}")
    return switch(root, case.app, (case.flag,), docker)


def selftest(root: Path, app: str, cycles: int, docker: Docker) -> list[Switch]:
    """Alternate the reserved self-test flag and the clean app, ending clean."""
    results: list[Switch] = []
    for _ in range(cycles):
        results.append(switch(root, app, (SELFTEST,), docker))
        results.append(switch(root, app, (), docker))
    return results


def show(root: Path, app: str, docker: Docker) -> str:
    """Which case is on, after checking that every tier agrees."""
    backend = _agreed_flags(root / manifest.APPS / app, stack_for(app), docker)
    if not backend:
        return "clean (no flags)"
    loaded = manifest.load(root)
    names = []
    for flag in backend:
        case = loaded.case_for_flag(flag)
        if flag == SELFTEST:
            names.append(f"self-test (flag {flag})")
        elif case is None:
            names.append(f"unknown flag {flag}")
        else:
            names.append(f"{case.id} (flag {flag})")
    return ", ".join(names)


def _agreed_flags(app_dir: Path, stack: Stack, docker: Docker) -> tuple[str, ...]:
    if stack.renderer is not None:
        _check_origin(app_dir, stack, stack.renderer, docker)
        readings = _readings(app_dir, stack, stack.renderer, docker)
        if len(set(readings.values())) != 1:
            raise FlagError(f"tiers disagree: {_told(readings)}")
        return readings[stack.backend]
    backend = _flag_list(_backend_env(app_dir, stack, docker))
    served = _frontend_flags(app_dir, stack, docker)
    if backend != served:
        raise FlagError(
            f"tiers disagree: backend has {backend}, frontend serves {served}"
        )
    return backend


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root", type=Path, default=manifest.REPO_ROOT, help="repository root"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("set", help="switch to one case").add_argument("case_id")
    commands.add_parser("clean", help="switch to the clean app").add_argument("app")
    commands.add_parser("show", help="print the active case").add_argument("app")
    selftest_parser = commands.add_parser(
        "selftest", help="alternate the self-test flag and the clean app"
    )
    selftest_parser.add_argument("app")
    selftest_parser.add_argument("--cycles", type=_positive, default=10)
    return parser


def _run(args: argparse.Namespace, docker: Docker) -> str:
    root: Path = args.root
    if args.command == "set":
        result = set_case(root, args.case_id, docker)
        flag = result.flags[0]
        return f"{args.case_id}: flag {flag} on in {result.seconds:.1f} s, verified"
    if args.command == "clean":
        result = switch(root, args.app, (), docker)
        return f"{args.app}: clean (no flags) in {result.seconds:.1f} s, verified"
    if args.command == "show":
        return f"{args.app}: {show(root, args.app, docker)}"
    results = selftest(root, args.app, args.cycles, docker)
    lines = [
        f"{i:3d}  {','.join(r.flags) or 'clean':5}  {r.seconds:.2f} s"
        for i, r in enumerate(results, 1)
    ]
    seconds = [r.seconds for r in results]
    lines.append(
        f"{args.app}: {len(results)} switches, all verified; seconds "
        f"min {min(seconds):.2f}, median {statistics.median(seconds):.2f}, "
        f"max {max(seconds):.2f}"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None, docker: Docker | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        print(_run(args, docker or LocalDocker()))
    except (FlagError, manifest.ManifestError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
