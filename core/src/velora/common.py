# -----------------------------------------------------------------------------
# Shared configuration and helpers for the Velora pipeline.
# -----------------------------------------------------------------------------
# Requires Python 3.11+ (the oldest version still receiving security updates).
# AI calls live in velora.llm; this module has no model or SDK code.
import hashlib
import os
import re
import tempfile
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


def iter_project_files(root: Path, extra_ignored: Iterable[Path] = ()) -> Iterator[Path]:
    """Yields every file under root, skipping IGNORED_DIRS and any folder in extra_ignored."""
    root = Path(root)
    skip = {Path(p).resolve() for p in extra_ignored}
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        dirnames[:] = sorted(
            d for d in dirnames
            if not is_ignored_dir(d) and (current / d).resolve() not in skip
        )
        for filename in sorted(filenames):
            yield current / filename


def module_name_for(rel_path: str) -> str | None:
    """'src/pkg/mod.py' -> 'src.pkg.mod', 'src/pkg/__init__.py' -> 'src.pkg'.

    Returns None for paths Python cannot import as a dotted module
    (not a .py file, or a path part that is not a valid identifier).
    """
    if not rel_path.endswith(".py"):
        return None
    parts = rel_path[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts or not all(part.isidentifier() for part in parts):
        return None
    return ".".join(parts)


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
