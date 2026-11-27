"""Velora's workflow: plan (discover + plan), review, apply (copy or git branch), undo.

Shared by the CLI and the JSON-RPC server. Plans and runs are saved in the work
folder, so a plan can be reviewed and edited before it is applied, and any run can
be undone later.
"""
from __future__ import annotations

import json
import shutil
import traceback
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from pydantic import ValidationError

from velora import llm
from velora.analysis import analyze_project
from velora.common import PERSONAS, iter_project_files, resolve_locations
from velora.estimate import estimate_run
from velora.health import compare, format_report, health_report
from velora.discovery import execute_phase1
from velora.documentation import execute_phase3
from velora import gitops
from velora.restructure import (
    OUTPUT_MARKER, apply_phase2, plan_phase2, prepare_output_folder, validate_file_mapping,
)
from velora.docs_writer import DocsProse
from velora.runlock import locked
from velora.generate import GenerateOptions, GenerationContext
from velora.rewrite import build_module_mapping
from velora.verification import baseline as verify_baseline, print_report, verify_result
from velora.verify import CheckRun, VerifyOptions, find_project_python

MODES = ("copy", "git")
PLANS_DIR = "plans"
RUNS_FILE = "runs.json"

# Exit codes for the CLI; the extension maps them (and RPC error data) to messages.
EXIT_CODE_GENERAL_ERROR = 1
EXIT_CODE_PHASE_1_FAILED = 2
EXIT_CODE_PHASE_2_FAILED = 3
EXIT_CODE_PHASE_3_FAILED = 4
EXIT_CODE_VERIFY_FAILED = 5   # `velora verify`: the result has new problems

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
    error = None
    try:
        ok = func(**kwargs)
    except Exception as e:
        traceback.print_exc()
        ok, error = False, e
        _progress(emit, number, "Error", f"Phase {number} failed: {e}")
    if not ok:
        reason = f": {type(error).__name__}: {error}" if error is not None else ""
        message = f"Phase {number} ({name}) failed{reason}. See the output above for details."
        _progress(emit, number, "Error", message)
        raise PipelineError(number, exit_code, message)
    _progress(emit, number, "Success", f"{name} complete.")


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]


def _locations(options: RunOptions):
    return resolve_locations(SimpleNamespace(
        project_path=options.project_path, work_dir=options.work_dir, output_dir=options.output_dir))


def _add_usage(a: dict, b: dict) -> dict:
    return {k: a.get(k, 0) + b.get(k, 0) for k in set(a) | set(b)}


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------
def create_plan(options: RunOptions, emit: Emit) -> dict:
    """Discovers the project and builds a plan; nothing in the project is changed.
    The plan is saved in the work folder and identified by its planId."""
    project_root, work_dir, output_root = _locations(options)
    if not project_root.is_dir():
        raise ValueError(f"project folder not found: {project_root}")
    if next(iter_project_files(project_root, [work_dir, output_root]), None) is None:
        raise ValueError(f"{project_root} has no files Velora can restructure (it is empty, or every file is "
                         "ignored by .gitignore).")
    if not options.offline and not llm.is_configured():
        raise PipelineError(1, EXIT_CODE_PHASE_1_FAILED,
                            "No AI model is configured. Set a Google API key, or run in offline mode.")
    limit = None if options.offline or not options.max_tokens else options.max_tokens
    llm.reset_usage(limit)
    model = "offline (no AI)" if options.offline else llm.describe()

    _progress(emit, 0, "Initializing", "Starting the refactoring process...")
    print(f"Project: {project_root}\nWork files: {work_dir}\nModel: {model}")
    estimate = estimate_run(project_root, options.persona, split_list(options.pain_points),
                            split_list(options.use_cases), [work_dir, output_root], options.offline)
    if not options.offline:
        print(f"Estimated AI usage: about {estimate['total']} tokens in {estimate['aiCalls']} call(s)"
              + (f" (budget {limit})" if limit else " (no budget limit)"))
    print("-" * 50)

    _run_phase(emit, 1, "Discovery & Strategy", EXIT_CODE_PHASE_1_FAILED, execute_phase1,
               project_path=str(project_root), persona=options.persona,
               pain_points=split_list(options.pain_points),
               use_cases=split_list(options.use_cases) or ["Suggest a clean project structure"],
               success_metrics=options.success_metrics, work_dir=work_dir, output_root=output_root,
               offline=options.offline)

    info: dict = {}
    holder: dict = {}

    def plan_step() -> bool:
        holder["plan"] = plan_phase2(work_dir, output_root, options.offline, info)
        return holder["plan"] is not None
    _run_phase(emit, 2, "Planning", EXIT_CODE_PHASE_2_FAILED, plan_step)
    plan = holder["plan"]

    plan_id = f"p{_stamp()}"
    record = {
        "id": plan_id, "created": datetime.now().isoformat(timespec="seconds"),
        "options": asdict(options), "projectRoot": str(project_root), "outputRoot": str(output_root),
        "workDir": str(work_dir), "plan": plan, "info": info, "estimate": estimate, "limit": limit,
        "usage": llm.usage.as_dict(), "skipped": list(llm.skipped),
    }
    plans = work_dir / PLANS_DIR
    plans.mkdir(parents=True, exist_ok=True)
    (plans / f"{plan_id}.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    _progress(emit, 2, "Planned", f"Plan {plan_id} ready for review.")
    return {
        "planId": plan_id, "fileMapping": plan["file_mapping"], "reasons": plan.get("placement_reasons", {}),
        "groups": plan.get("groups", []), "warnings": plan.get("warnings", []), "notes": plan.get("notes", []),
        "source": plan.get("source", ""), "package": plan.get("package", ""), "persona": options.persona,
        "healthBefore": info.get("health_before"), "gitignored": info.get("gitignored", 0),
        "projectRoot": str(project_root), "outputRoot": str(output_root),
        "usage": record["usage"], "estimate": estimate, "budget": {"limit": limit, "skipped": record["skipped"]},
        "git": gitops.git_state(project_root).as_dict(),
    }


def load_plan(work_dir: Path, plan_id: str) -> dict:
    path = Path(work_dir) / PLANS_DIR / f"{plan_id}.json"
    if not plan_id or "/" in plan_id or "\\" in plan_id or not path.exists():
        raise ValueError(f"unknown plan: {plan_id}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ValueError(f"plan {plan_id} is damaged ({e}); plan the restructure again") from e


# ---------------------------------------------------------------------------
# Runs (history, apply, undo)
# ---------------------------------------------------------------------------
def list_runs(work_dir: Path) -> list[dict]:
    path = Path(work_dir) / RUNS_FILE
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []


def _save_runs(work_dir: Path, runs: list[dict]) -> None:
    (Path(work_dir) / RUNS_FILE).write_text(json.dumps(runs, indent=1), encoding="utf-8")


def _update_run(work_dir: Path, run: dict) -> None:
    runs = [r for r in list_runs(work_dir) if r["runId"] != run["runId"]] + [run]
    _save_runs(work_dir, runs)


def _save_originals(project_root: Path, originals: Path, mode: str, old_paths: list[str]) -> None:
    """Keeps the original of each repaired file (for diffs) if it is not saved yet."""
    for old in old_paths:
        saved = originals / old
        if saved.exists():
            continue
        if mode == "git":
            content = gitops.show_file(project_root, old)
        else:
            content = (project_root / old).read_bytes() if (project_root / old).exists() else None
        if content is not None:
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_bytes(content)


@locked(lambda work_dir, *args, **kwargs: work_dir)
def apply_plan(work_dir: Path, plan_id: str, emit: Emit, file_mapping: dict | None = None,
               mode: str = "copy", run_entry_points: bool | None = None,
               verify: VerifyOptions | dict | None = None,
               generate: GenerateOptions | dict | None = None, docs_prose: dict | None = None) -> dict:
    """Applies a saved plan, optionally with the user's edited file mapping.

    copy: writes a fresh <project>/structured_project; the project is untouched.
    git:  creates branch velora/restructure-<time>, restructures in place, commits.
    Both are verified against the original project (and imports repaired) before the
    run finishes; in git mode, before the commit.
    Any failure rolls back (output folder removed / branch deleted)."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of: {', '.join(MODES)}")
    work_dir = Path(work_dir)
    record = load_plan(work_dir, plan_id)
    options = RunOptions(**record["options"])
    project_root = Path(record["projectRoot"])
    output_root = Path(record["outputRoot"])
    target_root = project_root if mode == "git" else output_root
    plan = dict(record["plan"])
    info = record["info"]
    if run_entry_points is None:
        run_entry_points = options.run_entry_points
    verify_options = verify if isinstance(verify, VerifyOptions) else VerifyOptions.from_dict(verify)
    generate_options = generate if isinstance(generate, GenerateOptions) else GenerateOptions.from_dict(generate)
    prose = None
    if docs_prose is not None:   # documentation text from the calling agent (MCP host mode)
        try:
            prose = DocsProse.model_validate(docs_prose)
        except ValidationError as e:
            raise ValueError(f"docs does not match the DocsProse schema: {e.errors()[0].get('msg', e)}") from e

    if file_mapping is not None:  # the user edited the plan: check it again
        clean, notes = validate_file_mapping(file_mapping, list(record["plan"]["file_mapping"]), target_root)
        for note in notes:
            print(f"⚠️ {note}")
        if clean is None:
            raise ValueError("The edited plan cannot be applied: " + "; ".join(notes))
        plan["file_mapping"] = clean

    limit = record.get("limit")
    used = record.get("usage", {}).get("totalTokens", 0)
    llm.reset_usage(None if limit is None else max(0, limit - used))

    run_id = f"r{_stamp()}"
    run_dir = work_dir / "runs" / run_id
    originals = run_dir / "originals"
    run = {"runId": run_id, "planId": plan_id, "mode": mode, "created": datetime.now().isoformat(timespec="seconds"),
           "projectRoot": str(project_root), "outputPath": str(target_root), "status": "applying"}
    applied: dict = {}
    issues: list[str] = []
    verification: dict = {}
    generated: list[dict] = []

    if mode == "git":
        state = gitops.git_state(project_root)
        if not state.clean:
            raise PipelineError(2, EXIT_CODE_PHASE_2_FAILED, f"Git-branch mode is not available: {state.reason}")

    # Baseline: the same checks on the original, so only problems Velora introduces count.
    python, python_source = find_project_python(project_root, verify_options.python)
    scratch = run_dir / "verify"
    before_runs: list[CheckRun] | None = None
    _progress(emit, 4, "Running", "Checking the original project (baseline)...")
    try:
        before_runs = verify_baseline(project_root, verify_options, scratch, [work_dir, output_root], python)
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "baseline.json").write_text(json.dumps({
            "options": verify_options.as_dict(), "python": python, "pythonSource": python_source,
            "checks": [r.as_dict() for r in before_runs]}, indent=1), encoding="utf-8")
    except Exception as e:  # verification must never stop a run
        traceback.print_exc()
        print(f"⚠️ Could not check the original project, so the result will not be verified: {e}")

    def restructure_step() -> bool:
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "mapping.json").write_text(json.dumps(plan["file_mapping"], indent=1), encoding="utf-8")
        applied.update(apply_phase2(project_root, work_dir, output_root, plan, info["persona"],
                                    in_place=(mode == "git"), originals_dir=originals))
        return True

    def docs_step() -> bool:
        context = GenerationContext(
            project_name="", persona=info["persona"], original_root=project_root,
            project_python=None if python_source.startswith("Velora") else python,
            file_mapping=plan["file_mapping"], module_mapping=build_module_mapping(plan["file_mapping"]),
            reasons=plan.get("placement_reasons", {}), data_paths=applied.get("dataPaths", []),
            mode=mode, branch=run.get("branch"), original_branch=run.get("originalBranch"))
        return execute_phase3(work_dir, target_root, run_entry_points=run_entry_points,
                              issues_out=issues, offline=options.offline, generation=context,
                              generate=generate_options, generated_out=generated, prose=prose)

    def verify_step() -> None:
        if before_runs is None:
            verification.update({"passed": None, "error": "the original project could not be checked"})
            return
        _progress(emit, 4, "Running", "Verifying the result against the original...")
        ignored = [work_dir] + ([output_root] if mode == "git" else [])
        try:
            report, repairs, _ = verify_result(
                target_root, before_runs, plan["file_mapping"], verify_options, scratch, ignored,
                info.get("internal_names", []), python, options.offline)
        except Exception as e:  # verification must never stop a run
            traceback.print_exc()
            verification.update({"passed": None, "error": f"verification failed to run: {e}"})
            _progress(emit, 4, "Error", f"Verification could not run: {e}")
            return
        report["python"] = {"path": python, "source": python_source}
        verification.update(report)
        if repairs:
            reverse = {new: old for old, new in plan["file_mapping"].items()}
            repaired_old = sorted({reverse.get(r["path"], r["path"]) for r in repairs})
            _save_originals(project_root, originals, mode, repaired_old)
            for change in applied.get("changes", []):
                if change["from"] in repaired_old:
                    change.update({"rewritten": True, "repaired": True,
                                   "original": str(originals / change["from"])})
        print_report(report)
        (run_dir / "verification.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        status = "Success" if report["passed"] else "Warning"
        _progress(emit, 4, status, "Verification passed: no new problems." if report["passed"] else
                  f"Verification found {report['newErrors']} new problem(s).")

    if mode == "copy":
        if not prepare_output_folder(output_root, project_root):
            raise PipelineError(2, EXIT_CODE_PHASE_2_FAILED,
                                f"{output_root} exists and was not created by Velora; rename or move it first.")
        _update_run(work_dir, run)
        try:
            _run_phase(emit, 2, "Restructuring", EXIT_CODE_PHASE_2_FAILED, restructure_step)
            _run_phase(emit, 3, "Documentation", EXIT_CODE_PHASE_3_FAILED, docs_step)
            verify_step()
        except BaseException:
            shutil.rmtree(output_root, ignore_errors=True)  # never leave a half-written output
            run["status"] = "failed"
            _update_run(work_dir, run)
            raise
    else:
        branch = f"velora/restructure-{run_id[1:16]}"
        run.update({"branch": branch, "originalBranch": state.branch})
        gitops.create_branch(project_root, branch)
        _update_run(work_dir, run)  # recorded first, so an interrupted run can be undone
        try:
            _run_phase(emit, 2, "Restructuring", EXIT_CODE_PHASE_2_FAILED, restructure_step)
            _run_phase(emit, 3, "Documentation", EXIT_CODE_PHASE_3_FAILED, docs_step)
            verify_step()
            moved = sum(1 for c in applied.get("changes", []) if c["from"] != c["to"])
            rewrites = applied.get("rewrites", {})
            if verification.get("passed"):
                checked = "Verification: no new problems."
            elif verification.get("passed") is False:
                checked = f"Verification: {verification.get('newErrors', 0)} new problem(s), see the run report."
            else:
                checked = "Verification did not run."
            if verification.get("repairs"):
                checked += f" Repaired {len(verification['repairs'])} import(s)."
            gitops.forget_case_renames(project_root, plan["file_mapping"])
            run["commit"] = gitops.commit_all(project_root, (
                f"Restructure project with Velora ({info['persona']} layout)\n\n"
                f"{moved} file(s) moved. Rewrote {rewrites.get('pythonFiles', 0)} Python file(s), "
                f"{rewrites.get('notebooks', 0)} notebook(s), {rewrites.get('configFiles', 0)} config file(s) "
                f"and {rewrites.get('dataPaths', 0)} data-file path(s); generated docs and missing files.\n"
                f"{checked}\n\n"
                f"Velora plan {plan_id}, run {run_id}."))
        except BaseException:
            _rollback_git(project_root, run)
            run["status"] = "failed"
            _update_run(work_dir, run)
            raise

    after = health_report(analyze_project(target_root, [work_dir], internal_hint=info.get("internal_names", [])))
    health = compare(info["health_before"], after) if info.get("health_before") else None
    usage = _add_usage(record.get("usage", {}), llm.usage.as_dict())
    skipped = record.get("skipped", []) + list(llm.skipped)
    run["status"] = "applied"
    run["verification"] = _verification_summary(verification)
    _update_run(work_dir, run)

    print("-" * 50)
    if health:
        print(f"Health score: {health['before']} -> {health['after']} ({health['change']:+d})")
        print("  " + format_report(after).replace("\n", "\n  "))
    print(f"AI usage: {usage.get('totalTokens', 0)} tokens in {usage.get('calls', 0)} call(s)")
    for note in skipped:
        print(f"ℹ️ Skipped to stay within the budget: {note}")
    where = f"branch {run['branch']} (commit {run['commit'][:8]})" if mode == "git" else str(target_root)
    _progress(emit, 0, "Complete", f"Agent finished! Your restructured project is ready: {where}"
              + (f" ({len(issues)} smoke-test issue(s), see the log)" if issues else ""))
    return {
        "runId": run_id, "planId": plan_id, "mode": mode, "outputPath": str(target_root),
        "branch": run.get("branch"), "originalBranch": run.get("originalBranch"), "commit": run.get("commit"),
        "issues": issues, "usage": usage, "health": health, "warnings": plan.get("warnings", []),
        "gitignored": info.get("gitignored", 0), "offline": options.offline,
        "rewrites": applied.get("rewrites", {}), "dataPaths": applied.get("dataPaths", []),
        "changes": applied.get("changes", []), "requirements": applied.get("requirements"),
        "budget": {"limit": record.get("limit"), "estimated": record.get("estimate", {}).get("total", 0),
                   "used": usage.get("totalTokens", 0), "skipped": skipped},
        "verification": verification,
        "generated": generated,
    }


def _verification_summary(report: dict) -> dict:
    return {"passed": report.get("passed"), "newErrors": report.get("newErrors", 0),
            "newWarnings": report.get("newWarnings", 0), "repairs": len(report.get("repairs", []))}


@locked(lambda work_dir, *args, **kwargs: work_dir)
def verify_run(work_dir: Path, run_id: str | None = None, options: VerifyOptions | dict | None = None) -> dict:
    """Checks an applied run's result again against the baseline saved when it was
    applied (read-only: no repairs). For `velora verify` and the RPC `verify` method."""
    work_dir = Path(work_dir)
    runs = [r for r in list_runs(work_dir) if r.get("status") == "applied" and r.get("mode") != "docs"
            and (run_id is None or r["runId"] == run_id)]
    if not runs:
        raise ValueError(f"no applied run to verify{f' with id {run_id}' if run_id else ''}")
    run = runs[-1]
    run_dir = work_dir / "runs" / run["runId"]
    saved_path = run_dir / "baseline.json"
    if not saved_path.exists():
        raise ValueError(f"run {run['runId']} has no saved baseline (it was applied by an older Velora)")
    saved = json.loads(saved_path.read_text(encoding="utf-8"))
    record = load_plan(work_dir, run["planId"]) if run.get("planId") else None   # a sync has no plan
    target_root = Path(run["outputPath"])
    if run["mode"] == "git" or run.get("syncMode") == "git":
        current = gitops.current_branch(target_root)
        if current != run["branch"]:
            raise ValueError(f"switch to branch '{run['branch']}' first (the project is on '{current}')")
    elif not target_root.exists():
        raise ValueError(f"{target_root} no longer exists")
    if isinstance(options, VerifyOptions):
        verify_options = options
    else:
        verify_options = VerifyOptions.from_dict(options if options is not None else saved.get("options"))
    python = verify_options.python or saved.get("python") or \
        find_project_python(Path(run["projectRoot"]))[0]
    mapping = _applied_mapping(run_dir, record)
    if record is None:
        ignored, internal = [work_dir, target_root / "structured_project"], run.get("internalNames", [])
    else:
        ignored = [work_dir] + ([Path(record["outputRoot"])] if run["mode"] == "git" else [])
        internal = record["info"].get("internal_names", [])
    report, _, _ = verify_result(target_root, [CheckRun.from_dict(c) for c in saved["checks"]], mapping,
                                 verify_options, run_dir / "verify", ignored, internal, python, True,
                                 allow_repair=False)
    print_report(report)
    (run_dir / "verification.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    run["verification"] = _verification_summary(report)
    _update_run(work_dir, run)
    return {"runId": run["runId"], **report}


def _applied_mapping(run_dir: Path, record: dict | None) -> dict:
    path = run_dir / "mapping.json"
    if path.exists() or record is None:
        return json.loads(path.read_text(encoding="utf-8"))
    return record["plan"]["file_mapping"]


def _rollback_git(project_root: Path, run: dict) -> None:
    """Back to the original branch and delete Velora's branch, discarding its changes."""
    branch, original = run.get("branch"), run.get("originalBranch")
    if gitops.current_branch(project_root) == branch:
        gitops.discard_changes(project_root)
        if original:
            gitops.switch(project_root, original)
    if branch and original:
        gitops.git(project_root, "branch", "-D", branch, check=False)


@locked(lambda work_dir, *args, **kwargs: work_dir)
def undo_run(work_dir: Path, run_id: str | None = None) -> dict:
    """Undoes a run: removes the copy-mode output folder, or deletes the git branch
    (switching back to the original branch). Also recovers interrupted runs."""
    work_dir = Path(work_dir)
    runs = list_runs(work_dir)
    candidates = [r for r in runs if r.get("status") in ("applied", "applying")
                  and (run_id is None or r["runId"] == run_id)]
    if not candidates:
        raise ValueError(f"no run to undo{f' with id {run_id}' if run_id else ''}")
    run = candidates[-1]
    later = runs[runs.index(run) + 1:]
    newer = [r for r in later if r.get("status") in ("applied", "applying")
             and Path(r.get("outputPath", "")) == Path(run.get("outputPath", ""))]
    if newer:   # e.g. two copy runs share structured_project/: undoing the older would delete the newer
        raise ValueError(f"Undo the newer run {newer[-1]['runId']} first: it changed the same folder after "
                         f"run {run['runId']}.")
    project_root = Path(run["projectRoot"])
    if run["mode"] == "docs":
        from velora.docs_update import undo_docs
        detail = undo_docs(work_dir, run)
    elif run["mode"] == "sync" and run.get("syncMode") == "inplace":
        from velora.sync import undo_sync
        detail = undo_sync(work_dir, run)
    elif run["mode"] == "copy":
        output = Path(run["outputPath"])
        if output.exists():
            if not (output / OUTPUT_MARKER).exists():
                raise ValueError(f"{output} was not created by Velora; not deleting it.")
            shutil.rmtree(output)
        detail = f"Removed {output}."
    else:
        branch, original = run["branch"], run["originalBranch"]
        if run.get("commit") and gitops.is_ancestor(project_root, run["commit"], original):
            raise ValueError(f"Velora's commit is already part of '{original}'; revert it there instead.")
        current = gitops.current_branch(project_root)
        if current == branch:
            if gitops.is_dirty(project_root) and run.get("status") == "applied":
                raise ValueError(f"Branch '{branch}' has uncommitted changes; commit or discard them first.")
            gitops.discard_changes(project_root)  # only Velora's leftovers when interrupted
            gitops.switch(project_root, original)
        gitops.git(project_root, "branch", "-D", branch, check=False)
        detail = f"Deleted branch {branch}" + (f" and switched back to {original}." if current == branch else ".")
    run["status"] = "undone"
    run["undone"] = datetime.now().isoformat(timespec="seconds")
    _update_run(work_dir, run)
    print(f"↩️ Undid run {run['runId']}: {detail}")
    return {"runId": run["runId"], "mode": run["mode"], "detail": detail}


def run_pipeline(options: RunOptions, emit: Emit, mode: str = "copy",
                 verify: VerifyOptions | dict | None = None,
                 generate: GenerateOptions | dict | None = None) -> dict:
    """Plan and apply in one go (CLI `velora run`, RPC `run`)."""
    plan = create_plan(options, emit)
    _, work_dir, _ = _locations(options)
    return apply_plan(work_dir, plan["planId"], emit, mode=mode, verify=verify, generate=generate)


def work_dir_for(project_path: str | None, work_dir: str | None) -> Path:
    """The work folder of a project (where plans and runs are kept)."""
    return resolve_locations(SimpleNamespace(project_path=project_path, work_dir=work_dir, output_dir=None))[1]
