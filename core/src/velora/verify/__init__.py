"""Verification: run the same checks on the original project (the baseline) and on the
result, and report only the problems the restructure introduced.

Checks, cheapest first:
  syntax, imports, names  built in, always on
  ruff                    F821/F822 undefined names, F811/F401 redefined/unused imports
  pyright                 missing imports / unknown import symbols (when installed)
  smoke                   import every module (opt-in: runs the project's code)
  pytest                  run the test suite (opt-in: runs the project's code)
"""
from __future__ import annotations

import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from velora.analysis import ProjectAnalysis, analyze_project
from velora.verify.model import ERROR, WARNING, CheckRun, Finding, compare
from velora.verify.runtime import copy_tree, find_project_python, run_import_smoke, run_pytest
from velora.verify.docs import check_docs
from velora.verify.static import static_checks
from velora.verify.tools import run_pyright, run_ruff

__all__ = ["VerifyOptions", "CheckRun", "Finding", "run_checks", "build_report", "find_project_python",
           "CHECK_LABELS", "ERROR", "WARNING"]

CHECK_LABELS = {
    "syntax": "Syntax", "imports": "Project imports", "names": "Imported names",
    "ruff": "Undefined names (ruff)", "pyright": "Type checker imports (pyright)",
    "smoke": "Import every module", "pytest": "Tests (pytest)",
    "docs": "Docs (commands, links, reference)",
}
STATIC = ("syntax", "imports", "names", "docs")
TOOLS = ("ruff", "pyright")
RUNTIME = ("smoke", "pytest")
MAX_LISTED = 100


@dataclass
class VerifyOptions:
    import_smoke: bool = False     # imports every module: runs the project's top-level code
    run_tests: bool = False        # runs pytest: runs the project's tests
    type_checker: str = "auto"     # "auto": pyright/basedpyright when installed; "off"
    lint: bool = True              # ruff
    python: str | None = None      # the project's interpreter for smoke/pytest (default: detected)

    def __post_init__(self):
        if self.type_checker not in ("auto", "off"):
            raise ValueError("type_checker must be 'auto' or 'off'")

    @classmethod
    def from_dict(cls, data: dict | None) -> "VerifyOptions":
        data = data or {}
        return cls(import_smoke=bool(data.get("importSmoke", data.get("import_smoke", False))),
                   run_tests=bool(data.get("runTests", data.get("run_tests", False))),
                   type_checker=data.get("typeChecker", data.get("type_checker", "auto")) or "auto",
                   lint=bool(data.get("lint", True)),
                   python=data.get("python") or None)

    def as_dict(self) -> dict:
        return {"importSmoke": self.import_smoke, "runTests": self.run_tests,
                "typeChecker": self.type_checker, "lint": self.lint, "python": self.python}


def run_checks(root: Path, options: VerifyOptions, scratch: Path, ignored: Iterable[Path] = (),
               internal_hint: Iterable[str] = (), python: str | None = None,
               stages: Iterable[str] = ("static", "tools", "runtime"),
               expected_imports: dict[str, set[str]] | None = None) -> tuple[list[CheckRun], ProjectAnalysis]:
    """Runs the selected stages of checks on one tree. `expected_imports`: imports per
    file (new paths) that resolved in the original project."""
    root = Path(root)
    ignored = list(ignored)
    stages = set(stages)
    analysis = analyze_project(root, ignored, internal_hint=internal_hint)
    files = sorted(analysis.modules)
    runs: list[CheckRun] = []
    if "static" in stages:
        runs += static_checks(analysis, expected_imports)
        runs.append(check_docs(root, analysis))
    if "tools" in stages:
        runs.append(run_ruff(root, files) if options.lint else CheckRun("ruff", skipped="turned off"))
        runs.append(run_pyright(root, scratch / "pyright", ignored, python)
                    if options.type_checker != "off" else CheckRun("pyright", skipped="turned off"))
    if "runtime" in stages:
        if options.import_smoke or options.run_tests:
            tree = scratch / "tree"
            copy_tree(root, analysis.inventory.paths(), tree)
            interpreter = python or find_project_python(root)[0]
            try:
                runs.append(run_import_smoke(tree, files, interpreter) if options.import_smoke
                            else CheckRun("smoke", skipped="turned off"))
                runs.append(run_pytest(tree, files, interpreter) if options.run_tests
                            else CheckRun("pytest", skipped="turned off"))
            finally:
                shutil.rmtree(tree, ignore_errors=True)
        else:
            runs += [CheckRun("smoke", skipped="turned off"), CheckRun("pytest", skipped="turned off")]
    return runs, analysis


def _sort_key(f: Finding):
    return (f.severity != ERROR, f.path, f.line, f.check)


def build_report(baseline: list[CheckRun], after: list[CheckRun], file_mapping: dict,
                 repairs: list[dict] | None = None, notes: list[str] | None = None) -> dict:
    """Compares the result with the baseline. Only new error-level findings fail it."""
    before = {run.name: run for run in baseline}
    checks, new_all, fixed_total = [], [], 0
    for run in after:
        base = before.get(run.name)
        entry = {"name": run.name, "label": CHECK_LABELS.get(run.name, run.name)}
        if run.skipped or base is None or base.skipped:
            reason = run.skipped or (base.skipped if base else "not checked on the original")
            checks.append({**entry, "status": "skipped", "detail": reason,
                           "before": None, "after": None, "new": 0, "fixed": 0})
            continue
        new, fixed = compare(base.findings, run.findings, file_mapping)
        errors = [f for f in new if f.severity == ERROR]
        status = "failed" if errors else ("warning" if new else "passed")
        checks.append({**entry, "status": status, "detail": "", "before": len(base.findings),
                       "after": len(run.findings), "new": len(new), "fixed": len(fixed)})
        new_all += new
        fixed_total += len(fixed)
    new_all.sort(key=_sort_key)
    errors = sum(1 for f in new_all if f.severity == ERROR)
    return {
        "passed": errors == 0,
        "checks": checks,
        "newErrors": errors,
        "newWarnings": len(new_all) - errors,
        "fixed": fixed_total,
        "newProblems": [f.as_dict() for f in new_all[:MAX_LISTED]],
        "repairs": repairs or [],
        "notes": notes or [],
    }


def expected_imports(baseline: list[CheckRun], file_mapping: dict) -> dict[str, set[str]]:
    """The baseline's internally resolved imports, keyed by each file's new path."""
    imports = next((run for run in baseline if run.name == "imports"), None)
    resolved = (imports.data.get("resolved") if imports else None) or {}
    return {file_mapping.get(path, path): set(names) for path, names in resolved.items()}


def new_findings(baseline: list[CheckRun], after: list[CheckRun], file_mapping: dict,
                 checks: Iterable[str]) -> list[Finding]:
    """New findings of the given checks (used to decide what to repair)."""
    before = {run.name: run for run in baseline}
    found = []
    for run in after:
        if run.name in checks and not run.skipped and run.name in before and not before[run.name].skipped:
            found += compare(before[run.name].findings, run.findings, file_mapping)[0]
    return found
