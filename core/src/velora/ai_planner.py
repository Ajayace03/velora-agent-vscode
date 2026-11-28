"""The token-minimal AI planner.

Everything checkable is decided locally first (rules place non-code files and
packages; modules are grouped). The AI only answers one question: which folder
each group of related modules belongs in. The prompt lists groups, not files, and
never contains file contents, so its size stays roughly flat as projects grow.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import BaseModel, Field

from velora import llm
from velora.analysis import ProjectAnalysis
from velora.common import importable_name
from velora.grouping import Group
from velora.planner import (
    Layout, Plan, _entry_folder, build_plan, code_root_for, library_modules, needs_folder_decisions,
)

MAX_GROUP_LINES = 60          # groups beyond this are placed by the offline rules
MAX_GOALS_CHARS = 240
PLAN_THINKING = "medium"


class FolderAssignment(BaseModel):
    folder: str = Field(max_length=80, description="Folder path, e.g. 'src/shop/billing'.")
    groups: list[str] = Field(description="Group ids placed in this folder, e.g. ['g1', 'g4'].")
    reason: str = Field(default="", max_length=120, description="One short reason.")


class GroupPlan(BaseModel):
    # As many folders as groups can be listed (one group per folder at most).
    folders: list[FolderAssignment] = Field(max_length=MAX_GROUP_LINES)


# Fixed instructions first: identical across calls, so the provider can cache them.
INSTRUCTIONS = """You choose the folder layout for a Python project.
Velora has already placed tests, data, docs, notebooks and other non-code files, and keeps existing packages as they are. You only place groups of related modules.
Rules:
- Put every group id in exactly one folder.
- Folders are paths of short lowercase names (letters, digits, underscores).
- Use only the allowed folders below; a subfolder of the code root becomes a sub-package.
- Prefer few, meaningful sub-packages; leave small or general groups in the code root.
- Give one short reason per folder.
"""


@dataclass
class PlanRequest:
    prompt: str
    groups: list[Group]          # groups listed in the prompt (the AI decides these)
    expected_output: int         # estimated output + thinking tokens


def _goals(metadata: dict) -> str:
    pains = metadata.get("pain_points") or {}
    items = [i for v in pains.values() for i in v] if isinstance(pains, dict) else list(pains)
    problems = "; ".join(i for i in items[:6] if i)
    wanted = "; ".join(u for u in (metadata.get("use_cases") or [])[:6] if u)
    return " -> ".join(part for part in (problems, wanted) if part)[:MAX_GOALS_CHARS]


def _group_line(group: Group, library: list[str], with_symbols: bool) -> str:
    names = [m.rsplit("/", 1)[-1].removesuffix(".py") for m in library]
    parts = [group.id, ", ".join(names)]
    if with_symbols and group.symbols:
        parts.append("defines " + ", ".join(group.symbols[:6]))
    if group.depends_on:
        parts.append("uses " + ", ".join(group.depends_on[:6]))
    return " | ".join(parts)


def build_plan_request(analysis: ProjectAnalysis, layout: Layout, metadata: dict,
                       max_chars: int = 8000) -> PlanRequest | None:
    """The compact prompt, or None when there is no layout decision for the AI to make."""
    if not needs_folder_decisions(layout.groups, layout.rules, analysis):
        return None
    rules = layout.rules
    code_root = code_root_for(rules)
    library = library_modules(layout.groups, rules, analysis)
    groups = [g for g in layout.groups if library[g.id]][:MAX_GROUP_LINES]

    placed: dict[str, int] = {}
    for dest in rules.mapping.values():
        folder = dest.rsplit("/", 1)[0] + "/" if "/" in dest else "(root)"
        placed[folder] = placed.get(folder, 0) + 1
    placed_text = ", ".join(f"{f} ({n})" for f, n in sorted(placed.items(), key=lambda kv: -kv[1])[:10])
    allowed = f"'{code_root}' and its subfolders"
    entry = _entry_folder(rules.persona)
    if entry:
        allowed += f" (runnable scripts already go to '{entry}/')"

    def render(with_symbols: bool, count: int) -> str:
        lines = [INSTRUCTIONS, f"Allowed folders: {allowed}.", "",
                 f"PERSONA: {rules.persona.name} - {rules.persona.summary}",
                 f"GOALS: {_goals(metadata) or '-'}",
                 f"FRAMEWORKS: {', '.join(analysis.frameworks) or 'none'}",
                 f"ALREADY PLACED: {placed_text or '-'}",
                 "GROUPS (id | modules | defines | uses):"]
        lines += [_group_line(g, library[g.id], with_symbols) for g in groups[:count]]
        return "\n".join(lines)

    # Fit the prompt: drop symbol lists first, then list fewer groups.
    count = len(groups)
    prompt = render(True, count)
    if len(prompt) > max_chars:
        prompt = render(False, count)
    while len(prompt) > max_chars and count > 5:
        count -= 5
        prompt = render(False, count)
    listed = groups[:count]
    return PlanRequest(prompt=prompt, groups=listed, expected_output=300 + 40 * len(listed) + 800)


_NAME = re.compile(r"[^a-z0-9_]+")


def _clean_folder(folder: str, code_root: str, entry_folder: str | None) -> str | None:
    """Normalise an AI folder to a path inside the code root (or the entry folder)."""
    parts = []
    for part in folder.replace("\\", "/").strip().strip("/").lower().split("/"):
        part = _NAME.sub("_", part).strip("_")
        if not part or part in (".", ".."):
            continue
        if part[0].isdigit():
            part = f"m_{part}"
        parts.append(importable_name(part))
    path = "/".join(parts)
    if entry_folder and path == entry_folder:
        return path
    root = code_root.lower()
    if path == root or path.startswith(root + "/"):
        path = code_root + path[len(root):]
    else:
        path = f"{code_root}/{path}" if path else code_root
    if path.count("/") - code_root.count("/") > 2:   # at most two sub-package levels
        path = "/".join(path.split("/")[:code_root.count("/") + 3])
    if any(p in ("tests", "test", "src") for p in path.split("/")[code_root.count("/") + 1:]):
        return None
    return path


def assignments_from(response: GroupPlan, request: PlanRequest, layout: Layout) -> dict[str, tuple[str, str]]:
    code_root = code_root_for(layout.rules)
    entry = _entry_folder(layout.rules.persona)
    valid = {g.id for g in request.groups}
    result: dict[str, tuple[str, str]] = {}
    for item in response.folders:
        folder = _clean_folder(item.folder, code_root, entry)
        if folder is None:
            continue
        for gid in item.groups:
            gid = gid.strip()
            if gid in valid and gid not in result:
                result[gid] = (folder, item.reason.strip())
    return result


def ai_plan(analysis: ProjectAnalysis, layout: Layout, metadata: dict) -> tuple[Plan, list[str]]:
    """Plan with one compact AI call. Returns (plan, notes). Falls back to the offline
    plan when no decision is needed, the call fails, or it would exceed the budget."""
    request = build_plan_request(analysis, layout, metadata)
    if request is None:
        return build_plan(analysis, layout, source="rules"), ["No folder decisions needed: placed by rules (no AI call)."]
    try:
        result = llm.complete(request.prompt, schema=GroupPlan, thinking=PLAN_THINKING,
                              expected_output=request.expected_output, step="Structure planning")
        assignments = assignments_from(result.parsed, request, layout)
    except llm.ProviderError as e:
        return build_plan(analysis, layout, source="offline"), [f"{e} Used the offline plan instead."]
    except Exception as e:  # noqa: BLE001 - a bad AI answer must never stop the run
        return build_plan(analysis, layout, source="offline"), [
            f"The AI's plan could not be used ({type(e).__name__}). Used the offline plan instead."]
    notes = []
    assignments, flattened = _drop_single_module_folders(assignments, analysis, layout)
    if flattened:
        notes.append(f"Kept single-module folders flat ({', '.join(flattened)}): a package for one module "
                     "adds a level without grouping anything.")
    missing = [g.id for g in request.groups if g.id not in assignments]
    if missing:
        notes.append(f"The AI did not place {', '.join(missing)}; placed by the offline rules.")
    plan = build_plan(analysis, layout, assignments, source="ai")
    clashing = _file_folder_clashes(plan.file_mapping)
    if clashing:
        # e.g. a folder src/pkg/utils/ next to a module src/pkg/utils.py: drop those decisions.
        assignments = {gid: (f, r) for gid, (f, r) in assignments.items() if f.lower() not in clashing}
        plan = build_plan(analysis, layout, assignments, source="ai")
        notes.append(f"Ignored AI folder(s) that clash with module names: {', '.join(sorted(clashing))}.")
        if _file_folder_clashes(plan.file_mapping):
            return build_plan(analysis, layout, source="offline"), notes + ["Used the offline plan instead."]
    return plan, notes


MIN_MODULES_PER_FOLDER = 2


def _drop_single_module_folders(assignments: dict[str, tuple[str, str]], analysis: ProjectAnalysis,
                                layout: Layout) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """AI folders (below the code root) that would hold fewer than two library modules
    are dropped; those groups go to the code root like any small group."""
    code_root = code_root_for(layout.rules)
    entry = _entry_folder(layout.rules.persona)
    library = library_modules(layout.groups, layout.rules, analysis)
    per_folder: dict[str, int] = {}
    for gid, (folder, _) in assignments.items():
        per_folder[folder] = per_folder.get(folder, 0) + len(library.get(gid, []))
    small = {f for f, n in per_folder.items()
             if n < MIN_MODULES_PER_FOLDER and f not in (code_root, entry) and f.startswith(code_root + "/")}
    kept = {gid: (code_root, "Application code.") if folder in small else (folder, reason)
            for gid, (folder, reason) in assignments.items()}
    return kept, sorted(small)


def _file_folder_clashes(mapping: dict[str, str]) -> set[str]:
    """Paths used both as a file (without .py) and as a folder."""
    folders = {p.lower() for dest in mapping.values() for p in _parents(dest)}
    return {dest.lower().removesuffix(".py") for dest in mapping.values()
            if dest.lower().removesuffix(".py") in folders}


def _parents(path: str) -> list[str]:
    parts = path.split("/")[:-1]
    return ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
