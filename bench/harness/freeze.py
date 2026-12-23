"""The content hash over the test split: its cases' manifest rows, their spec files
and the toggle checks (ADR-0022, D2; DATA_MODEL.md §8).

The checks' files are found by following toggle_checks.py's imports and
checks.Dockerfile's COPY and ADD lines, never from a list, so a new helper can't be
left out. What the walk can't follow is refused. A refusal is a ValueError that
names a file, never what it holds.

Run: uv run python bench/harness/freeze.py [--root DIR]   # print the hash
"""

import argparse
import ast
import hashlib
import json
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

import manifest
from aqa_core.spec import canonical_hash
from toggle import HARNESS

CONTENT_HASH = Path("bench/manifest.v1.content.sha256")
CHECKS = "toggle_checks.py"
DOCKERFILE = "checks.Dockerfile"
# What loads code or reads a file by a name that no import statement shows.
UNFOLLOWED = frozenset(
    {
        *("importlib", "runpy", "__import__", "exec", "eval"),
        *("open", "read_text", "read_bytes"),
    }
)


def content_hash(root: Path) -> str:
    """The sha256 of the canonical JSON of each test-split case's row, by case ID,
    and of the sha256 of each file that decides those cases, by its path."""
    manifest.load(root)  # the validated manifest names only files that exist
    cases = json.loads((root / manifest.MANIFEST).read_text())["cases"]
    rows = {case_id: row for case_id, row in cases.items() if row["split"] == "test"}
    files = {HARNESS / name for name in check_files(root / HARNESS)}
    for row in rows.values():
        qa = manifest.APPS / row["app"] / "qa"
        files |= {qa / f"{entry['spec']}.spec.md" for entry in row["expected"]}
    hashes = {path.as_posix(): _sha256(root / path) for path in files}
    return canonical_hash({"cases": rows, "files": hashes}).removeprefix("sha256:")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def committed(root: Path) -> dict[str, str | None]:
    """What the two committed hash files hold, None for one that doesn't exist."""
    return {
        "split": _held(root / manifest.SPLIT_HASH),
        "content": _held(root / CONTENT_HASH),
    }


def _held(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        return None


def check_files(harness: Path) -> tuple[str, ...]:
    """The files of `harness` that decide what a toggle check answers, sorted: the
    checks, every file they import at any depth, the image's Dockerfile, and what it
    copies in."""
    found, waiting = {DOCKERFILE, *_copied(harness)}, [CHECKS]
    while waiting:
        name = waiting.pop()
        if name not in found:
            found.add(name)
            waiting += _imported(harness, name)
    return tuple(sorted(found))


def _imported(harness: Path, name: str) -> Iterator[str]:
    """Each file of `harness` that `name` imports, inside a function included."""
    try:
        tree = ast.parse((harness / name).read_bytes())
    except SyntaxError:
        raise ValueError(f"{HARNESS / name}: doesn't parse") from None
    for node in ast.walk(tree):
        if not UNFOLLOWED.isdisjoint(_names(node)):
            raise ValueError(
                f"{HARNESS / name}: loads code or reads a file in a way the content "
                "hash can't follow"
            )
        for module in _modules(node):
            beside = [p.name for p in harness.iterdir() if _stem(p) == module]
            if beside == [f"{module}.py"]:
                yield beside[0]
            # A folder, a binary beside the file, or a relative import. Anything else
            # that isn't here comes from outside the harness.
            elif beside or not module:
                raise ValueError(
                    f"{HARNESS / name}: an import that isn't of one plain .py file"
                )


def _stem(path: Path) -> str:
    """The module that `path` could be loaded as: `native` for native.abi3.so."""
    return path.name.split(".")[0]


def _names(node: ast.AST) -> set[str]:
    """What `node` calls by name, or gives another name to."""
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return {name}
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            return {alias.name for alias in aliases} | set(_modules(node))
    return set()


def _modules(node: ast.AST) -> list[str]:
    """The top-level modules that `node` imports, "" for a relative import."""
    match node:
        case ast.Import(names=aliases):
            return [alias.name.split(".")[0] for alias in aliases]
        case ast.ImportFrom(module=str(module), level=0):
            return [module.split(".")[0]]
        case ast.ImportFrom():
            return [""]
    return []


def _copied(harness: Path) -> Iterator[str]:
    """Each file that the checks image's Dockerfile copies in from `harness`."""
    for line in (harness / DOCKERFILE).read_text().splitlines():
        words = line.split()
        if not words or words[0].upper() not in ("COPY", "ADD"):
            continue
        # A last word that is no absolute path leaves room for sources on the next line.
        plain = len(words) == 3 and words[2].startswith("/")
        source = harness / words[1] if plain else harness
        if source.parent != harness or not source.is_file():
            raise ValueError(
                f"{HARNESS / DOCKERFILE}: a COPY or ADD that isn't of one plain file "
                f"in {HARNESS}"
            )
        yield source.name


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Print the content hash over the test split."
    )
    parser.add_argument("--root", type=Path, default=manifest.REPO_ROOT)
    args = parser.parse_args(argv)
    try:
        print(content_hash(args.root))
    except (ValueError, OSError, manifest.ManifestError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
