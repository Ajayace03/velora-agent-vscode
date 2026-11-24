"""Documentation for the restructured project: templates plus at most one short AI call.

Velora already knows the facts (folders, modules, symbols, entry points, run commands,
dependencies), so templates write most of README.md and PROJECT_WORKFLOW.md. The AI
only writes a few short prose fields (DocsProse); offline, the templates stand alone.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, Field

MAX_PROMPT_CHARS = 4000
DOCS_THINKING = "low"
DOCS_EXPECTED_OUTPUT = 1000   # output + thinking tokens


class FolderPurpose(BaseModel):
    folder: str = Field(max_length=100)
    purpose: str = Field(max_length=120)


class DocsProse(BaseModel):
    description: str = Field(max_length=600, description="2-4 sentences: what the project does.")
    features: list[str] = Field(default_factory=list, max_length=6, description="Up to 6 short bullets.")
    folder_purposes: list[FolderPurpose] = Field(default_factory=list, max_length=30)
    workflow_overview: str = Field(default="", max_length=900, description="How the parts work together.")


INSTRUCTIONS = """Write short documentation text for a Python project.
Velora fills in installation, usage commands, the file tree and module lists itself; you write only the prose fields.
Describe only what the facts below support; do not invent features.
- description: 2-4 sentences.
- features: up to 6 bullets, each under 12 words.
- folder_purposes: one short line for each listed folder.
- workflow_overview: how the parts work together, under 120 words.
"""


@dataclass
class FolderInfo:
    path: str
    modules: list[str]
    symbols: list[str]
    depends_on: list[str] = field(default_factory=list)


@dataclass
class DocsContext:
    name: str
    persona: str
    goals: str
    frameworks: list[str]
    folders: list[FolderInfo]
    entry_points: list[str]
    run_commands: str
    dependencies: list[str]
    has_tests: bool
    tree: str
    modules: list[dict]            # {path, role, doc, symbols}
    links: list[tuple[str, str]] = field(default_factory=list)   # (file, what it is) for "More"
    facts: list[str] = field(default_factory=list)   # endpoints, commands, pipeline... for the prompt


def _requirements(project_root: Path) -> list[str]:
    req = project_root / "requirements.txt"
    if not req.exists():
        return []
    names = []
    for line in req.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "-")):
            names.append(re.split(r"[<>=!~;\[ ]", line, maxsplit=1)[0])
    return names


def build_context(project_root: Path, analysis: dict, metadata: dict, project_name: str,
                  run_commands: str, tree: str) -> DocsContext:
    """Facts for the docs, from Phase 3's analysis of the restructured project."""
    details: dict = analysis.get("detailed_metadata", {})
    by_folder: dict[str, list[str]] = {}
    for path in details:
        if PurePosixPath(path).name == "__init__.py":
            continue
        by_folder.setdefault(PurePosixPath(path).parent.as_posix(), []).append(path)

    folder_of = {p: PurePosixPath(p).parent.as_posix() for p in details}
    folders = []
    for folder, paths in sorted(by_folder.items()):
        symbols = []
        for p in paths:
            meta = details[p]
            symbols += [c["name"] for c in meta.get("classes", [])]
            symbols += [f["name"] for f in meta.get("functions", []) if not f["name"].startswith("_")]
        deps = sorted({folder_of[t] for p in paths for t in analysis.get("dependency_graph", {}).get(p, [])
                       if t in folder_of and folder_of[t] != folder and folder_of[t] in by_folder})
        folders.append(FolderInfo(folder, sorted(PurePosixPath(p).stem for p in paths), symbols[:8], deps))

    pains = metadata.get("pain_points") or {}
    items = [i for v in pains.values() for i in v] if isinstance(pains, dict) else list(pains)
    goals = "; ".join(items[:5] + (metadata.get("use_cases") or [])[:5])[:240]
    modules = [{
        "path": p, "role": m.get("role", ""),
        "doc": (m.get("docstring") or "").strip().splitlines()[0][:120] if m.get("docstring") else "",
        "symbols": ([c["name"] for c in m.get("classes", [])]
                    + [f["name"] for f in m.get("functions", []) if not f["name"].startswith("_")])[:8],
    } for p, m in sorted(details.items()) if PurePosixPath(p).name != "__init__.py"]

    return DocsContext(
        name=project_name, persona=metadata.get("persona", "Developer"), goals=goals,
        frameworks=list(metadata.get("frameworks", [])), folders=folders,
        entry_points=list(analysis.get("entry_points", [])), run_commands=run_commands,
        dependencies=_requirements(project_root)[:12],
        has_tests=any(m["role"] == "test" for m in modules), tree=tree, modules=modules,
    )


def build_prompt(ctx: DocsContext, max_chars: int = MAX_PROMPT_CHARS) -> str:
    """The compact docs prompt: fixed instructions, then facts, trimmed to max_chars."""
    head = [INSTRUCTIONS, f"PROJECT: {ctx.name}", f"PERSONA: {ctx.persona}", f"GOALS: {ctx.goals or '-'}",
            f"DEPENDENCIES: {', '.join(ctx.dependencies) or '-'}",
            f"ENTRY POINTS: {', '.join(ctx.entry_points[:6]) or '-'}", *ctx.facts,
            "FOLDERS (path | modules | defines | uses):"]

    def lines(with_symbols: bool, count: int) -> list[str]:
        out = []
        for f in ctx.folders[:count]:
            parts = [f.path, ", ".join(f.modules[:8])]
            if with_symbols and f.symbols:
                parts.append("defines " + ", ".join(f.symbols[:6]))
            if f.depends_on:
                parts.append("uses " + ", ".join(f.depends_on[:4]))
            out.append(" | ".join(parts))
        return out

    count = len(ctx.folders)
    prompt = "\n".join(head + lines(True, count))
    if len(prompt) > max_chars:
        prompt = "\n".join(head + lines(False, count))
    while len(prompt) > max_chars and count > 3:
        count -= 3
        prompt = "\n".join(head + lines(False, count))
    return prompt[:max_chars]


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------
def _purposes(ctx: DocsContext, prose: DocsProse | None) -> dict[str, str]:
    given = {fp.folder.strip("/"): fp.purpose for fp in (prose.folder_purposes if prose else [])}
    result = {}
    for f in ctx.folders:
        result[f.path] = given.get(f.path) or (
            f"{len(f.modules)} module(s): {', '.join(f.modules[:5])}{'…' if len(f.modules) > 5 else ''}")
    return result


def mermaid_diagram(ctx: DocsContext) -> str:
    """Folder-level dependency diagram (Mermaid), or "" for single-folder projects."""
    folders = [f for f in ctx.folders if f.path != "."]
    if len(folders) < 2:
        return ""
    ids = {f.path: f"F{i}" for i, f in enumerate(folders)}
    out = ["```mermaid", "flowchart LR"]
    out += [f'    {ids[f.path]}["{f.path}"]' for f in folders]
    out += [f"    {ids[f.path]} --> {ids[d]}" for f in folders for d in f.depends_on if d in ids]
    out.append("```")
    return "\n".join(out)


def render_readme(ctx: DocsContext, prose: DocsProse | None) -> str:
    description = prose.description.strip() if prose and prose.description.strip() else (
        f"`{ctx.name}` is a Python project with {len(ctx.modules)} module(s), organised by Velora "
        f"with a {ctx.persona} layout.")
    features = [f.strip() for f in (prose.features if prose else []) if f.strip()] or [
        f"`{f.path}`: {p}" for f, p in zip(ctx.folders, _purposes(ctx, prose).values())][:6]
    purposes = _purposes(ctx, prose)
    structure = "\n".join(f"| `{folder}/` | {purpose} |" for folder, purpose in purposes.items())
    deps = ", ".join(f"`{d}`" for d in ctx.dependencies) or "none listed"

    parts = [f"# {ctx.name}", "", description, ""]
    if features:
        parts += ["## Features", ""] + [f"- {f}" for f in features] + [""]
    parts += [
        "## Installation", "", "```bash", "python -m venv .venv", "pip install -r requirements.txt",
        "```", "", f"Dependencies: {deps}.", "",
        "## Usage", "", "Run these from the project folder:", "", "```bash", ctx.run_commands, "```", "",
        "## Project Structure", "", "| Folder | Contents |", "|---|---|", structure or "| `.` | Project root |", "",
        "```", ctx.tree, "```", "",
    ]
    if ctx.has_tests:
        parts += ["## Tests", "", "```bash", "pip install pytest", "pytest", "```", ""]
    parts += ["## More", "", "See [PROJECT_WORKFLOW.md](PROJECT_WORKFLOW.md) for how the code fits together.", ""]
    if ctx.links:
        parts += [f"- [{name}]({name}): {what}" for name, what in ctx.links] + [""]
    parts += [
              "---", "", "*Restructured and documented by Velora.*", ""]
    return "\n".join(parts)


def render_workflow(ctx: DocsContext, prose: DocsProse | None) -> str:
    overview = prose.workflow_overview.strip() if prose and prose.workflow_overview.strip() else (
        f"The code is organised into {len(ctx.folders)} folder(s). Entry points start the program; "
        "they import the modules listed below.")
    parts = ["# Project Workflow", "", "## Overview", "", overview, ""]
    diagram = mermaid_diagram(ctx)
    if diagram:
        parts += ["## Architecture", "", "How the folders depend on each other:", "", diagram, ""]
    parts += ["## Entry Points", ""]
    parts += [f"- `{e}`" for e in ctx.entry_points] or ["- none found"]
    parts += ["", "Run them from the project folder:", "", "```bash", ctx.run_commands, "```", "",
              "## Modules", "", "| Module | Role | Defines |", "|---|---|---|"]
    for m in ctx.modules:
        defines = ", ".join(f"`{s}`" for s in m["symbols"]) or "-"
        parts.append(f"| `{m['path']}` | {m['role'].replace('_', ' ')} | {defines} |")
    parts += ["", "## Development Workflow", "", "1. Create a virtual environment and install the project "
              "(`pip install -e .` or `pip install -r requirements.txt`).",
              "2. Make changes in the folders above; keep related modules together.",
              "3. Run the tests" + (" with `pytest`." if ctx.has_tests else " (add tests in `tests/`)."),
              "4. Update the documentation when the structure changes.", ""]
    return "\n".join(parts)
