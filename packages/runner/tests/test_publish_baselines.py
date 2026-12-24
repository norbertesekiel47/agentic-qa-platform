"""Publishing a script with the first baselines its `pixel_diff` checks are
pinned to (ADR-0024's #369 amendment; DATA_MODEL §7, "Making a baseline"):
each baseline forced to disk and linked into place, never over a file or
through a link, then read back, and only then the script; and what a failure
at each point leaves. One real screenshot, spec roots under `tmp_path`, and
faults injected at the operating system's calls."""

import asyncio
import errno
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from aqa_core.compiled import CompiledScript, MadeOn, PixelDiff
from aqa_core.compiler import pinned_baselines
from aqa_core.config import ProjectConfig
from aqa_core.project import load_config, load_spec, parse_compiled
from aqa_runner.pixel_diff import Rectangle, read_baseline
from aqa_runner.publication import (
    Baselines,
    Publication,
    PublishError,
    PublishWriteError,
    baselines_linked,
    publication,
    publish,
    publish_text,
    published_text,
)
from aqa_runner.redaction import NO_SECRETS, Redactor
from aqa_runner.run_record import LineCheck, RefusedWriteError, require_clean
from aqa_runner.screenshots import Screenshot, take_screenshot

from packages.runner.tests.document_fixtures import browsing, serving_sites
from packages.runner.tests.executor_fixtures import SHOP_TARGETS, compiled, for_spec
from packages.runner.tests.result_redaction_fixtures import fake_secret
from packages.runner.tests.secret_fixtures import FAKE_VALUE
from packages.runner.tests.test_pixel_diff import pinned
from packages.runner.tests.test_publication import (
    MINUTES,
    Faults,
    failing,
    on_directory,
    project,
    unchecked,
)

# Three blocks, each 40 by 24 CSS pixels, side by side.
BLOCKS = "".join(
    f'<div style="position:absolute;left:{40 * n}px;top:0;width:40px;height:24px;'
    f'background:{colour}"></div>'
    for n, colour in enumerate(("#3366cc", "#cc3333", "#33aa55"))
)
MADE_ON = MadeOn(os="Linux 6.8.0 x86_64", browser="chromium 153.0.8010.12")
UNWRITTEN = "a baseline couldn't be written, so the compiled script wasn't published"
SCRIPT_UNWRITTEN = "the compiled script couldn't be written"
OTHER = "a file with other bytes is already at a new baseline's path"
LINKED = "a directory or file explore publishes through became a link"


@pytest.fixture(scope="module")
def page() -> Screenshot:
    """A real screenshot of `BLOCKS`, taken in a run that binds nothing."""

    async def scenario() -> Screenshot:
        with pytest.MonkeyPatch.context() as patch, serving_sites(patch) as sites:
            async with browsing(sites) as session:
                await session.navigate(f"{sites.app}/kept")
                await session.page.set_content(f"<body>{BLOCKS}</body>")
                return await take_screenshot(session)

    return asyncio.run(scenario())


def crops(page: Screenshot, *blocks: int) -> dict[str, Screenshot]:
    """The crops of `blocks`, for the checks a1, a2, ... in turn."""
    return {
        f"a{n}": page.cropped(Rectangle(40 * block, 0, 40 * block + 40, 24))
        for n, block in enumerate(blocks, 1)
    }


def script_for(at: Publication, taken: dict[str, Screenshot]) -> CompiledScript:
    """A script for `at`'s spec whose checks are pinned to the crops `taken`."""
    config = load_config(at.root / "config.yaml")
    spec = load_spec(at.spec, config)
    checks = [
        {
            "id": check_id,
            "expect_index": 0,
            "check": "pixel_diff",
            "target": "status",
            "baseline": "replay/placeholder.png",
            "baseline_sha256": "sha256:" + "0" * 64,
            "max_diff_ratio": 0,
            "pixel_threshold": 0,
        }
        for check_id in taken
    ]
    script = for_spec(compiled([], targets=SHOP_TARGETS, assertions=checks), spec)
    digests = {check_id: pinned(crop.png) for check_id, crop in taken.items()}
    return pinned_baselines(script, digests, MADE_ON)


def published(
    at: Publication,
    script: CompiledScript,
    taken: dict[str, Screenshot],
    *,
    check: LineCheck = unchecked,
    redactor: Redactor = NO_SECRETS,
) -> None:
    async def scenario() -> None:
        await publish(
            at,
            script,
            check=check,
            deadline=asyncio.get_running_loop().time() + 60,
            baselines=Baselines(taken, redactor),
        )

    asyncio.run(scenario())


def place(check_id: str, crop: Screenshot) -> str:
    """Where `crop` is saved below the spec root as `check_id`'s baseline."""
    digits = pinned(crop.png).removeprefix("sha256:")[:12]
    return f".compiled/baselines/replay/{check_id}-{digits}.png"


def files(root: Path) -> dict[str, bytes]:
    """Every file under `.compiled` of `root`, by its path below `root`."""
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in (root / ".compiled").rglob("*")
        if path.is_file()
    }


def read_back(root: Path, script: CompiledScript) -> int:
    """How many of `script`'s baselines strict replay's own read accepts."""
    return len(
        [
            read_baseline(root, each.baseline, each.baseline_sha256)
            for each in script.assertions
            if isinstance(each, PixelDiff)
        ]
    )


def test_each_baseline_is_published_below_the_specs_folder_by_its_hash(
    tmp_path: Path, page: Screenshot
) -> None:
    at = project(tmp_path)
    taken = crops(page, 0, 1)
    script = script_for(at, taken)

    published(at, script, taken)

    assert files(tmp_path) == {
        ".compiled/replay.json": published_text(script).encode(),
        place("a1", taken["a1"]): taken["a1"].png,
        place("a2", taken["a2"]): taken["a2"].png,
    }
    assert read_back(tmp_path, script) == 2


def published_before(tmp_path: Path, page: Screenshot) -> CompiledScript:
    """A script published earlier, with one baseline, a1's, of the first
    block."""
    taken = crops(page, 0)
    at = project(tmp_path)
    script = script_for(at, taken)
    published(at, script, taken)
    return script


def again(tmp_path: Path) -> Publication:
    """Where a later run of the same project publishes."""
    config = load_config(tmp_path / "config.yaml")
    spec = load_spec(tmp_path / "qa" / "replay.spec.md", config)
    return publication(tmp_path, spec)


def test_unchanged_pixels_keep_their_file_and_changed_ones_add_another(
    tmp_path: Path, page: Screenshot
) -> None:
    published_before(tmp_path, page)
    taken = crops(page, 0, 1)
    first = tmp_path / place("a1", taken["a1"])
    was = first.stat()
    at = again(tmp_path)

    published(at, script_for(at, taken), taken)

    now = first.stat()
    assert (now.st_ino, now.st_mtime_ns) == (was.st_ino, was.st_mtime_ns)

    changed = crops(page, 2, 1)
    at = again(tmp_path)
    published(at, script_for(at, changed), changed)

    assert set(files(tmp_path)) == {
        ".compiled/replay.json",
        place("a1", taken["a1"]),
        place("a1", changed["a1"]),
        place("a2", taken["a2"]),
    }
    now = first.stat()
    assert (now.st_ino, now.st_mtime_ns) == (was.st_ino, was.st_mtime_ns)


def test_a_file_with_other_bytes_at_a_baselines_path_publishes_nothing(
    tmp_path: Path, page: Screenshot
) -> None:
    published_before(tmp_path, page)
    taken = crops(page, 2, 1)
    theirs = tmp_path / place("a2", taken["a2"])
    theirs.write_bytes(b"theirs")
    before = files(tmp_path)
    at = again(tmp_path)

    with pytest.raises(PublishError) as refused:
        published(at, script_for(at, taken), taken)

    assert str(refused.value) == OTHER
    assert refused.value.left == (place("a1", taken["a1"]),)
    assert files(tmp_path) == before | {place("a1", taken["a1"]): taken["a1"].png}


def test_a_link_at_a_baselines_path_publishes_nothing(
    tmp_path: Path, page: Screenshot
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    taken = crops(page, 0)
    at = project(root)
    outside = tmp_path / "outside.png"
    outside.write_bytes(taken["a1"].png)
    link = root / place("a1", taken["a1"])
    link.parent.mkdir(parents=True)
    link.symlink_to(outside)

    with pytest.raises(PublishError) as refused:
        published(at, script_for(at, taken), taken)

    assert str(refused.value) == OTHER
    assert refused.value.left == ()
    assert link.is_symlink()
    assert not at.target.exists()


def linked(root: Path, folder: str) -> Path:
    """`folder`, below `root`, made a link to an empty directory outside it."""
    outside = root.parent / "outside"
    outside.mkdir()
    link = root / folder
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(outside)
    return outside


@pytest.mark.parametrize(
    "folder", [".compiled/baselines", ".compiled/baselines/replay"]
)
def test_a_link_at_the_baselines_folders_during_the_run_is_never_written_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: Screenshot, folder: str
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    taken = crops(page, 0)
    at = project(root)
    outside = linked(root, folder)

    with pytest.raises(PublishError) as refused:
        published(at, script_for(at, taken), taken)

    assert str(refused.value) == LINKED
    assert list(outside.iterdir()) == []
    assert not at.target.exists()

    # A link put there after that check: the folders are opened through none.
    monkeypatch.setattr(Path, "is_symlink", lambda _self: False)
    with pytest.raises(PublishWriteError) as failed:
        published(at, script_for(at, taken), taken)

    assert (failed.value.installed, str(failed.value)) == (False, UNWRITTEN)
    assert list(outside.iterdir()) == []
    assert not at.target.exists()


@pytest.mark.parametrize(
    "folder", [".compiled/baselines", ".compiled/baselines/replay"]
)
def test_a_link_at_the_baselines_folders_at_the_start_is_named(
    tmp_path: Path, folder: str
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    at = project(root)
    assert baselines_linked(at) is None

    linked(root, folder)

    # A script with no `pixel_diff` is still published past the link.
    assert baselines_linked(again(root)) == (
        f"{root / folder}: a link, and explore writes only in {root}"
    )


def folder_unforced(faults: Faults) -> None:
    faults.directory_unforced()


def write_refused(faults: Faults) -> None:
    faults.full_after_five_bytes()


def temporary_unforced(faults: Faults) -> None:
    faults.temporary_unforced()


def link_refused(faults: Faults) -> None:
    def link(*_paths: Any, **_options: Any) -> None:
        raise failing(errno.EIO)

    faults.patch.setattr(os, "link", link)


def install_refused(faults: Faults) -> None:
    faults.rename()


@pytest.mark.parametrize(
    ("fault", "words", "stay"),
    [
        (write_refused, UNWRITTEN, False),
        (temporary_unforced, UNWRITTEN, False),
        (link_refused, UNWRITTEN, False),
        (folder_unforced, UNWRITTEN, True),
        (install_refused, SCRIPT_UNWRITTEN, True),
    ],
    ids=["write", "force", "link", "force of the folders", "script's install"],
)
def test_a_fault_before_the_script_is_installed_keeps_the_old_script_and_baselines(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    page: Screenshot,
    fault: Callable[[Faults], None],
    *,
    words: str,
    stay: bool,
) -> None:
    old = published_before(tmp_path, page)
    before = files(tmp_path)
    at = again(tmp_path)
    taken = crops(page, 0, 1)  # a1's pixels are unchanged, so its file is kept
    script = script_for(at, taken)
    fault(Faults(monkeypatch))

    with pytest.raises(PublishWriteError) as failed:
        published(at, script, taken)

    new = {place("a2", taken["a2"]): taken["a2"].png} if stay else {}
    assert (failed.value.installed, str(failed.value)) == (False, words)
    assert failed.value.left == tuple(new)
    # The old script's bytes and its baseline, and no temporary file.
    assert files(tmp_path) == before | new
    assert read_back(tmp_path, old) == 1


def forcing(monkeypatch: pytest.MonkeyPatch, then: Callable[[int], None]) -> None:
    """Have `then` called with each descriptor once it is forced to disk."""
    real = os.fsync

    def fsync(handle: int) -> None:
        real(handle)
        then(handle)

    monkeypatch.setattr(os, "fsync", fsync)


def test_bytes_changed_before_the_read_back_publish_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: Screenshot
) -> None:
    old = published_before(tmp_path, page)
    was = (tmp_path / ".compiled" / "replay.json").read_bytes()
    at = again(tmp_path)
    taken = crops(page, 1)
    script = script_for(at, taken)
    new = place("a1", taken["a1"])

    def changed(handle: int) -> None:
        if on_directory(handle):
            (tmp_path / new).write_bytes(b"theirs")

    forcing(monkeypatch, changed)

    with pytest.raises(PublishError) as refused:
        published(at, script, taken)

    assert str(refused.value) == (
        "a baseline didn't read back as the script pins it: pixel_diff's baseline "
        "file isn't the one baseline_sha256 pins"
    )
    assert refused.value.left == (new,)
    assert at.target.read_bytes() == was
    assert read_back(tmp_path, old) == 1


def test_the_deadline_passing_before_the_scripts_install_leaves_its_new_baselines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: Screenshot
) -> None:
    old = published_before(tmp_path, page)
    before = files(tmp_path)
    at = again(tmp_path)
    taken = crops(page, 1)
    script = script_for(at, taken)
    new = place("a1", taken["a1"])

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        now = loop.time

        def late(handle: int) -> None:
            # The baseline's folders are forced an hour after the deadline
            # was set.
            if on_directory(handle):
                monkeypatch.setattr(loop, "time", lambda: now() + 3600)

        forcing(monkeypatch, late)
        await publish(
            at,
            script,
            check=unchecked,
            deadline=now() + 60,
            baselines=Baselines(taken, NO_SECRETS),
        )

    with pytest.raises(PublishError) as refused:
        asyncio.run(scenario())

    assert str(refused.value) == MINUTES
    assert refused.value.left == (new,)
    assert files(tmp_path) == before | {new: taken["a1"].png}
    assert read_back(tmp_path, old) == 1


def test_a_deadline_passed_at_the_comparisons_writes_no_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: Screenshot
) -> None:
    at = project(tmp_path)
    taken = crops(page, 0)
    script = script_for(at, taken)

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        now = loop.time
        # The config is read, inside the lock, after the deadline.
        monkeypatch.setattr(
            "aqa_runner.publication.load_config",
            lambda path: (
                monkeypatch.setattr(loop, "time", lambda: now() + 3600),
                load_config(path),
            )[1],
        )
        await publish(
            at,
            script,
            check=unchecked,
            deadline=now() + 60,
            baselines=Baselines(taken, NO_SECRETS),
        )

    with pytest.raises(PublishError) as refused:
        asyncio.run(scenario())

    assert (str(refused.value), refused.value.left) == (MINUTES, ())
    assert not (tmp_path / ".compiled").exists()


def test_a_temporary_that_cannot_be_removed_publishes_nothing_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: Screenshot
) -> None:
    at = project(tmp_path)
    taken = crops(page, 0)
    script = script_for(at, taken)
    Faults(monkeypatch).temporary_kept()

    with pytest.raises(PublishWriteError) as failed:
        published(at, script, taken)

    assert (failed.value.installed, str(failed.value)) == (False, UNWRITTEN)
    assert failed.value.left == (place("a1", taken["a1"]),)
    assert not at.target.exists()


def test_a_failure_after_the_install_names_no_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: Screenshot
) -> None:
    at = project(tmp_path)
    taken = crops(page, 0)
    script = script_for(at, taken)
    forced: list[int] = []
    real = os.fsync

    def fsync(handle: int) -> None:
        if on_directory(handle) and at.target.exists():
            raise failing(errno.EIO)
        if on_directory(handle):
            forced.append(os.fstat(handle).st_ino)
        real(handle)

    monkeypatch.setattr(os, "fsync", fsync)

    with pytest.raises(PublishWriteError) as failed:
        published(at, script, taken)

    assert (failed.value.installed, failed.value.left) == (True, ())
    assert read_back(tmp_path, script) == 1
    # Every folder that holds a new entry was forced before the script.
    folders = (".", ".compiled", ".compiled/baselines", ".compiled/baselines/replay")
    assert set(forced) == {(tmp_path / each).stat().st_ino for each in folders}


def test_only_a_screenshot_of_the_runs_own_scan_is_published(
    tmp_path: Path, page: Screenshot
) -> None:
    at = project(tmp_path)
    taken = crops(page, 0)
    script = script_for(at, taken)
    theirs = Redactor([fake_secret("TEST_PASSWORD", FAKE_VALUE, "https://app.test")])
    unscanned: Any = {"a1": taken["a1"].png}

    for given, redactor in ((taken, theirs), (unscanned, NO_SECRETS)):
        with pytest.raises(ValueError, match="the run's own scan"):
            published(at, script, given, redactor=redactor)

    assert not (tmp_path / ".aqa").exists()
    assert not (tmp_path / ".compiled").exists()


def test_a_script_that_spells_a_bound_value_writes_no_baseline(
    tmp_path: Path, page: Screenshot
) -> None:
    at = project(tmp_path)
    taken = crops(page, 0)
    script = script_for(at, taken)
    status = script.targets["status"].model_copy(update={"semantic": FAKE_VALUE})
    secret = Redactor([fake_secret("TEST_PASSWORD", FAKE_VALUE, "https://app.test")])

    with pytest.raises(RefusedWriteError):
        published(
            at,
            script.model_copy(update={"targets": script.targets | {"status": status}}),
            taken,
            check=require_clean(secret, ".compiled/replay.json"),
        )

    assert not (tmp_path / ".aqa").exists()
    assert not (tmp_path / ".compiled").exists()


def test_a_script_naming_a_baseline_that_isnt_on_disk_is_never_published(
    tmp_path: Path, page: Screenshot
) -> None:
    at = project(tmp_path)
    script = script_for(at, crops(page, 0))

    with pytest.raises(PublishError) as refused:
        published(at, script, {})

    assert str(refused.value) == (
        "a baseline didn't read back as the script pins it: pixel_diff's baseline "
        "file is missing"
    )
    assert not at.target.exists()


def test_a_text_published_as_it_is_neither_reads_nor_writes_a_baseline(
    tmp_path: Path, page: Screenshot
) -> None:
    # `aqa heal apply`, whose patch changes nothing a pixel_diff compares: a
    # missing baseline is replay's to refuse (P7).
    at = project(tmp_path)
    script = script_for(at, crops(page, 0))

    async def scenario() -> None:
        deadline = asyncio.get_running_loop().time() + 60
        await publish_text(at, script, published_text(script), deadline=deadline)

    asyncio.run(scenario())

    assert files(tmp_path) == {".compiled/replay.json": published_text(script).encode()}


def test_a_hand_written_check_without_made_on_is_published_back_unchanged(
    tmp_path: Path, page: Screenshot
) -> None:
    at = project(tmp_path)
    script = script_for(at, crops(page, 0))
    [check] = script.assertions
    by_hand = check.model_copy(update={"made_on": None})
    script = script.model_copy(update={"assertions": (by_hand,)})

    text = published_text(script)

    assert "made_on" not in text
    assert parse_compiled(text, ProjectConfig(), source=at.target) == script


def test_a_spec_root_named_through_a_link_gets_its_baselines_where_it_leads(
    tmp_path: Path, page: Screenshot
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    named = tmp_path / "named"
    named.symlink_to(root)
    real = project(root)
    at = publication(named, load_spec(real.spec, load_config(root / "config.yaml")))
    taken = crops(page, 0)
    script = script_for(real, taken)

    published(at, script, taken)

    assert (root / place("a1", taken["a1"])).read_bytes() == taken["a1"].png
    assert read_back(root, script) == 1
