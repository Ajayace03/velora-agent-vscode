# -----------------------------------------------------------------------------
# Shared configuration and helpers for the Velora agent phases.
# -----------------------------------------------------------------------------
# Requires Python 3.11+ (the oldest version still receiving security updates).
MIN_PYTHON = (3, 11)
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from collections.abc import Iterable, Iterator

AGENT_VERSION = "1.2.0"
DEFAULT_MODEL = "gemini-2.5-flash"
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


def model_name() -> str:
    """The Gemini model to use; the extension passes its setting through VELORA_MODEL."""
    return os.getenv("VELORA_MODEL") or DEFAULT_MODEL


_client = None


def get_client():
    """Returns a shared Gemini client, or None if GOOGLE_API_KEY is not set."""
    global _client
    if _client is None:
        api_key = os.getenv("GOOGLE_API_KEY")
        if not api_key:
            return None
        from google import genai  # Imported lazily so tests run without network setup.
        _client = genai.Client(api_key=api_key)
    return _client


def generate_text(prompt: str, json_mode: bool = False, temperature: float | None = None) -> str:
    """Sends a prompt to Gemini and returns the response text. Raises on failure."""
    client = get_client()
    if client is None:
        raise RuntimeError("GOOGLE_API_KEY environment variable is not set.")
    config = {}
    if json_mode:
        config["response_mime_type"] = "application/json"
    if temperature is not None:
        config["temperature"] = temperature
    response = client.models.generate_content(model=model_name(), contents=prompt, config=config or None)
    if not response.text:
        raise RuntimeError("The AI returned an empty response.")
    return response.text


def generate_json(prompt: str, temperature: float | None = None):
    """Like generate_text, but parses the response as JSON."""
    return json.loads(generate_text(prompt, json_mode=True, temperature=temperature))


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
