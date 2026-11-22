"""Runs Velora's three phases in order. Shared by the CLI and the JSON-RPC server."""
from __future__ import annotations

import traceback
from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace

from velora import llm
from velora.common import PERSONAS, resolve_locations
from velora.discovery import execute_phase1
from velora.documentation import execute_phase3
from velora.restructure import execute_phase2

# Exit codes for the CLI; the extension maps them (and RPC error data) to messages.
EXIT_CODE_GENERAL_ERROR = 1
EXIT_CODE_PHASE_1_FAILED = 2
EXIT_CODE_PHASE_2_FAILED = 3
EXIT_CODE_PHASE_3_FAILED = 4

Emit = Callable[[dict], None]


@dataclass
class RunOptions:
    project_path: str
    persona: str
    pain_points: str
    use_cases: str
    success_metrics: str = "A functional, easy-to-navigate project structure."
    work_dir: str | None = None
    output_dir: str | None = None
    run_entry_points: bool = False

    def __post_init__(self):
        if self.persona not in PERSONAS:
            raise ValueError(f"persona must be one of: {', '.join(PERSONAS)}")
        if not self.project_path:
            raise ValueError("project_path is required")


class PipelineError(Exception):
    def __init__(self, phase: int, exit_code: int, message: str):
        super().__init__(message)
        self.phase = phase
        self.exit_code = exit_code


def split_list(value: str) -> list[str]:
    return [item.strip() for item in value.split(',') if item.strip()]


def _progress(emit: Emit, phase: int, status: str, message: str) -> None:
    emit({"type": "progress", "phase": phase, "status": status, "message": message})


def _run_phase(emit: Emit, number: int, name: str, exit_code: int, func, **kwargs) -> None:
    _progress(emit, number, "Running", f"{name}...")
    try:
        ok = func(**kwargs)
    except Exception as e:
        traceback.print_exc()
        ok = False
        _progress(emit, number, "Error", f"Phase {number} failed: {e}")
    if not ok:
        message = f"Phase {number} ({name}) failed. See the output above for details."
        _progress(emit, number, "Error", message)
        raise PipelineError(number, exit_code, message)
    _progress(emit, number, "Success", f"{name} complete.")


def run_pipeline(options: RunOptions, emit: Emit) -> dict:
    """Runs all phases. Returns {"outputPath", "issues", "usage"}; raises PipelineError."""
    project_root, work_dir, output_root = resolve_locations(SimpleNamespace(
        project_path=options.project_path, work_dir=options.work_dir, output_dir=options.output_dir))
    llm.reset_usage()

    _progress(emit, 0, "Initializing", "Starting the refactoring process...")
    print(f"Project: {project_root}\nOutput:  {output_root}\nWork files: {work_dir}\nModel: {llm.describe()}")
    print("-" * 50)

    _run_phase(emit, 1, "Discovery & Strategy", EXIT_CODE_PHASE_1_FAILED, execute_phase1,
               project_path=str(project_root),
               persona=options.persona,
               pain_points=split_list(options.pain_points),
               use_cases=split_list(options.use_cases) or ["Suggest a clean project structure"],
               success_metrics=options.success_metrics,
               work_dir=work_dir,
               output_root=output_root)

    _run_phase(emit, 2, "Execution & Refactoring", EXIT_CODE_PHASE_2_FAILED, execute_phase2,
               work_dir=work_dir, output_root=output_root, auto_confirm=True)

    issues: list[str] = []
    _run_phase(emit, 3, "Documentation & Verification", EXIT_CODE_PHASE_3_FAILED, execute_phase3,
               work_dir=work_dir, output_root=output_root,
               run_entry_points=options.run_entry_points, issues_out=issues)

    usage = llm.usage.as_dict()
    print("-" * 50)
    print(f"AI usage: {usage['totalTokens']} tokens in {usage['calls']} call(s) "
          f"({usage['inputTokens']} in, {usage['outputTokens']} out, {usage['thinkingTokens']} thinking)")
    summary = f"Agent finished! Your new project is ready at: {output_root}"
    if issues:
        summary += f" ({len(issues)} smoke-test issue(s), see the log)"
    _progress(emit, 0, "Complete", summary)
    return {"outputPath": str(output_root), "issues": issues, "usage": usage}
