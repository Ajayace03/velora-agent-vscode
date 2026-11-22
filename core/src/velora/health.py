"""Project health score (0-100), computed locally from the analysis.

Used to show a project's state before and after restructuring. Every deduction is
listed, so the score explains itself.
"""
from __future__ import annotations

from collections import Counter
from pathlib import PurePosixPath

from velora.analysis import ProjectAnalysis

_ROOT_CLUTTER_KINDS = {"python", "notebook", "data", "model_artifact", "test", "asset"}


def health_report(analysis: ProjectAnalysis) -> dict:
    inv = analysis.inventory
    kinds = inv.kinds()
    paths = set(kinds)
    code_modules = [p for p, k in kinds.items() if k == "python"]
    unresolved = sum(len(v) for v in analysis.unresolved.values())
    root_clutter = sorted(p for p, k in kinds.items() if "/" not in p and k in _ROOT_CLUTTER_KINDS)
    folder_sizes = Counter(PurePosixPath(p).parent.as_posix() for p in paths)
    largest_folder, largest_size = (folder_sizes.most_common(1)[0] if folder_sizes else (".", 0))
    documented = [p for p in code_modules if analysis.modules.get(p) and analysis.modules[p].doc]
    doc_coverage = len(documented) / len(code_modules) if code_modules else 1.0
    parse_errors = sorted(p for p, m in analysis.modules.items() if m.parse_error)
    lower = {p.lower() for p in paths}

    metrics = {
        "files": len(paths),
        "pythonModules": len(code_modules),
        "tests": sum(1 for k in kinds.values() if k == "test"),
        "unresolvedImports": unresolved,
        "importCycles": len(analysis.cycles),
        "rootClutter": len(root_clutter),
        "largestFolder": {"path": largest_folder, "files": largest_size},
        "docstringCoverage": round(doc_coverage, 2),
        "parseErrors": len(parse_errors),
        "hasReadme": any(p.startswith("readme") and "/" not in p for p in lower),
        "hasDependencyFile": bool({"requirements.txt", "pyproject.toml", "setup.py", "pipfile"} & lower),
        "hasGitignore": ".gitignore" in lower,
        "frameworks": analysis.frameworks,
    }

    deductions: list[tuple[int, str]] = []

    def deduct(points: int, reason: str) -> None:
        if points > 0:
            deductions.append((points, reason))

    deduct(min(30, 5 * unresolved), f"{unresolved} import(s) that resolve nowhere")
    deduct(min(15, 5 * len(analysis.cycles)), f"{len(analysis.cycles)} circular import group(s)")
    deduct(min(20, 2 * len(root_clutter)), f"{len(root_clutter)} code/data file(s) loose in the project root")
    deduct(min(10, 5 * len(parse_errors)), f"{len(parse_errors)} file(s) with syntax errors")
    if not metrics["hasReadme"]:
        deduct(10, "no README")
    if not metrics["tests"] and code_modules:
        deduct(10, "no tests")
    if not metrics["hasDependencyFile"]:
        deduct(5, "no requirements.txt or pyproject.toml")
    if not metrics["hasGitignore"]:
        deduct(5, "no .gitignore")
    if largest_size > 30:
        deduct(5, f"{largest_size} files in one folder ({largest_folder})")
    deduct(round((1 - doc_coverage) * 5), f"{len(code_modules) - len(documented)} module(s) without a docstring")

    score = max(0, 100 - sum(points for points, _ in deductions))
    return {"score": score, "metrics": metrics,
            "deductions": [{"points": p, "reason": r} for p, r in deductions]}


def compare(before: dict, after: dict) -> dict:
    keys = ("unresolvedImports", "importCycles", "rootClutter", "parseErrors")
    return {
        "before": before["score"], "after": after["score"], "change": after["score"] - before["score"],
        "metrics": {k: {"before": before["metrics"][k], "after": after["metrics"][k]} for k in keys},
    }


def format_report(report: dict) -> str:
    lines = [f"Health score: {report['score']}/100"]
    lines += [f"  -{d['points']:>2}  {d['reason']}" for d in report["deductions"]]
    return "\n".join(lines)
