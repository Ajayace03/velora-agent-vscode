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
import sys
from pathlib import Path

from velora import llm
from velora.common import (
    AGENT_VERSION, PHASE1_METADATA_FILE, SOURCE_ROOTS, add_location_args, iter_project_files,
    module_name_for, resolve_locations,
)

# The AI prompts get a compact project summary capped at this many characters, so
# large projects do not exceed the model's input limits.
MAX_PROMPT_ANALYSIS_CHARS = 40_000
REPORT_DIR_NAME = "_refactor_report"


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
            tree = ast.parse(file_path.read_text(encoding='utf-8'))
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


def _first_line(text: str, limit: int = 160) -> str:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line[:limit]


def compact_analysis(analysis: dict, max_chars: int = MAX_PROMPT_ANALYSIS_CHARS) -> str:
    """A JSON summary of the analysis for AI prompts, trimmed to fit within max_chars.

    Keeps file roles, one-line docstrings and class/function names, and drops detail
    (functions, then dependencies, classes, docstrings, then whole files) until it fits.
    """
    files = {}
    for path, meta in analysis['detailed_metadata'].items():
        files[path] = {
            'role': meta['role'],
            'doc': _first_line(meta['docstring']),
            'classes': [c['name'] for c in meta['classes']][:20],
            'functions': [f['name'] for f in meta['functions'] if not f['name'].startswith('_')][:25],
            'depends_on': analysis['dependency_graph'].get(path, [])[:10],
        }
    summary = {
        'total_python_files': analysis['total_files'],
        'entry_points': analysis['entry_points'],
        'total_classes': analysis['total_classes'],
        'total_functions': analysis['total_functions'],
        'files': files,
    }

    def render():
        return json.dumps(summary, indent=1)

    for field in ('functions', 'depends_on', 'classes', 'doc'):
        if len(render()) <= max_chars:
            break
        for info in files.values():
            info.pop(field, None)

    paths = list(files)
    while len(render()) > max_chars and paths:
        # Drop files from the end, keeping entry points as long as possible.
        victim = next((p for p in reversed(paths) if p not in analysis['entry_points']), paths[-1])
        paths.remove(victim)
        files.pop(victim)
        summary['omitted_files'] = analysis['total_files'] - len(files)
    return render()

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
        self._generate_main_file()
        self._generate_gitignore()
        self._generate_setup_py()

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

    def _generate_main_file(self):
        """Generate main.py if no clear entry point exists."""
        if self.analysis['entry_points']:
            return  # Already has entry points

        main_path = self.project_root / 'main.py'
        if main_path.exists():
            return

        content = '''"""Main application entry point.

This file was auto-generated. Modify as needed for your application.
"""


def main():
    """Main application function."""
    print("Hello from your restructured project!")
    print("This is an auto-generated main file.")

    # TODO: Add your main application logic here


if __name__ == "__main__":
    main()
'''
        main_path.write_text(content, encoding='utf-8')
        print("Created: main.py")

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

    def _generate_setup_py(self):
        """Generate a basic setup.py listing the project's requirements."""
        setup_path = self.project_root / 'setup.py'
        if setup_path.exists():
            return

        requirements = "".join(f"        {req!r},\n" for req in self.requirements)
        src = self.project_root / 'src'
        if src.is_dir():
            # src layout: packages and top-level modules live in src/.
            modules = sorted(p.stem for p in src.glob('*.py') if p.stem.isidentifier())
            layout = '    package_dir={"": "src"},\n    packages=find_packages("src"),\n'
            if modules:
                layout += f"    py_modules={modules!r},\n"
        else:
            layout = '    packages=find_packages(),\n'
        content = f'''"""Setup script for {self.project_name}. Install with: pip install -e ."""

from setuptools import setup, find_packages

setup(
    name={self.project_name!r},
    version="1.0.0",
    description="Auto-generated setup for restructured project",
{layout}    python_requires=">=3.9",
    install_requires=[
{requirements}    ],
)
'''
        setup_path.write_text(content, encoding='utf-8')
        print("Created: setup.py")

# -----------------------------------------------------------------------------
# 3. AI-Powered Documentation Agent
# -----------------------------------------------------------------------------
class DocumentationAgent:
    def __init__(self, project_root: Path, analysis: dict, phase1_metadata: dict, project_name: str,
                 offline: bool = False):
        self.project_root = project_root
        self.analysis = analysis
        self.phase1_metadata = phase1_metadata
        self.project_name = project_name
        self.offline = offline
        self.analysis_for_prompt = compact_analysis(analysis)

    def generate_documentation(self):
        """Generate comprehensive project documentation (from templates when offline)."""
        print("📝 Generating professional README and documentation...")
        if self.offline:
            self._write_readme(self._fallback_readme())
            self._write_workflow_doc(self._fallback_workflow())
        else:
            self._write_readme(self._generate_readme())
            self._write_workflow_doc(self._generate_workflow_doc())
        print("✅ Documentation generated.")

    def _run_instructions(self) -> str:
        commands = []
        if (self.project_root / 'src').is_dir():
            commands.append("pip install -e .        # once: makes the packages in src/ importable")
        for entry in self.analysis['entry_points'][:5]:
            module = module_name_for(entry)
            commands.append(f"python -m {module}" if module else f"python {entry}")
        return "\n".join(commands) or "python main.py"

    def _generate_readme(self) -> str:
        """Generate professional README using AI."""
        prompt = f"""
Generate a professional, comprehensive README.md for this Python project, named "{self.project_name}".

**Project Analysis (summary):**
{self.analysis_for_prompt}

**User Context:**
- Persona: {self.phase1_metadata.get('persona', 'Developer')}
- Pain Points: {self.phase1_metadata.get('pain_points', {})}
- Use Cases: {self.phase1_metadata.get('use_cases', [])}

**How to run it:** imports are rooted at the project folder, so entry points are run
from the project folder as modules:
{self._run_instructions()}

Create a README that includes:
1. Project title and description
2. Features and capabilities (inferred from code analysis)
3. Installation instructions (pip install -r requirements.txt)
4. Usage examples (use the run commands above exactly)
5. Project structure overview
6. Contributing guidelines
7. License information

Make it professional, clear, and tailored to the user's persona and project type.
Output only the README content in Markdown format.
"""
        try:
            return llm.complete(prompt, thinking="low").text.strip()
        except Exception as e:
            print(f"❌ AI README generation failed: {e}")
            return self._fallback_readme()

    def _generate_workflow_doc(self) -> str:
        """Generate project workflow documentation."""
        prompt = f"""
Create a detailed PROJECT_WORKFLOW.md document explaining how this Python project works.

**Project Analysis (summary):**
{self.analysis_for_prompt}

**How to run it:** from the project folder,
{self._run_instructions()}

Include:
1. Project architecture overview
2. File organization and responsibilities
3. Data flow and dependencies
4. Entry points and how to run the project
5. Key classes and functions
6. Development workflow
7. Testing approach

Make it technical but accessible for developers joining the project.
Output only the workflow document in Markdown format.
"""
        try:
            return llm.complete(prompt, thinking="low").text.strip()
        except Exception as e:
            print(f"❌ Workflow generation failed: {e}")
            return self._fallback_workflow()

    def _fallback_readme(self) -> str:
        """Fallback README template."""
        return f'''# {self.project_name}

## Description
This project was automatically restructured and documented using Velora AI Agent.

## Installation
```bash
pip install -r requirements.txt
```

## Usage
Run from the project folder:
```bash
{self._run_instructions()}
```

## Project Structure
```
{self._generate_tree_structure()}
```

## Contributing
Contributions are welcome! Please follow standard Python conventions.
'''

    def _fallback_workflow(self) -> str:
        """Fallback workflow documentation."""
        entry_points = "\n".join(f"- {ep}" for ep in self.analysis['entry_points']) or "- main.py"
        return f'''# Project Workflow

## Overview
This document describes the workflow and architecture of the project.

## Entry Points
{entry_points}

Run them from the project folder:
```bash
{self._run_instructions()}
```

## Development Workflow
1. Make changes to source files
2. Run tests (if available)
3. Update documentation as needed
4. Commit and push changes

## Dependencies
See requirements.txt for project dependencies.
'''

    def _generate_tree_structure(self, limit: int = 40) -> str:
        """Generate an indented tree of the project structure (first `limit` lines)."""
        lines = []
        shown_dirs = set()
        for path in iter_project_files(self.project_root):
            rel = path.relative_to(self.project_root)
            if rel.parts[0] == REPORT_DIR_NAME or rel.name.startswith('.velora'):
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
        """Write README.md, keeping any existing one as README.original.md."""
        readme_path = self.project_root / 'README.md'
        backup = self.project_root / 'README.original.md'
        if readme_path.exists() and not backup.exists():
            readme_path.replace(backup)
            print("Kept the project's existing README as README.original.md")
        readme_path.write_text(content, encoding='utf-8')
        print("Created: README.md")

    def _write_workflow_doc(self, content: str):
        """Write PROJECT_WORKFLOW.md file."""
        (self.project_root / 'PROJECT_WORKFLOW.md').write_text(content, encoding='utf-8')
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
                ast.parse(py_file.read_text(encoding='utf-8'))
            except (SyntaxError, UnicodeDecodeError) as e:
                issues.append(f"Cannot parse {py_file.relative_to(self.project_root).as_posix()}: {e}")
        return issues

    def _test_entry_points(self) -> list[str]:
        """Run each entry point for up to 10 seconds and report failures."""
        issues = []
        for entry_point in self.analysis['entry_points']:
            # Imports are rooted at the project folder and at src/ (src layout), so run
            # entry points as modules from the root with src/ on the path — what
            # `pip install -e .` gives users.
            module = module_name_for(entry_point)
            command = [sys.executable, '-m', module] if module else [sys.executable, str(self.project_root / entry_point)]
            env = dict(os.environ)
            src = self.project_root / 'src'
            if src.is_dir():
                env['PYTHONPATH'] = os.pathsep.join(filter(None, [str(src), env.get('PYTHONPATH', '')]))
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=10,
                                        cwd=self.project_root, stdin=subprocess.DEVNULL, env=env)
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
        return [f"Missing required file: {name}" for name in ('README.md', 'requirements.txt')
                if not (self.project_root / name).exists()]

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


def execute_phase3(work_dir: Path, output_root: Path, run_entry_points: bool = False,
                   issues_out: list[str] | None = None, offline: bool = False) -> bool:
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

    # Step 2: Generate missing files
    MissingFileGenerator(output_root, analysis, project_name, _read_requirements(output_root)).generate_missing_files()

    # Step 3: Generate comprehensive documentation
    DocumentationAgent(output_root, analysis, phase1_metadata, project_name, offline).generate_documentation()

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
