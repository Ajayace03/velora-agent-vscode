# -----------------------------------------------------------------------------
# Phase 3: Documentation & Verification
# -----------------------------------------------------------------------------
# Analyzes the restructured project, generates missing files and documentation,
# and runs smoke tests. Running the project's own scripts is opt-in.
# -----------------------------------------------------------------------------

import argparse
import ast
import json
import os
import re
import subprocess
import tempfile
import sys
from pathlib import Path

from velora import llm
from velora.common import GENERATED_MODULE_BYTES, parse_python, read_source, user_code_env
from velora.verify.runtime import copy_tree
from velora.facts import build_fact_sheet
from velora.generate.readme import (
    VELORA_FOOTER, ReadmeInputs, fallback_description, fallback_features, facts_for_prompt, render_project_readme,
)
from velora.generate import GenerateOptions, GenerationContext, fill_description, generate_project_files
from velora.generate.templates import EDITED, edited_since_velora, stamp, velora_owned
from velora.docs_writer import _purposes, mermaid_diagram
from velora.docs_writer import (
    DOCS_EXPECTED_OUTPUT, DOCS_THINKING, DocsContext, DocsProse, build_context, render_readme,
    render_workflow,
)
from velora.docs_writer import build_prompt as build_docs_prompt
from velora.providers.base import ProviderError
from velora.common import (
    AGENT_VERSION, PHASE1_METADATA_FILE, SOURCE_ROOTS, add_location_args, iter_project_files,
    module_name_for, resolve_locations,
)

REPORT_DIR_NAME = "_refactor_report"
# Written after the tree is drawn: left out so the tree is the same on every run.
_OWN_DOCS = {"README.md", "README.original.md", "PROJECT_WORKFLOW.md"}


def project_python_files(root: Path) -> list[Path]:
    return [p for p in iter_project_files(root) if p.suffix == ".py"]

# -----------------------------------------------------------------------------
# 1. AST-based Code Analysis & Dependency Graph Builder
# -----------------------------------------------------------------------------
class CodeAnalyzer:
    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.file_metadata = {}
        self.dependency_graph = {}
        self.entry_points = []
        self.all_classes = []
        self.all_functions = []

    def analyze_project(self) -> dict:
        """Comprehensive project analysis."""
        for py_file in project_python_files(self.project_root):
            rel_path = py_file.relative_to(self.project_root).as_posix()
            metadata = self._analyze_file(py_file, rel_path)
            self.file_metadata[rel_path] = metadata

            if metadata['entry_point']:
                self.entry_points.append(rel_path)
            self.all_classes.extend(metadata['classes'])
            self.all_functions.extend(metadata['functions'])

        self._build_dependency_graph()
        return self._generate_analysis_summary()

    def _analyze_file(self, file_path: Path, rel_path: str) -> dict:
        """Extract functions, classes, imports, docstrings from a file."""
        try:
            source = read_source(file_path)
            if len(source) > GENERATED_MODULE_BYTES:    # generated code: nothing to describe
                print(f"ℹ️ {rel_path} looks generated ({len(source) // 1_000_000} MB); not described in the docs.")
                return self._empty_metadata()
            tree = parse_python(source)                 # cached for big files
        except Exception as e:
            print(f"⚠️ Could not parse {rel_path}: {e}")
            return self._empty_metadata()

        package = rel_path.split('/')[:-1]
        imports = []
        classes = []
        functions = []
        docstring = ast.get_docstring(tree) or ""
        entry_point = False

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:  # Relative import: make it absolute from the file's package.
                    if node.level - 1 > len(package):
                        continue
                    base = package[:len(package) - (node.level - 1)]
                    module = ".".join(base + (node.module.split(".") if node.module else []))
                else:
                    module = node.module or ""
                if module:
                    imports.append(module)
                # `from pkg import mod` may import a submodule.
                imports.extend(f"{module}.{a.name}" if module else a.name for a in node.names if a.name != "*")
            elif isinstance(node, ast.ClassDef):
                classes.append({
                    'name': node.name,
                    'docstring': ast.get_docstring(node) or "",
                    'methods': [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
                })
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.append({
                    'name': node.name,
                    'docstring': ast.get_docstring(node) or "",
                    'args': [arg.arg for arg in node.args.args]
                })
            elif isinstance(node, ast.If) and self._is_main_guard(node):
                entry_point = True

        return {
            'imports': sorted(set(imports)),
            'classes': classes,
            'functions': functions,
            'docstring': docstring,
            'entry_point': entry_point,
            'role': self._classify_file_role(rel_path, classes, functions, entry_point)
        }

    def _is_main_guard(self, node: ast.If) -> bool:
        """Check if node is 'if __name__ == "__main__"'."""
        test = node.test
        return (isinstance(test, ast.Compare) and
                isinstance(test.left, ast.Name) and
                test.left.id == "__name__" and
                any(isinstance(c, ast.Constant) and c.value == "__main__" for c in test.comparators))

    def _classify_file_role(self, rel_path: str, classes: list, functions: list, entry_point: bool) -> str:
        """Heuristically classify file role."""
        path_lower = rel_path.lower()

        if 'test' in path_lower:
            return 'test'
        elif '__init__' in path_lower:
            return 'package_init'
        elif entry_point:
            return 'entry_point'
        elif 'main' in path_lower:
            return 'main_module'
        elif 'config' in path_lower or 'setting' in path_lower:
            return 'configuration'
        elif 'util' in path_lower or 'helper' in path_lower:
            return 'utility'
        elif classes and not functions:
            return 'class_definition'
        elif functions and not classes:
            return 'function_module'
        else:
            return 'mixed_module'

    def _build_dependency_graph(self):
        """Build internal dependency relationships (exact module-name matches)."""
        module_to_file = {}
        for file_path in self.file_metadata:
            name = module_name_for(file_path)
            if name:
                module_to_file[name] = file_path
        for file_path, metadata in self.file_metadata.items():
            deps = {module_to_file[imp] for imp in metadata['imports']
                    if imp in module_to_file and module_to_file[imp] != file_path}
            self.dependency_graph[file_path] = sorted(deps)

    def _generate_analysis_summary(self) -> dict:
        """Generate comprehensive analysis summary."""
        file_roles = {}
        for f, m in self.file_metadata.items():
            file_roles.setdefault(m['role'], []).append(f)
        return {
            'total_files': len(self.file_metadata),
            'entry_points': self.entry_points,
            'total_classes': len(self.all_classes),
            'total_functions': len(self.all_functions),
            'file_roles': file_roles,
            'dependency_graph': self.dependency_graph,
            'detailed_metadata': self.file_metadata
        }

    def _empty_metadata(self) -> dict:
        return {
            'imports': [], 'classes': [], 'functions': [],
            'docstring': '', 'entry_point': False, 'role': 'unknown'
        }


# -----------------------------------------------------------------------------
# 2. Missing File Generator
# -----------------------------------------------------------------------------
class MissingFileGenerator:
    def __init__(self, project_root: Path, analysis: dict, project_name: str, requirements: list[str]):
        self.project_root = project_root
        self.analysis = analysis
        self.project_name = project_name
        self.requirements = requirements

    def generate_missing_files(self):
        """Generate all missing essential files."""
        print("🔧 Generating missing core files...")

        self._generate_init_files()
        self._generate_gitignore()

        print("✅ Missing files generated.")

    def _generate_init_files(self):
        """Add a minimal __init__.py to every sub-folder with Python files, so it is a
        regular package. Deliberately no `from .x import *`: importing every module on
        package import causes side effects and circular imports."""
        folders = {p.parent for p in project_python_files(self.project_root)}
        for folder in sorted(folders):
            rel = folder.relative_to(self.project_root)
            if rel == Path('.') or rel.parts[0] == REPORT_DIR_NAME:
                continue  # The project root itself is not a package.
            if len(rel.parts) == 1 and rel.parts[0] in SOURCE_ROOTS:
                continue  # src/ holds packages but is not one (src layout).
            if not all(part.isidentifier() for part in rel.parts):
                continue  # Not importable anyway (e.g. 'my-scripts').
            init_path = folder / '__init__.py'
            if not init_path.exists():
                init_path.write_text(f'"""{folder.name} package."""\n', encoding='utf-8')
                print(f"Created: {init_path.relative_to(self.project_root).as_posix()}")

    def _generate_gitignore(self):
        """Generate .gitignore file."""
        gitignore_path = self.project_root / '.gitignore'
        if gitignore_path.exists():
            return

        content = '''# Python
__pycache__/
*.py[cod]
*$py.class
*.so
build/
dist/
*.egg-info/
.eggs/

# Virtual environments
.venv/
venv/
env/

# Environment variables and secrets
.env

# Tooling
.pytest_cache/
.mypy_cache/
.ipynb_checkpoints/

# IDE
.idea/
*.swp

# OS
.DS_Store
Thumbs.db

# Logs
*.log
'''
        gitignore_path.write_text(content, encoding='utf-8')
        print("Created: .gitignore")

# -----------------------------------------------------------------------------
# 3. AI-Powered Documentation Agent
# -----------------------------------------------------------------------------
class DocumentationAgent:
    """Writes README.md and PROJECT_WORKFLOW.md: templates filled with facts, plus one
    short AI call for prose (skipped offline or when it would exceed the token budget)."""

    def __init__(self, project_root: Path, analysis: dict, phase1_metadata: dict, project_name: str,
                 offline: bool = False, prose: DocsProse | None = None, deep: bool = False):
        self.project_root = project_root
        self.analysis = analysis
        self.phase1_metadata = phase1_metadata
        self.project_name = project_name
        self.offline = offline
        self.given_prose = prose      # written by the calling agent (MCP host mode): no AI call
        self.deep = deep              # velora.docs.depth = "deep": one more call for ARCHITECTURE.md
        self.deep_docs = None         # fact-checked DeepDocs, when the call ran
        self.prose: DocsProse | None = None
        self.kept: list[str] = []     # Velora docs left alone: written or edited by people

    LINKS = (("docs/reference/index.md", "API reference: every module, class and function, plus endpoints, "
                                         "commands and configuration when the project has them"),
             ("data/README.md", "the data files: columns, types, sizes and the code that uses them"),
             ("docs/DATA.md", "the data files: columns, types, sizes and the code that uses them"),
             ("notebooks/README.md", "an index of the notebooks and what they use"),
             ("docs/NOTEBOOKS.md", "an index of the notebooks and what they use"),
             ("models/README.md", "the model files and a model card to complete"),
             ("docs/MODELS.md", "the model files and a model card to complete"),
             ("MIGRATION.md", "where every moved file went, and the new import names"),
             ("CONTRIBUTING.md", "how to set up, check and propose changes"),
             ("CHANGELOG.md", "what changed, starting with the restructure"),
             ("CITATION.cff", "how to cite this work"),
             ("AGENTS.md", "layout, commands and conventions for contributors and AI assistants"),
             (".env.example", "the environment variables the code reads"),
             (".github/workflows/ci.yml", "continuous integration: lint, import contracts, tests"))

    def context(self) -> DocsContext:
        ctx = build_context(self.project_root, self.analysis, self.phase1_metadata, self.project_name,
                            self._run_instructions(), self._generate_tree_structure())
        ctx.links = [(name, what) for name, what in self.LINKS if (self.project_root / name).exists()]
        return ctx

    def generate_documentation(self):
        print("📝 Generating README and workflow documentation...")
        ctx = self.context()
        sheet = self._fact_sheet(ctx)
        if sheet is not None:
            ctx.facts = facts_for_prompt(sheet)
        prose = self.given_prose
        if prose is None and not self.offline:
            try:
                prose = llm.complete(build_docs_prompt(ctx), schema=DocsProse, thinking=DOCS_THINKING,
                                     expected_output=DOCS_EXPECTED_OUTPUT, step="Documentation").parsed
            except ProviderError as e:
                print(f"ℹ️ {e} Writing the documentation from templates.")
        self.prose = prose
        if self.deep and sheet is not None:
            self._deep_docs(ctx, sheet)
        self._write_readme(self._project_readme(ctx, prose, sheet))
        self._write_workflow_doc(render_workflow(ctx, prose))
        source = " (with your prose)." if self.given_prose else " (with AI prose)." if prose else " (from templates)."
        print("✅ Documentation generated" + source)

    def _deep_docs(self, ctx: DocsContext, sheet) -> None:
        if self.given_prose is not None or self.offline:
            print("ℹ️ Deep docs need an AI model; skipped (offline or host-agent mode).")
            return
        from velora.analysis import analyze_project
        from velora.generate import deepdocs
        from velora.generate.reference import REFERENCE_DIR, render_reference
        analysis = analyze_project(self.project_root)
        try:
            answer = llm.complete(deepdocs.build_prompt(sheet, analysis, ctx.name), schema=deepdocs.DeepDocs,
                                  thinking=deepdocs.DEEP_THINKING, expected_output=deepdocs.DEEP_EXPECTED_OUTPUT,
                                  step="Deep documentation").parsed
        except ProviderError as e:
            print(f"ℹ️ {e} Skipped the deep docs.")
            return
        checked = deepdocs.fact_check(answer, sheet, analysis)
        self.deep_docs = checked
        for note in checked.dropped:
            print(f"✂️ Removed (not in the code): {note}")
        target = self.project_root / deepdocs.ARCHITECTURE_DOC
        if why := velora_owned(target):
            print(f"👉 Kept {deepdocs.ARCHITECTURE_DOC} ({why}).")
            self.kept.append(deepdocs.ARCHITECTURE_DOC)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(stamp(deepdocs.architecture_page(checked, mermaid_diagram(ctx), ctx.name)),
                              encoding="utf-8", newline="\n")
            print(f"Created: {deepdocs.ARCHITECTURE_DOC} ({len(checked.dropped)} sentence(s) removed by the fact check)")
        reference = self.project_root / REFERENCE_DIR
        pages = sorted(reference.glob("*.md")) if reference.is_dir() else []
        if checked.module_summaries and pages and not any(velora_owned(p) for p in pages):
            for name, text in render_reference(sheet, checked.module_summaries).items():
                (reference / name).write_text(stamp(text), encoding="utf-8", newline="\n")
        improved = deepdocs.improve_package_docstrings(self.project_root, checked.folder_guides)
        if improved:
            print(f"Updated: {improved} package docstring(s) with the folder guides")
        ctx.links.insert(0, (deepdocs.ARCHITECTURE_DOC, "how the parts fit together (AI-written, fact-checked)"))

    def _fact_sheet(self, ctx: DocsContext):
        try:
            return build_fact_sheet(self.project_root, persona=ctx.persona)
        except Exception as e:  # noqa: BLE001 - the README falls back to the simple template
            print(f"ℹ️ Could not read the project's facts ({e}); writing a simpler README.")
            return None

    def _project_readme(self, ctx: DocsContext, prose: DocsProse | None, sheet) -> str:
        if sheet is None:
            return render_readme(ctx, prose)
        original = None
        for name in ('README.md', 'README.original.md'):   # README.md is Velora's own after an earlier run
            path = self.project_root / name
            if path.exists():
                text = path.read_text(encoding='utf-8', errors='replace')
                if VELORA_FOOTER not in text:
                    original = text
                    break
        description = prose.description.strip() if prose and prose.description.strip() else fallback_description(
            ctx.name, sheet)
        features = [f.strip() for f in (prose.features if prose else []) if f.strip()] or fallback_features(sheet)
        purposes = {folder: purpose for folder, purpose in _purposes(ctx, prose).items() if folder != "."}
        if self.deep_docs is not None:   # deeper folder guides, fact-checked
            purposes.update({f: g.split(". ")[0].rstrip(".") + "." for f, g in self.deep_docs.folder_guides.items()})
        remote = ((self.phase1_metadata.get('git_info') or {}).get('remote')
                  if isinstance(self.phase1_metadata.get('git_info'), dict) else None)
        return render_project_readme(ReadmeInputs(
            name=ctx.name, description=description, features=features, folder_purposes=purposes, tree=ctx.tree,
            links=ctx.links, sheet=sheet, root=self.project_root, remote=remote, original=original))

    def _run_instructions(self) -> str:
        commands = []
        if (self.project_root / 'pyproject.toml').exists() or (self.project_root / 'setup.py').exists():
            what = "the packages in src/ importable" if (self.project_root / 'src').is_dir() else "the project importable"
            commands.append(f"pip install -e .        # once: installs dependencies and makes {what}")
        for entry in self.analysis['entry_points'][:5]:
            module = module_name_for(entry)
            commands.append(f"python -m {module}" if module else f"python {entry}")
        return "\n".join(commands) or "# no entry points found: see PROJECT_WORKFLOW.md for the modules"

    def _generate_tree_structure(self, limit: int = 40) -> str:
        """Generate an indented tree of the project structure (first `limit` lines)."""
        lines = []
        shown_dirs = set()
        for path in iter_project_files(self.project_root):
            rel = path.relative_to(self.project_root)
            if rel.parts[0] == REPORT_DIR_NAME or rel.name.startswith('.velora') or rel.as_posix() in _OWN_DOCS:
                continue
            for depth in range(len(rel.parts) - 1):
                folder = rel.parts[:depth + 1]
                if folder not in shown_dirs:
                    shown_dirs.add(folder)
                    lines.append("  " * depth + folder[-1] + "/")
            lines.append("  " * (len(rel.parts) - 1) + rel.name)
            if len(lines) >= limit:
                lines.append("...")
                break
        return "\n".join(lines)

    def _write_readme(self, content: str):
        """Write README.md. A README someone else wrote is kept as README.original.md (or, when
        that exists already, left as it is); Velora's own README is refreshed unless edited."""
        readme_path = self.project_root / 'README.md'
        backup = self.project_root / 'README.original.md'
        if readme_path.exists():
            current = readme_path.read_text(encoding='utf-8', errors='replace')
            if VELORA_FOOTER not in current:
                if backup.exists():
                    print("👉 Kept README.md: it was not written by Velora (README.original.md already exists).")
                    self.kept.append("README.md")
                    return
                readme_path.replace(backup)
                print("Kept the project's existing README as README.original.md")
            elif edited_since_velora(current):
                print(f"👉 Kept README.md: {EDITED}.")
                self.kept.append("README.md")
                return
        readme_path.write_text(stamp(content), encoding='utf-8', newline='\n')
        print("Created: README.md")

    def _write_workflow_doc(self, content: str):
        """Write PROJECT_WORKFLOW.md (unless someone else wrote one)."""
        path = self.project_root / 'PROJECT_WORKFLOW.md'
        if path.exists():
            current = path.read_text(encoding='utf-8', errors='replace')
            if not current.startswith('# Project Workflow') or edited_since_velora(current):
                why = EDITED if current.startswith('# Project Workflow') else "not written by Velora"
                print(f"👉 Kept PROJECT_WORKFLOW.md ({why}).")
                self.kept.append("PROJECT_WORKFLOW.md")
                return
        path.write_text(stamp(content), encoding='utf-8', newline='\n')
        print("Created: PROJECT_WORKFLOW.md")

# -----------------------------------------------------------------------------
# 4. Smoke Test Suite
# -----------------------------------------------------------------------------
class SmokeTestSuite:
    def __init__(self, project_root: Path, analysis: dict, run_entry_points: bool = False):
        self.project_root = project_root
        self.analysis = analysis
        self.run_entry_points = run_entry_points

    def run_smoke_tests(self) -> tuple[bool, list[str]]:
        """Run basic smoke tests on the restructured project."""
        print("🧪 Running smoke tests...")

        issues = []
        issues.extend(self._test_syntax())
        if self.run_entry_points:
            issues.extend(self._test_entry_points())
        else:
            print("ℹ️ Skipped running the project's entry points. Turn on the "
                  "'Run Entry Points' setting to execute them (this runs your code).")
        issues.extend(self._test_required_files())

        success = len(issues) == 0
        print(f"{'✅' if success else '⚠️'} Smoke tests {'passed' if success else 'completed with issues'}")
        return success, issues

    def _test_syntax(self) -> list[str]:
        """Test that all Python files have valid syntax."""
        issues = []
        for py_file in project_python_files(self.project_root):
            try:
                source = read_source(py_file)
                if len(source) <= GENERATED_MODULE_BYTES:   # generated code: checked by verification
                    parse_python(source)
            except (SyntaxError, UnicodeDecodeError) as e:
                issues.append(f"Cannot parse {py_file.relative_to(self.project_root).as_posix()}: {e}")
        return issues

    def _test_entry_points(self) -> list[str]:
        """Run each entry point for up to 10 seconds and report failures. They run on a
        scratch copy (whatever they write never reaches the project or a git commit)
        and without Velora's API keys in their environment."""
        issues = []
        with tempfile.TemporaryDirectory(prefix="velora-entry-") as scratch:
            tree = Path(scratch) / "project"
            copy_tree(self.project_root, [p.relative_to(self.project_root).as_posix()
                                          for p in iter_project_files(self.project_root)], tree)
            for entry_point in self.analysis['entry_points']:
                issues += self._run_entry_point(tree, entry_point)
        return issues

    def _run_entry_point(self, tree: Path, entry_point: str) -> list[str]:
        issues = []
        # Imports are rooted at the project folder and at src/ (src layout), so run
        # entry points as modules from the root with src/ on the path — what
        # `pip install -e .` gives users.
        module = module_name_for(entry_point)
        command = [sys.executable, '-m', module] if module else [sys.executable, str(tree / entry_point)]
        env = user_code_env()
        src = tree / 'src'
        if src.is_dir():
            env['PYTHONPATH'] = os.pathsep.join(filter(None, [str(src), env.get('PYTHONPATH', '')]))
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=10,
                                    cwd=tree, stdin=subprocess.DEVNULL, env=env)
            if result.returncode != 0:
                last_error = (result.stderr.strip().splitlines() or [""])[-1]
                issues.append(f"Entry point {entry_point} failed with return code {result.returncode}: {last_error}")
        except subprocess.TimeoutExpired:
            print(f"ℹ️ {entry_point} was still running after 10 seconds; stopped it (not counted as a failure).")
        except Exception as e:
            issues.append(f"Could not execute {entry_point}: {e}")
        return issues

    def _test_required_files(self) -> list[str]:
        """Test that required files exist."""
        issues = [] if (self.project_root / 'README.md').exists() else ["Missing required file: README.md"]
        if not any((self.project_root / name).exists() for name in ('requirements.txt', 'pyproject.toml', 'setup.py')):
            issues.append("Missing a dependency file (requirements.txt or pyproject.toml)")
        return issues

# -----------------------------------------------------------------------------
# 5. Main Phase 3 Execution
# -----------------------------------------------------------------------------

def _project_name(phase1_metadata: dict, fallback: str) -> str:
    original = Path(phase1_metadata.get('project_root') or fallback).name
    name = re.sub(r'[^A-Za-z0-9._-]+', '-', original).strip('-.')
    return name or 'project'


def _read_requirements(project_root: Path) -> list[str]:
    req_file = project_root / 'requirements.txt'
    if not req_file.exists():
        return []
    lines = req_file.read_text(encoding='utf-8', errors='replace').splitlines()
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith(('#', '-'))]


def write_docs(root: Path, context: GenerationContext, generate: GenerateOptions | None, offline: bool,
               prose: DocsProse | None, phase1_metadata: dict, project_name: str,
               analysis: dict | None = None) -> tuple[list[dict], "DocumentationAgent"]:
    """The generated project files and the docs (README, PROJECT_WORKFLOW.md, reference, data
    docs...). Shared by a full run and `velora docs` (which turns off the non-docs files)."""
    analysis = analysis or CodeAnalyzer(root).analyze_project()
    if not context.project_name:
        context.project_name = project_name
    git_info = phase1_metadata.get("git_info")
    if not context.remote and isinstance(git_info, dict):
        context.remote = git_info.get("remote")
    generated, _ = generate_project_files(root, context, generate)
    docs = DocumentationAgent(root, analysis, phase1_metadata, project_name, offline, prose,
                              deep=bool(generate and generate.deep_docs))
    docs.generate_documentation()
    if any(g["path"] == "pyproject.toml" and g["status"] == "created" for g in generated):
        fill_description(root, docs.prose.description if docs.prose else None)
    return generated, docs


def execute_phase3(work_dir: Path, output_root: Path, run_entry_points: bool = False,
                   issues_out: list[str] | None = None, offline: bool = False,
                   generation: GenerationContext | None = None, generate: GenerateOptions | None = None,
                   generated_out: list[dict] | None = None, prose: DocsProse | None = None) -> bool:
    """
    Executes the core logic of Phase 3 on the restructured project in output_root.
    Returns True if documentation was generated; smoke-test issues are printed and
    appended to issues_out (they do not count as a failure). Offline, documentation
    comes from templates.
    """
    print(f"🚀 Velora Phase 3: Documentation & Verification v{AGENT_VERSION}")

    if not offline and not llm.is_configured():
        print("❌ No AI model is configured. Set a Google API key, or run in offline mode.")
        return False

    output_root = Path(output_root)
    if not output_root.exists():
        print(f"❌ Phase 2 output not found at {output_root}. Please run Phase 2 first.")
        return False

    phase1_metadata = {}
    metadata_file = Path(work_dir) / PHASE1_METADATA_FILE
    if metadata_file.exists():
        try:
            phase1_metadata = json.loads(metadata_file.read_text(encoding="utf-8")).get("metadata", {})
        except Exception as e:
            print(f"⚠️ Could not load Phase 1 metadata: {e}")
    project_name = _project_name(phase1_metadata, str(output_root))

    print(f"📁 Analyzing structured project at: {output_root}")

    # Step 1: Comprehensive code analysis
    analysis = CodeAnalyzer(output_root).analyze_project()
    print("📊 Analysis complete:")
    print(f"   - {analysis['total_files']} Python files analyzed")
    print(f"   - {len(analysis['entry_points'])} entry points found")
    print(f"   - {analysis['total_classes']} classes, {analysis['total_functions']} functions")

    # Step 2: Generate missing files: packages, .gitignore, then the templated project
    # files (pyproject.toml, CI, pre-commit, .env.example, AGENTS.md, MIGRATION.md, tests)
    MissingFileGenerator(output_root, analysis, project_name, _read_requirements(output_root)).generate_missing_files()
    context = generation or GenerationContext(project_name=project_name)
    generated, _ = write_docs(output_root, context, generate, offline, prose, phase1_metadata, project_name, analysis)
    if generated_out is not None:
        generated_out.extend(generated)

    # Step 4: Run smoke tests
    success, issues = SmokeTestSuite(output_root, analysis, run_entry_points).run_smoke_tests()
    if issues:
        print("\n⚠️ Issues detected:")
        for issue in issues:
            print(f"   - {issue}")
    if issues_out is not None:
        issues_out.extend(issues)

    # Step 5: Final summary
    print(f"\n✅ Phase 3 complete{'' if success else ' (with smoke-test issues, see above)'}.")
    print(f"📁 Enhanced project available at: {output_root.resolve()}")
    return True


def main():
    """Handles command-line execution for standalone use (run Phases 1 and 2 first)."""
    parser = argparse.ArgumentParser(description="Velora Phase 3: Documentation & Verification")
    add_location_args(parser)
    parser.add_argument("--run-entry-points", action="store_true",
                        help="Also run the project's entry points as a smoke test (executes its code).")
    args = parser.parse_args()
    _, work_dir, output_root = resolve_locations(args)
    if not execute_phase3(work_dir, output_root, args.run_entry_points):
        sys.exit(1)


if __name__ == "__main__":
    main()
