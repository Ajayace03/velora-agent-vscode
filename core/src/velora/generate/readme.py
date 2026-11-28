"""A README shaped to the project: built from the fact sheet, plus the AI's short prose.

Sections appear only when there are facts for them, in the order readers look for
things: what it is, quick start, usage (endpoints / commands / pipeline / scripts /
import example), configuration, structure, development, docs, license. Every command
and name comes from the code; the AI only writes the description, features and
folder purposes (DocsProse), and the README works without them.
"""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from velora.facts import FactSheet, RunCommand

VELORA_FOOTER = "*Restructured and documented by Velora.*"
SERVER_HINTS = {"uvicorn": "Starts the API at http://127.0.0.1:8000 (interactive docs at /docs).",
                "flask": "Starts the app at http://127.0.0.1:5000.",
                "manage.py": "Starts the site at http://127.0.0.1:8000.",
                "streamlit": "Opens the app in your browser."}
MAX_TABLE_ROWS = 12
_BADGE_OR_HTML = re.compile(r"^\s*(!\[|\[!\[|<|\||```|---|\*\*\*)")


@dataclass
class ReadmeInputs:
    name: str
    description: str                       # AI prose, or a factual fallback
    features: list[str]
    folder_purposes: dict[str, str]        # folder -> one line
    tree: str
    links: list[tuple[str, str]]
    sheet: FactSheet
    root: Path
    remote: str | None = None              # https://github.com/owner/repo
    original: str | None = None            # the project's own README text, if it had one
    workflow_overview: str = ""
    sections: list[str] = field(default_factory=list)   # filled while rendering (for the TOC)


# ---------------------------------------------------------------------------
# Facts the README needs beyond the sheet
# ---------------------------------------------------------------------------
def requires_python(root: Path) -> str | None:
    try:
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    value = (data.get("project") or {}).get("requires-python")
    return str(value) if value else None


def license_name(root: Path) -> tuple[str | None, str | None]:
    """(license name, file) from a LICENSE/COPYING file's opening lines."""
    for name in ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "COPYING"):
        path = root / name
        if path.is_file():
            head = path.read_text(encoding="utf-8", errors="replace")[:600].upper()
            for marker, spdx in (("MIT LICENSE", "MIT"), ("APACHE LICENSE", "Apache-2.0"),
                                 ("GNU AFFERO", "AGPL-3.0"), ("GNU LESSER", "LGPL"),
                                 ("GNU GENERAL PUBLIC LICENSE", "GPL"), ("MOZILLA PUBLIC", "MPL-2.0"),
                                 ("BSD", "BSD"), ("UNLICENSE", "Unlicense")):
                if marker in head:
                    if spdx == "GPL":
                        spdx = "GPL-3.0" if "VERSION 3" in head else "GPL-2.0" if "VERSION 2" in head else "GPL"
                    return spdx, name
            return None, name
    return None, None


def github_repo(remote: str | None) -> str | None:
    """'https://github.com/owner/repo' from a GitHub remote URL (https or ssh)."""
    if not remote:
        return None
    match = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/|\s|$)", remote.strip())
    return f"https://github.com/{match.group(1)}/{match.group(2)}" if match else None


def original_parts(text: str | None) -> tuple[str, str]:
    """(first paragraph, usage section) of the project's own README, or ''."""
    if not text or VELORA_FOOTER in text:
        return "", ""
    lines = text.splitlines()
    paragraph: list[str] = []
    for line in lines:
        if line.startswith("#") or _BADGE_OR_HTML.match(line):
            if paragraph:
                break
            continue
        if not line.strip():
            if paragraph:
                break
            continue
        paragraph.append(line.strip())
    first = " ".join(paragraph)[:700]
    usage, level, collecting = [], 0, False
    for line in lines:
        heading = re.match(r"^(#+)\s+(.*)", line)
        if heading:
            if collecting and len(heading.group(1)) <= level:
                break
            if not collecting and re.search(r"usage|example|getting started|how to (run|use)|quick ?start",
                                            heading.group(2), re.I):
                collecting, level = True, len(heading.group(1))
                continue
        if collecting:
            usage.append(line)
    return first, "\n".join(usage).strip()[:1500]


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------
def _md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def primary_command(sheet: FactSheet) -> RunCommand | None:
    commands = sheet.run_commands
    for kind in ("server", "console-script"):
        found = next((c for c in commands if c.kind == kind), None)
        if found:
            return found
    if sheet.pipeline.steps:
        return next((c for c in commands if c.target == sheet.pipeline.steps[0]), None)
    return next((c for c in commands if c.kind in ("module", "script")), None)


def install_commands(root: Path) -> list[str]:
    commands = []
    if (root / "requirements.txt").exists() and (root / "requirements.txt").read_text(encoding="utf-8").strip():
        commands.append("pip install -r requirements.txt")
    if (root / "pyproject.toml").exists() or (root / "setup.py").exists():
        commands.append("pip install -e .")
    return commands


def badges(inputs: ReadmeInputs) -> str:
    out = []
    repo = github_repo(inputs.remote)
    if repo and (inputs.root / ".github/workflows/ci.yml").exists():
        out.append(f"[![CI]({repo}/actions/workflows/ci.yml/badge.svg)]({repo}/actions/workflows/ci.yml)")
    python = requires_python(inputs.root)
    if python:
        version = python.replace(">=", "").replace(" ", "")
        out.append(f"![Python {python}](https://img.shields.io/badge/python-{version.replace('-', '--')}%2B-blue)")
    spdx, file = license_name(inputs.root)
    if spdx and file:
        out.append(f"[![License: {spdx}](https://img.shields.io/badge/license-{spdx.replace('-', '--')}-green)]({file})")
    return " ".join(out)


def quick_start(inputs: ReadmeInputs) -> list[str]:
    root, sheet = inputs.root, inputs.sheet
    lines = ["python -m venv .venv",
             "# Windows: .venv\\Scripts\\activate    macOS/Linux: source .venv/bin/activate"]
    lines += install_commands(root)
    command = primary_command(sheet)
    if command:
        lines.append(command.command)
    out = ["```bash"] + lines + ["```"]
    if command:
        hint = next((h for key, h in SERVER_HINTS.items() if key in command.command), None) if command.kind == "server" \
            else command.description
        if hint:
            out += ["", hint]
    elif "library" in sheet.profiles:
        example = library_example(sheet)
        if example:
            out += ["", "Then, in Python:", "", "```python", example, "```"]
    return out


def library_example(sheet: FactSheet) -> str:
    for api in sheet.api:
        if api.is_test or "." not in api.module:
            continue
        sym = next((s for s in api.symbols if s.kind in ("class", "function", "async function")), None)
        if sym:
            return f"from {api.module} import {sym.name}"
    return ""


def usage(inputs: ReadmeInputs) -> list[str]:
    sheet = inputs.sheet
    out: list[str] = []
    if sheet.routes:
        out += ["### Endpoints", "", "| Method | Path | Handler | Description |", "|---|---|---|---|"]
        for r in sheet.routes[:MAX_TABLE_ROWS]:
            out.append(f"| `{r.method}` | `{_md(r.path)}` | `{r.handler.rsplit('.', 1)[-1]}` | {_md(r.doc) or '–'} |")
        more = f" ({len(sheet.routes) - MAX_TABLE_ROWS} more)" if len(sheet.routes) > MAX_TABLE_ROWS else ""
        out += ["", f"All endpoints{more}: [docs/reference/endpoints.md](docs/reference/endpoints.md)", ""]
    if sheet.cli:
        from velora.generate.reference import program_name
        out += ["### Commands", ""]
        for c in sheet.cli[:8]:
            arguments = " ".join("{" + "|".join(o.choices) + "}" if o.choices else o.name.split(",")[0]
                                 for o in c.options if o.kind == "argument")
            usage_line = " ".join(part for part in (program_name(c, sheet), c.name, arguments) if part)
            options = ", ".join(f"`{o.name.split(',')[0]}`" for o in c.options if o.kind != "argument")[:200]
            out.append(f"- `{usage_line}`{f': {_md(c.help)}' if c.help else ''}"
                       + (f" Options: {options}." if options else ""))
        out += ["", "Every option: [docs/reference/cli.md](docs/reference/cli.md)", ""]
    commands = {c.target: c for c in sheet.run_commands}
    if sheet.pipeline.steps:
        out += ["### Pipeline", "", f"Run the steps in this order ({sheet.pipeline.reason}):", ""]
        for i, step in enumerate(sheet.pipeline.steps, 1):
            flow = sheet.pipeline.data.get(step, {})
            io = []
            if flow.get("reads"):
                io.append("reads " + ", ".join(f"`{r}`" for r in flow["reads"][:3]))
            if flow.get("writes"):
                io.append("writes " + ", ".join(f"`{w}`" for w in flow["writes"][:3]))
            command = commands[step].command if step in commands else f"python {step}"
            out.append(f"{i}. `{command}`" + (f" ({'; '.join(io)})" if io else ""))
        out.append("")
    cli_files = {c.file for c in sheet.cli}
    scripts = [c for c in sheet.run_commands if c.kind in ("script", "module")
               and c.target not in sheet.pipeline.steps and c.target not in cli_files]
    if scripts and not sheet.routes:
        out += ["### Scripts", "", "| Script | Run | What it does |", "|---|---|---|"]
        out += [f"| `{c.target}` | `{c.command}` | {_md(c.description) or '–'} |" for c in scripts[:MAX_TABLE_ROWS]]
        out.append("")
    if "library" in sheet.profiles and not (sheet.routes or sheet.cli):
        example = library_example(sheet)
        if example:
            out += ["### In your code", "", "```python", example, "```", "",
                    "Everything public: [docs/reference/index.md](docs/reference/index.md)", ""]
    if inputs.original:
        _, original_usage = original_parts(inputs.original)
        if original_usage:
            out += ["### From the original README", "",
                    "_Written before the restructure: paths may have moved (see [MIGRATION.md](MIGRATION.md))._", "",
                    original_usage, ""]
    return out


def configuration(inputs: ReadmeInputs) -> list[str]:
    sheet = inputs.sheet
    out: list[str] = []
    if sheet.env_vars:
        where = " (see [`.env.example`](.env.example))" if (inputs.root / ".env.example").exists() else ""
        out += [f"Environment variables{where}:", "", "| Variable | Default | Required |", "|---|---|---|"]
        for v in sheet.env_vars[:MAX_TABLE_ROWS * 2]:
            default = f"`{_md(v.default)}`" if v.default is not None else "–"
            out.append(f"| `{v.name}` | {default} | {'**yes**' if v.required else 'no'} |")
        out.append("")
    if sheet.config_files:
        out += ["Configuration files:", ""]
        for c in sheet.config_files:
            keys = ", ".join(f"`{k}`" for k in c.keys[:8])
            out.append(f"- [`{c.path}`]({c.path})" + (f": {keys}" if keys else ""))
        out.append("")
    if out:
        out.append("Where each one is read: [docs/reference/configuration.md](docs/reference/configuration.md)")
    return out


def structure(inputs: ReadmeInputs) -> list[str]:
    out = []
    if inputs.folder_purposes:
        out += ["| Folder | Contents |", "|---|---|"]
        out += [f"| `{folder}/` | {_md(purpose)} |" for folder, purpose in inputs.folder_purposes.items()]
        out.append("")
    if inputs.tree:
        out += ["```", inputs.tree, "```"]
    return out


def development(inputs: ReadmeInputs) -> list[str]:
    root, sheet = inputs.root, inputs.sheet
    lines = []
    has_tests = any(m.is_test for m in sheet.api) or (root / "tests").is_dir()
    if has_tests:
        lines.append("pytest                                   # run the tests")
    lines.append("ruff check .                             # lint")
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8", errors="replace") \
        if (root / "pyproject.toml").exists() else ""
    if "importlinter" in pyproject:
        lines.append("lint-imports                             # check the layering contract")
    if (root / ".pre-commit-config.yaml").exists():
        lines.append("pre-commit install                       # run the checks before each commit")
    out = ["```bash", "pip install pytest ruff" + (" import-linter" if any("lint-imports" in l for l in lines) else "")
           + (" pre-commit" if (root / ".pre-commit-config.yaml").exists() else "")] + lines + ["```"]
    if (root / ".github/workflows/ci.yml").exists():
        out += ["", "CI runs the same checks on every push ([.github/workflows/ci.yml](.github/workflows/ci.yml))."]
    return out


def license_section(inputs: ReadmeInputs) -> list[str]:
    spdx, file = license_name(inputs.root)
    if file:
        return [f"{spdx + ': ' if spdx else ''}see [{file}]({file})."]
    return ["No license file yet. Until one is added, others may not reuse this code; "
            "[choosealicense.com](https://choosealicense.com) helps pick one."]


def render_project_readme(inputs: ReadmeInputs) -> str:
    sections: list[tuple[str, list[str]]] = []
    if inputs.features:
        sections.append(("Features", [f"- {f}" for f in inputs.features]))
    sections.append(("Quick start", quick_start(inputs)))
    use = usage(inputs)
    if use:
        sections.append(("Usage", use))
    config = configuration(inputs)
    if config:
        sections.append(("Configuration", config))
    sections.append(("Project structure", structure(inputs)))
    sections.append(("Development", development(inputs)))
    if inputs.links:
        sections.append(("Documentation", [f"- [{name}]({name}): {what}" for name, what in inputs.links]))
    sections.append(("License", license_section(inputs)))

    out = [f"# {inputs.name}", ""]
    badge_line = badges(inputs)
    if badge_line:
        out += [badge_line, ""]
    out += [inputs.description, ""]
    first, _ = original_parts(inputs.original)
    if first and first not in inputs.description:
        out += [f"> {first}", ">", "> — from the project's original README", ""]
    if len(sections) > 6:
        out += ["## Contents", ""] + [f"- [{title}](#{title.lower().replace(' ', '-')})" for title, _ in sections] + [""]
    for title, body in sections:
        out += [f"## {title}", ""] + body + [""]
    out += ["---", "", VELORA_FOOTER, ""]
    inputs.sections = [title for title, _ in sections]
    return "\n".join(out)


def facts_for_prompt(sheet: FactSheet, limit: int = 900) -> list[str]:
    """A few lines of facts for the docs prompt, so the AI's prose matches the code."""
    lines = [f"KIND: {', '.join(sheet.profiles)}"]
    if sheet.routes:
        lines.append("ENDPOINTS: " + "; ".join(f"{r.method} {r.path}" for r in sheet.routes[:12]))
    if sheet.cli:
        lines.append("COMMANDS: " + "; ".join((c.name or "(main)") + (f" - {c.help}" if c.help else "")
                                               for c in sheet.cli[:8]))
    if sheet.pipeline.steps:
        lines.append("PIPELINE: " + " -> ".join(s.rsplit("/", 1)[-1] for s in sheet.pipeline.steps))
    if sheet.env_vars:
        lines.append("SETTINGS: " + ", ".join(v.name for v in sheet.env_vars[:12]))
    text = "\n".join(lines)
    return text[:limit].splitlines()


def fallback_description(name: str, sheet: FactSheet) -> str:
    """A factual one-paragraph description when there is no AI prose."""
    frameworks = {"fastapi": "FastAPI", "flask": "Flask", "django": "Django", "streamlit": "Streamlit"}
    web = next((label for key, label in frameworks.items() if key in sheet.frameworks), None)
    parts = []
    if sheet.routes:
        parts.append(f"a {web or 'web'} service with {len(sheet.routes)} endpoint(s)")
    elif web:
        parts.append(f"a {web} application")
    if sheet.cli:
        parts.append(f"a command-line tool with {len(sheet.cli)} command(s)")
    if sheet.pipeline.steps:
        parts.append(f"a {len(sheet.pipeline.steps)}-step pipeline")
    if not parts and "data" in sheet.profiles:
        parts.append("a data analysis project")
    if not parts:
        modules = sum(1 for m in sheet.api if not m.is_test)
        parts.append(f"a Python project with {modules} module(s)")
    text = f"`{name}` is " + ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] + "."
    if sheet.notebooks:
        text += f" It includes {len(sheet.notebooks)} notebook(s)."
    return text


def fallback_features(sheet: FactSheet) -> list[str]:
    features = []
    if sheet.routes:
        paths = sorted({r.path for r in sheet.routes})
        features.append(f"{len(sheet.routes)} HTTP endpoint(s), e.g. `{paths[0]}`")
    if sheet.cli:
        from velora.generate.reference import program_name
        features.append("Command line: " + ", ".join(f"`{(program_name(c, sheet) + ' ' + c.name).strip()}`"
                                                     for c in sheet.cli[:4]))
    if sheet.pipeline.steps:
        features.append("Pipeline: " + " → ".join(s.rsplit("/", 1)[-1] for s in sheet.pipeline.steps))
    if sheet.env_vars:
        features.append(f"Configured through {len(sheet.env_vars)} environment variable(s)")
    if sheet.notebooks:
        features.append(f"{len(sheet.notebooks)} notebook(s) for exploration and reports")
    return features[:6]
