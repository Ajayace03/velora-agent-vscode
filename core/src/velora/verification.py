"""Verify and repair a restructured project against its original (stages 9 and 10).

baseline():       checks on the original project, before anything moves
verify_result():  the same checks on the result -> local repair -> optional AI repair
                  (one call, choices only) -> runtime checks -> report
Only problems the result has and the original did not count.
"""
from __future__ import annotations

from pathlib import Path

from velora import llm
from velora.repair import ai_choose, apply_repairs, plan_repairs, revert
from velora.rewrite import build_module_mapping
from velora.verify import CheckRun, VerifyOptions, build_report, expected_imports, new_findings, run_checks
from velora.verify.model import ERROR

REPAIRABLE = ("imports", "names")


def baseline(project_root: Path, options: VerifyOptions, scratch: Path, ignored: list[Path],
             python: str) -> list[CheckRun]:
    runs, _ = run_checks(project_root, options, scratch / "before", ignored, python=python)
    return runs


def _error_count(baseline_runs: list[CheckRun], runs: list[CheckRun], file_mapping: dict) -> int:
    names = {run.name for run in runs}
    return sum(1 for f in new_findings(baseline_runs, runs, file_mapping, names) if f.severity == ERROR)


def verify_result(target_root: Path, baseline_runs: list[CheckRun], file_mapping: dict,
                  options: VerifyOptions, scratch: Path, ignored: list[Path], internal_hint: list[str],
                  python: str, offline: bool, allow_repair: bool = True) -> tuple[dict, list[dict], dict]:
    """Returns (report, applied repairs, original contents of repaired files)."""
    notes: list[str] = []
    after = scratch / "after"
    expected = expected_imports(baseline_runs, file_mapping)
    runs, analysis = run_checks(target_root, options, after, ignored, internal_hint, python,
                                stages=("static", "tools"), expected_imports=expected)
    applied, backups = [], {}
    if allow_repair:
        broken = [f for f in new_findings(baseline_runs, runs, file_mapping, REPAIRABLE) if f.severity == ERROR]
        if broken:
            print(f"🔧 {len(broken)} new import problem(s); trying local repairs...")
            items = plan_repairs(analysis, broken, file_mapping, build_module_mapping(file_mapping))
            ambiguous = [i for i in items if not i.mapping and i.candidates]
            if ambiguous and not offline and llm.is_configured():
                print(f"🤖 Asking the AI to choose between candidates for {len(ambiguous)} import(s)...")
                ai_choose(items, notes)
            elif ambiguous:
                notes.append(f"{len(ambiguous)} import(s) have several possible targets; "
                             "AI repair is off in offline mode, so they are listed for review.")
            fixed, backups = apply_repairs(target_root, items)
            if fixed:
                repaired, _ = run_checks(target_root, options, after, ignored, internal_hint, python,
                                         stages=("static", "tools"), expected_imports=expected)
                if _error_count(baseline_runs, repaired, file_mapping) < _error_count(baseline_runs, runs, file_mapping):
                    runs = repaired
                    applied = [i.as_dict() for i in fixed]
                    for item in applied:
                        print(f"   repaired {item['path']}:{item['line']}: {item['statement']} -> {item['target']} "
                              f"({item['reason']})")
                else:
                    revert(target_root, backups)
                    backups = {}
                    notes.append("Automatic repairs did not reduce the problems, so they were undone.")
    runtime, _ = run_checks(target_root, options, after, ignored, internal_hint, python, stages=("runtime",))
    report = build_report(baseline_runs, runs + runtime, file_mapping, applied, notes)
    return report, applied, backups


def print_report(report: dict) -> None:
    print("🔎 Verification (compared with the original project):")
    for check in report["checks"]:
        if check["status"] == "skipped":
            print(f"   - {check['label']}: skipped ({check['detail']})")
        else:
            mark = {"passed": "✅", "warning": "⚠️", "failed": "❌"}[check["status"]]
            extra = f", {check['fixed']} fixed" if check["fixed"] else ""
            print(f"   {mark} {check['label']}: {check['before']} before, {check['after']} after, "
                  f"{check['new']} new{extra}")
    for problem in report["newProblems"][:20]:
        print(f"   {'❌' if problem['severity'] == ERROR else '⚠️'} {problem['message']}")
    if len(report["newProblems"]) > 20:
        print(f"   ... and {len(report['newProblems']) - 20} more")
    for note in report["notes"]:
        print(f"ℹ️ {note}")
    if report["passed"]:
        print("✅ Verification passed: no new problems.")
    else:
        print(f"❌ Verification found {report['newErrors']} new problem(s). Review them, or undo the run.")
