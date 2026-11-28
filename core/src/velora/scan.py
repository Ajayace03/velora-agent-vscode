"""Finds a project's files (respecting .gitignore) and classifies each one by kind."""
from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import pathspec

from velora.common import is_ignored_dir

# File kinds. Python modules that are not tests are "python"; everything else is
# placed by persona rules.
KINDS = ("python", "test", "notebook", "data", "model_artifact", "config", "docs",
         "ci", "asset", "root", "other")

ROOT_FILES = {
    "readme", "license", "licence", "changelog", "contributing", "code_of_conduct", "authors",
    ".gitignore", ".gitattributes", ".editorconfig", ".dockerignore", ".python-version",
    "pyproject.toml", "setup.py", "setup.cfg", "manifest.in", "pipfile", "pipfile.lock",
    "poetry.lock", "uv.lock", "requirements.txt", "dockerfile", "makefile", "justfile",
    "tox.ini", "noxfile.py", "manage.py", "procfile", ".pre-commit-config.yaml", "conftest.py",
}
DATA_SUFFIXES = {".csv", ".tsv", ".parquet", ".feather", ".xlsx", ".xls", ".jsonl", ".ndjson",
                 ".db", ".sqlite", ".sqlite3", ".h5ad", ".npy", ".npz", ".arrow", ".avro", ".orc",
                 ".dta", ".sav", ".mat"}
MODEL_SUFFIXES = {".pkl", ".pickle", ".joblib", ".h5", ".hdf5", ".pt", ".pth", ".ckpt", ".onnx",
                  ".safetensors", ".keras", ".pb", ".tflite", ".bin"}
CONFIG_SUFFIXES = {".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf", ".env"}
DOC_SUFFIXES = {".md", ".rst", ".adoc"}
ASSET_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".bmp",
                  ".html", ".css", ".js", ".ttf", ".woff", ".woff2", ".mp3", ".wav", ".mp4", ".pdf"}
DATA_DIR_NAMES = {"data", "datasets", "dataset", "raw", "processed", "inputs", "input"}


@dataclass(frozen=True)
class FileEntry:
    path: str      # relative POSIX path
    kind: str
    size: int


@dataclass
class Inventory:
    root: Path
    files: list[FileEntry] = field(default_factory=list)
    gitignored: list[str] = field(default_factory=list)   # files skipped because of .gitignore

    def paths(self, kind: str | None = None) -> list[str]:
        return [f.path for f in self.files if kind is None or f.kind == kind]

    def kinds(self) -> dict[str, str]:
        return {f.path: f.kind for f in self.files}


def classify(rel_path: str) -> str:
    """The kind of a file, from its path alone."""
    p = PurePosixPath(rel_path)
    name = p.name.lower()
    stem = name.rsplit(".", 1)[0] if "." in name[1:] else name
    suffix = p.suffix.lower()
    parts = [part.lower() for part in p.parts[:-1]]

    if parts and parts[0] == ".github":
        return "ci"
    if len(p.parts) == 1 and (name in ROOT_FILES or stem in ROOT_FILES
                              or name.startswith(("requirements", "readme", "license"))):
        return "root"
    if suffix == ".py":
        if name == "conftest.py" or name.startswith("test_") or name.endswith("_test.py") \
                or any(part in ("tests", "test") for part in parts):
            return "test"
        return "python"
    if suffix == ".ipynb":
        return "notebook"
    if suffix in DATA_SUFFIXES:
        return "data"
    if suffix == ".json":
        # JSON next to data, or in data folders, is data; elsewhere it is configuration.
        return "data" if any(part in DATA_DIR_NAMES for part in parts) else "config"
    if suffix in MODEL_SUFFIXES:
        return "model_artifact"
    if suffix in CONFIG_SUFFIXES or name.startswith(".env") or name in ("dockerfile", "docker-compose.yml",
                                                                         "docker-compose.yaml", "makefile"):
        return "config"
    if name.startswith("requirements") and suffix == ".txt":
        return "config"
    if suffix in DOC_SUFFIXES or (suffix == ".txt" and any(part == "docs" for part in parts)):
        return "docs"
    if suffix in ASSET_SUFFIXES:
        return "asset"
    return "other"


class _GitIgnore:
    """All .gitignore files found so far, each applying to its own folder and below."""

    def __init__(self):
        self._specs: list[tuple[PurePosixPath, pathspec.GitIgnoreSpec]] = []

    def add(self, folder_rel: PurePosixPath, gitignore: Path) -> None:
        try:
            lines = gitignore.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return
        self._specs.append((folder_rel, pathspec.GitIgnoreSpec.from_lines(lines)))

    def ignored(self, rel: PurePosixPath, is_dir: bool) -> bool:
        for base, spec in self._specs:
            if base != PurePosixPath(".") and base not in rel.parents:
                continue
            sub = rel.relative_to(base) if base != PurePosixPath(".") else rel
            if spec.match_file(str(sub) + ("/" if is_dir else "")):
                return True
        return False


def walk(root: Path, extra_ignored: Iterable[Path] = (), respect_gitignore: bool = True,
         gitignored_out: list[str] | None = None) -> Iterator[Path]:
    """Yields project files, skipping built-in ignored folders, `extra_ignored` folders and,
    unless disabled, anything matched by .gitignore files (paths collected in gitignored_out)."""
    root = Path(root)
    real_root = root.resolve()
    skip = {Path(p).resolve() for p in extra_ignored}
    gitignore = _GitIgnore()
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        rel_dir = PurePosixPath(current.relative_to(root).as_posix())
        if respect_gitignore and ".gitignore" in filenames:
            gitignore.add(rel_dir, current / ".gitignore")

        kept_dirs = []
        for d in sorted(dirnames):
            if is_ignored_dir(d) or (current / d).resolve() in skip or _is_link(current / d):
                continue                    # linked folders and junctions are never followed
            if (current / d / ".git").exists():
                continue                    # a nested repository (vendored code, a submodule) is not moved
            if respect_gitignore and gitignore.ignored(rel_dir / d, is_dir=True):
                if gitignored_out is not None:
                    gitignored_out.extend((rel_dir / d / f).as_posix().removeprefix("./")
                                          for f in _all_files(current / d))
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            if _links_outside(current / filename, real_root):
                continue                    # a link to a file outside the project is not the project's
            rel = rel_dir / filename
            if respect_gitignore and gitignore.ignored(rel, is_dir=False):
                if gitignored_out is not None:
                    gitignored_out.append(rel.as_posix().removeprefix("./"))
                continue
            yield current / filename


def _is_link(path: Path) -> bool:
    """A symbolic link or (Windows) a junction: following one could leave the project, or
    loop, and moving files out of it in git mode would change the folder it points to."""
    isjunction = getattr(os.path, "isjunction", None)          # Python 3.12+
    if os.path.islink(path) or (isjunction and isjunction(path)):
        return True
    try:                                                        # junctions on Python 3.11
        return bool(os.stat(path, follow_symlinks=False).st_file_attributes & 0x400)  # REPARSE_POINT
    except (OSError, AttributeError):
        return False


def _links_outside(path: Path, real_root: Path) -> bool:
    if not os.path.islink(path):
        return False
    try:
        path.resolve().relative_to(real_root)
    except (ValueError, OSError):
        return True
    return False


def _all_files(folder: Path, limit: int = 1000) -> list[str]:
    """Relative paths of files under an ignored folder (capped; only for reporting)."""
    found = []
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = [d for d in dirnames if not is_ignored_dir(d)]
        for f in filenames:
            found.append((Path(dirpath) / f).relative_to(folder).as_posix())
            if len(found) >= limit:
                return found
    return found


def scan_project(root: Path, extra_ignored: Iterable[Path] = (), respect_gitignore: bool = True) -> Inventory:
    root = Path(root).resolve()
    inventory = Inventory(root=root)
    for path in walk(root, extra_ignored, respect_gitignore, inventory.gitignored):
        rel = path.relative_to(root).as_posix()
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        inventory.files.append(FileEntry(rel, classify(rel), size))
    return inventory
