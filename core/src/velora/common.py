# -----------------------------------------------------------------------------
# Shared configuration and helpers for the Velora pipeline.
# -----------------------------------------------------------------------------
# Requires Python 3.11+ (the oldest version still receiving security updates).
# AI calls live in velora.llm; this module has no model or SDK code.
import ast
import functools
import hashlib
import io
import keyword
import os
import re
import tempfile
import tokenize
from collections.abc import Iterable, Iterator
from pathlib import Path

from velora import __version__ as AGENT_VERSION

MIN_PYTHON = (3, 11)
PERSONAS = ["Developer", "Data Scientist", "Researcher", "Student"]

OUTPUT_DIR_NAME = "structured_project"
PHASE1_METADATA_FILE = "phase1_metadata.json"
PHASE1_DOCUMENT_FILE = "phase1_discovery_document.md"

# Folders that are never scanned, copied or restructured: version control, virtual
# environments, caches, build output and Velora's own output.
IGNORED_DIRS = {
    ".git", ".hg", ".svn",
    ".venv", "venv", "env", ".tox", ".nox",
    "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".ipynb_checkpoints",
    "node_modules", "build", "dist",
    ".idea", ".velora", OUTPUT_DIR_NAME,
}


def is_ignored_dir(name: str) -> bool:
    return name in IGNORED_DIRS or name.endswith(".egg-info")


def iter_project_files(root: Path, extra_ignored: Iterable[Path] = (),
                       respect_gitignore: bool = True) -> Iterator[Path]:
    """Yields every project file, skipping IGNORED_DIRS, folders in extra_ignored and
    (by default) anything matched by the project's .gitignore files."""
    from velora.scan import walk  # Local import: scan depends on this module.
    return walk(root, extra_ignored, respect_gitignore)


# Source roots: folders that hold packages but are not packages themselves ("src
# layout"). A module at src/pkg/mod.py is imported as `pkg.mod`.
SOURCE_ROOTS = ("src",)


def _dotted_parts(rel_path: str) -> list[str] | None:
    if not rel_path.endswith(".py"):
        return None
    parts = rel_path[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts or not all(part.isidentifier() for part in parts):
        return None
    return parts


def module_name_for(rel_path: str) -> str | None:
    """'pkg/mod.py' -> 'pkg.mod', 'pkg/__init__.py' -> 'pkg', 'src/pkg/mod.py' -> 'pkg.mod'.

    A leading source root (src/) is not part of the module name. Returns None for
    paths Python cannot import as a dotted module (not a .py file, or a path part
    that is not a valid identifier).
    """
    parts = _dotted_parts(rel_path)
    if parts and len(parts) > 1 and parts[0] in SOURCE_ROOTS:
        parts = parts[1:]
    return ".".join(parts) if parts else None


def module_names_for_existing(rel_path: str) -> list[str]:
    """Every name an *existing* module may be imported by. Projects that put code in
    src/ sometimes import it as `src.pkg.mod` (src as a package) and sometimes as
    `pkg.mod` (src layout), so both are accepted when reading the original code."""
    parts = _dotted_parts(rel_path)
    if not parts:
        return []
    names = [".".join(parts)]
    if len(parts) > 1 and parts[0] in SOURCE_ROOTS:
        names.append(".".join(parts[1:]))
    return names


def import_package_parts(rel_path: str) -> list[str]:
    """The package a file belongs to, as module-name parts (source root stripped)."""
    parts = rel_path.split("/")[:-1]
    return parts[1:] if parts and parts[0] in SOURCE_ROOTS else parts


# Secrets Velora itself holds (put in its environment by the editor extension). They are
# removed before the project's own code runs (smoke tests, pytest, entry points).
SECRET_ENV_LIST = "VELORA_SECRET_ENV"
ALWAYS_SECRET = ("VELORA_OPENAI_API_KEY",)


def user_code_env(extra: dict | None = None) -> dict:
    """The environment for running the project's code: Velora's secrets removed."""
    env = dict(os.environ)
    names = set(ALWAYS_SECRET) | {n.strip() for n in env.get(SECRET_ENV_LIST, "").split(",") if n.strip()}
    for name in names | {SECRET_ENV_LIST}:
        env.pop(name, None)
    env.update(extra or {})
    return env


def read_exact(path: Path) -> str:
    """A UTF-8 text file exactly as stored: line endings untouched (CRLF stays CRLF, mixed
    stays mixed) and a byte-order mark kept as a leading U+FEFF. Pair with write_exact, so
    rewriting a file changes only what was rewritten."""
    return Path(path).read_bytes().decode("utf-8")


def write_exact(path: Path, text: str) -> None:
    """Writes text without newline translation (Path.write_text would turn LF into CRLF on Windows)."""
    Path(path).write_bytes(text.encode("utf-8"))


def _declared_encoding(head: bytes) -> str:
    """The source encoding of a Python file (PEP 263 coding comment), utf-8 by default."""
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(head).readline)
    except SyntaxError:          # unknown or conflicting coding comment
        return "utf-8"
    return "utf-8" if encoding in ("utf-8", "utf-8-sig") else encoding


def read_source(path: Path) -> str:
    """A Python file's text, decoded with its declared encoding (`# -*- coding: latin-1 -*-`)
    and otherwise exactly as stored, like read_exact. Pair with write_source."""
    data = Path(path).read_bytes()
    return data.decode(_declared_encoding(data[:2048]))


def write_source(path: Path, text: str) -> None:
    """Writes Python source in the encoding its own coding comment declares (utf-8 if none),
    without newline translation."""
    head = "\n".join(text.split("\n", 2)[:2]).encode("utf-8", "replace")
    Path(path).write_bytes(text.encode(_declared_encoding(head)))


# Python files bigger than this are almost always generated (data tables, protobuf output):
# they are still moved and their imports rewritten, but left out of the API reference.
GENERATED_MODULE_BYTES = 1_000_000


@functools.lru_cache(maxsize=4)
def _parse_big(source: str):
    return ast.parse(source)


def parse_python(source: str):
    """ast.parse, remembering the last few big files: one run analyses the project several
    times, and re-parsing a big module each time dominated the run. Generated modules (over
    GENERATED_MODULE_BYTES) are not kept: one tree can take gigabytes, and only their
    summary (analysis.module_facts, cached) is needed again."""
    if 100_000 < len(source) <= GENERATED_MODULE_BYTES:
        return _parse_big(source)
    return ast.parse(source)


def newline_of(text: str) -> str:
    """The line ending a text mostly uses."""
    crlf = text.count("\r\n")
    return "\r\n" if crlf > text.count("\n") - crlf else "\n"


def importable_name(name: str) -> str:
    """A folder/module name Python can import: keywords get PEP 8's trailing underscore
    (`import` -> `import_`, `class` -> `class_`)."""
    return f"{name}_" if keyword.iskeyword(name) else name


def without_keywords(rel_path: str) -> str:
    """A .py destination whose folders and file name are all importable names."""
    if not rel_path.endswith(".py"):
        return rel_path
    *folders, leaf = rel_path.split("/")
    stem = leaf[:-3]
    return "/".join([importable_name(f) for f in folders] + [importable_name(stem) + ".py"])


def strip_url_credentials(text: str) -> str:
    """Removes 'user:token@' from URLs, e.g. git remotes with an embedded access token."""
    return re.sub(r"(\b[a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@", r"\1", text)


def default_work_dir(project_path) -> Path:
    """Folder for Velora's intermediate files, outside the user's project."""
    digest = hashlib.sha1(str(Path(project_path).resolve()).encode("utf-8")).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / "velora" / digest


def add_location_args(parser) -> None:
    """Adds the --project-path / --work-dir / --output-dir options shared by every entry point."""
    parser.add_argument("--project-path", type=str, help="Path to the project to restructure.")
    parser.add_argument("--work-dir", type=str,
                        help="Folder for intermediate files (default: a folder in the system temp directory).")
    parser.add_argument("--output-dir", type=str,
                        help=f"Where the restructured project is written (default: <project>/{OUTPUT_DIR_NAME}).")


def resolve_locations(args, project_path: str | None = None):
    """Returns (project_root, work_dir, output_root) as absolute paths, creating work_dir."""
    project_root = Path(project_path or args.project_path or ".").resolve()
    work_dir = Path(args.work_dir).resolve() if args.work_dir else default_work_dir(project_root)
    output_root = Path(args.output_dir).resolve() if args.output_dir else project_root / OUTPUT_DIR_NAME
    work_dir.mkdir(parents=True, exist_ok=True)
    return project_root, work_dir, output_root
