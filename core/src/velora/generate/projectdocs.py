"""Project docs: CHANGELOG.md (the restructure as its first entry), CONTRIBUTING.md (the
real setup and check commands) and CITATION.cff (research projects). Templates only."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from velora.facts import FactSheet
from velora.generate.readme import github_repo, install_commands, license_name, requires_python
from velora.generate.templates import GENERATED_MARK

CHANGELOG_NAMES = ("CHANGELOG.md", "CHANGELOG.rst", "CHANGELOG", "CHANGES.md", "CHANGES.rst", "HISTORY.md",
                   "HISTORY.rst", "NEWS.md")


def existing(root: Path, names) -> str | None:
    return next((n for n in names if (root / n).exists()), None)


def changelog(file_mapping: dict, persona: str, generated: list[str]) -> str:
    moved = sum(1 for a, b in file_mapping.items() if a != b)
    added = [g for g in generated if g != "CHANGELOG.md" and " " not in g]   # files and folders only
    lines = [GENERATED_MARK, "# Changelog", "",
             "All notable changes to this project are documented here, following "
             "[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).", "",
             "## [Unreleased]", "", "### Changed", "",
             f"- Restructured the project ({persona} layout): {moved} file(s) moved, imports and paths updated. "
             "See [MIGRATION.md](MIGRATION.md) for every old and new path."]
    if added:
        lines += ["", "### Added", ""] + [f"- `{g}`" for g in added]
    return "\n".join(lines) + "\n"


def contributing(root: Path, sheet: FactSheet, name: str) -> str:
    install = install_commands(root)
    python = requires_python(root)
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8", errors="replace") \
        if (root / "pyproject.toml").exists() else ""
    checks = []
    if any(m.is_test for m in sheet.api) or (root / "tests").is_dir():
        checks.append(("Tests", "pytest"))
    checks.append(("Lint (errors that break code)", "ruff check --select E9,F63,F7,F82 ."))
    checks.append(("All lint suggestions", "ruff check ."))
    if "importlinter" in pyproject:
        checks.append(("Layering contract", "lint-imports"))
    out = [GENERATED_MARK, f"# Contributing to {name}", "", "Thanks for helping. This page has everything needed to work on the code.",
           "", "## Set up", "", "```bash", "git clone <this repository>", f"cd {name}",
           "python -m venv .venv",
           "# Windows: .venv\\Scripts\\activate    macOS/Linux: source .venv/bin/activate"]
    out += install + ["pip install pytest ruff" + (" import-linter" if "importlinter" in pyproject else "")
                      + (" pre-commit" if (root / ".pre-commit-config.yaml").exists() else "")]
    if (root / ".pre-commit-config.yaml").exists():
        out.append("pre-commit install")
    out += ["```", ""]
    if python:
        out += [f"Python {python} is required.", ""]
    out += ["## Before you open a pull request", "", "Run the same checks as CI:", "", "```bash"]
    out += [command for _, command in checks] + ["```", ""]
    out += ["## Where things go", ""]
    if (root / "src").is_dir():
        out.append("- Code lives in `src/<package>/` (src layout). Import it as `package.module`, never `src.package.module`.")
    if (root / "tests").is_dir():
        out.append("- Tests go in `tests/`, in files named `test_*.py`.")
    if (root / "AGENTS.md").exists():
        out.append("- [AGENTS.md](AGENTS.md) describes each folder, the commands and the conventions.")
    if (root / "docs" / "reference" / "index.md").exists():
        out.append("- The [API reference](docs/reference/index.md) is generated from the code: keep docstrings up to date.")
    if sheet.env_vars:
        out.append("- New settings are read from environment variables; add them to `.env.example`.")
    out += ["", "## Pull requests", "",
            "- Keep each pull request to one change, with a short description of what and why.",
            "- Add or update tests for behaviour you change.",
            "- Update the docs (README, docstrings) when you change how something is used."]
    spdx, file = license_name(root)
    if file:
        out += ["", f"By contributing you agree that your contributions are licensed under the project's license"
                    f"{f' ({spdx})' if spdx else ''}: see [{file}]({file})."]
    return "\n".join(out) + "\n"


def citation(name: str, remote: str | None, spdx: str | None) -> str:
    """CITATION.cff (Citation File Format 1.2.0), with placeholders for what only the authors know."""
    lines = ["cff-version: 1.2.0", "message: \"If you use this software, please cite it as below.\"",
             "type: software", f"title: {json.dumps(name)}",
             "authors:", "  - family-names: \"Fill in\"", "    given-names: \"Fill in\"",
             f"date-released: {date.today().isoformat()}", "version: \"0.1.0\""]
    repo = github_repo(remote)
    if repo:
        lines.append(f"repository-code: {json.dumps(repo)}")
    if spdx:
        lines.append(f"license: {json.dumps(spdx)}")
    return "\n".join(lines) + "\n"
