"""Benchmark v1's release, made from committed files and checked against them (#399;
ADR-0036's amendment on `bench-v1`; bench/README.md, *Benchmark v1*).

`make` writes the release's text and its files into a new folder, and `check` makes them
again and names what differs. Both read Git for what is right, repeat no figure, and
start no Docker, no browser and no model: the one program that they start is `git`. A
refusal is a ValueError that names a file by its checked place or its number, a key or an
option, never what was typed or held.

Run: uv run python bench/harness/bench_release.py make bench/results/NAME.json
     [bench/results/FILE ...] --freeze COMMIT --out DIR [--root DIR]
     uv run python bench/harness/bench_release.py check DIR [--root DIR]
"""

import argparse
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, NamedTuple

import freeze
import manifest
import results_table
import roster
import starts
from comparison import _PLACE, _UNFIT, FOLDER, _text
from pydantic import ValidationError
from results_table import _list, _machine, _table
from starts import _env, _printed

REPOSITORY: Final = "https://github.com/norbertesekiel47/agentic-qa-platform"
RELEASE: Final = "release.md"
FILES: Final = "files"
FROZEN: Final = (
    *(manifest.MANIFEST, manifest.SPLIT_HASH, freeze.CONTENT_HASH),
    *(roster.ROSTER, roster.SPLIT_HASH),
)
_COMPARISON: Final = re.compile(rf"{FOLDER}/comparison-[0-9a-f]{{12}}\.md")
_ID: Final = re.compile("[0-9a-f]{40}|[0-9a-f]{64}")
_SHA256: Final = re.compile("[0-9a-f]{64}")
# A row of the release's table that names one of the results files.
_LISTED: Final = re.compile(
    rf"^\| `[^`\n]+` \| `({FOLDER}/[^`\n]+)` \| `", re.MULTILINE
)
# The values that `_machine` prints as they were typed. In a list, `escaped` would
# escape nothing.
_TYPED: Final = ("os", "architecture", "chromium")
# GitHub makes a mention of an escaped one too.
_MENTION: Final = re.compile("@[A-Za-z0-9]")

OPENING: Final = """This is the benchmark behind the tool's first published numbers: open-source web apps with planted bugs and harmless changes, the right answer for each, and what the tool answered. The numbers are in the results files below, each with its interval, and every miss is listed there. None is repeated here."""
TAGGED: Final = """**The tag `bench-v1`** has to name `{}`. The runs of the test split that these results count were made at that commit, and *Runs of the test split* below has the commit of every start. In a clone that has the tag, `git rev-parse 'bench-v1^{{commit}}'` prints it."""
FROZEN_AT: Final = "**The benchmark was frozen** at `{}`, an earlier commit."
READ_AT: Final = (
    "**The results files** were read at `{}`. The tag's own tree doesn't have the "
    "test split's."
)
CHECKING: Final = """To check the files alone, save the lines above as `hashes.txt` beside them and run `shasum -a 256 -c hashes.txt`. To compare one with Git, run `git show <commit>:<place> | shasum -a 256` in an ordinary clone. [bench/README.md]({}#benchmark-v1) has a command that compares this text and the files with what Git gives. It takes the freeze commit from this text, so TESTING.md §5 is what confirms that one."""
STARTED: Final = (
    "The test split is meant to be run once for each app. Every start is listed, "
    "finished or not."
)
CLONE: Final = f"""```bash
git clone --single-branch --branch bench-v1 {REPOSITORY}.git
cd agentic-qa-platform
uv sync --locked
uv run playwright install --with-deps --only-shell chromium
```"""
AGAIN: Final = """- **Clone exactly like this.** An ordinary clone also has `main`, which holds the records of our runs, so the test split is refused there: "it has a start record that HEAD doesn't, so merge it first". Don't merge. Make the clone above, and don't run `git fetch --tags` in it, since a later tag can hold those records too. A source archive won't do, because the commands read the commit from Git.
- **You need** Docker, your own provider key and each app's test password. [bench/README.md]({}#benchmark-run) names the variables and says where the passwords are.
- **Type the commands as they stand,** from the clone's root, both apps in the same clone, one after the other. Commit nothing until both have finished.
- **A command with `--resume`** went on with a run that had stopped. The app's first command does the whole run, so use the others only if yours stops.
- **Leave out `--rerun-reason` and its text,** unless the guard says that the app ran before. The tag itself then holds the record of an earlier run.
- **The test split costs you money.** It calls a paid model, up to about the `--max-usd` in the command. The repeated replays call none.
- **Your numbers will differ.** A model doesn't answer the same way twice, and replay times depend on the machine."""
SPENT: Final = """The v1 test set is spent once its results influence a design decision. A later number measured on it would no longer be a fair test, so the next release gets a new test set, v2 (TESTING.md §5, ADR-0015)."""


class File(NamedTuple):
    """One file of the release: its place below the root, the commit that it was read
    at, and its bytes there."""

    place: str
    commit: str
    raw: bytes

    @property
    def name(self) -> str:
        return Path(self.place).name

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.raw).hexdigest()


class Source(NamedTuple):
    """What a release is made from: the places of its results files, the test split's
    first, the commit that they are read at, and the freeze commit."""

    places: Sequence[str]
    at: str
    frozen_at: str


class Release(NamedTuple):
    text: str
    files: Sequence[File]


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    """Git, asked as starts.py asks it. What it prints of a failure can name what was
    typed, so nothing shows that."""
    command = ["git", *args]
    return subprocess.run(
        command, cwd=root, env=_env(), capture_output=True, check=False
    )


def _commit(root: Path, name: str) -> str | None:
    """The full ID of the commit that `name` stands for, None when Git has none."""
    found = _git(root, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}")
    return None if found.returncode else found.stdout.decode().strip()


def _has(root: Path, commit: str) -> bool:
    """Whether `commit` is a full ID, and Git has that commit."""
    return _ID.fullmatch(commit) is not None and _commit(root, commit) == commit


def _split(place: str) -> tuple[str | None, str | None]:
    """The split and the overlay in the name of the results file at `place`. The
    comparison's has neither."""
    named = _PLACE.fullmatch(place)
    if named is None:
        return None, None
    return named[2], named[3]


def _places(typed: Sequence[str]) -> list[str]:
    """The places that were `typed`, each once, the test split's first and the others in
    their own order. Each is judged before it is shown or Git sees it."""
    for number, place in enumerate(typed, 1):
        if not (_PLACE.fullmatch(place) or _COMPARISON.fullmatch(place)):
            raise ValueError(
                f"file {number}: not {FOLDER}/NAME.json with a name that `write` gives, "
                f"nor {FOLDER}/comparison-SHA.md"
            )
    first, *others = typed
    if _split(first) != ("test", None):
        raise ValueError(
            f"{first}: the first file has to be a test split's, without an overlay"
        )
    for place in others:
        if _split(place)[0] == "test":
            raise ValueError(f"{place}: only the first file can be of the test split")
    return [first, *sorted(set(others))]


def _refuse_freeze(root: Path, typed: str) -> None:
    if _ID.fullmatch(typed) is None:
        raise ValueError(
            "--freeze: must be a full commit ID, 40 or 64 lowercase hexadecimal digits"
        )
    if not _has(root, typed):
        raise ValueError("--freeze: Git has no such commit")


def _read(root: Path, commit: str, place: str, whose: str) -> File:
    try:
        return File(place, commit, starts.file_at(root, commit, place))
    except ValueError:
        raise ValueError(f"{place}: Git has no such file at {whose}") from None


def _results(root: Path, source: Source) -> list[File]:
    """The results files, each JSON with the Markdown beside it."""
    if not _has(root, source.at):
        raise ValueError("the results files' commit: Git has no such commit")
    wanted: list[str] = []
    for place in source.places:
        name, suffix = place.rsplit(".", 1)
        wanted += [place, f"{name}.md"] if suffix == "json" else [place]
    whose = "the results files' commit, which is HEAD for `make`"
    return [_read(root, source.at, place, whose) for place in wanted]


def _judged(file: File) -> Any:
    """All that the results file `file` holds, judged as comparison.py judges one."""
    try:
        held = json.loads(file.raw)
        results_table.render(held)  # as `results.py table` judges it
        name, _ = results_table.file_name(held), _commands(held)
        kept = all(run["source_unchanged"] for run in held["runs"].values())
    except _UNFIT:
        raise ValueError(f"{file.place}: not a results file") from None
    if name != Path(file.place).stem:
        raise ValueError(f"{file.place}: not the name that its contents give")
    if not kept:
        raise ValueError(
            f"{file.place}: source_unchanged: false, so no commit has these numbers"
        )
    return held


def _before(root: Path, earlier: str, later: str) -> bool:
    """Whether `earlier` is another commit than `later`, and in its history."""
    found = _git(root, "merge-base", "--is-ancestor", earlier, later)
    return not found.returncode and earlier != later


def _frozen(root: Path, source: Source, commit: str) -> list[File]:
    """The five frozen files at `commit`, that of the runs in the test split's file,
    once the freeze came before it and the results came after it. The tag publishes
    `commit` with its whole history, so it has to be in theirs."""
    place = source.places[0]
    if not _has(root, commit):
        raise ValueError(f"{place}: commit: Git has no such commit")
    if not _before(root, source.frozen_at, commit):
        raise ValueError(
            f"{place}: commit: --freeze isn't an earlier commit in its history"
        )
    if not _before(root, commit, source.at):
        raise ValueError(
            f"{place}: commit: not in the history of the results files' commit"
        )
    whose = "the runs' commit"
    return [_read(root, commit, each.as_posix(), whose) for each in FROZEN]


def _refuse_unfrozen(place: str, held: Any, frozen: Sequence[File]) -> None:
    """Refuse hash files that are none or that differ, and then the test split's file
    at `place`, which has `held`, when it isn't of what was frozen."""
    cases, split, content, _, drawn = frozen
    hashes = {}
    for each in (split, content, drawn):
        found = each.raw.decode(errors="replace").strip()
        if _SHA256.fullmatch(found) is None:
            raise ValueError(f"{each.place}: doesn't hold exactly one sha256")
        hashes[each.place] = found
    if hashes[split.place] != hashes[drawn.place]:
        raise ValueError(f"{drawn.place}: not the hash that {split.place} holds")
    both = {"split": hashes[split.place], "content": hashes[content.place]}
    for key, ours, theirs in (
        ("freeze", both, held["freeze"]),
        ("manifest.version", starts.VERSION, held["manifest"]["version"]),
        ("manifest.hash", f"sha256:{cases.sha256}", held["manifest"]["hash"]),
    ):
        if ours != theirs:
            raise ValueError(f"{place}: {key}: not what the frozen files give")


def _refuse_untyped(place: str, held: Any) -> None:
    """Refuse what the text couldn't show as the test split's file at `place` has it."""
    for each in held["starts"]:
        try:
            starts.StartRecord.model_validate(each)
        except ValidationError:
            raise ValueError(f"{place}: starts: not a start record") from None
    runs = [run for each in _runs(held).values() for run in each.values()]
    if not all(_is_commands(run["commands"]) for run in runs):
        raise ValueError(
            f"{place}: commands: each has to be one line of printable characters"
        )
    if not all(_is_typed(each) for run in runs for each in run["commands"]):
        raise ValueError(f"{place}: commands: not as run.py or flake.py records one")
    if not all(isinstance(run["machine"][key], str) for run in runs for key in _TYPED):
        raise ValueError(f"{place}: machine: not text")
    shown = [*held["runs"], *(_machine(run["machine"]) for run in runs)]
    if any(_MENTION.search(each) for each in shown):
        raise ValueError(
            f"{place}: an app's name or a machine: it would mention someone"
        )


def _is_commands(held: Any) -> bool:
    if not (isinstance(held, list) and held):
        return False
    return all(isinstance(each, str) and each and each.isprintable() for each in held)


def _is_typed(command: str) -> bool:
    """Whether `command` is what run.py and flake.py record of themselves, `shlex.join`
    of what was typed. So a shell reads one command in it, and Python no option."""
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if shlex.join(words) != command:
        return False
    script = words[0]
    return not script.startswith("-") and Path(script).name in ("run.py", "flake.py")


def _runs(held: Any) -> dict[str, dict[str, Any]]:
    """Each app's runs, by what the text calls them."""
    found = {app: {"Test split": run} for app, run in held["runs"].items()}
    for app, run in held.get("flake_runs", {}).items():
        found[app]["Repeated replays"] = run
    return found


def _commands(held: Any) -> list[str]:
    """Each app's heading, and its commands as they were typed, but for the `uv run
    python` in front: the file leaves that out, and no command starts without it."""
    blocks: list[str] = []
    for app, runs in _runs(held).items():
        blocks.append(f"### {_text(app)}")
        for what, run in runs.items():
            typed = (f"uv run python {command}" for command in run["commands"])
            blocks += [f"{what}, on {_machine(run['machine'])}:", _fence("bash", typed)]
    return blocks


def _started(held: Any) -> Iterator[str]:
    for each in held["starts"]:
        ours = held["runs"][each["app"]]["start"] == each["number"]
        yield (
            f"{each['app']}, run {each['number']}, started {each['started_at']}, commit "
            f"{each['commit']}, in these results: {'yes' if ours else 'no'}, reason for "
            f"running again: {each['reason'] or 'none'}"
        )


def _fence(language: str, lines: Iterable[str]) -> str:
    """`lines` as they are, in a fence that nothing in them can end."""
    inside = "\n".join(lines)
    longest = max(map(len, re.findall("`+", inside)), default=0)
    marks = "`" * max(3, longest + 1)
    return f"{marks}{language}\n{inside}\n{marks}"


def _written(source: Source, held: Any, files: Sequence[File]) -> str:
    """The release's text for `files`, of which the test split's has `held`. Each value
    in a code span or a link was matched with its shape first."""
    readme = f"{REPOSITORY}/blob/{source.at}/bench/README.md"
    commits = (
        TAGGED.format(held["commit"]),
        FROZEN_AT.format(source.frozen_at),
        READ_AT.format(source.at),
    )
    frozen = (
        f"Version: `{held['manifest']['version']}`",
        f"Case list: `{held['manifest']['hash']}`",
        f"Split: `{held['freeze']['split']}`",
        f"Test cases, their specs and their checks: `{held['freeze']['content']}`",
    )
    rows = [(f"`{each.name}`", f"`{each.place}`", f"`{each.commit}`") for each in files]
    blocks = [
        OPENING,
        *("## Commits", _list(commits)),
        *("## What was frozen", _list(frozen)),
        *("## Files", _table(("File", "In the repository", "At commit"), rows)),
        _fence("text", (f"{each.sha256}  {each.name}" for each in files)),
        CHECKING.format(readme),
        *("## Runs of the test split", STARTED, _fence("text", _started(held))),
        *("## Commands", *_commands(held)),
        *("## Run it yourself", CLONE, AGAIN.format(readme)),
        *("## When this test set is spent", SPENT),
    ]
    return "\n\n".join(blocks) + "\n"


def _released(root: Path, source: Source) -> Release:
    """The release of `source`, whose places and freeze commit were judged."""
    results = _results(root, source)
    held, *_ = [_judged(each) for each in results if each.place.endswith(".json")]
    place = source.places[0]
    frozen = _frozen(root, source, held["commit"])
    _refuse_unfrozen(place, held, frozen)
    _refuse_untyped(place, held)
    files = [*frozen, *results]
    return Release(_written(source, held, files), files)


def make(root: Path, typed: Sequence[str], frozen_at: str, out: Path) -> None:
    """Write the release of the results files at the places `typed` into `out`, whole
    or not at all."""
    places = _places(typed)
    _refuse_freeze(root, frozen_at)
    if out.exists(follow_symlinks=False):
        raise ValueError("--out: exists")
    at = _commit(root, "HEAD")
    if at is None:
        raise ValueError("HEAD: Git has no such commit")
    release = _released(root, Source(places, at, frozen_at))
    out.mkdir(parents=True)
    try:
        (out / FILES).mkdir()
        for each in release.files:
            (out / FILES / each.name).write_bytes(each.raw)
        (out / RELEASE).write_bytes(release.text.encode())
    except OSError:
        shutil.rmtree(out, ignore_errors=True)
        raise


def check(root: Path, folder: Path) -> list[str]:
    """Each difference between the release in `folder` and the one that Git gives for
    what its text says it was made from, a line for each."""
    try:
        raw = (folder / RELEASE).read_bytes()
    except FileNotFoundError:
        raise ValueError(f"{RELEASE}: no such file") from None
    text = _plain(raw.decode(errors="surrogateescape"))
    release = _again(root, _source(text))
    lines = _compared(folder / FILES, {each.name: each.raw for each in release.files})
    if text != _plain(release.text):
        lines.append(f"{RELEASE}: not the text that `make` gives")
    return lines


def _plain(text: str) -> str:
    """`text` without what GitHub can change in a release's: how a line ends, and the
    newlines after the last one."""
    return text.replace("\r\n", "\n").rstrip("\n")


def _source(text: str) -> Source:
    """What the release's `text` says it was made from. None of it is judged yet."""
    found = _LISTED.findall(text)
    places = [each for each in found if f"{each.removesuffix('.md')}.json" not in found]
    commits = [_named(shape, text) for shape in (READ_AT, FROZEN_AT)]
    if not places or [len(each) for each in commits] != [1, 1]:
        raise ValueError(f"{RELEASE}: doesn't say what it was made from")
    (at,), (frozen_at,) = commits
    return Source(places, at, frozen_at)


def _named(shape: str, text: str) -> list[str]:
    """Each commit that a line of `text` names as `shape` does."""
    line = re.escape(shape).replace(re.escape("{}"), f"({_ID.pattern})")
    return re.findall(f"^- {line}$", text, re.MULTILINE)


def _again(root: Path, source: Source) -> Release:
    """The release of `source`, which a text gave, once `make` would take it."""
    try:
        places = _places(source.places)
        _refuse_freeze(root, source.frozen_at)
        return _released(root, source._replace(places=places))
    except ValueError as error:
        raise ValueError(
            f"{RELEASE}: `make` would refuse what it was made from: {_shown(error)}"
        ) from None


def _compared(folder: Path, wanted: Mapping[str, bytes]) -> list[str]:
    """What of `wanted`, files by name, `folder` lacks or has otherwise, and what else
    is there."""
    there = {each.name: each for each in folder.iterdir()} if folder.is_dir() else {}
    lines = []
    for name in sorted({*wanted, *there}):
        place = _printed(f"{FILES}/{name}")
        if name not in there:
            lines.append(f"{place}: missing")
        elif name not in wanted:
            lines.append(f"{place}: doesn't belong to the release")
        elif not there[name].is_file() or there[name].read_bytes() != wanted[name]:
            lines.append(f"{place}: not what Git has")
    return lines


def _shown(error: Exception) -> str:
    """Our own message, or the type of any other error, which can quote a file."""
    return str(error) if type(error) is ValueError else type(error).__name__


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Make the release of Benchmark v1 from committed files, or check one."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("make", help="write the release's text and its files")
    one.add_argument("files", nargs="+", metavar=f"{FOLDER}/FILE")
    one.add_argument("--freeze", required=True, metavar="COMMIT")
    one.add_argument("--out", type=Path, required=True, metavar="DIR")
    other = commands.add_parser("check", help="compare a release with what Git gives")
    other.add_argument("folder", type=Path, metavar="DIR")
    for each in (one, other):
        each.add_argument("--root", type=Path, default=manifest.REPO_ROOT)
    args = parser.parse_args(argv)
    try:
        if args.command == "make":
            make(args.root, args.files, args.freeze, args.out)
            print(args.out)
            return 0
        lines = check(args.root, args.folder)
    except (ValueError, OSError) as error:
        print(f"error: {_shown(error)}", file=sys.stderr)
        return 2
    right = f"{RELEASE} and {FILES}/: OK, each is what Git gives"
    print("\n".join(lines) or right)
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
