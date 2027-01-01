"""Build the three distributions at a tag's version, and prove that they install.

The release workflow (.github/workflows/release.yml) runs this on a `v*` tag and
publishes what it leaves in OUT: a wheel and an sdist each of aqa-platform-core,
aqa-platform-runner and aqa-platform-cli. tests/test_release.py runs it offline.
The version comes from the tag, and each package requires its siblings at exactly
that version. Both are written to a copy, so the checkout doesn't change
(ADR-0036's 2027-01-01 amendment). It publishes nothing.

Run: python3 .github/scripts/build_release.py TAG OUT
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from email.parser import BytesParser
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# Each package under packages/, and the licence files it ships.
LICENCES = {
    "core": ("LICENSE", "LICENSE.litellm"),
    "runner": ("LICENSE",),
    "cli": ("LICENSE",),
}
NUMBER = "(?:0|[1-9][0-9]*)"
TAG = re.compile(rf"v(?P<release>{NUMBER}\.{NUMBER}\.{NUMBER})(?:rc{NUMBER})?")
# Runs in the venv that the wheels are installed in. The map's sha256 is checked
# as it loads (ADR-0007).
PROBE = """
import importlib.util
from aqa_core.price_map import load_price_map
load_price_map()
if importlib.util.find_spec("litellm"):
    raise SystemExit("litellm is installed")
"""


class ReleaseError(Exception):
    """The release was refused."""


def run(*command: str | Path, cwd: Path, **variables: str) -> str:
    """What `command` prints on stdout. Its stderr, which says what went wrong,
    passes through."""
    result = subprocess.run(
        command,
        cwd=cwd,
        env={**os.environ, **variables},
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    if result.returncode:
        line = " ".join(map(str, command))
        raise ReleaseError(f"exit {result.returncode} from: {line}\n{result.stdout}")
    return result.stdout


def version_of(tag: str) -> str:
    """The version `tag` names, which all three packages must be at."""
    match = TAG.fullmatch(tag)
    if not match:
        raise ReleaseError(f"{tag} is not a release tag: vX.Y.Z or vX.Y.ZrcN")
    for part in LICENCES:
        pyproject = f"packages/{part}/pyproject.toml"
        declared = tomllib.loads((REPO / pyproject).read_text())["project"]["version"]
        if declared != match["release"]:
            raise ReleaseError(
                f"{tag} releases {match['release']}, but {pyproject} says {declared}"
            )
    return tag.removeprefix("v")


def stamp(pyproject: Path, part: str, version: str) -> None:
    """Write `version` into `part`'s copied pyproject file, for itself and for each
    sibling it requires. `check` reads the built files for one this misses."""
    text = re.sub(
        r'^version = ".*"$',
        f'version = "{version}"',
        pyproject.read_text(),
        count=1,
        flags=re.MULTILINE,
    )
    for sibling in LICENCES.keys() - {part}:
        name = f"aqa-platform-{sibling}"
        text = text.replace(f'"{name}"', f'"{name}=={version}"')
    pyproject.write_text(text)


def build(out: Path, version: str) -> None:
    """Build each package's sdist, and its wheel from that sdist, into `out`."""
    with tempfile.TemporaryDirectory() as copies:
        for part in LICENCES:
            copy = Path(copies) / part
            shutil.copytree(REPO / "packages" / part, copy)
            stamp(copy / "pyproject.toml", part, version)
            run("uv", "build", "--out-dir", out, copy, cwd=Path(copies))


def requirement_problems(requirements: list[str], version: str) -> list[str]:
    """What the built `requirements` may not say."""
    found = []
    for requirement in requirements:
        name = re.split(r"[^\w.-]", requirement, maxsplit=1)[0].lower()
        if name == "litellm":
            found.append("requires litellm (ADR-0007)")
        if name.startswith("aqa") and requirement != f"{name}=={version}":
            found.append(f"requires {requirement}, not {name}=={version}")
    return found


def file_problems(out: Path, part: str, version: str) -> list[str]:
    """What is wrong in `part`'s wheel and sdist."""
    stem = f"aqa_platform_{part}-{version}"
    found = []
    with tempfile.TemporaryDirectory() as unpacked:
        wheel, sdist = f"{stem}-py3-none-any.whl", f"{stem}.tar.gz"
        shutil.unpack_archive(out / wheel, unpacked, "zip")
        shutil.unpack_archive(out / sdist, unpacked)
        info = Path(unpacked) / f"{stem}.dist-info"
        source = Path(unpacked) / stem
        for file, metadata, licences in (
            (wheel, info / "METADATA", info / "licenses"),
            (sdist, source / "PKG-INFO", source),
        ):
            requirements = (
                BytesParser()
                .parsebytes(metadata.read_bytes())
                .get_all("Requires-Dist", [])
            )
            problems = [
                f"has no {licence}"
                for licence in LICENCES[part]
                if not (licences / licence).is_file()
            ]
            problems += requirement_problems(requirements, version)
            found += [f"{file} {problem}" for problem in problems]
    return found


def check(out: Path, version: str) -> None:
    """Refuse `out` unless it holds exactly the release's six files, each with its
    licence files, exact siblings and no requirement on litellm."""
    expected = {
        f"aqa_platform_{part}-{version}{suffix}"
        for part in LICENCES
        for suffix in ("-py3-none-any.whl", ".tar.gz")
    }
    # uv writes a .gitignore beside what it builds.
    found = {path.name for path in out.iterdir()} - {".gitignore"}
    if found != expected:
        raise ReleaseError(
            f"{out} holds {sorted(found - expected)}, which the release doesn't, "
            f"and lacks {sorted(expected - found)}"
        )
    problems = [
        problem for part in LICENCES for problem in file_problems(out, part, version)
    ]
    if problems:
        raise ReleaseError("\n".join(problems))


def install(out: Path, version: str) -> None:
    """Install the wheels in a fresh venv outside the checkout, beside the locked
    third-party packages, and run what a user gets."""
    with tempfile.TemporaryDirectory() as directory:
        outside = Path(directory)
        venv = outside / "venv"
        python = venv / "bin/python"
        run(
            *("uv", "sync", "--locked", "--no-dev", "--package", "aqa-platform-cli"),
            "--no-install-workspace",
            cwd=REPO,
            UV_PROJECT_ENVIRONMENT=str(venv),
        )
        run(
            *("uv", "pip", "install", "--python", python, "--no-index"),
            *("--find-links", out, f"aqa-platform-cli=={version}"),
            cwd=outside,
        )
        run("uv", "pip", "check", "--python", python, cwd=outside)
        printed = run(venv / "bin/aqa", "--version", cwd=outside)
        if printed != f"aqa {version}\n":
            raise ReleaseError(f"aqa --version printed {printed!r}, not aqa {version}")
        run(python, "-I", "-c", PROBE, cwd=outside)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("tag", help="vX.Y.Z or vX.Y.ZrcN")
    parser.add_argument("out", type=Path, help="an empty directory for the six files")
    args = parser.parse_args()
    out = args.out.resolve()
    try:
        version = version_of(args.tag)
        build(out, version)
        check(out, version)
        install(out, version)
    except ReleaseError as problem:
        sys.exit(str(problem))
    return 0


if __name__ == "__main__":
    sys.exit(main())
