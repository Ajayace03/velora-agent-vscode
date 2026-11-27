"""`velora sync`: place new files in a project Velora has already restructured.

Files Velora placed before (and everything inside the existing packages and folders)
stay where they are. Only new files that are out of place move:

- tests, notebooks, data files and saved models go to the persona's folder for them;
- a new loose module goes next to the modules it imports (or that import it), else to
  the code root; a runnable script goes to scripts/ or experiments/ when the persona
  uses one; a new package goes under src/ (src layout).

Imports and data paths are rewritten, the result is verified against the project as it
was (only new problems count, broken imports are repaired) and the change can be undone:
in a clean git repository it is one commit on a new branch, otherwise the moved and
rewritten files are backed up in the work folder.
"""
from __future__ import annotations

import json
import shutil
import traceback
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath

from velora import gitops
from velora.analysis import ProjectAnalysis, analyze_project
from velora.common import PERSONAS, module_names_for_existing, write_source
from velora.runlock import locked
from velora.rules import (
    _relocate,
    adjust_for_frameworks,
    load_persona,
    package_name,
    top_package_dir,
)

SYNC_MODES = ("auto", "git", "inplace")
PLACED_KINDS = ("python", "test", "notebook", "data", "model_artifact")
_KIND_REASONS = {"test": "Tests, kept together.", "notebook": "Notebooks for exploration.",
                 "data": "Data files, separate from code.", "model_artifact": "Saved models and artifacts."}
_SKIP_TOP = {"_refactor_report", "structured_project"}


@dataclass
class SyncPlan:
    root: Path
    persona: str
    code_root: str
    placements: dict[str, str] = field(default_factory=dict)   # new file -> destination
    reasons: dict[str, str] = field(default_factory=dict)      # new file -> why there
    left: list[dict] = field(default_factory=list)             # new files that stay, and why
    known: int = 0                                             # files placed by earlier runs
    history: bool = False                                      # an earlier run's mapping was found
    note: str = ""                                             # why nothing can be placed

    def as_dict(self) -> dict:
        return {"projectPath": str(self.root), "persona": self.persona, "codeRoot": self.code_root,
                "placements": self.placements, "reasons": self.reasons, "left": self.left,
                "knownFiles": self.known, "history": self.history, "note": self.note}


# ---------------------------------------------------------------------------
# What is already placed
# ---------------------------------------------------------------------------
def known_files(root: Path, work_dir: Path) -> set[str] | None:
    """Files placed by earlier Velora runs on this folder (their new paths), or None
    when there is no record of one."""
    from velora.pipeline import list_runs
    known: set[str] = set()
    found = False
    report = root / "_refactor_report" / "mapping.json"      # copy mode: the report is in the result
    if report.exists():
        try:
            known |= set((json.loads(report.read_text(encoding="utf-8")).get("file_mapping") or {}).values())
            found = True
        except (OSError, json.JSONDecodeError, AttributeError):
            pass
    for run in list_runs(work_dir):                           # git mode and earlier syncs: the work folder
        if run.get("status") != "applied" or Path(run.get("outputPath", "")) != root:
            continue
        mapping = work_dir / "runs" / run["runId"] / "mapping.json"
        if mapping.exists():
            try:
                known |= set(json.loads(mapping.read_text(encoding="utf-8")).values())
                found = True
            except (OSError, json.JSONDecodeError):
                pass
    return known if found else None


def _code_root(root: Path, analysis: ProjectAnalysis, template: str) -> str:
    """The persona's code root as it exists on disk (src/<the one package>), else as planned."""
    if "{package}" in template:
        src = root / "src"
        packages = sorted(p.name for p in src.iterdir() if (p / "__init__.py").exists()) if src.is_dir() else []
        name = packages[0] if len(packages) == 1 else package_name(root, analysis)
        return template.format(package=name).strip("/")
    return template.strip("/")


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------
def plan_sync(root: Path, work_dir: Path, persona_name: str | None = None) -> SyncPlan:
    from velora.docs_update import detect_persona
    root = Path(root).resolve()
    persona_name = persona_name or detect_persona(root, work_dir)
    if persona_name not in PERSONAS:
        raise ValueError(f"persona must be one of: {', '.join(PERSONAS)}")
    analysis = analyze_project(root, [work_dir, root / "structured_project"])
    persona = adjust_for_frameworks(load_persona(persona_name), analysis.frameworks)
    code_root = _code_root(root, analysis, persona.code_root) if persona.code_root else ""
    entry_folder = {"scripts": "scripts", "experiments": "experiments"}.get(persona.entry_points)
    known = known_files(root, work_dir)
    plan = SyncPlan(root=root, persona=persona_name, code_root=code_root, known=len(known or ()),
                    history=known is not None)
    if known is None and not (code_root and (root / code_root).is_dir()):
        plan.note = ("Velora has not restructured this project yet (no earlier run and no "
                     f"{code_root or 'code'} folder): restructure it first, then sync new files.")
        return plan
    existing = {f.path.lower() for f in analysis.inventory.files}
    known_folders = {PurePosixPath(p).parent.as_posix() for p in known or ()}
    claimed: set[str] = set()

    def place(path: str, dest: str, reason: str) -> None:
        if dest == path:
            return
        if dest.lower() in existing or dest.lower() in claimed or (root / dest).exists():
            plan.left.append({"path": path, "why": f"{dest} already exists"})
            return
        claimed.add(dest.lower())
        plan.placements[path] = dest
        plan.reasons[path] = reason

    for entry in analysis.inventory.files:
        path, kind = entry.path, entry.kind
        parts = PurePosixPath(path).parts
        if kind not in PLACED_KINDS or parts[0] in _SKIP_TOP:
            continue
        if known is not None and path in known:
            continue
        if known is None and len(parts) > 1:      # no record of an earlier run: only loose root files
            continue
        if kind != "python":
            place(path, _relocate(path, kind, persona.folders.get(kind, "keep")), _KIND_REASONS[kind])
            continue
        top = top_package_dir(analysis, path)
        if top is not None:                        # inside a package
            if persona.existing_packages == "keep" or path.startswith("src/") or \
                    any(k.startswith(top + "/") for k in known or ()):
                continue
            place(path, f"src/{path}", "New package, moved under src/ (src layout).")
            continue
        folder = PurePosixPath(path).parent.as_posix()
        if not code_root:                          # the framework keeps modules where they are
            continue
        if folder != "." and (folder in known_folders or folder == entry_folder or
                              folder == code_root or folder.startswith(code_root + "/")):
            continue                               # already in a folder of the layout
        facts = analysis.modules.get(path)
        if entry_folder and facts and facts.is_entry_point and not analysis.importers(path):
            place(path, f"{entry_folder}/{PurePosixPath(path).name}", "Runnable script.")
            continue
        target, reason = _library_folder(path, analysis, code_root)
        place(path, f"{target}/{PurePosixPath(path).name}", reason)
    return plan


def _library_folder(path: str, analysis: ProjectAnalysis, code_root: str) -> tuple[str, str]:
    """The code folder holding most of the modules this one imports or is imported by."""
    neighbours = set(analysis.graph.successors(path)) | analysis.importers(path) if path in analysis.graph else set()
    folders = Counter(PurePosixPath(n).parent.as_posix() for n in neighbours if n.startswith(code_root + "/"))
    if folders:
        folder, _ = folders.most_common(1)[0]
        return folder, f"Next to the modules it works with ({folder})."
    return code_root, "Application code."


def validate_placements(plan: SyncPlan, edited: dict) -> dict[str, str]:
    """An edited set of placements: a subset of the plan's files, to new relative paths."""
    clean = {}
    for src, dst in edited.items():
        if src not in plan.placements:
            raise ValueError(f"{src} is not a new file Velora can place")
        dst = str(dst).replace("\\", "/").strip("/")
        if not dst or dst.startswith("/") or ".." in PurePosixPath(dst).parts or ":" in dst:
            raise ValueError(f"{dst!r} is not a path inside the project")
        if PurePosixPath(dst).suffix != PurePosixPath(src).suffix:
            raise ValueError(f"{src} -> {dst}: the file type would change")
        if dst != src and (plan.root / dst).exists():
            raise ValueError(f"{dst} already exists")
        if dst != src:
            clean[src] = dst
    if len(set(clean.values())) != len(clean):
        raise ValueError("two files would get the same path")
    return clean


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------
def _rewrite_set(analysis: ProjectAnalysis, placements: dict[str, str]) -> dict[str, str]:
    """The full mapping for the rewriter: every file that may mention a moved one, kept in
    place, plus the moves."""
    mapping = {f.path: f.path for f in analysis.inventory.files
               if f.path.endswith((".py", ".ipynb")) or f.kind in ("config", "ci", "root")}
    mapping.update(placements)
    return mapping


def _move_and_rewrite(root: Path, mapping: dict[str, str], temp: Path, originals: Path) -> dict:
    """Rewrites every mapped file in a temporary copy, then writes the changed files and the
    moves back. Originals of rewritten files are saved for undo."""
    from velora.restructure import _prune_empty_dirs
    from velora.rewrite import rewrite_project_copy
    if temp.exists():
        shutil.rmtree(temp)
    for rel in mapping:
        copy = temp / rel
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, copy)
    report = rewrite_project_copy(temp, mapping)
    changed = set(report.changed_files)
    for rel in changed:
        saved = originals / rel
        saved.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, saved)
    moved_from = set()
    for src, dst in mapping.items():
        if src != dst:
            (root / dst).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(temp / src, root / dst)
            (root / src).unlink()
            moved_from.add((root / src).parent)
        elif src in changed:
            shutil.copy2(temp / src, root / src)
    _prune_empty_dirs(root, moved_from)
    shutil.rmtree(temp, ignore_errors=True)
    return {"rewrites": report.as_dict(), "rewritten": sorted(changed), "warnings": report.warnings}


def restore_inplace(root: Path, run_dir: Path, placements: dict[str, str], rewritten: list[str],
                    repaired: dict[str, str]) -> None:
    """Undoes an in-place sync: moves files back and puts back rewritten and repaired ones."""
    from velora.restructure import _prune_empty_dirs
    for path, source in repaired.items():           # repaired files, by their new path
        write_source(root / path, source)
    moved_from = set()
    for src, dst in placements.items():
        if (root / dst).exists():
            (root / src).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(root / dst), str(root / src))
            moved_from.add((root / dst).parent)
    originals = run_dir / "originals"
    for rel in rewritten:
        saved = originals / rel
        if saved.exists():
            shutil.copy2(saved, root / rel)
    _prune_empty_dirs(root, moved_from)


def _work_dir_of(project_path, *args, work_dir=None, **kwargs) -> Path:
    from velora.pipeline import work_dir_for
    return Path(work_dir).resolve() if work_dir else work_dir_for(str(Path(project_path).expanduser().resolve()), None)


def _hashes(root: Path, paths) -> dict[str, str]:
    import hashlib
    return {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in sorted(set(paths)) if (root / p).is_file()}


@locked(_work_dir_of)
def apply_sync(project_path: str, emit=None, mode: str = "auto", persona: str | None = None,
               placements: dict | None = None, verify=None, offline: bool = True, dry_run: bool = False,
               work_dir: str | None = None) -> dict:
    """Plans (and unless dry_run, applies) a sync. Returns the plan, and after applying the
    run id, mode, verification and what was rewritten."""
    from velora import llm
    from velora.pipeline import (
        EXIT_CODE_PHASE_2_FAILED,
        PipelineError,
        _progress,
        _rollback_git,
        _stamp,
        _update_run,
        _verification_summary,
        work_dir_for,
    )
    from velora.verification import baseline, print_report, verify_result
    from velora.verify import VerifyOptions, find_project_python

    emit = emit or (lambda entry: None)
    if mode not in SYNC_MODES:
        raise ValueError(f"mode must be one of: {', '.join(SYNC_MODES)}")
    root = Path(project_path).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"project folder not found: {root}")
    work = Path(work_dir).resolve() if work_dir else work_dir_for(str(root), None)
    work.mkdir(parents=True, exist_ok=True)
    plan = plan_sync(root, work, persona)
    chosen = validate_placements(plan, placements) if placements is not None else dict(plan.placements)
    result = plan.as_dict()
    for line in (f"{src} -> {dst}  ({plan.reasons[src]})" for src, dst in chosen.items()):
        print(f"   {line}")
    for item in plan.left:
        print(f"   left: {item['path']} ({item['why']})")
    if dry_run or not chosen:
        message = (f"{len(chosen)} new file(s) to place." if chosen else plan.note or
                   "Nothing to place: every file is in the layout.")
        print(message)
        _progress(emit, 2, "Planned", message)
        return {**result, "applied": False}

    state = gitops.git_state(root)
    if mode == "git" and not state.clean:
        raise PipelineError(2, EXIT_CODE_PHASE_2_FAILED, f"Git-branch mode is not available: {state.reason}")
    use_git = mode == "git" or (mode == "auto" and state.clean)
    verify_options = verify if isinstance(verify, VerifyOptions) else VerifyOptions.from_dict(verify)
    if not offline and not llm.is_configured():
        offline = True                          # AI only helps choose ambiguous repairs
    llm.reset_usage(None)

    run_id = f"s{_stamp()}"
    run_dir = work / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    analysis = analyze_project(root, [work, root / "structured_project"])
    mapping = _rewrite_set(analysis, chosen)
    internal = sorted({n.split(".")[0] for p in analysis.modules for n in module_names_for_existing(p)})
    python, python_source = find_project_python(root, verify_options.python)
    scratch = run_dir / "verify"
    ignored = [work, root / "structured_project"]
    _progress(emit, 4, "Running", "Checking the project before the sync (baseline)...")
    before = None
    try:
        before = baseline(root, verify_options, scratch, ignored, python)
        (run_dir / "baseline.json").write_text(json.dumps({
            "options": verify_options.as_dict(), "python": python, "pythonSource": python_source,
            "checks": [r.as_dict() for r in before]}, indent=1), encoding="utf-8")
    except Exception as e:  # noqa: BLE001 - verification must never stop a run
        traceback.print_exc()
        print(f"⚠️ Could not check the project first, so the result will not be verified: {e}")
    (run_dir / "mapping.json").write_text(json.dumps(mapping, indent=1), encoding="utf-8")

    run = {"runId": run_id, "mode": "sync", "syncMode": "git" if use_git else "inplace",
           "created": datetime.now().isoformat(timespec="seconds"), "projectRoot": str(root),
           "outputPath": str(root), "status": "applying", "persona": plan.persona, "placements": chosen,
           "internalNames": internal}
    if use_git:
        run.update({"branch": f"velora/sync-{run_id[1:16]}", "originalBranch": state.branch})
        gitops.create_branch(root, run["branch"])
    _update_run(work, run)
    applied: dict = {}
    repaired: dict[str, str] = {}
    verification: dict = {}
    try:
        _progress(emit, 2, "Running", f"Placing {len(chosen)} new file(s)...")
        applied = _move_and_rewrite(root, mapping, work / "temp_sync", run_dir / "originals")
        run["rewritten"] = applied["rewritten"]
        _update_run(work, run)
        if before is None:
            verification = {"passed": None, "error": "the project could not be checked before the sync"}
        else:
            _progress(emit, 4, "Running", "Verifying the result...")
            report, _, backups = verify_result(root, before, mapping, verify_options, scratch, ignored,
                                                     internal, python, offline)
            repaired = backups
            report["python"] = {"path": python, "source": python_source}
            verification = report
            print_report(report)
            (run_dir / "verification.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        if repaired:
            (run_dir / "repaired.json").write_text(json.dumps(repaired), encoding="utf-8")
        if use_git:
            run["commit"] = gitops.commit_all(root, (
                f"Place {len(chosen)} new file(s) with Velora sync\n\n"
                + "".join(f"{src} -> {dst}\n" for src, dst in sorted(chosen.items()))
                + f"\nVelora run {run_id}."))
    except BaseException:
        if use_git:
            _rollback_git(root, run)
        elif applied:
            restore_inplace(root, run_dir, chosen, applied.get("rewritten", []), repaired)
        run["status"] = "failed"
        _update_run(work, run)
        raise
    run["status"] = "applied"
    run["verification"] = _verification_summary(verification)
    if not use_git:     # what the files look like now, so undo can tell if you edited them since
        run["after"] = _hashes(root, list(chosen.values()) + [p for p in applied.get("rewritten", []) if p not in chosen]
                               + list(repaired))
    _update_run(work, run)
    where = f"branch {run['branch']} (commit {run['commit'][:8]})" if use_git else "in place (backed up for undo)"
    _progress(emit, 0, "Complete", f"Placed {len(chosen)} new file(s), {where}.")
    return {**result, "placements": chosen, "applied": True, "runId": run_id, "mode": run["syncMode"],
            "branch": run.get("branch"), "originalBranch": run.get("originalBranch"), "commit": run.get("commit"),
            "rewrites": applied.get("rewrites", {}), "rewritten": applied.get("rewritten", []),
            "warnings": applied.get("warnings", []), "verification": verification,
            "usage": llm.usage.as_dict()}


def undo_sync(work_dir: Path, run: dict) -> str:
    root = Path(run["projectRoot"])
    after = run.get("after") or {}
    edited = sorted(p for p, digest in _hashes(root, after).items() if digest != after[p])
    edited += sorted(p for p in after if not (root / p).exists())
    if edited:
        raise ValueError(f"These files changed after the sync: {', '.join(edited[:5])}"
                         f"{' and more' if len(edited) > 5 else ''}. Undoing would lose those changes; move the "
                         "files back by hand, or put the changes aside and undo again.")
    run_dir = Path(work_dir) / "runs" / run["runId"]
    repaired_file = run_dir / "repaired.json"
    repaired = json.loads(repaired_file.read_text(encoding="utf-8")) if repaired_file.exists() else {}
    restore_inplace(root, run_dir, run.get("placements", {}), run.get("rewritten", []), repaired)
    return f"Moved {len(run.get('placements', {}))} file(s) back and restored {len(run.get('rewritten', []))} rewritten file(s)."
