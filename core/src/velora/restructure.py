# -----------------------------------------------------------------------------
# Phase 2: Execution & Refactoring
# -----------------------------------------------------------------------------
# Restructures the project based on an AI-generated file mapping: discovers files,
# validates the AI plan, rewrites imports with LibCST, and writes the result to
# the output folder. The user's original files are never modified.
# -----------------------------------------------------------------------------
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import libcst as cst
from libcst.helpers import get_full_name_for_node
from pydantic import BaseModel, Field

from velora import llm
from velora.analysis import analyze_project
from velora.health import format_report as format_health
from velora.health import health_report
from velora.planner import data_path_warnings, offline_plan
from velora.common import (
    AGENT_VERSION, PHASE1_METADATA_FILE, add_location_args,
    import_package_parts, iter_project_files, module_name_for, module_names_for_existing,
    resolve_locations,
)


# Schema for the AI's answer. A list of moves rather than a path-keyed object:
# Gemini's structured output handles lists of objects reliably, arbitrary keys less so.
class FileMove(BaseModel):
    source: str = Field(description="Original file path, exactly as listed.")
    destination: str = Field(description="New path inside the restructured project.")
    reason: str = Field(default="", max_length=200, description="One short reason for the placement.")


class StructurePlan(BaseModel):
    moves: list[FileMove]

# -----------------------------------------------------------------------------
# 1. Enhanced File Discovery
# -----------------------------------------------------------------------------
def discover_and_categorize_files(root: Path, extra_ignored=()):
    """Discovers all project files (skipping VCS, venvs, caches and Velora's own
    folders) and categorizes them by type."""
    categories = {
        "Python": [".py"], "Notebook": [".ipynb"], "Data": [".csv", ".json", ".parquet", ".db", ".sqlite3"],
        "Config": [".yaml", ".yml", ".toml", ".ini", ".env", "requirements.txt"], "Web": [".html", ".css", ".js"],
        "Docs": [".md", ".rst"], "Container": ["Dockerfile"], "Tests": [], "Other": []
    }
    file_list = {}

    ext_map = {ext: key for key, ext_list in categories.items() for ext in ext_list}

    for p in iter_project_files(root, extra_ignored):
        rel_path = p.relative_to(root).as_posix()
        
        # Heuristic for test files
        if "test" in p.name.lower() and p.suffix == ".py":
            category = "Tests"
        elif p.name in categories["Container"]:
            category = "Container"
        else:
            category = ext_map.get(p.suffix, "Other")
        
        file_list.setdefault(category, []).append(rel_path)
        
    return file_list

# -----------------------------------------------------------------------------
# 2. LibCST Code Refactoring Engine (CRITICAL COMPONENT)
# -----------------------------------------------------------------------------
def build_module_mapping(file_mapping: dict) -> dict:
    """Map each internal module's old dotted name(s) to its new dotted name.

    New names follow the src layout (src/pkg/mod.py -> pkg.mod). Old modules under
    src/ are reachable by both `src.pkg.mod` and `pkg.mod`; a name that belongs to
    another module exactly (e.g. a root-level module) takes precedence.
    """
    exact, alternates = {}, {}
    for src, dst in file_mapping.items():
        new = module_name_for(dst)
        names = module_names_for_existing(src)
        if not new or not names:
            continue
        exact[names[0]] = new
        for alt in names[1:]:
            alternates.setdefault(alt, new)
    return {**alternates, **exact}


def _dotted_node(name: str):
    """Build the LibCST node for a dotted module name such as 'src.utils'."""
    parts = name.split(".")
    node = cst.Name(parts[0])
    for part in parts[1:]:
        node = cst.Attribute(value=node, attr=cst.Name(part))
    return node


class ImportRefactorTransformer(cst.CSTTransformer):
    """
    A LibCST transformer that rewrites a file's imports of other project modules after
    the files are moved. This is the core logic that prevents the restructured project
    from breaking.

    Handles absolute imports (`import utils`, `from utils import x`) and relative imports
    (`from .utils import x`). New absolute imports are rooted at the project root
    (e.g. `from src.utils import x`), so scripts run from the root as `python -m src.main`.
    Anything it cannot resolve confidently is left untouched and reported in `warnings`.
    """
    def __init__(self, current_file_rel_path: str, file_mapping: dict, module_mapping: dict):
        self.current_file_rel_path = current_file_rel_path
        self.module_mapping = module_mapping
        # The package containing a file is its directory (also true for __init__.py).
        self.old_package = current_file_rel_path.split("/")[:-1]
        # New imports are written in src-layout terms (src/ is not a package).
        self.new_package = import_package_parts(file_mapping[current_file_rel_path])
        self.warnings = []

    def _absolute_candidates(self, name: str):
        """Old dotted names an absolute import could refer to.

        Run from the project root, `import utils` finds the root-level `utils`; run as a
        script, it finds `utils` next to the script. Root-level wins when both exist.
        """
        candidates = [name]
        if self.old_package:
            candidates.append(".".join(self.old_package + [name]))
        return candidates

    # --- `import a`, `import a.b as c` ------------------------------------------------
    def leave_Import(self, original_node: cst.Import, updated_node: cst.Import) -> cst.Import:
        new_names = []
        changed = False
        for alias in updated_node.names:
            full = get_full_name_for_node(alias.name)
            new = next((self.module_mapping[c] for c in self._absolute_candidates(full)
                        if c in self.module_mapping), None)
            if new is None or new == full:
                new_names.append(alias)
                continue
            if alias.asname is None and "." in full:
                # `import a.b` binds the name `a`; no single rewrite keeps that binding.
                self.warnings.append(f"left `import {full}` unchanged (now {new}); update it by hand")
                new_names.append(alias)
                continue
            asname = alias.asname or cst.AsName(name=cst.Name(full))
            new_names.append(alias.with_changes(name=_dotted_node(new), asname=asname))
            changed = True
        return updated_node.with_changes(names=new_names) if changed else updated_node

    # --- `from a import b`, `from .a import b` ----------------------------------------
    def leave_ImportFrom(self, original_node: cst.ImportFrom, updated_node: cst.ImportFrom) -> cst.ImportFrom:
        module = get_full_name_for_node(updated_node.module) if updated_node.module else ""
        is_relative = bool(updated_node.relative)

        if is_relative:
            level = len(updated_node.relative)
            if level - 1 > len(self.old_package):
                return updated_node  # Points above the project root; leave it alone.
            base_parts = self.old_package[:len(self.old_package) - (level - 1)]
            if module:
                base_parts = base_parts + module.split(".")
            old_bases = [".".join(base_parts)]
        else:
            old_bases = self._absolute_candidates(module)

        resolved = None
        for base in old_bases:
            resolved = self._resolve_from(base, updated_node.names)
            if resolved:
                break
        if not resolved:
            return updated_node  # External library or unresolvable: leave as is.

        new_from, new_names = resolved
        if not new_from:
            self.warnings.append(
                f"left `{cst.Module([]).code_for_node(original_node)}` unchanged; "
                "its target moved to the project root")
            return updated_node

        if is_relative:
            target = new_from.split(".")
            common = 0
            while (common < len(self.new_package) and common < len(target)
                   and self.new_package[common] == target[common]):
                common += 1
            if common > 0:
                rest = target[common:]
                return updated_node.with_changes(
                    relative=[cst.Dot() for _ in range(len(self.new_package) - common + 1)],
                    module=_dotted_node(".".join(rest)) if rest else None,
                    names=new_names,
                )
            # No shared package any more, so a relative import cannot express it.

        if not is_relative and new_from == module and new_names is updated_node.names:
            return updated_node
        return updated_node.with_changes(relative=[], module=_dotted_node(new_from), names=new_names)

    def _resolve_from(self, base: str, names):
        """Find where `from <base> import <names>` must point after the move.

        Returns (new_from_module, new_names) or None if `base` is not a project module.
        Each imported name may itself be a submodule (`from pkg import mod`).
        """
        if isinstance(names, cst.ImportStar):
            return (self.module_mapping[base], names) if base in self.module_mapping else None

        new_from = None
        new_names = []
        names_changed = False
        for alias in names:
            name = get_full_name_for_node(alias.name)
            submodule = f"{base}.{name}" if base else name
            if submodule in self.module_mapping:
                new_module = self.module_mapping[submodule]
                target_from, _, new_name = new_module.rpartition(".")
                asname = alias.asname
                if new_name != name and asname is None:
                    asname = cst.AsName(name=cst.Name(name))  # Keep the name the code uses.
                if new_name != name or asname is not alias.asname:
                    alias = alias.with_changes(name=cst.Name(new_name), asname=asname)
                    names_changed = True
            elif base in self.module_mapping:
                target_from = self.module_mapping[base]
            else:
                return None
            if new_from is None:
                new_from = target_from
            elif new_from != target_from:
                self.warnings.append(f"names imported from '{base}' now live in different modules; "
                                     "split that import by hand")
                return None
            new_names.append(alias)
        return new_from, (new_names if names_changed else names)


def refactor_imports_in_project(project_copy_root: Path, file_mapping: dict):
    """
    Iterates through all Python files in the temporary project copy and refactors their
    imports in-place before they are moved.
    """
    module_mapping = build_module_mapping(file_mapping)
    rewritten = 0
    for src_rel_path in file_mapping.keys():
        if not src_rel_path.endswith(".py"):
            continue

        file_abs_path = project_copy_root / src_rel_path
        try:
            source_code = file_abs_path.read_text(encoding="utf-8")
            tree = cst.parse_module(source_code)
            transformer = ImportRefactorTransformer(src_rel_path, file_mapping, module_mapping)
            modified_tree = tree.visit(transformer)
            if modified_tree.code != source_code:
                file_abs_path.write_text(modified_tree.code, encoding="utf-8")
                rewritten += 1
            for warning in transformer.warnings:
                print(f"⚠️ {src_rel_path}: {warning}")
        except Exception as e:
            print(f"⚠️ Could not parse or refactor {src_rel_path}: {e}")
    print(f"Rewrote imports in {rewritten} file(s).")

# -----------------------------------------------------------------------------
# 3. AI Interaction, File Operations, and Reporting
# -----------------------------------------------------------------------------
def generate_ai_structure(file_categories, persona):
    """Generates the AI prompt and calls the LLM to get the file mapping."""
    
    # --- NEW: More detailed and structured persona instructions ---
    persona_instructions = {
        "Developer": """
- **Primary Goal**: Create a maintainable, scalable application structure.
- **Source Code**: Place all application source code inside a `src/` directory. Inside `src/`, create sub-packages for different concerns (e.g., `api`, `core`, `utils`).
- **Testing**: Create a top-level `tests/` directory that mirrors the structure of `src/`.
- **Configuration**: Keep configuration files (`.toml`, `.yaml`, `.env`) at the project root.
- **Deployment**: Place `Dockerfile` and CI/CD files (e.g., `.github/workflows`) at the project root.
- **Documentation**: A `docs/` folder for detailed documentation and a primary `README.md` at the root.
""",
        "Data Scientist": """
- **Primary Goal**: Ensure reproducibility and clear separation between data, code, and experiments.
- **Data**: Create a `data/` directory with subfolders for different stages (e.g., `raw`, `processed`, `final`).
- **Notebooks**: Place all Jupyter notebooks for exploration and analysis in a top-level `notebooks/` directory.
- **Source Code**: Reusable Python code (for data processing, feature engineering, modeling) should go into a `src/` directory.
- **Scripts**: One-off scripts for training models or running pipelines should be in `scripts/`.
- **Models**: Saved/serialized models should be placed in a `models/` directory.
- **Reports**: Generated outputs like plots and summary files should go in `reports/`.
""",
        "Researcher": """
- **Primary Goal**: Organize work around experiments, data, and findings for publication.
- **Experiments**: Core runnable scripts should be in an `experiments/` or `scripts/` directory.
- **Source Code**: Place shared, reusable algorithms and utility functions in a `src/` directory.
- **Data**: A `data/` directory is essential, with subfolders for raw and processed data.
- **Results**: Store all outputs (plots, tables, figures) in a `results/` directory, perhaps with subfolders per experiment.
- **Documentation**: A `docs/` or `papers/` directory is crucial for notes, literature, and manuscript drafts.
""",
        "Student": """
- **Primary Goal**: Create a simple, clear, and easy-to-navigate structure. Avoid excessive complexity.
- **Source Code**: Place main scripts in a `src/` or `source/` folder. A single `main.py` or `app.py` at the root is also acceptable if the project is small.
- **Data/Assets**: All data files, images, or other assets should be in a single `data/` or `assets/` folder.
- **Simplicity**: Prefer a flatter structure. Avoid nesting directories more than one or two levels deep.
- **Clarity**: Use simple, self-explanatory folder names.
"""
    }

    prompt = f"""
You are an expert AI software architect tasked with refactoring a messy project. Your goal is to propose a clean, professional folder structure.

**User Persona:** {persona}
**Persona Guidance:** {persona_instructions.get(persona, persona_instructions['Developer'])}

**Project Files:**
```json
{json.dumps(file_categories, indent=2)}
```

**Your Task:**
Propose a move for every single file listed above: its original path (`source`), its new
path in the clean structure (`destination`), and one short `reason`. Do not omit any files.
"""
    try:
        plan = llm.complete(prompt, schema=StructurePlan, thinking="medium").parsed
        # The rest of the pipeline works with the source -> destination mapping.
        return {
            "file_mapping": {m.source: m.destination for m in plan.moves},
            "placement_reasons": {m.destination: m.reason for m in plan.moves if m.reason},
        }
    except Exception as e:
        print(f"❌ AI generation failed: {e}")
        return None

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
        try:
            rel = (root / dst).resolve().relative_to(root).as_posix()
        except ValueError:
            return None
        return None if rel == "." else rel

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


def generate_requirements(project_path: Path, original_project_root: Path):
    """
    Writes requirements.txt for the restructured project with pipreqs (based on the
    imports in the code). If pipreqs fails, keeps the original project's requirements.txt.
    """
    project_path = Path(project_path)
    target = project_path / "requirements.txt"
    try:
        # Run pipreqs through this interpreter: the agent's venv Scripts/bin folder is not
        # on PATH, so a bare "pipreqs" command is usually not found.
        # Output is captured so its log lines on stderr don't show up as agent errors.
        subprocess.run(
            [sys.executable, "-m", "pipreqs.pipreqs", str(project_path), "--force", "--encoding", "utf-8"],
            capture_output=True, text=True, check=True,
        )
        print("✅ requirements.txt generated using pipreqs")
        return
    except subprocess.CalledProcessError as e:
        details = (e.stderr or e.stdout or "").strip().splitlines()
        print(f"⚠️ pipreqs failed: {details[-1] if details else e}")
    except Exception as e:
        print(f"⚠️ pipreqs failed: {e}")

    original = Path(original_project_root) / "requirements.txt"
    if target.exists():
        print("👉 Keeping the requirements.txt that was moved into the new structure.")
    elif original.exists():
        shutil.copyfile(original, target)
        print("👉 Copied the original project's requirements.txt.")
    else:
        print("⚠️ No requirements.txt could be generated; add one by hand.")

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


def execute_phase2(work_dir: Path, output_root: Path, auto_confirm: bool = False,
                   offline: bool = False, result_out: dict | None = None) -> bool:
    """
    Executes the core logic of Phase 2.
    Reads Phase 1's metadata from work_dir and writes the restructured project to
    output_root. Returns True on success (or if the user declines), False on failure.

    Args:
        auto_confirm (bool): If True, bypasses the user confirmation prompt
                             and proceeds with the refactoring.
        offline (bool): Plan with persona rules and import-graph grouping; no AI calls.
        result_out (dict): Receives the health score before restructuring, plan
                           warnings, gitignored files and names for later checks.
    """
    if not offline and not llm.is_configured():
        print("❌ No AI model is configured. Set a Google API key, or run in offline mode.")
        return False

    work_dir = Path(work_dir)
    output_root = Path(output_root).resolve()
    metadata_file = work_dir / PHASE1_METADATA_FILE
    if not metadata_file.exists():
        print(f"❌ Phase 1 output not found at {metadata_file}. Please run Phase 1 first.")
        return False

    try:
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))["metadata"]
        project_root = Path(metadata["project_root"]).resolve()
        persona = metadata.get("persona", "Developer")
    except (json.JSONDecodeError, KeyError) as e:
        print(f"❌ Failed to read or parse Phase 1 metadata: {e}")
        return False

    print(f"🤖 Velora Refactoring Engine v{AGENT_VERSION} ({'offline' if offline else 'AI'} planning)")
    print(f"Loaded Phase 1 metadata for '{persona}' on project: {project_root}")

    print("\nStep 1: Scanning and analyzing the project (locally)...")
    ignored = [work_dir, output_root]
    analysis = analyze_project(project_root, ignored)
    inventory = analysis.inventory
    if not inventory.files:
        print("❌ No files found in the project root to refactor.")
        return False
    before = health_report(analysis)
    print(f"   {len(inventory.files)} files, {len(analysis.modules)} Python modules, "
          f"frameworks: {', '.join(analysis.frameworks) or 'none'}")
    if inventory.gitignored:
        print(f"   {len(inventory.gitignored)} file(s) matched by .gitignore are not restructured "
              f"(e.g. {', '.join(inventory.gitignored[:3])}).")
    print("   " + format_health(before).replace("\n", "\n   "))
    if result_out is not None:
        result_out.update({
            "health_before": before,
            "gitignored": len(inventory.gitignored),
            "internal_names": sorted({n.split(".")[0] for p in analysis.modules
                                      for n in module_names_for_existing(p)}),
        })

    if offline:
        print("\nStep 2: Planning the new structure with persona rules and import-graph grouping...")
        plan = offline_plan(analysis, persona, project_root)
        ai_plan = plan.as_dict()
        for group in plan.groups:
            print(f"   group {group.id} '{group.label}': {', '.join(group.names)}")
    else:
        print("\nStep 2: Asking AI architect for a new project structure...")
        file_categories = discover_and_categorize_files(project_root, ignored)
        ai_plan = generate_ai_structure(file_categories, persona)
        if not ai_plan:
            return False

    invalid_plan_file = work_dir / "phase2_invalid_plan.json"
    mapping = ai_plan.get("file_mapping")
    if not isinstance(mapping, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                 for k, v in mapping.items()):
        print("❌ The AI plan has no usable file mapping.")
        invalid_plan_file.write_text(json.dumps(ai_plan, indent=2), encoding="utf-8")
        return False
    print("✅ Plan ready.")

    discovered_files = inventory.paths()
    file_mapping, notes = validate_file_mapping(ai_plan["file_mapping"], discovered_files, output_root)
    for note in notes:
        print(f"⚠️ {note}")
    if file_mapping is None:
        print("❌ The AI plan cannot be applied safely.")
        invalid_plan_file.write_text(json.dumps(ai_plan, indent=2), encoding="utf-8")
        return False
    ai_plan["file_mapping"] = file_mapping
    ai_plan["warnings"] = data_path_warnings(file_mapping, analysis)
    for warning in ai_plan["warnings"]:
        print(f"⚠️ {warning}")
    if result_out is not None:
        result_out["plan_warnings"] = ai_plan["warnings"]

    print("\nProposed File Structure Changes:")
    for src, dst in file_mapping.items():
        print(f"  - {src}  ->  {dst}")

    if auto_confirm:
        print("\nAuto-confirming to apply the structure.")
    elif input("\nDo you want to apply this structure? (y/n): ").strip().lower() != 'y':
        print("Operation aborted by user.")
        return True  # Aborting is a successful exit, not a failure.

    # --- Start Refactoring Process ---
    if not prepare_output_folder(output_root, project_root):
        return False

    # Copy only the files being restructured (not gitignored data, venvs, caches...).
    temp_project_copy = work_dir / "temp_project_for_refactor"
    if temp_project_copy.exists():
        shutil.rmtree(temp_project_copy)
    for rel in file_mapping:
        target = temp_project_copy / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(project_root / rel, target)
    print(f"\nCreated temporary copy at '{temp_project_copy}' for safe refactoring.")

    print("\n--- Applying Changes ---")
    print("\nStep A (CRITICAL): Refactoring Python imports in the project copy...")
    refactor_imports_in_project(temp_project_copy, file_mapping)
    print("✅ Import refactoring complete.")

    print("\nStep B: Moving refactored files to the new structure...")
    for src_rel, dst_rel in file_mapping.items():
        src_abs = temp_project_copy / src_rel
        dst_abs = output_root / dst_rel
        if not src_abs.exists(): 
            print(f"⚠️ Source file not found in temp copy, skipping: {src_rel}")
            continue
        try:
            dst_abs.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src_abs), str(dst_abs))
        except Exception as e:
            print(f"❌ Error moving {src_rel} -> {dst_rel}: {e}")
    print("✅ File movement complete.")
    
    shutil.rmtree(temp_project_copy)
    print(f"Cleaned up temporary directory '{temp_project_copy}'.")

    print("\nStep C: Generating and cleaning requirements.txt for the new project...")
    generate_requirements(output_root, project_root)
    clean_requirements(output_root / "requirements.txt")

    print("\nStep D: Saving refactor report...")
    save_refactor_report(output_root, ai_plan, persona)

    print(f"\n✅ Phase 2 complete! Your newly structured project is ready at: {output_root}")
    return True  # Signal success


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