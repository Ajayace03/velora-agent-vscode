# -----------------------------------------------------------------------------
# Phase 2: Execution & Refactoring
# -----------------------------------------------------------------------------
# Restructures the project based on an AI-generated file mapping: discovers files,
# validates the AI plan, rewrites imports with LibCST, and writes the result to
# the output folder. The user's original files are never modified.
# -----------------------------------------------------------------------------
import argparse
import json
import posixpath
import re
import shutil
import sys
from pathlib import Path

from velora import llm
from velora.generate import detect_dependencies, requirements_text
from velora.verify.runtime import find_project_python
from velora.analysis import analyze_project
from velora.health import format_report as format_health
from velora.health import health_report
from velora.ai_planner import ai_plan as plan_with_ai
from velora.planner import data_path_warnings, offline_plan, prepare_layout
from velora.common import without_keywords
from velora.common import (
    AGENT_VERSION, PHASE1_METADATA_FILE, add_location_args,
    module_names_for_existing, resolve_locations,
)


# The import rewriter lives in velora.rewrite; re-exported here for compatibility.
from velora.rewrite import (  # noqa: E402
    ImportRefactorTransformer, RewriteReport, build_module_mapping, rewrite_project_copy,
)


# -----------------------------------------------------------------------------
# 3. AI Interaction, File Operations, and Reporting
# -----------------------------------------------------------------------------
def generate_ai_structure(analysis, persona: str, project_root: Path, metadata: dict) -> dict:
    """Plans the structure with one compact AI call (groups -> folders); see ai_planner.
    Falls back to the offline plan if the call fails or would exceed the token budget."""
    layout = prepare_layout(analysis, persona, project_root)
    plan, notes = plan_with_ai(analysis, layout, metadata)
    for note in notes:
        print(f"ℹ️ {note}")
    return {**plan.as_dict(), "notes": list(notes)}   # shown on the review screen

def validate_file_mapping(file_mapping: dict, discovered_files: list, output_root: Path):
    """
    Makes the AI's mapping safe to apply. Every discovered file ends up exactly once,
    inside output_root:
    - destinations that are absolute or escape output_root (e.g. '../x') are rejected;
    - source paths the AI invented are dropped;
    - files the AI left out, or whose destination is already taken, keep their
      original relative path (or go under '_unmapped/' if that is taken too).

    Returns (clean_mapping, notes), or (None, notes) if the mapping cannot be applied.
    """
    root = output_root.resolve()
    clean = {}
    taken = {}  # lower-cased destination -> source (Windows/macOS paths are case-insensitive)
    notes = []

    def safe_destination(dst):
        dst = str(dst).replace("\\", "/").strip()
        if not dst or dst.startswith("/") or re.match(r"^[A-Za-z]:", dst):
            return None
        rel = posixpath.normpath(dst)          # keeps the case typed (resolve() would use the case on disk)
        if rel in (".", "..") or rel.startswith("../"):
            return None
        try:
            (root / rel).resolve().relative_to(root)   # and no escape through a link
        except ValueError:
            return None
        return rel

    def claim(src, dst):
        if dst.lower() in taken:
            return False
        taken[dst.lower()] = src
        clean[src] = dst
        return True

    discovered = set(discovered_files)
    for src, dst in file_mapping.items():
        src = src.replace("\\", "/")
        if src not in discovered:
            notes.append(f"Ignoring a file the AI plan made up: {src}")
            continue
        safe = safe_destination(dst)
        if safe is not None and without_keywords(safe) != safe:
            notes.append(f"'{safe}' uses a Python keyword as a name, so it could not be imported; "
                         f"using '{without_keywords(safe)}'.")
            safe = without_keywords(safe)
        if safe is None:
            notes.append(f"Rejected unsafe destination '{dst}' for {src}; keeping its original path.")
        elif not claim(src, safe):
            notes.append(f"'{safe}' is already used by {taken[safe.lower()]}; keeping {src} at its original path.")

    for src in discovered_files:
        if src in clean:
            continue
        if src not in file_mapping:
            notes.append(f"The AI plan left out {src}; keeping its original path.")
        if not (claim(src, src) or claim(src, f"_unmapped/{src}")):
            notes.append(f"Cannot place {src}: both its original path and _unmapped/{src} are taken.")
            return None, notes

    # A destination cannot be a file and a folder at the same time.
    folders = {parent.as_posix().lower() for dst in clean.values() for parent in Path(dst).parents}
    clashes = [dst for dst in clean.values() if dst.lower() in folders]
    if clashes:
        notes.append(f"These destinations are also used as folders: {', '.join(clashes)}")
        return None, notes

    return clean, notes


def generate_requirements(target_root: Path, original_project_root: Path) -> str:
    """
    Makes sure the restructured project has a requirements.txt. An existing file is
    never overwritten (it may pin versions): keep the one in the new structure, else
    copy the original project's, else generate one from the code's imports (locally;
    versions come from the project's own .venv/venv/env when there is one).
    Returns "kept", "copied", "generated" or "missing" (no third-party imports).
    """
    target_root = Path(target_root)
    target = target_root / "requirements.txt"
    if target.exists():
        print("👉 Keeping the project's requirements.txt.")
        return "kept"
    original = Path(original_project_root) / "requirements.txt"
    if original.exists() and original.resolve() != target.resolve():
        shutil.copyfile(original, target)
        print("👉 Copied the original project's requirements.txt.")
        return "copied"
    python, source = find_project_python(Path(original_project_root))
    project_python = None if python == sys.executable and source.startswith("Velora") else python
    deps = detect_dependencies(analyze_project(target_root), project_python)
    if not deps.runtime:
        print("ℹ️ The code imports no third-party packages; no requirements.txt needed.")
        return "missing"
    target.write_text(requirements_text(deps), encoding="utf-8")
    pinned = " with versions from the project's environment" if deps.pinned_from else ""
    print(f"✅ requirements.txt generated from the code's imports ({len(deps.runtime)} package(s){pinned}).")
    return "generated"


def clean_requirements(req_file: Path):
    """
    Cleans the generated requirements.txt: drops blank and comment lines, strips
    whitespace, and removes duplicates (package names compared case-insensitively,
    as pip does). The first entry for each package wins.
    """
    req_file = Path(req_file)
    if not req_file.exists():
        print(f"⚠️ No requirements.txt found at {req_file}")
        return

    cleaned = []
    seen = set()
    for line in req_file.read_text(encoding="utf-8", errors="replace").splitlines():
        requirement = re.sub(r"\s+", "", line.split(" #", 1)[0])
        if not requirement or requirement.startswith("#"):
            continue
        name = re.split(r"[<>=!~;\[@]", requirement, 1)[0].lower().replace("_", "-")
        if name not in seen:
            seen.add(name)
            cleaned.append(requirement)

    req_file.write_text("\n".join(cleaned) + "\n", encoding="utf-8")
    print(f"✅ Cleaned requirements.txt saved ({len(cleaned)} packages)")

def save_refactor_report(output_root: Path, mapping: dict, persona: str):
    """Saves JSON and Markdown reports of the refactoring."""
    report_dir = output_root / "_refactor_report"
    report_dir.mkdir(exist_ok=True)

    # Save JSON mapping
    (report_dir / "mapping.json").write_text(json.dumps(mapping, indent=2), encoding="utf-8")

    # Save Markdown summary
    md_content = [f"# Refactoring Report (Persona: {persona})\n\n## File Placement Reasons\n"]
    for dest, reason in mapping.get("placement_reasons", {}).items():
        md_content.append(f"- **{dest}**: {reason}\n")
    (report_dir / "README.md").write_text("".join(md_content), encoding="utf-8")
    
    print(f"📑 Refactor report saved to {report_dir}")

# -----------------------------------------------------------------------------
# Main Execution
# -----------------------------------------------------------------------------

OUTPUT_MARKER = ".velora-output"


def prepare_output_folder(output_root: Path, project_root: Path) -> bool:
    """Empties output_root for a fresh run, refusing to delete anything that is not
    an earlier Velora output (or an empty folder). Returns False if it is unsafe."""
    output_root = output_root.resolve()
    project_root = project_root.resolve()
    if output_root == project_root or output_root in project_root.parents:
        print(f"❌ The output folder {output_root} would contain the project itself; choose another one.")
        return False
    if output_root.exists():
        if not output_root.is_dir():
            print(f"❌ {output_root} exists and is not a folder.")
            return False
        if any(output_root.iterdir()) and not (output_root / OUTPUT_MARKER).exists():
            print(f"❌ {output_root} already exists and was not created by Velora; "
                  "move or rename it, then run again.")
            return False
        print(f"⚠️ Replacing the previous Velora output in {output_root}.")
        shutil.rmtree(output_root)
    output_root.mkdir(parents=True)
    (output_root / OUTPUT_MARKER).write_text(
        "Created by Velora. This folder is replaced on the next run.\n", encoding="utf-8")
    return True


def plan_phase2(work_dir: Path, output_root: Path, offline: bool = False,
                result_out: dict | None = None) -> dict | None:
    """
    Analyses the project and builds a validated plan (nothing is written).

    Reads Phase 1's metadata from work_dir. Returns the plan dict ({"file_mapping",
    "placement_reasons", "groups", "warnings", ...}) or None on failure. result_out
    receives the project root, persona, health before, gitignored count, internal
    module names and plan notes.
    """
    if not offline and not llm.is_configured():
        print("❌ No AI model is configured. Set a Google API key, or run in offline mode.")
        return None

    work_dir = Path(work_dir)
    output_root = Path(output_root).resolve()
    metadata_file = work_dir / PHASE1_METADATA_FILE
    if not metadata_file.exists():
        print(f"❌ Phase 1 output not found at {metadata_file}. Please run Phase 1 first.")
        return None
    try:
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))["metadata"]
        project_root = Path(metadata["project_root"]).resolve()
        persona = metadata.get("persona", "Developer")
    except (json.JSONDecodeError, KeyError) as e:
        print(f"❌ Failed to read or parse Phase 1 metadata: {e}")
        return None

    print(f"🤖 Velora Refactoring Engine v{AGENT_VERSION} ({'offline' if offline else 'AI'} planning)")
    print(f"Project: {project_root} ({persona})")

    print("\nStep 1: Scanning and analyzing the project (locally)...")
    ignored = [work_dir, output_root]
    analysis = analyze_project(project_root, ignored)
    inventory = analysis.inventory
    if not inventory.files:
        print("❌ No files found in the project root to refactor.")
        return None
    before = health_report(analysis)
    print(f"   {len(inventory.files)} files, {len(analysis.modules)} Python modules, "
          f"frameworks: {', '.join(analysis.frameworks) or 'none'}")
    if inventory.gitignored:
        print(f"   {len(inventory.gitignored)} file(s) matched by .gitignore are not restructured "
              f"(e.g. {', '.join(inventory.gitignored[:3])}).")
    print("   " + format_health(before).replace("\n", "\n   "))
    info = {
        "project_root": str(project_root), "persona": persona, "health_before": before,
        "gitignored": len(inventory.gitignored),
        "internal_names": sorted({n.split(".")[0] for p in analysis.modules for n in module_names_for_existing(p)}),
    }

    if offline:
        print("\nStep 2: Planning the new structure with persona rules and import-graph grouping...")
        plan = offline_plan(analysis, persona, project_root).as_dict()
    else:
        print("\nStep 2: Planning the new structure (rules and grouping locally, one compact AI call)...")
        plan = generate_ai_structure(analysis, persona, project_root, metadata)
        if not plan:
            return None
    for group in plan.get("groups", []):
        print(f"   group {group['id']} '{group['label']}': {len(group['modules'])} module(s)")

    invalid_plan_file = work_dir / "phase2_invalid_plan.json"
    mapping = plan.get("file_mapping")
    if not isinstance(mapping, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                 for k, v in mapping.items()):
        print("❌ The AI plan has no usable file mapping.")
        invalid_plan_file.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        return None

    file_mapping, notes = validate_file_mapping(mapping, inventory.paths(), output_root)
    for note in notes:
        print(f"⚠️ {note}")
    if file_mapping is None:
        print("❌ The plan cannot be applied safely.")
        invalid_plan_file.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        return None
    plan["file_mapping"] = file_mapping
    plan["warnings"] = data_path_warnings(file_mapping, analysis)
    plan["notes"] = plan.get("notes", []) + notes   # planner notes first, then validation
    info["plan_warnings"] = plan["warnings"]
    info["notes"] = notes
    if result_out is not None:
        result_out.update(info)
    moving = sum(1 for s, d in file_mapping.items() if s != d)
    print(f"✅ Plan ready: {moving} of {len(file_mapping)} file(s) move.")
    return plan


def _prune_empty_dirs(root: Path, folders: set[Path]) -> None:
    """Removes now-empty folders left behind by moves (never root itself)."""
    for folder in sorted(folders, key=lambda f: len(f.parts), reverse=True):
        current = folder
        while current != root and root in current.parents:
            try:
                current.rmdir()  # only succeeds when empty
            except OSError:
                break
            current = current.parent


def apply_phase2(project_root: Path, work_dir: Path, output_root: Path, plan: dict, persona: str,
                 in_place: bool = False, originals_dir: Path | None = None) -> dict:
    """
    Applies a validated plan. Files are copied to a temporary folder, rewritten there
    (imports, data paths, notebooks, configs), then written out:
    - copy mode: into output_root (a fresh Velora output folder);
    - in place (git-branch mode): sources are removed and destinations written in the
      project itself; the caller commits or rolls back with git.
    Originals of rewritten files are saved in originals_dir (for diffs). Raises on failure.
    """
    project_root = Path(project_root).resolve()
    work_dir = Path(work_dir)
    file_mapping: dict[str, str] = plan["file_mapping"]
    target_root = project_root if in_place else Path(output_root).resolve()

    temp = work_dir / "temp_project_for_refactor"
    if temp.exists():
        shutil.rmtree(temp)
    for rel in file_mapping:
        copy = temp / rel
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(project_root / rel, copy)

    print("\n--- Applying Changes ---")
    print("Step A: Rewriting imports, data-file paths, notebooks and config files...")
    report = rewrite_project_copy(temp, file_mapping)
    print(f"   Rewrote {len(report.python_files)} Python file(s), {len(report.notebooks)} notebook(s), "
          f"{len(report.config_files)} config file(s), {len(report.data_paths)} data-file path(s).")
    for line in report.data_paths:
        print(f"   path: {line}")
    for warning in report.warnings:
        print(f"⚠️ {warning}")

    if originals_dir is not None:
        for rel in report.changed_files:
            saved = Path(originals_dir) / rel
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(project_root / rel, saved)

    print("Step B: Writing the new structure" + (" in place..." if in_place else f" to {target_root}..."))
    moved_from: set[Path] = set()
    if in_place:
        for src, dst in file_mapping.items():
            if src != dst:
                (project_root / src).unlink()
                moved_from.add((project_root / src).parent)
    for src, dst in file_mapping.items():
        destination = target_root / dst
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(temp / src, destination)
    if in_place:
        _prune_empty_dirs(project_root, moved_from)
    shutil.rmtree(temp, ignore_errors=True)

    print("Step C: Checking requirements.txt...")
    requirements = generate_requirements(target_root, project_root)
    if requirements == "generated":
        clean_requirements(target_root / "requirements.txt")

    print("Step D: Saving the refactor report...")
    report_root = work_dir / "last_run" if in_place else target_root
    report_root.mkdir(parents=True, exist_ok=True)
    save_refactor_report(report_root, plan, persona)

    changed = set(report.changed_files)
    changes = [{"from": s, "to": d, "rewritten": s in changed,
                "original": str(Path(originals_dir) / s) if originals_dir and s in changed else None}
               for s, d in sorted(file_mapping.items())]
    return {"rewrites": report.as_dict(), "dataPaths": report.data_paths, "changes": changes,
            "requirements": requirements}


def execute_phase2(work_dir: Path, output_root: Path, auto_confirm: bool = False,
                   offline: bool = False, result_out: dict | None = None) -> bool:
    """
    Plans and applies in copy mode (kept for the CLI phase scripts and tests).
    Returns True on success (or if the user declines), False on failure.
    """
    info: dict = {}
    plan = plan_phase2(work_dir, output_root, offline, info)
    if result_out is not None:
        result_out.update(info)
    if plan is None:
        return False
    if auto_confirm:
        print("\nAuto-confirming to apply the structure.")
    elif input("\nDo you want to apply this structure? (y/n): ").strip().lower() != 'y':
        print("Operation aborted by user.")
        return True  # Aborting is a successful exit, not a failure.
    project_root = Path(info["project_root"])
    output_root = Path(output_root).resolve()
    if not prepare_output_folder(output_root, project_root):
        return False
    try:
        applied = apply_phase2(project_root, work_dir, output_root, plan, info["persona"])
    except Exception:
        shutil.rmtree(output_root, ignore_errors=True)  # never leave a half-written output
        raise
    if result_out is not None:
        result_out["applied"] = applied
    print(f"\n✅ Phase 2 complete! Your newly structured project is ready at: {output_root}")
    return True


def main():
    """Handles command-line execution for standalone use (run Phase 1 first)."""
    parser = argparse.ArgumentParser(description="Velora Phase 2: Execution & Refactoring")
    add_location_args(parser)
    args = parser.parse_args()
    _, work_dir, output_root = resolve_locations(args)
    # When run directly, we always want user confirmation for safety.
    if not execute_phase2(work_dir, output_root, auto_confirm=False):
        sys.exit(1)


if __name__ == "__main__":
    main()