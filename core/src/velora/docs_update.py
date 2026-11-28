"""`velora docs`: rebuild Velora's docs from the code as it is now, without moving anything.

README.md, PROJECT_WORKFLOW.md, docs/reference/, the data/notebook/model docs, package
docstrings in the __init__.py files Velora created, and (when missing) AGENTS.md,
CONTRIBUTING.md and .env.example. A doc someone else wrote is never overwritten: only
files that carry Velora's mark are refreshed. Every file that changes is backed up in
the work folder, so the update can be undone like any run.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tomllib
from datetime import datetime
from pathlib import Path

from velora import llm
from velora.common import PHASE1_METADATA_FILE, iter_project_files
from velora.generate import GenerateOptions, GenerationContext
from velora.runlock import locked

DOCS_RUN_MODE = "docs"
# The generated files that are docs; pyproject.toml, CI, pre-commit, the test skeleton
# and MIGRATION.md (which describes a restructure) are left alone.
DOCS_ONLY = {"pyproject": False, "importContract": False, "ci": False, "preCommit": False, "testSkeleton": False,
             "migration": False}
_WATCHED_SUFFIXES = (".md", ".cff")
_WATCHED_NAMES = (".env.example", "__init__.py")


def docs_options(deep: bool = False, turned_off: list[str] | None = None) -> GenerateOptions:
    options = GenerateOptions.from_dict({**DOCS_ONLY, **{k: False for k in turned_off or []}, "deepDocs": deep})
    options.docs_only = True
    return options


def _watched(root: Path, ignored: list[Path]) -> dict[str, str]:
    """Hash of every file a docs update may write."""
    hashes = {}
    for path in iter_project_files(root, ignored, respect_gitignore=False):
        if path.suffix.lower() in _WATCHED_SUFFIXES or path.name in _WATCHED_NAMES:
            rel = path.relative_to(root).as_posix()
            if rel.split("/")[0] == "_refactor_report":
                continue
            hashes[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def project_name(root: Path, metadata: dict) -> str:
    try:
        name = (tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8")).get("project") or {}).get("name")
    except (OSError, tomllib.TOMLDecodeError):
        name = None
    if not name:
        original = metadata.get("project_root")
        name = Path(original).name if original else root.name
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(name)).strip("-.") or "project"


def original_project(root: Path) -> Path | None:
    """For a copy-mode result (<project>/structured_project), the original project."""
    from velora.restructure import OUTPUT_MARKER
    return root.parent if (root / OUTPUT_MARKER).exists() else None


def load_metadata(root: Path) -> dict:
    """Phase 1 facts (git remote, original name) from the run that made this project, if any."""
    from velora.pipeline import work_dir_for
    for folder in [root] + ([original] if (original := original_project(root)) else []):
        path = work_dir_for(str(folder), None) / PHASE1_METADATA_FILE
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8")).get("metadata", {}) or {}
            except (OSError, json.JSONDecodeError):
                return {}
    return {}


def detect_persona(root: Path, work_dir: Path | None = None) -> str:
    """The persona of an earlier Velora run on this project (Developer if unknown)."""
    from velora.common import PERSONAS
    report = root / "_refactor_report" / "README.md"
    if report.exists():
        match = re.search(r"Persona: ([^)]+)\)", report.read_text(encoding="utf-8", errors="replace"))
        if match and match.group(1) in PERSONAS:
            return match.group(1)
    from velora.pipeline import list_runs, load_plan, work_dir_for
    work_dir = work_dir or work_dir_for(str(root), None)
    for run in reversed(list_runs(work_dir)):
        if run.get("persona") in PERSONAS:
            return run["persona"]
        if run.get("planId") and run.get("status") == "applied":
            try:
                persona = load_plan(work_dir, run["planId"])["options"]["persona"]
            except (ValueError, KeyError, OSError):
                continue
            if persona in PERSONAS:
                return persona
    return "Developer"


def _work_dir_of(project_path, *args, work_dir=None, **kwargs) -> Path:
    from velora.pipeline import work_dir_for
    return Path(work_dir).resolve() if work_dir else work_dir_for(str(Path(project_path).expanduser().resolve()), None)


@locked(_work_dir_of)
def update_docs(project_path: str, emit=None, offline: bool = False, deep: bool = False,
                persona: str | None = None, turned_off: list[str] | None = None,
                prose: dict | None = None, work_dir: str | None = None) -> dict:
    """Rebuilds Velora's docs in `project_path` (in place). Returns what changed, the files
    kept because someone else wrote them, the docs check and the AI usage."""
    from velora.analysis import analyze_project
    from velora.docs_writer import DocsProse
    from velora.documentation import write_docs
    from velora.pipeline import (
        PipelineError,
        _progress,
        _stamp,
        _update_run,
        work_dir_for,
    )
    from velora.verify import find_project_python
    from velora.verify.docs import check_docs

    emit = emit or (lambda entry: None)
    root = Path(project_path).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"project folder not found: {root}")
    if prose is None and not offline and not llm.is_configured():
        raise PipelineError(3, 4, "No AI model is configured. Set a Google API key, or update the docs offline.")
    docs_prose = DocsProse.model_validate(prose) if prose is not None else None
    work = Path(work_dir).resolve() if work_dir else work_dir_for(str(root), None)
    work.mkdir(parents=True, exist_ok=True)
    llm.reset_usage(None)

    run_id = f"d{_stamp()}"
    run_dir = work / "runs" / run_id
    ignored = [work, root / "structured_project"]
    if not any(p.suffix == ".py" for p in iter_project_files(root, ignored)):
        raise ValueError(f"{root} has no Python files to document")
    before = _watched(root, ignored)
    backup = run_dir / "before"
    for rel in before:          # cheap: only docs and __init__.py files
        target = backup / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, target)

    metadata = load_metadata(root)
    name = project_name(root, metadata)
    persona = persona or detect_persona(root, work)
    python, source = find_project_python(root)
    context = GenerationContext(project_name=name, persona=persona,
                                project_python=None if source.startswith("Velora") else python)
    _progress(emit, 3, "Running", "Updating the docs from the code...")
    try:
        generated, agent = write_docs(root, context, docs_options(deep, turned_off), offline, docs_prose,
                                      metadata, name)
    except BaseException:
        _restore(root, backup, before, _watched(root, ignored))
        shutil.rmtree(run_dir, ignore_errors=True)
        raise

    after = _watched(root, ignored)
    created = sorted(set(after) - set(before))
    updated = sorted(rel for rel in before if rel in after and after[rel] != before[rel])
    for rel in set(before) - set(updated):          # keep backups of changed files only
        (backup / rel).unlink(missing_ok=True)
    kept = [g["path"] for g in generated if g["status"] == "kept"
            and ("not written by Velora" in g.get("detail", "") or "edited" in g.get("detail", ""))] + agent.kept
    findings = check_docs(root, analyze_project(root, ignored)).findings
    problems = [{"path": f.path, "code": f.code, "message": f.message} for f in findings]
    usage = llm.usage.as_dict()
    run = {"runId": run_id, "mode": DOCS_RUN_MODE, "created": datetime.now().isoformat(timespec="seconds"),
           "projectRoot": str(root), "outputPath": str(root), "status": "applied", "persona": persona,
           "files": {"created": created, "updated": updated,
                     "written": {rel: after[rel] for rel in created + updated}}}
    if created or updated:
        _update_run(work, run)
    else:
        shutil.rmtree(run_dir, ignore_errors=True)
    source_text = ("your prose" if docs_prose else "AI prose" if agent.prose else "templates")
    summary = (f"Docs updated: {len(created)} created, {len(updated)} updated, "
               f"{len(after) - len(created) - len(updated)} unchanged ({source_text}).")
    print(summary)
    for problem in problems:
        print(f"⚠️ {problem['message']}")
    _progress(emit, 3, "Success" if not problems else "Warning",
              summary + (f" Docs check: {len(problems)} problem(s)." if problems else " Docs check passed."))
    return {"runId": run_id if created or updated else None, "projectPath": str(root), "persona": persona,
            "created": created, "updated": updated, "kept": kept, "docsCheck": {"problems": problems},
            "deep": bool(deep and agent.deep_docs is not None), "usage": usage, "offline": offline}


def _restore(root: Path, backup: Path, before: dict[str, str], now: dict[str, str],
             written: dict[str, str] | None = None) -> list[str]:
    """Puts back the backed-up files and removes new ones. With `written` (the hashes
    Velora wrote), files edited since are left alone and returned."""
    skipped = []
    for rel, digest in now.items():
        if written is not None and rel in written and digest != written[rel]:
            skipped.append(rel)
            continue
        saved = backup / rel
        if saved.exists():
            shutil.copy2(saved, root / rel)
        elif rel not in before:
            (root / rel).unlink(missing_ok=True)
            _prune(root, (root / rel).parent)
    return skipped


def _prune(root: Path, folder: Path) -> None:
    while folder != root and root in folder.parents:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def undo_docs(work_dir: Path, run: dict) -> str:
    root = Path(run["projectRoot"])
    files = run.get("files", {})
    written = files.get("written", {})
    current = {rel: hashlib.sha256((root / rel).read_bytes()).hexdigest()
               for rel in written if (root / rel).exists()}
    backup = Path(work_dir) / "runs" / run["runId"] / "before"
    before = {rel: "" for rel in files.get("updated", [])}
    skipped = _restore(root, backup, before, current, written)
    restored = len(current) - len(skipped)
    detail = f"Restored {restored} doc file(s)"
    if skipped:
        detail += f"; left {len(skipped)} you edited since: {', '.join(skipped[:5])}"
    return detail + "."
