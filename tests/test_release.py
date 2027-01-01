"""The release: what a `v*` tag builds, and the workflow that publishes it (ADR-0036).

The first half runs `.github/scripts/build_release.py`, the one build step of
`.github/workflows/release.yml`, with `UV_OFFLINE=1`: `uv sync --locked` has put
every wheel it installs in uv's cache. The second half reads the workflow, which
can't run before it is on `main`.
"""

import os
import shutil
import subprocess
import sys
import tomllib
import zipfile
from email.message import Message
from email.parser import BytesParser
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
SCRIPT = ".github/scripts/build_release.py"
PARTS = ("core", "runner", "cli")
VERSION: str = tomllib.loads((REPO / "packages/cli/pyproject.toml").read_text())[
    "project"
]["version"]
LICENCES = {
    "core": ("Apache-2.0 AND MIT", ["LICENSE", "LICENSE.litellm"]),
    "runner": ("Apache-2.0", ["LICENSE"]),
    "cli": ("Apache-2.0", ["LICENSE"]),
}
SIBLINGS = {"core": [], "runner": ["core"], "cli": ["core", "runner"]}

# --- the build -------------------------------------------------------------------


def build(tree: Path, tag: str, out: Path) -> subprocess.CompletedProcess[str]:
    """Run `tree`'s script offline, outside this suite's own coverage run."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("COVERAGE_")}
    return subprocess.run(
        [sys.executable, str(tree / SCRIPT), tag, str(out)],
        capture_output=True,
        text=True,
        env={**env, "UV_OFFLINE": "1"},
        timeout=300,
        check=False,
    )


def copy_of_the_tree(root: Path) -> Path:
    """What the script reads of this checkout, in `root`, to plant a fault in. It
    is whole, so a fault the script misses would end in a release, not an error."""
    for name in (
        "pyproject.toml",
        "uv.lock",
        ".python-version",
        "bench/harness/pyproject.toml",
        "spikes/hosted-chromium/pyproject.toml",
        SCRIPT,
    ):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / name, root / name)
    for name in ("packages", "spikes/hosted-chromium/src"):
        shutil.copytree(
            REPO / name, root / name, ignore=shutil.ignore_patterns("__pycache__")
        )
    return root


def metadata(wheel: Path) -> Message:
    """The `METADATA` a wheel was built with."""
    with zipfile.ZipFile(wheel) as archive:
        [name] = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
        return BytesParser().parsebytes(archive.read(name))


def git_status() -> str:
    return subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True,
        text=True,
        cwd=REPO,
        timeout=60,
        check=True,
    ).stdout


@pytest.mark.parametrize(
    "version", [VERSION, f"{VERSION}rc1"], ids=["final", "pre-release"]
)
def test_a_tag_builds_six_files_at_its_version_and_changes_no_checkout(
    tmp_path: Path, version: str
) -> None:
    before = git_status()

    result = build(REPO, f"v{version}", tmp_path)

    # It exits 0 only once the wheels are installed and `aqa --version` ran.
    assert result.returncode == 0, result.stderr
    assert git_status() == before
    assert {path.name for path in tmp_path.iterdir()} - {".gitignore"} == {
        f"aqa_platform_{part}-{version}{suffix}"
        for part in PARTS
        for suffix in ("-py3-none-any.whl", ".tar.gz")
    }
    for part in PARTS:
        wheel = metadata(tmp_path / f"aqa_platform_{part}-{version}-py3-none-any.whl")
        expression, files = LICENCES[part]
        assert wheel["Name"] == f"aqa-platform-{part}"
        assert wheel["Version"] == version
        assert wheel["License-Expression"] == expression
        assert wheel.get_all("License-File") == files
        assert [
            requirement
            for requirement in wheel.get_all("Requires-Dist", [])
            if requirement.startswith("aqa")
        ] == [f"aqa-platform-{sibling}=={version}" for sibling in SIBLINGS[part]]


def next_version() -> str:
    release, _, patch = VERSION.rpartition(".")
    return f"{release}.{int(patch) + 1}"


@pytest.mark.parametrize(
    ("tag", "problem"),
    [
        (f"v{next_version()}", f"packages/core/pyproject.toml says {VERSION}"),
        (f"v{VERSION}a1", "is not a release tag"),
        (VERSION, "is not a release tag"),
    ],
    ids=["another-version", "alpha", "no-v"],
)
def test_a_tag_that_names_no_release_of_this_tree_is_refused(
    tmp_path: Path, tag: str, problem: str
) -> None:
    result = build(REPO, tag, tmp_path)

    assert result.returncode == 1
    assert problem in result.stderr
    assert not list(tmp_path.iterdir())


def test_one_package_left_at_another_version_is_refused(tmp_path: Path) -> None:
    tree = copy_of_the_tree(tmp_path / "tree")
    pyproject = tree / "packages/runner/pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace(VERSION, next_version(), 1))

    result = build(tree, f"v{VERSION}", tmp_path / "out")

    assert result.returncode == 1
    assert f"packages/runner/pyproject.toml says {next_version()}" in result.stderr


@pytest.mark.parametrize(
    "requirement",
    ["litellm", "LiteLLM[proxy]>=1.80"],
    ids=["bare", "extra-and-other-case"],
)
def test_a_requirement_on_litellm_is_refused(tmp_path: Path, requirement: str) -> None:
    tree = copy_of_the_tree(tmp_path / "tree")
    pyproject = tree / "packages/runner/pyproject.toml"
    text = pyproject.read_text()
    assert "\ndependencies = [\n" in text
    pyproject.write_text(
        text.replace(
            "\ndependencies = [\n", f'\ndependencies = [\n    "{requirement}",\n'
        )
    )

    result = build(tree, f"v{VERSION}", tmp_path / "out")

    assert result.returncode == 1
    assert "aqa_platform_runner" in result.stderr
    assert "requires litellm" in result.stderr


def test_a_build_whose_price_map_licence_is_gone_is_refused(tmp_path: Path) -> None:
    tree = copy_of_the_tree(tmp_path / "tree")
    (tree / "packages/core/LICENSE.litellm").unlink()

    result = build(tree, f"v{VERSION}", tmp_path / "out")

    # uv itself refuses a listed licence file that isn't there.
    assert result.returncode == 1
    assert "`LICENSE.litellm` did not match any files" in result.stderr


def test_a_build_that_leaves_the_price_maps_licence_out_is_refused(
    tmp_path: Path,
) -> None:
    tree = copy_of_the_tree(tmp_path / "tree")
    pyproject = tree / "packages/core/pyproject.toml"
    text = pyproject.read_text()
    assert ', "LICENSE.litellm"' in text
    pyproject.write_text(text.replace(', "LICENSE.litellm"', ""))

    result = build(tree, f"v{VERSION}", tmp_path / "out")

    assert result.returncode == 1
    for file in (
        f"aqa_platform_core-{VERSION}-py3-none-any.whl",
        f"aqa_platform_core-{VERSION}.tar.gz",
    ):
        assert f"{file} has no LICENSE.litellm" in result.stderr


def test_a_sibling_the_stamp_misses_is_refused(tmp_path: Path) -> None:
    tree = copy_of_the_tree(tmp_path / "tree")
    pyproject = tree / "packages/cli/pyproject.toml"
    text = pyproject.read_text()
    assert '"aqa-platform-core"' in text
    pyproject.write_text(
        text.replace('"aqa-platform-core"', '"aqa-platform-core>=0.0.1"')
    )

    result = build(tree, f"v{VERSION}", tmp_path / "out")

    assert result.returncode == 1
    assert "requires aqa-platform-core>=0.0.1" in result.stderr


def test_a_file_that_is_not_the_releases_is_refused(tmp_path: Path) -> None:
    (tmp_path / "aqa_platform_core-0.0.9.tar.gz").write_bytes(b"")

    result = build(REPO, f"v{VERSION}", tmp_path)

    assert result.returncode == 1
    assert "aqa_platform_core-0.0.9.tar.gz" in result.stderr


# --- the workflow ----------------------------------------------------------------

RELEASE = REPO / ".github/workflows/release.yml"
CHECKOUT = "actions/checkout"
PYTHON = "actions/setup-python"
UPLOAD = "actions/upload-artifact"
DOWNLOAD = "actions/download-artifact"
INSTALL_UV = "Install uv (checksum-verified)"
FILES = '"dist/aqa_platform_$PART-"*'
PUBLISH = "uv publish --trusted-publishing always "


def workflow(path: Path = RELEASE) -> dict[Any, Any]:
    parsed: dict[Any, Any] = yaml.safe_load(path.read_text())
    return parsed


def jobs() -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = workflow()["jobs"]
    return found


def steps(job: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = jobs()[job]["steps"]
    return found


def what_runs(job: str) -> list[str]:
    """Each step of `job`: its action's name, the uv install's name, or its command."""
    return [
        step["uses"].partition("@")[0]
        if "uses" in step
        else INSTALL_UV
        if step.get("name") == INSTALL_UV
        else step["run"]
        for step in steps(job)
    ]


def settings(job: str, action: str) -> Any:
    """The `with` of `job`'s one step that uses `action`."""
    [step] = [s for s in steps(job) if s.get("uses", "").startswith(f"{action}@")]
    return step["with"]


def test_a_pushed_version_tag_is_the_only_trigger() -> None:
    # YAML 1.1 reads the key `on` as true.
    assert workflow()[True] == {"push": {"tags": ["v*"]}}


def test_only_the_publish_jobs_can_ask_for_an_identity_and_nothing_is_secret() -> None:
    assert workflow()["permissions"] == {}
    assert {name: job["permissions"] for name, job in jobs().items()} == {
        "build": {"contents": "read"},
        "testpypi": {"id-token": "write"},
        "pypi": {"id-token": "write"},
    }
    text = RELEASE.read_text()
    assert "secrets." not in text
    assert "github.token" not in text


def test_a_pre_release_stops_at_testpypi_and_a_release_reaches_pypi_after_it() -> None:
    gates = {name: (job.get("needs"), job.get("if")) for name, job in jobs().items()}

    # An `if` with no status function also asks that every needed job succeeded.
    assert gates == {
        "build": (None, None),
        "testpypi": ("build", None),
        "pypi": ("testpypi", "${{ !contains(github.ref_name, 'rc') }}"),
    }


def test_every_job_has_a_time_limit_on_a_runner_no_variable_can_move() -> None:
    assert {job["runs-on"] for job in jobs().values()} == {"ubuntu-latest"}
    assert all(0 < job["timeout-minutes"] <= 30 for job in jobs().values())


def test_no_step_is_conditional_or_allowed_to_fail() -> None:
    keys = {key for job in jobs() for step in steps(job) for key in step}

    assert keys == {"name", "uses", "with", "env", "run"}


def test_each_package_publishes_from_an_environment_of_its_own() -> None:
    # PyPI refuses two pending publishers with one repository, workflow and
    # environment, so these six names are the ones the publishers are made with.
    environments = {}
    for index in ("testpypi", "pypi"):
        job = jobs()[index]
        assert job["strategy"] == {
            "fail-fast": False,
            "matrix": {"part": list(PARTS)},
        }
        environments[index] = [
            job["environment"].replace("${{ matrix.part }}", part) for part in PARTS
        ]

    assert environments == {
        "testpypi": ["testpypi-core", "testpypi-runner", "testpypi-cli"],
        "pypi": ["pypi-core", "pypi-runner", "pypi-cli"],
    }


def test_the_build_job_runs_the_script_on_a_commit_of_main() -> None:
    assert what_runs("build") == [
        CHECKOUT,
        "git merge-base --is-ancestor HEAD refs/remotes/origin/main",
        PYTHON,
        INSTALL_UV,
        f'python {SCRIPT} "$GITHUB_REF_NAME" dist',
        UPLOAD,
    ]
    assert settings("build", CHECKOUT) == {
        "fetch-depth": 0,
        "persist-credentials": False,
    }
    assert settings("build", UPLOAD) == {
        "name": "dist",
        "path": "dist/aqa_platform_*",
        "if-no-files-found": "error",
    }


@pytest.mark.parametrize(
    ("job", "command"),
    [
        (
            "testpypi",
            f"{PUBLISH}--publish-url https://test.pypi.org/legacy/ {FILES}",
        ),
        ("pypi", f"{PUBLISH}{FILES}"),
    ],
    ids=["testpypi", "pypi"],
)
def test_a_publish_job_only_uploads_what_the_build_job_built(
    job: str, command: str
) -> None:
    assert what_runs(job) == [DOWNLOAD, INSTALL_UV, command]
    assert settings(job, DOWNLOAD) == {"name": "dist", "path": "dist"}
    assert steps(job)[-1]["env"] == {"PART": "${{ matrix.part }}"}


@pytest.mark.parametrize("part", PARTS)
def test_the_publish_lines_pattern_names_one_packages_two_files(
    tmp_path: Path, part: str
) -> None:
    (tmp_path / "dist").mkdir()
    for other in PARTS:
        (tmp_path / f"dist/aqa_platform_{other}-1.0.0.tar.gz").touch()
        (tmp_path / f"dist/aqa_platform_{other}-1.0.0-py3-none-any.whl").touch()

    found = subprocess.run(
        ["bash", "-e", "-c", f"printf '%s\\n' {FILES}"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={"PATH": os.environ["PATH"], "PART": part},
        timeout=30,
        check=True,
    ).stdout

    assert found.splitlines() == [
        f"dist/aqa_platform_{part}-1.0.0-py3-none-any.whl",
        f"dist/aqa_platform_{part}-1.0.0.tar.gz",
    ]


def test_actions_python_and_uv_are_the_ones_ci_runs() -> None:
    gate = workflow(REPO / ".github/workflows/ci.yml")["jobs"]["python"]["steps"]
    pinned = {step["uses"] for step in gate if "uses" in step}
    pinned |= {
        step["uses"]
        for step in workflow(REPO / ".github/workflows/ci.yml")["jobs"]["tests"][
            "steps"
        ]
        if "uses" in step
    }
    [ci_uv] = [step for step in gate if step.get("name") == INSTALL_UV]
    [ci_python] = [
        step["with"] for step in gate if step.get("uses", "").startswith(f"{PYTHON}@")
    ]

    for job in jobs():
        assert {step["uses"] for step in steps(job) if "uses" in step} <= pinned
        assert [step for step in steps(job) if step.get("name") == INSTALL_UV] == [
            ci_uv
        ]
    assert settings("build", PYTHON) == ci_python
