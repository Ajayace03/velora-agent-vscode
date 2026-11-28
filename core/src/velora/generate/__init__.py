"""Stage 11, Generate: project files from templates (no AI).

pyproject.toml (PEP 621, ruff, pytest and import-linter config), a GitHub Actions CI
workflow, a pre-commit config, .env.example, AGENTS.md, a smoke-test skeleton and
MIGRATION.md. Existing files are never overwritten: each one is reported as created,
kept (already there) or skipped (turned off or not applicable).
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from velora.analysis import analyze_project
from velora.generate import templates
from velora.generate.deps import Dependencies, detect_dependencies, read_requirements
from velora.facts import build_fact_sheet
from velora.generate.facts import ProjectFacts, build_facts, python_version
from velora.generate.reference import REFERENCE_DIR, render_reference, write_package_docstrings
from velora.generate.datadocs import render_data_docs
from velora.generate import projectdocs
from velora.generate.readme import license_name

__all__ = ["GenerateOptions", "GenerationContext", "generate_project_files", "detect_dependencies",
           "ci_checks_for", "fill_description"]


@dataclass
class GenerateOptions:
    pyproject: bool = True
    import_contract: bool = True     # import-linter layers in pyproject.toml
    ci: bool = True                  # .github/workflows/ci.yml
    pre_commit: bool = True
    env_example: bool = True
    agents_md: bool = True
    test_skeleton: bool = True
    migration: bool = True
    reference: bool = True           # docs/reference/: API, endpoints, CLI, configuration
    package_docstrings: bool = True  # describe each package in the __init__.py Velora created
    data_docs: bool = True           # data dictionary, notebook index, model card
    project_docs: bool = True        # CHANGELOG.md, CONTRIBUTING.md, CITATION.cff (research)
    deep_docs: bool = False          # one more AI call: docs/ARCHITECTURE.md, folder guides, module summaries
    docs_only: bool = False          # Update Docs: build, CI and test files are not its job (set by docs_update)

    _KEYS = {"pyproject": "pyproject", "importContract": "import_contract", "ci": "ci", "preCommit": "pre_commit",
             "envExample": "env_example", "agentsMd": "agents_md", "testSkeleton": "test_skeleton",
             "migration": "migration", "reference": "reference", "packageDocstrings": "package_docstrings",
             "dataDocs": "data_docs", "projectDocs": "project_docs", "deepDocs": "deep_docs"}

    @classmethod
    def from_dict(cls, data: dict | None) -> "GenerateOptions":
        data = data or {}
        unknown = set(data) - set(cls._KEYS) - set(cls._KEYS.values())
        if unknown:
            raise ValueError(f"unknown generate option(s): {', '.join(sorted(unknown))}")
        values = {}
        for key, attr in cls._KEYS.items():
            for name in (key, attr):
                if name in data:
                    values[attr] = bool(data[name])
        return cls(**values)

    def as_dict(self) -> dict:
        return {key: getattr(self, attr) for key, attr in self._KEYS.items()}


@dataclass
class GenerationContext:
    """What the run knows besides the files on disk."""
    project_name: str
    persona: str = "Developer"
    original_root: Path | None = None
    project_python: str | None = None        # the project's interpreter (versions, Python version)
    file_mapping: dict = field(default_factory=dict)
    module_mapping: dict = field(default_factory=dict)
    reasons: dict = field(default_factory=dict)
    data_paths: list[str] = field(default_factory=list)
    mode: str | None = None
    branch: str | None = None
    original_branch: str | None = None
    remote: str | None = None                # git remote of the original project (badges, CITATION.cff)


def distribution_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-._")
    return re.sub(r"[-_.]+", "-", cleaned).lower() or "project"


def _has_packaging(root: Path) -> str | None:
    for name in ("pyproject.toml", "setup.py", "setup.cfg"):
        if (root / name).exists():
            return name
    return None


def _workflows(root: Path) -> list[Path]:
    folder = root / ".github" / "workflows"
    return sorted(folder.glob("*.y*ml")) if folder.is_dir() else []


def _record(results: list[dict], path: str, status: str, detail: str = "") -> None:
    results.append({"path": path, "status": status, "detail": detail})
    icon = {"created": "✅ Created", "kept": "👉 Kept", "skipped": "ℹ️ Skipped"}[status]
    print(f"{icon}: {path}" + (f" ({detail})" if detail else ""))


def _write(root: Path, rel: str, text: str, results: list[dict]) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    _record(results, rel, "created")


def ci_checks_for(facts: ProjectFacts, contract: bool) -> list[templates.Check]:
    return templates.ci_checks(facts, contract)


def _importable_packages(facts: ProjectFacts, root: Path) -> list[str]:
    """Packages (and subpackages) whose __init__ imports nothing outside the project,
    so a smoke test of them passes without the project's dependencies."""
    base = root / facts.code_root if facts.code_root else root
    internal = set(facts.packages) | set(facts.modules)
    names = []
    for package in facts.packages:
        for name in [package] + facts.subpackages.get(package, []):
            init = base.joinpath(*name.split(".")) / "__init__.py"
            try:
                text = init.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            tops = re.findall(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", text, flags=re.M)
            modules = {(a or b).split(".")[0] for a, b in tops if (a or b) and not (a or b).startswith(".")}
            if all(m in internal or m in sys.stdlib_module_names for m in modules):
                names.append(name)
    return names


def generate_project_files(root: Path, context: GenerationContext,
                           options: GenerateOptions | None = None) -> tuple[list[dict], ProjectFacts]:
    """Writes the generated files into `root` (the restructured project)."""
    options = options or GenerateOptions()
    root = Path(root)
    print("🧩 Generating project files (templates, no AI)...")
    analysis = analyze_project(root)
    python = context.project_python
    deps = detect_dependencies(analysis, python)
    facts = build_facts(root, analysis, distribution_name(context.project_name), deps,
                        python_version(python), context.file_mapping, context.reasons)
    results: list[dict] = []
    requirements = (root / "requirements.txt").exists()

    # pyproject.toml
    packaging = _has_packaging(root)
    contract = False
    if not options.pyproject:
        _record(results, "pyproject.toml", "skipped", _off(options))
    elif packaging:
        _record(results, "pyproject.toml", "kept" if packaging == "pyproject.toml" else "skipped",
                "already there" if packaging == "pyproject.toml" else f"the project is packaged with {packaging}")
    else:
        contract = options.import_contract and bool(facts.layers)
        dependencies = read_requirements(root / "requirements.txt") if requirements else deps.runtime
        _write(root, "pyproject.toml", templates.pyproject(facts, dependencies, contract), results)
    installable = _has_packaging(root) is not None

    # Smoke-test skeleton (before CI, which runs pytest when there are tests)
    if not options.test_skeleton:
        _record(results, "tests/test_smoke.py", "skipped", _off(options))
    elif facts.test_files:
        _record(results, "tests/test_smoke.py", "skipped", "the project has tests")
    elif not (packages := _importable_packages(facts, root)):
        _record(results, "tests/test_smoke.py", "skipped", "no packages to import")
    else:
        _write(root, "tests/test_smoke.py", templates.test_skeleton(packages), results)
        facts.test_files = ["tests/test_smoke.py"]

    checks = templates.ci_checks(facts, contract)

    # CI workflow
    if not options.ci:
        _record(results, ".github/workflows/ci.yml", "skipped", _off(options))
    elif existing := _workflows(root):
        _record(results, existing[0].relative_to(root).as_posix(), "kept", "the project already has CI")
    else:
        _write(root, ".github/workflows/ci.yml",
               templates.ci_workflow(facts, checks, requirements, installable), results)

    # pre-commit
    if not options.pre_commit:
        _record(results, ".pre-commit-config.yaml", "skipped", _off(options))
    elif (root / ".pre-commit-config.yaml").exists():
        _record(results, ".pre-commit-config.yaml", "kept", "already there")
    else:
        _write(root, ".pre-commit-config.yaml", templates.pre_commit_config(), results)

    # .env.example
    existing_env = next((n for n in (".env.example", ".env.sample", ".env.template") if (root / n).exists()), None)
    if not options.env_example:
        _record(results, ".env.example", "skipped", "turned off")
    elif existing_env:
        _record(results, existing_env, "kept", "already there")
    elif not facts.env_vars:
        _record(results, ".env.example", "skipped", "the code reads no environment variables")
    else:
        _write(root, ".env.example", templates.env_example(facts), results)

    # MIGRATION.md (before AGENTS.md, which links to it)
    moved = any(a != b for a, b in context.file_mapping.items())
    migration = root / "MIGRATION.md"
    if not options.migration:
        _record(results, "MIGRATION.md", "skipped", _off(options))
    elif not moved:
        _record(results, "MIGRATION.md", "skipped", "no files moved")
    elif why := templates.velora_owned(migration):
        _record(results, "MIGRATION.md", "kept", why)
    else:
        _write(root, "MIGRATION.md", templates.stamp(templates.migration_md(
            facts, context.file_mapping, context.module_mapping, context.data_paths, context.persona,
            context.mode, context.branch, context.original_branch)), results)

    # Reference docs and package docstrings, from the fact sheet (no AI)
    sheet = build_fact_sheet(root, analysis, context.persona)
    if options.reference or options.package_docstrings:
        if not options.package_docstrings:
            _record(results, "__init__.py docstrings", "skipped", "turned off")
        else:
            updated = write_package_docstrings(root, sheet, analysis.graph)
            if updated:
                _record(results, "__init__.py docstrings", "created", f"{len(updated)} package(s)")
                sheet = build_fact_sheet(root, analyze_project(root), context.persona)   # the new docstrings
            else:
                _record(results, "__init__.py docstrings", "skipped", "no new packages to describe")
        if not options.reference:
            _record(results, f"{REFERENCE_DIR}/", "skipped", "turned off")
        else:
            _write_reference(root, sheet, results)
    else:
        _record(results, "__init__.py docstrings", "skipped", "turned off")
        _record(results, f"{REFERENCE_DIR}/", "skipped", "turned off")

    # Data dictionary, notebook index, model card
    if not options.data_docs:
        _record(results, "data docs", "skipped", "turned off")
    else:
        docs = render_data_docs(analysis, sheet)
        if not docs:
            _record(results, "data docs", "skipped", "no data files, notebooks or models")
        for rel, text in docs.items():
            _write_generated(root, rel, text, results)

    # AGENTS.md
    if not options.agents_md:
        _record(results, "AGENTS.md", "skipped", "turned off")
    elif (root / "AGENTS.md").exists():
        _record(results, "AGENTS.md", "kept", "already there")
    else:
        _write(root, "AGENTS.md", templates.agents_md(facts, requirements, installable, checks), results)

    # CHANGELOG.md, CONTRIBUTING.md, CITATION.cff
    if not options.project_docs:
        _record(results, "CHANGELOG.md, CONTRIBUTING.md", "skipped", "turned off")
    else:
        _project_docs(root, context, sheet, results)
    return results, facts


NOT_IN_UPDATE_DOCS = "not part of Update Docs (a restructure creates it)"


def _off(options: GenerateOptions) -> str:
    """Why a build, CI or test file was not generated: turned off by the user, or Update Docs."""
    return NOT_IN_UPDATE_DOCS if options.docs_only else "turned off"


def _write_generated(root: Path, rel: str, text: str, results: list[dict]) -> None:
    """Writes a doc Velora owns: refreshed when Velora wrote it before and nobody edited it,
    kept when someone else wrote it or edited it."""
    why = templates.velora_owned(root / rel)
    if why:
        _record(results, rel, "kept", why)
        return
    _write(root, rel, templates.stamp(text), results)


def _project_docs(root: Path, context: "GenerationContext", sheet, results: list[dict]) -> None:
    created = [r["path"] for r in results if r["status"] == "created"]
    if "student" in sheet.profiles:
        _record(results, "CHANGELOG.md, CONTRIBUTING.md", "skipped", "not needed for student projects")
    else:
        found = projectdocs.existing(root, projectdocs.CHANGELOG_NAMES)
        if found:
            _record(results, found, "kept", "already there")
        elif not any(a != b for a, b in context.file_mapping.items()):
            _record(results, "CHANGELOG.md", "skipped", "no files moved")
        else:
            _write(root, "CHANGELOG.md", projectdocs.changelog(context.file_mapping, context.persona, created), results)
        if (root / "CONTRIBUTING.md").exists():
            _record(results, "CONTRIBUTING.md", "kept", "already there")
        else:
            _write(root, "CONTRIBUTING.md", projectdocs.contributing(root, sheet, context.project_name), results)
    if "research" in sheet.profiles:
        if (root / "CITATION.cff").exists():
            _record(results, "CITATION.cff", "kept", "already there")
        else:
            spdx, _ = license_name(root)
            _write(root, "CITATION.cff", projectdocs.citation(context.project_name, context.remote, spdx), results)


def _write_reference(root: Path, sheet, results: list[dict]) -> None:
    folder = root / REFERENCE_DIR
    existing = sorted(folder.glob("*.md")) if folder.is_dir() else []
    for page in existing:               # one page written or edited by people: keep the whole folder
        why = templates.velora_owned(page)
        if why:
            detail = why if why != templates.EDITED else f"you edited {page.name} since Velora wrote it"
            _record(results, f"{REFERENCE_DIR}/", "kept", detail)
            return
    files = render_reference(sheet)
    if not files:
        _record(results, f"{REFERENCE_DIR}/", "skipped", "no public code to document")
        return
    for old in existing:            # Velora's own earlier pages: refresh them
        old.unlink()
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (folder / name).write_text(templates.stamp(text), encoding="utf-8", newline="\n")
    pages = ", ".join(sorted(n[:-3] for n in files))
    _record(results, f"{REFERENCE_DIR}/", "created", pages)


def fill_description(root: Path, description: str | None) -> None:
    """Replaces the placeholder description in a generated pyproject.toml with the
    docs' one-line description (when there is one)."""
    path = Path(root) / "pyproject.toml"
    if not description or not path.exists():
        return
    text = path.read_text(encoding="utf-8")
    placeholder = f"description = {templates._q(templates.DESCRIPTION_PLACEHOLDER)}"
    if placeholder in text:
        first = re.split(r"(?<=[.!?])\s", description.strip(), maxsplit=1)[0][:200]
        path.write_text(text.replace(placeholder, f"description = {templates._q(first)}"), encoding="utf-8",
                        newline="\n")


def requirements_text(deps: Dependencies) -> str:
    return "".join(f"{line}\n" for line in deps.runtime)
