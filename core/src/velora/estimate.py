"""Pre-flight estimate of a run's AI token usage, computed locally before any call."""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from velora import llm
from velora.ai_planner import build_plan_request
from velora.analysis import ProjectAnalysis, analyze_project
from velora.docs_writer import DOCS_EXPECTED_OUTPUT, INSTRUCTIONS as DOCS_INSTRUCTIONS
from velora.planner import build_plan, prepare_layout

# Per-folder line in the docs prompt (path, module names, symbols) and its fixed header.
_DOCS_TOKENS_PER_FOLDER = 30
_DOCS_HEADER_TOKENS = 120


def estimate_run(project_root: Path, persona: str, pain_points: list[str], use_cases: list[str],
                 extra_ignored: Iterable[Path] = (), offline: bool = False,
                 analysis: ProjectAnalysis | None = None) -> dict:
    """Estimated tokens per AI step (prompt + expected output and thinking)."""
    if offline:
        return {"plan": 0, "docs": 0, "total": 0, "aiCalls": 0}
    analysis = analysis or analyze_project(project_root, extra_ignored)
    layout = prepare_layout(analysis, persona, project_root)
    metadata = {"pain_points": {"Pain points": pain_points}, "use_cases": use_cases}
    request = build_plan_request(analysis, layout, metadata)
    plan_tokens = llm.estimate_tokens(request.prompt) + request.expected_output if request else 0

    plan = build_plan(analysis, layout)
    code_folders = {PurePosixPath(dest).parent.as_posix() for src, dest in plan.file_mapping.items()
                    if dest.endswith(".py")}
    docs_tokens = (llm.estimate_tokens(DOCS_INSTRUCTIONS) + _DOCS_HEADER_TOKENS
                   + _DOCS_TOKENS_PER_FOLDER * len(code_folders) + DOCS_EXPECTED_OUTPUT)
    return {"plan": plan_tokens, "docs": docs_tokens, "total": plan_tokens + docs_tokens,
            "aiCalls": (1 if request else 0) + 1}
