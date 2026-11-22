"""Facts about a restructured project that the generated files are built from.

All local: the layout on disk, the import graph and the detected dependencies.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import networkx as nx

from velora.analysis import ProjectAnalysis
from velora.common import SOURCE_ROOTS, module_name_for
from velora.generate.deps import Dependencies

# Top-level folders of a flat layout that are not packages to install.
NOT_PACKAGES = {"tests", "test", "scripts", "docs", "notebooks", "data", "examples", "models", "reports",
                "config", "configs", "assets", "static", "templates", "_refactor_report", "migrations"}
NOT_MODULES = {"setup", "conftest", "noxfile", "fabfile", "manage"}
DEFAULT_PYTHON = "3.12"           # CI interpreter when the project's is unknown
DEFAULT_REQUIRES = "3.10"         # oldest Python still supported upstream


@dataclass
class EntryPoint:
    old_path: str | None      # where it was before the restructure (None if unknown)
    path: str                 # where it is now
    module: str | None        # dotted name when it is inside an installable package
    has_main: bool            # defines main(): can become a console script

    def command(self) -> str:
        return f"python -m {self.module}" if self.module else f"python {self.path}"


@dataclass
class ProjectFacts:
    root: Path
    name: str                                   # distribution name, e.g. "sales-report"
    code_root: str                              # "src" or "" (flat layout)
    packages: list[str]                         # top-level packages to install
    modules: list[str]                          # top-level modules to install
    subpackages: dict[str, list[str]]           # package -> its direct subpackages (dotted)
    entry_points: list[EntryPoint]
    env_vars: dict[str, list[str]]              # variable -> files that read it
    test_files: list[str]
    deps: Dependencies
    python: str | None                          # the project's Python ("3.12"), if known
    layers: dict[str, list[str]] = field(default_factory=dict)   # package -> import-linter layers
    folder_purposes: dict[str, str] = field(default_factory=dict)

    @property
    def src_layout(self) -> bool:
        return self.code_root == "src"

    @property
    def requires_python(self) -> str:
        return self.python or DEFAULT_REQUIRES

    @property
    def ci_python(self) -> str:
        return self.python or DEFAULT_PYTHON


def python_version(python: str | None) -> str | None:
    if not python:
        return None
    try:
        result = subprocess.run([python, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                                capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        version = result.stdout.strip()
        return version if result.returncode == 0 and version.count(".") == 1 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _is_package(folder: Path) -> bool:
    return folder.is_dir() and folder.name.isidentifier() and (folder / "__init__.py").exists()


def _layers(package: str, subpackages: list[str], analysis: ProjectAnalysis) -> list[str]:
    """Import-linter layers for a package's subpackages, highest first, from the actual
    imports between them. Empty when there is nothing to enforce or the imports form a
    cycle (no layering exists yet)."""
    if len(subpackages) < 2:
        return []
    graph = nx.DiGraph()
    graph.add_nodes_from(subpackages)

    def owner(path: str) -> str | None:
        name = module_name_for(path) or ""
        return next((s for s in subpackages if name == s or name.startswith(s + ".")), None)

    for a, b in analysis.graph.edges:
        sa, sb = owner(a), owner(b)
        if sa and sb and sa != sb:
            graph.add_edge(sa, sb)
    if not graph.number_of_edges() or not nx.is_directed_acyclic_graph(graph):
        return []
    level: dict[str, int] = {}
    for node in reversed(list(nx.topological_sort(graph))):
        level[node] = 1 + max((level[d] for d in graph.successors(node)), default=-1)
    by_level: dict[int, list[str]] = {}
    for node, n in level.items():
        by_level.setdefault(n, []).append(node)
    return [" : ".join(sorted(by_level[n])) for n in sorted(by_level, reverse=True)]


def build_facts(root: Path, analysis: ProjectAnalysis, name: str, deps: Dependencies, python: str | None,
                file_mapping: dict | None = None, reasons: dict | None = None) -> ProjectFacts:
    root = Path(root)
    code_root = "src" if (root / "src").is_dir() and "src" in SOURCE_ROOTS else ""
    base = root / code_root if code_root else root
    packages, modules = [], []
    if base.is_dir():
        for child in sorted(base.iterdir()):
            if _is_package(child) and (code_root or child.name not in NOT_PACKAGES):
                packages.append(child.name)
            elif child.suffix == ".py" and child.stem.isidentifier() and child.stem not in NOT_MODULES:
                modules.append(child.stem)
    subpackages = {p: [f"{p}.{c.name}" for c in sorted((base / p).iterdir()) if _is_package(c)] for p in packages}

    reverse = {new: old for old, new in (file_mapping or {}).items()}
    installable = set(packages) | set(modules)
    entry_points = []
    for path, facts in sorted(analysis.modules.items()):
        if not facts.is_entry_point:
            continue
        module = module_name_for(path)
        in_package = module and module.split(".")[0] in installable and \
            (not code_root or path.startswith(code_root + "/")) and "/" in path.removeprefix(code_root + "/")
        entry_points.append(EntryPoint(reverse.get(path), path, module if in_package else None,
                                       "main" in facts.functions))

    env_vars: dict[str, list[str]] = {}
    for path, facts in sorted(analysis.modules.items()):
        for var in facts.env_vars:
            env_vars.setdefault(var, []).append(path)
    test_files = sorted(p for p, kind in analysis.inventory.kinds().items() if kind == "test")

    facts = ProjectFacts(root=root, name=name, code_root=code_root, packages=packages, modules=modules,
                         subpackages=subpackages, entry_points=entry_points, env_vars=env_vars,
                         test_files=test_files, deps=deps, python=python)
    facts.layers = {p: layers for p in packages if (layers := _layers(p, subpackages[p], analysis))}
    facts.folder_purposes = folder_purposes(facts, reasons or {}, analysis.inventory.paths())
    return facts


_DEFAULT_PURPOSES = {
    "tests": "Tests (pytest)", "scripts": "Runnable scripts and one-off tasks", "docs": "Documentation",
    "notebooks": "Jupyter notebooks (exploration, reports)", "data": "Data files", "data/raw": "Original, immutable data",
    "data/processed": "Data produced by the code", "models": "Trained model files", "reports": "Generated reports and figures",
    "config": "Configuration files", "configs": "Configuration files", "assets": "Images and other static files",
}


def folder_purposes(facts: ProjectFacts, reasons: dict, files: list[str]) -> dict[str, str]:
    """Folder -> one line on what goes there, for AGENTS.md (plan reasons first).
    Covers top-level folders and their direct subfolders."""
    purposes: dict[str, str] = {}
    folders = {PurePosixPath(p).parent.as_posix() for p in files} - {"."}
    candidates = sorted({f.split("/")[0] for f in folders} |
                        {"/".join(f.split("/")[:2]) for f in folders if "/" in f})
    for folder in candidates:
        if folder.startswith(".") or folder.split("/")[0] in ("_refactor_report", "__pycache__"):
            continue
        name = folder.split("/")[-1]
        if folder in reasons:
            purposes[folder] = str(reasons[folder]).rstrip(".")
        elif folder in _DEFAULT_PURPOSES:
            purposes[folder] = _DEFAULT_PURPOSES[folder]
        elif facts.src_layout and folder == "src":
            purposes[folder] = "Source root (not a package): the installable packages live here"
        elif facts.src_layout and folder.startswith("src/") and name in facts.packages:
            purposes[folder] = f"The `{name}` package; import it as `{name}.…`"
        elif not facts.src_layout and name in facts.packages and "/" not in folder:
            purposes[folder] = f"The `{name}` package"
    return purposes
