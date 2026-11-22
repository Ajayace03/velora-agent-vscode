"""Runs Velora's three phases in order. Shared by the CLI and the JSON-RPC server."""
from __future__ import annotations

import traceback
from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace

from velora import llm
from velora.analysis import analyze_project
from velora.common import PERSONAS, resolve_locations
from velora.estimate import estimate_run
from velora.health import compare, format_report, health_report
from velora.discovery import execute_phase1
from velora.documentation import execute_phase3
from velora.restructure import execute_phase2

# Exit codes for the CLI; the extension maps them (and RPC error data) to messages.
EXIT_CODE_GENERAL_ERROR = 1
EXIT_CODE_PHASE_1_FAILED = 2
EXIT_CODE_PHASE_2_FAILED = 3
EXIT_CODE_PHASE_3_FAILED = 4

Emit = Callable[[dict], None]

DEFAULT_MAX_TOKENS = 10_000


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
    offline: bool = False  # Plan with rules + import graph and template docs: no AI calls.
    max_tokens: int | None = DEFAULT_MAX_TOKENS  # Token budget for the run (None or 0: no limit).

    def __post_init__(self):
        if self.persona not in PERSONAS:
            raise ValueError(f"persona must be one of: {', '.join(PERSONAS)}")
        if not self.project_path:
            raise ValueError("project_path is required")
        if self.max_tokens is not None and self.max_tokens < 0:
            raise ValueError("max_tokens must be 0 (no limit) or positive")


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
    """Runs all phases. Returns {"outputPath", "issues", "usage", "health", "warnings",
    "gitignored", "offline"}; raises PipelineError."""
    project_root, work_dir, output_root = resolve_locations(SimpleNamespace(
        project_path=options.project_path, work_dir=options.work_dir, output_dir=options.output_dir))
    if not options.offline and not llm.is_configured():
        raise PipelineError(1, EXIT_CODE_PHASE_1_FAILED,
                            "No AI model is configured. Set a Google API key, or run in offline mode.")
    limit = None if options.offline or not options.max_tokens else options.max_tokens
    llm.reset_usage(limit)
    model = "offline (no AI)" if options.offline else llm.describe()

    _progress(emit, 0, "Initializing", "Starting the refactoring process...")
    print(f"Project: {project_root}\nOutput:  {output_root}\nWork files: {work_dir}\nModel: {model}")
    estimate = estimate_run(project_root, options.persona, split_list(options.pain_points),
                            split_list(options.use_cases), [work_dir, output_root], options.offline)
    if not options.offline:
        print(f"Estimated AI usage: about {estimate['total']} tokens in {estimate['aiCalls']} call(s)"
              + (f" (budget {limit})" if limit else " (no budget limit)"))
    print("-" * 50)

    _run_phase(emit, 1, "Discovery & Strategy", EXIT_CODE_PHASE_1_FAILED, execute_phase1,
               project_path=str(project_root),
               persona=options.persona,
               pain_points=split_list(options.pain_points),
               use_cases=split_list(options.use_cases) or ["Suggest a clean project structure"],
               success_metrics=options.success_metrics,
               work_dir=work_dir,
               output_root=output_root,
               offline=options.offline)

    phase2: dict = {}
    _run_phase(emit, 2, "Execution & Refactoring", EXIT_CODE_PHASE_2_FAILED, execute_phase2,
               work_dir=work_dir, output_root=output_root, auto_confirm=True,
               offline=options.offline, result_out=phase2)

    issues: list[str] = []
    _run_phase(emit, 3, "Documentation & Verification", EXIT_CODE_PHASE_3_FAILED, execute_phase3,
               work_dir=work_dir, output_root=output_root,
               run_entry_points=options.run_entry_points, issues_out=issues, offline=options.offline)

    # Health of the result, judged with the original project's module names, so an
    # import of a module that no longer exists counts as unresolved.
    after = health_report(analyze_project(output_root, internal_hint=phase2.get("internal_names", [])))
    health = compare(phase2["health_before"], after) if "health_before" in phase2 else None

    usage = llm.usage.as_dict()
    print("-" * 50)
    if health:
        print(f"Health score: {health['before']} -> {health['after']} ({health['change']:+d})")
        print("  " + format_report(after).replace("\n", "\n  "))
    print(f"AI usage: {usage['totalTokens']} tokens in {usage['calls']} call(s) "
          f"({usage['inputTokens']} in, {usage['outputTokens']} out, {usage['thinkingTokens']} thinking)")
    for note in llm.skipped:
        print(f"ℹ️ Skipped to stay within the budget: {note}")
    summary = f"Agent finished! Your new project is ready at: {output_root}"
    if issues:
        summary += f" ({len(issues)} smoke-test issue(s), see the log)"
    _progress(emit, 0, "Complete", summary)
    return {"outputPath": str(output_root), "issues": issues, "usage": usage, "health": health,
            "warnings": phase2.get("plan_warnings", []), "gitignored": phase2.get("gitignored", 0),
            "offline": options.offline,
            "budget": {"limit": limit, "estimated": estimate["total"], "used": usage["totalTokens"],
                       "skipped": list(llm.skipped)}}
