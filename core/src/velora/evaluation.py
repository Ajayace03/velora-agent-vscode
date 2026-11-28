"""Evaluation harness (`velora eval`): runs the corpus against one or more models and
measures what matters for users, so the default model can be chosen on evidence.

Per run: no new unresolved imports, tests still pass (where the project has tests),
the generated CI's lint passes, AI plan used without fallback, tokens and time.
Per model: those rates, token median / p95, and whether the targets are met. The
recommended model is the one with the best success rate, then the fewest tokens.

Models: "offline", "gemini:<model>", "openai:<model>@<base url>" (keys from the
environment: GOOGLE_API_KEY, VELORA_OPENAI_API_KEY / OPENAI_API_KEY).
"""
from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from velora import llm

TARGETS = {"noNewUnresolvedImports": 0.95, "testsStillPass": 0.90, "medianTokens": 3000, "p95Tokens": 6000,
           "largeProjectSeconds": 120, "docsCoverage": 0.95, "docsChecks": 1.0}
LARGE_NAME = "synthetic_large"


@dataclass
class RunResult:
    project: str
    model: str
    ok: bool = False                 # the run finished
    error: str = ""
    seconds: float = 0.0
    files: int = 0
    tokens: int = 0
    ai_calls: int = 0
    plan_source: str = ""
    ai_plan_without_fallback: bool | None = None
    new_unresolved_imports: int | None = None
    verification_passed: bool | None = None
    has_tests: bool = False
    tests_still_pass: bool | None = None
    ci_lint_passes: bool | None = None
    health_before: int | None = None
    health_after: int | None = None
    docs_coverage: float | None = None      # share of endpoints, commands, settings, run commands, names in the docs
    docs_ok: bool | None = None             # the docs check found nothing


@dataclass
class ModelSummary:
    model: str
    runs: int
    finished: int
    no_new_unresolved_imports: float
    tests_still_pass: float | None
    ci_lint_passes: float | None
    ai_plan_without_fallback: float | None
    median_tokens: float
    p95_tokens: float
    large_project_seconds: float | None
    docs_coverage: float | None = None
    docs_checks: float | None = None
    targets_met: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
def configure_model(spec: str) -> bool:
    """Configures llm for a model spec. Returns True for offline (no model)."""
    llm.configure(None)
    if spec == "offline":
        return True
    kind, _, rest = spec.partition(":")
    if kind == "gemini":
        key = os.getenv("GOOGLE_API_KEY")
        if not key:
            raise ValueError("gemini models need GOOGLE_API_KEY")
        from velora.providers.gemini import GeminiProvider
        llm.configure(GeminiProvider(api_key=key, model=rest))
        return False
    if kind == "openai":
        model, _, base_url = rest.partition("@")
        if not model or not base_url:
            raise ValueError("openai models are written openai:<model>@<base url>")
        from velora.providers.openai_compat import OpenAICompatibleProvider
        llm.configure(OpenAICompatibleProvider(base_url, model,
                                               os.getenv("VELORA_OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY")))
        return False
    raise ValueError(f"unknown model spec {spec!r} (use offline, gemini:<model> or openai:<model>@<url>)")


# ---------------------------------------------------------------------------
# A large synthetic repository
# ---------------------------------------------------------------------------
def synthetic_project(root: Path, files: int = 700) -> None:
    """A messy repository of about `files` files: loose modules in related clusters,
    an existing package, tests, scripts, notebooks and data, all at the root."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    topics = ["billing", "users", "orders", "reports", "search", "cache", "auth", "export", "import", "mail",
              "pricing", "stock", "audit", "metrics", "jobs", "geo", "media", "notify", "tax", "ledger"]
    written = 0

    def write(rel: str, text: str) -> None:
        nonlocal written
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        written += 1

    write("legacy/__init__.py", "")
    for i in range(10):
        write(f"legacy/old_{i}.py", f'"""Legacy {i}."""\nfrom . import old_{max(i - 1, 0)}\n\nVALUE = {i}\n')
    per_topic = 0
    while written < files * 0.55:
        for t, topic in enumerate(topics):
            n = per_topic
            dep = f"import {topic}_{n - 1}\n" if n else f"import {topics[t - 1]}_0\n" if t else ""
            write(f"{topic}_{n}.py", f'"""{topic.title()} part {n}."""\n{dep}\n\ndef {topic}_step_{n}(x):\n'
                                     f'    return x + {n}\n')
        per_topic += 1
    while written < files * 0.70:
        topic = topics[written % len(topics)]
        write(f"test_{topic}_{written}.py", f"from {topic}_0 import {topic}_step_0\n\n\ndef test_step():\n"
                                            f"    assert {topic}_step_0(1) == 1\n")
    while written < files * 0.80:
        topic = topics[written % len(topics)]
        write(f"run_{topic}_{written}.py", f"from {topic}_1 import {topic}_step_1\n\nif __name__ == '__main__':\n"
                                           f"    print({topic}_step_1(1))\n")
    while written < files * 0.85:
        write(f"analysis_{written}.ipynb", json.dumps({"cells": [{"cell_type": "code", "source": [
            f"import {topics[written % len(topics)]}_0\n"]}], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}))
    while written < files:
        write(f"data_{written}.csv", "a,b\n1,2\n")
    write("requirements.txt", "")


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------
def load_manifest(corpus: Path) -> dict[str, dict]:
    manifest = Path(corpus) / "projects.toml"
    if manifest.exists():
        return tomllib.loads(manifest.read_text(encoding="utf-8"))
    return {p.name: {"persona": "Developer"} for p in sorted(Path(corpus).iterdir()) if p.is_dir()}


def _ci_lint(out: Path) -> bool | None:
    try:
        result = subprocess.run([sys.executable, "-m", "ruff", "check", "--isolated", "--select", "E9,F63,F7,F82",
                                 "--extend-exclude", "*.ipynb", "."], cwd=out, capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.returncode == 0


def run_project(source: Path, name: str, persona: str, model: str, offline: bool, base: Path,
                run_tests: bool = True) -> RunResult:
    from velora.pipeline import RunOptions, apply_plan, create_plan
    result = RunResult(project=name, model=model)
    project = base / name
    shutil.copytree(source, project)
    result.files = sum(1 for p in project.rglob("*") if p.is_file())
    options = RunOptions(project_path=str(project), persona=persona, pain_points="messy layout",
                         use_cases="clean structure", work_dir=str(base / f"{name}-work"), offline=offline,
                         max_tokens=0)
    started = time.perf_counter()
    try:
        plan = create_plan(options, lambda entry: None)
        applied = apply_plan(Path(options.work_dir), plan["planId"], lambda entry: None, verify={
            "typeChecker": "off", "runTests": run_tests, "python": sys.executable})
    except Exception as e:  # noqa: BLE001 - a failed run is a result, not a crash
        result.error = f"{type(e).__name__}: {e}"
        result.seconds = round(time.perf_counter() - started, 2)
        return result
    result.seconds = round(time.perf_counter() - started, 2)
    result.ok = True
    result.tokens = applied["usage"].get("totalTokens", 0)
    result.ai_calls = applied["usage"].get("calls", 0)
    result.plan_source = plan.get("source", "")
    if not offline:
        result.ai_plan_without_fallback = plan.get("source") in ("ai", "rules") and not any(
            "offline" in note.lower() for note in plan.get("notes", []))
    checks = {c["name"]: c for c in (applied.get("verification") or {}).get("checks", [])}
    if "imports" in checks and checks["imports"]["status"] != "skipped":
        result.new_unresolved_imports = checks["imports"]["new"]
    result.verification_passed = (applied.get("verification") or {}).get("passed")
    pytest_check = checks.get("pytest") or {}
    result.has_tests = pytest_check.get("status", "skipped") != "skipped"
    if result.has_tests:
        result.tests_still_pass = pytest_check.get("new") == 0
    result.ci_lint_passes = _ci_lint(Path(applied["outputPath"]))
    health = applied.get("health") or {}
    result.health_before, result.health_after = health.get("before"), health.get("after")
    if "docs" in checks and checks["docs"]["status"] != "skipped":
        result.docs_ok = checks["docs"]["new"] == 0
    from velora.analysis import analyze_project
    from velora.verify.docs import docs_coverage
    out = Path(applied["outputPath"])
    found, total = docs_coverage(out, analyze_project(out, [base / f"{name}-work"]))
    result.docs_coverage = round(found / total, 3) if total else None
    return result


def _rate(values: list[bool]) -> float | None:
    return round(sum(values) / len(values), 3) if values else None


def summarize(model: str, results: list[RunResult]) -> ModelSummary:
    finished = [r for r in results if r.ok]
    tokens = sorted(r.tokens for r in finished) or [0]
    p95 = tokens[min(len(tokens) - 1, max(0, round(0.95 * len(tokens)) - 1))]
    large = next((r.seconds for r in finished if r.project == LARGE_NAME), None)
    imports_ok = [r.new_unresolved_imports == 0 for r in results]   # failed runs count as failures
    summary = ModelSummary(
        model=model, runs=len(results), finished=len(finished),
        no_new_unresolved_imports=_rate(imports_ok) or 0.0,
        tests_still_pass=_rate([bool(r.tests_still_pass) for r in finished if r.has_tests]),
        ci_lint_passes=_rate([bool(r.ci_lint_passes) for r in finished if r.ci_lint_passes is not None]),
        ai_plan_without_fallback=_rate([r.ai_plan_without_fallback for r in finished
                                        if r.ai_plan_without_fallback is not None]),
        median_tokens=statistics.median(tokens), p95_tokens=p95, large_project_seconds=large,
        docs_coverage=round(statistics.mean([r.docs_coverage for r in finished if r.docs_coverage is not None]), 3)
        if any(r.docs_coverage is not None for r in finished) else None,
        docs_checks=_rate([bool(r.docs_ok) for r in finished if r.docs_ok is not None]))
    summary.targets_met = {
        "noNewUnresolvedImports": summary.no_new_unresolved_imports >= TARGETS["noNewUnresolvedImports"],
        "testsStillPass": summary.tests_still_pass is None or summary.tests_still_pass >= TARGETS["testsStillPass"],
        "medianTokens": summary.median_tokens <= TARGETS["medianTokens"],
        "p95Tokens": summary.p95_tokens <= TARGETS["p95Tokens"],
        "largeProjectSeconds": large is None or large <= TARGETS["largeProjectSeconds"],
        "docsCoverage": summary.docs_coverage is None or summary.docs_coverage >= TARGETS["docsCoverage"],
        "docsChecks": summary.docs_checks is None or summary.docs_checks >= TARGETS["docsChecks"],
    }
    return summary


def recommend(summaries: list[ModelSummary]) -> str | None:
    """Best success rate, then fewest tokens, among AI models meeting every target."""
    ai = [s for s in summaries if s.model != "offline" and all(s.targets_met.values())]
    if not ai:
        return None
    return min(ai, key=lambda s: (-s.no_new_unresolved_imports, -(s.tests_still_pass or 0), s.median_tokens)).model


def run_eval(corpus: Path, models: list[str], large_files: int = 700, run_tests: bool = True,
             only: list[str] | None = None, progress=print) -> dict:
    corpus = Path(corpus)
    manifest = load_manifest(corpus)
    projects = [(name, corpus / name, meta.get("persona", "Developer")) for name, meta in manifest.items()
                if (corpus / name).is_dir() and (not only or name in only)]
    report = {"targets": TARGETS, "models": [], "runs": []}
    summaries = []
    real_stdout = sys.stdout
    for model in models:
        offline = configure_model(model)
        results = []
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            jobs = list(projects)
            if large_files:
                synthetic_project(base / "_large_source" / LARGE_NAME, large_files)
                jobs.append((LARGE_NAME, base / "_large_source" / LARGE_NAME, "Developer"))
            for name, source, persona in jobs:
                sys.stdout = open(os.devnull, "w", encoding="utf-8")   # the pipeline is chatty
                try:
                    result = run_project(source, name, persona, model, offline, base, run_tests)
                finally:
                    sys.stdout.close()
                    sys.stdout = real_stdout
                results.append(result)
                progress(f"{model:>28} | {name:<20} | {'ok ' if result.ok else 'ERR'} | {result.seconds:>6.1f}s | "
                         f"{result.tokens:>5} tok | imports+{result.new_unresolved_imports} | "
                         f"tests {'-' if result.tests_still_pass is None else result.tests_still_pass} "
                         f"{result.error[:80]}")
        llm.configure(None)
        summary = summarize(model, results)
        summaries.append(summary)
        report["models"].append(asdict(summary))
        report["runs"] += [asdict(r) for r in results]
    report["recommended"] = recommend(summaries)
    return report


def markdown_report(report: dict) -> str:
    def pct(value):
        return "–" if value is None else f"{value * 100:.0f}%"

    lines = ["# Velora evaluation", "",
             "| Model | Runs | 0 new unresolved imports | Tests still pass | CI lint | AI plan used | Docs coverage | Docs checks | Median / p95 tokens | 700 files | Targets |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for s in report["models"]:
        met = "all met" if all(s["targets_met"].values()) else "missed: " + ", ".join(
            k for k, v in s["targets_met"].items() if not v)
        large = "–" if s["large_project_seconds"] is None else f"{s['large_project_seconds']:.0f} s"
        lines.append(f"| {s['model']} | {s['finished']}/{s['runs']} | {pct(s['no_new_unresolved_imports'])} | "
                     f"{pct(s['tests_still_pass'])} | {pct(s['ci_lint_passes'])} | {pct(s['ai_plan_without_fallback'])} | "
                     f"{pct(s['docs_coverage'])} | {pct(s['docs_checks'])} | "
                     f"{s['median_tokens']:.0f} / {s['p95_tokens']:.0f} | {large} | {met} |")
    t = report["targets"]
    lines += ["", f"Targets: ≥{t['noNewUnresolvedImports']:.0%} runs with no new unresolved imports, "
                  f"≥{t['testsStillPass']:.0%} of projects with tests still passing, ≤{t['medianTokens']} median and "
                  f"≤{t['p95Tokens']} p95 tokens, ≤{t['largeProjectSeconds']} s for 700 files, "
                  f"≥{t['docsCoverage']:.0%} of the code's endpoints, commands, settings and public names in the docs, "
                  f"docs checks clean in every run.",
              "", f"**Recommended default model:** {report['recommended'] or 'none (no AI model met every target)'}", "",
              "## Runs", "", "| Model | Project | Result | Seconds | Tokens | New unresolved imports | Tests still pass | Health |",
              "|---|---|---|---|---|---|---|---|"]
    for r in report["runs"]:
        health = f"{r['health_before']} → {r['health_after']}" if r["health_before"] is not None else "–"
        tests = "–" if r["tests_still_pass"] is None else ("yes" if r["tests_still_pass"] else "**no**")
        result = "ok" if r["ok"] else f"**error**: {r['error'][:80]}"
        lines.append(f"| {r['model']} | {r['project']} | {result} | {r['seconds']} | {r['tokens']} | "
                     f"{r['new_unresolved_imports']} | {tests} | {health} |")
    return "\n".join(lines) + "\n"
