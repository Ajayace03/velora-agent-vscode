"""Persona placement rules: decide where every non-Python file and every existing package goes.

Personas are TOML files in velora/personas/. Loose Python modules (not in a package)
are left for the grouping step and the planner.
"""
from __future__ import annotations

import keyword
import re
import sys
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from velora.analysis import ProjectAnalysis

PERSONA_DIR = Path(__file__).parent / "personas"
_PERSONA_FILES = {"Developer": "developer", "Data Scientist": "data_scientist",
                  "Researcher": "researcher", "Student": "student"}

# Folder names that mark a file as already being in the right kind of folder; the
# path from that folder down is kept (e.g. data/processed/x.csv stays as is).
_ANCHORS = {
    "test": {"tests": "tests", "test": "tests"},
    "notebook": {"notebooks": "notebooks", "notebook": "notebooks"},
    "docs": {"docs": "docs", "doc": "docs", "documentation": "docs"},
    "data": {"data": "data", "datasets": "data", "dataset": "data"},
    "model_artifact": {"models": "models", "artifacts": "models"},
    "asset": {"assets": "assets", "static": "static", "images": "assets", "img": "assets", "figures": "figures"},
}
# Data sub-folders that keep their name under data/ (raw/x.csv -> data/raw/x.csv).
_DATA_STAGES = {"raw", "processed", "interim", "external", "inputs", "input", "output", "outputs", "final"}


@dataclass(frozen=True)
class Persona:
    name: str
    summary: str
    code_root: str
    group_subpackages: bool
    entry_points: str
    existing_packages: str
    folders: dict[str, str] = field(default_factory=dict)


def load_persona(name: str, override_file: Path | None = None) -> Persona:
    path = override_file or PERSONA_DIR / f"{_PERSONA_FILES.get(name, 'developer')}.toml"
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    layout = data.get("layout", {})
    return Persona(
        name=data.get("name", name),
        summary=data.get("summary", ""),
        code_root=layout.get("code_root", "src/{package}"),
        group_subpackages=bool(layout.get("group_subpackages", True)),
        entry_points=layout.get("entry_points", "group"),
        existing_packages=layout.get("existing_packages", "src"),
        folders=dict(data.get("folders", {})),
    )


def adjust_for_frameworks(persona: Persona, frameworks: list[str]) -> Persona:
    """Frameworks with layout conventions override parts of the persona."""
    if "django" in frameworks:
        # Django finds apps and settings by dotted name (e.g. "mysite.settings") and
        # expects manage.py next to them: keep packages and loose modules in place.
        return replace(persona, code_root="", existing_packages="keep", group_subpackages=False,
                       entry_points="code_root")
    return persona


def package_name(project_root: Path, analysis: ProjectAnalysis | None = None) -> str:
    """A valid, non-clashing package name for the project's code."""
    if analysis is not None:
        existing = existing_top_packages(analysis)
        if len(existing) == 1:
            return PurePosixPath(next(iter(existing))).name
    name = re.sub(r"[^0-9a-zA-Z]+", "_", project_root.name).strip("_").lower() or "app"
    if name[0].isdigit():
        name = f"p_{name}"
    if keyword.iskeyword(name) or name in sys.stdlib_module_names or name in ("src", "tests", "test"):
        name = f"{name}_app"
    return name


def _is_package_dir(analysis: ProjectAnalysis, folder: PurePosixPath) -> bool:
    return (folder / "__init__.py").as_posix() in analysis.modules


def top_package_dir(analysis: ProjectAnalysis, path: str) -> str | None:
    """The outermost package folder containing `path`, or None if it is a loose module."""
    folder = PurePosixPath(path).parent
    top = None
    while folder != PurePosixPath(".") and _is_package_dir(analysis, folder):
        top = folder
        folder = folder.parent
    return top.as_posix() if top else None


def existing_top_packages(analysis: ProjectAnalysis) -> set[str]:
    tops = set()
    for path, kind in analysis.inventory.kinds().items():
        if kind == "python":
            top = top_package_dir(analysis, path)
            if top:
                tops.add(top)
    return tops


def _relocate(path: str, kind: str, folder: str) -> str:
    """Destination for a non-Python file of the given kind."""
    p = PurePosixPath(path)
    if folder == "keep":
        return path
    if folder == "":
        return p.name
    parts = list(p.parts[:-1])
    anchors = _ANCHORS.get(kind, {})
    for i, part in enumerate(parts):
        canonical = anchors.get(part.lower())
        if canonical:
            # Already in a folder of this kind: keep the path below it, under the persona's
            # top-level folder for this kind (e.g. "data" for "data/raw").
            base = folder.split("/")[0] if kind == "data" else folder
            return PurePosixPath(base, *parts[i + 1:], p.name).as_posix()
        if kind == "data" and part.lower() in _DATA_STAGES:
            return PurePosixPath(folder.split("/")[0], *parts[i:], p.name).as_posix()
    return PurePosixPath(folder, p.name).as_posix()


@dataclass
class RulePlacement:
    mapping: dict[str, str]          # path -> destination (non-Python files, root files, packages)
    loose_modules: list[str]         # Python modules left for grouping
    reasons: dict[str, str]          # destination folder -> reason
    package: str                     # package name for loose modules
    persona: Persona


def place_by_rules(analysis: ProjectAnalysis, persona: Persona, project_root: Path) -> RulePlacement:
    persona = adjust_for_frameworks(persona, analysis.frameworks)
    pkg = package_name(project_root, analysis)
    mapping: dict[str, str] = {}
    reasons: dict[str, str] = {}
    loose: list[str] = []

    def put(path: str, dest: str, reason: str) -> None:
        mapping[path] = dest
        folder = PurePosixPath(dest).parent.as_posix()
        reasons.setdefault("(project root)" if folder == "." else folder, reason)

    for entry in analysis.inventory.files:
        path, kind = entry.path, entry.kind
        if kind == "python":
            top = top_package_dir(analysis, path)
            if top is None:
                loose.append(path)
            elif persona.existing_packages == "keep" or path.startswith("src/"):
                put(path, path, "Existing package, kept as it is.")
            else:
                put(path, f"src/{path}", "Existing package, moved under src/ (src layout).")
            continue
        if kind == "root" or (kind == "test" and path == "conftest.py"):
            put(path, path, "Project-level file, kept at the root.")
            continue
        folder = persona.folders.get(kind, "keep")
        dest = _relocate(path, kind, folder)
        put(path, dest, {
            "test": "Tests, kept together.",
            "notebook": "Notebooks for exploration.",
            "data": "Data files, separate from code.",
            "model_artifact": "Saved models and artifacts.",
            "docs": "Documentation.",
            "asset": "Images and other assets.",
        }.get(kind, "Kept where it was."))
    return RulePlacement(mapping=mapping, loose_modules=sorted(loose), reasons=reasons, package=pkg, persona=persona)
