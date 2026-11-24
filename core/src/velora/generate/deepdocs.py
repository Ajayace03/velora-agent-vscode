"""Deep docs (opt-in: velora.docs.depth = "deep"): one more AI call that explains how the
project fits together, then a fact check of everything it wrote.

The prompt is a fact sheet, never file contents: folders with their modules, public
names and docstring first lines, the imports between folders, endpoints, commands and
the pipeline. The answer is short structured text (DeepDocs). Before anything is
written, every code-like name in it (identifiers, modules, paths, endpoints) is checked
against the project's facts; a sentence that names something that doesn't exist is
dropped and reported.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, Field

from velora.analysis import ProjectAnalysis
from velora.common import module_name_for
from velora.facts import FactSheet
from velora.generate.readme import facts_for_prompt
from velora.generate.templates import GENERATED_MARK

MAX_PROMPT_CHARS = 6000
MAX_KEY_MODULES = 30
DEEP_THINKING = "low"
DEEP_EXPECTED_OUTPUT = 1800
ARCHITECTURE_DOC = "docs/ARCHITECTURE.md"


class FolderGuide(BaseModel):
    folder: str = Field(max_length=100)
    guide: str = Field(max_length=400, description="2-3 sentences: what this folder is for and how it is used.")


class ModuleSummary(BaseModel):
    module: str = Field(max_length=120, description="Dotted module name, exactly as listed.")
    summary: str = Field(max_length=300, description="1-2 sentences.")


class DeepDocs(BaseModel):
    architecture: str = Field(max_length=1500, description="How the parts work together, under 200 words.")
    folder_guides: list[FolderGuide] = Field(default_factory=list, max_length=20)
    module_summaries: list[ModuleSummary] = Field(default_factory=list, max_length=MAX_KEY_MODULES)
    getting_started: str = Field(default="", max_length=700,
                                 description="A short walkthrough for a new contributor, under 100 words.")


INSTRUCTIONS = """Explain how a Python project is organised, for a new contributor.
Use only the facts below. Mention modules, functions, classes, folders, endpoints and settings only by the exact names listed; anything else will be removed.
- architecture: how the parts work together (data or request flow, main layers), under 200 words.
- folder_guides: 2-3 sentences for each listed folder.
- module_summaries: 1-2 sentences for each listed key module, using its dotted name.
- getting_started: where to start reading and how to make a first change, under 100 words.
"""


# ---------------------------------------------------------------------------
# The prompt
# ---------------------------------------------------------------------------
def key_modules(sheet: FactSheet, analysis: ProjectAnalysis) -> list[str]:
    """The modules worth summarising: entry points first, then the most imported."""
    by_path = {m.path: m for m in sheet.api if not m.is_test and not m.path.endswith("__init__.py")}
    entries = [p for p in by_path if analysis.modules.get(p) and analysis.modules[p].is_entry_point]
    ranked = sorted(by_path, key=lambda p: (-len(analysis.importers(p)), p))
    ordered = list(dict.fromkeys(entries + ranked))
    return [by_path[p].module for p in ordered[:MAX_KEY_MODULES]]


def build_prompt(sheet: FactSheet, analysis: ProjectAnalysis, name: str, max_chars: int = MAX_PROMPT_CHARS) -> str:
    folders: dict[str, list] = {}
    for api in sheet.api:
        if not api.is_test and not api.path.endswith("__init__.py"):
            folders.setdefault(PurePosixPath(api.path).parent.as_posix(), []).append(api)
    folder_of = {m.path: PurePosixPath(m.path).parent.as_posix() for m in sheet.api}
    uses: dict[str, set[str]] = {}
    for a, b in analysis.graph.edges:
        fa, fb = folder_of.get(a), folder_of.get(b)
        if fa and fb and fa != fb:
            uses.setdefault(fa, set()).add(fb)
    keys = set(key_modules(sheet, analysis))

    def render(detail: bool) -> str:
        lines = [INSTRUCTIONS, f"PROJECT: {name}", *facts_for_prompt(sheet), "FOLDERS (folder | modules | uses):"]
        for folder, mods in sorted(folders.items()):
            line = f"{folder} | {', '.join(m.module.rsplit('.', 1)[-1] for m in mods[:12])}"
            if uses.get(folder):
                line += f" | uses {', '.join(sorted(uses[folder])[:5])}"
            lines.append(line)
        lines.append("KEY MODULES (module | defines | doc):")
        for api in sheet.api:
            if api.module not in keys:
                continue
            names = ", ".join(s.name for s in api.symbols[:6 if detail else 3])
            doc = f" | {api.doc[:100]}" if detail and api.doc else ""
            lines.append(f"{api.module} | {names or '-'}{doc}")
        return "\n".join(lines)

    prompt = render(True)
    return prompt if len(prompt) <= max_chars else render(False)[:max_chars]


# ---------------------------------------------------------------------------
# The fact check
# ---------------------------------------------------------------------------
ALLOWED_WORDS = {
    # Common technical words that look like code names but aren't project facts.
    "fastapi", "flask", "django", "streamlit", "pandas", "numpy", "scipy", "pytorch", "tensorflow", "scikit-learn",
    "sklearn", "matplotlib", "seaborn", "jupyter", "github", "gitlab", "javascript", "typescript", "postgresql",
    "mysql", "sqlite", "openapi", "pydantic", "sqlalchemy", "uvicorn", "pytest", "ruff", "json", "yaml", "csv",
    "http", "https", "api", "apis", "rest", "cli", "readme", "pyproject", "pip", "venv", "python", "markdown",
    "e.g", "i.e", "etc", "vs", "ci", "url", "urls", "sql", "orm", "ml", "ai", "id", "ids", "io", "ok", "dataframe",
    "dataframes", "repo", "src", "docs", "tests", "test", "mypy", "pyright", "jsonschema",
}
_BACKTICK = re.compile(r"`([^`]+)`")
_CANDIDATE = re.compile(r"(?<![\w/.])(/[\w{}<>:./-]*|[A-Za-z_][\w]*(?:[./][\w{}<>:-]+)+|[a-z]+_[\w]+|[a-z]+[A-Z]\w*|"
                        r"[A-Z][a-z]+[A-Z]\w*|[A-Z][A-Z0-9_]{2,})(?![\w])")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z`(\"'])")


@dataclass
class KnownNames:
    names: set[str] = field(default_factory=set)       # compared case-sensitively
    lower: set[str] = field(default_factory=set)       # case-insensitive extras (libraries)

    def knows(self, token: str) -> bool:
        token = token.strip().strip(".,;:()[]\"'").rstrip("/")
        if not token:
            return True
        if token in self.names or token.lower() in self.lower or token.lower() in ALLOWED_WORDS:
            return True
        if token.endswith("()") and token[:-2] in self.names:
            return True
        if token.startswith(("http://", "https://")):
            return True
        parts = [p for p in re.split(r"[./]", token) if p]
        # a.b.c is known when it is a known dotted name, or a known module plus a known attribute
        for i in range(len(parts), 0, -1):
            head = ".".join(parts[:i])
            if head in self.names and all(p in self.names or p.lower() in ALLOWED_WORDS for p in parts[i:]):
                return True
        return False


def known_names(sheet: FactSheet, analysis: ProjectAnalysis) -> KnownNames:
    known = KnownNames()
    add = known.names.add
    for api in sheet.api:
        add(api.module)
        for i, part in enumerate(api.module.split(".")):
            add(part)
            add(".".join(api.module.split(".")[:i + 1]))
        add(api.path)
        add(PurePosixPath(api.path).name)
        add(PurePosixPath(api.path).stem)
        for sym in api.symbols:
            add(sym.name)
            add(f"{api.module}.{sym.name}")
            for member in sym.members:
                add(member.name)
                add(f"{sym.name}.{member.name}")
    for rel in analysis.inventory.paths():
        path = PurePosixPath(rel)
        add(rel)
        add(path.name)
        for parent in path.parents:
            if parent.as_posix() != ".":
                add(parent.as_posix())
                add(parent.name)
    for route in sheet.routes:
        add(route.path)
        add(route.path.rstrip("/"))
        add(route.handler)
        add(route.handler.rsplit(".", 1)[-1])
    for command in sheet.cli:
        if command.name:
            add(command.name)
        for option in command.options:
            for flag in option.name.split(","):
                add(flag.strip())
    for var in sheet.env_vars:
        add(var.name)
    for run in sheet.run_commands:
        add(run.command)
        add(run.command.split()[0])
    known.lower |= {n.lower() for n in analysis.third_party} | {f.lower() for f in sheet.frameworks}
    framework_paths = {"fastapi": ("/docs", "/redoc", "/openapi.json"), "django": ("/admin", "/admin/")}
    for framework, paths in framework_paths.items():   # pages the framework itself serves
        if framework in sheet.frameworks:
            known.names.update(paths)
    return known


def unknown_names(text: str, known: KnownNames) -> list[str]:
    tokens = _BACKTICK.findall(text)
    without_code = _BACKTICK.sub(" ", text)
    tokens += [m.group(0) for m in _CANDIDATE.finditer(without_code)]
    unknown = []
    for token in tokens:
        if known.knows(token):                          # e.g. a whole run command
            continue
        for piece in token.split():                     # `python -m shop.app`: check each code-like piece
            if piece.startswith("-") or piece in ("python", "-m", "pip"):
                continue
            parts = piece.split(":") if ":" in piece and not piece.startswith("http") else [piece]
            unknown += [part for part in parts if part and not known.knows(part)]   # module:attr
    return unknown


def check_text(text: str, known: KnownNames, dropped: list[str]) -> str:
    """The text without sentences that name something not in the project."""
    kept = []
    for paragraph in text.split("\n"):
        sentences = [s for s in _SENTENCE.split(paragraph) if s.strip()]
        good = []
        for sentence in sentences:
            missing = unknown_names(sentence, known)
            if missing:
                dropped.append(f"{sentence.strip()[:120]} (unknown: {', '.join(sorted(set(missing))[:3])})")
            else:
                good.append(sentence.strip())
        kept.append(" ".join(good))
    return "\n".join(line for line in kept).strip()


@dataclass
class CheckedDocs:
    architecture: str = ""
    folder_guides: dict[str, str] = field(default_factory=dict)
    module_summaries: dict[str, str] = field(default_factory=dict)
    getting_started: str = ""
    dropped: list[str] = field(default_factory=list)


def fact_check(docs: DeepDocs, sheet: FactSheet, analysis: ProjectAnalysis) -> CheckedDocs:
    known = known_names(sheet, analysis)
    modules = {m.module for m in sheet.api}
    folders = {PurePosixPath(m.path).parent.as_posix() for m in sheet.api} | set(known.names)
    checked = CheckedDocs()
    checked.architecture = check_text(docs.architecture, known, checked.dropped)
    checked.getting_started = check_text(docs.getting_started, known, checked.dropped)
    for guide in docs.folder_guides:
        folder = guide.folder.strip().strip("/")
        if folder not in folders:
            checked.dropped.append(f"folder guide for unknown folder '{folder}'")
            continue
        text = check_text(guide.guide, known, checked.dropped)
        if text:
            checked.folder_guides[folder] = text
    for summary in docs.module_summaries:
        module = summary.module.strip()
        if module not in modules:
            checked.dropped.append(f"summary for unknown module '{module}'")
            continue
        text = check_text(summary.summary, known, checked.dropped)
        if text:
            checked.module_summaries[module] = text
    return checked


# ---------------------------------------------------------------------------
# Writing it
# ---------------------------------------------------------------------------
def architecture_page(checked: CheckedDocs, diagram: str, name: str) -> str:
    out = [GENERATED_MARK, f"# Architecture of {name}", "",
           "_Written by AI from Velora's facts about the code, then fact-checked: sentences that named anything "
           "not in the project were removed._", ""]
    if checked.architecture:
        out += ["## How it fits together", "", checked.architecture, ""]
    if diagram:
        out += ["## Folder dependencies", "", diagram, ""]
    if checked.folder_guides:
        out += ["## Folders", ""]
        for folder, guide in sorted(checked.folder_guides.items()):
            out += [f"### `{folder}/`", "", guide, ""]
    if checked.module_summaries:
        out += ["## Key modules", "", "| Module | What it does |", "|---|---|"]
        out += [f"| [`{m}`](reference/index.md) | {s.replace('|', '/')} |" for m, s in checked.module_summaries.items()]
        out.append("")
    if checked.getting_started:
        out += ["## Getting started", "", checked.getting_started, ""]
    out += ["See also: [API reference](reference/index.md)."]
    return "\n".join(out).rstrip() + "\n"


def improve_package_docstrings(root: Path, guides: dict[str, str]) -> int:
    """Uses a folder guide's first sentence as the summary line of the package docstring
    Velora wrote (`The `x` package.`). User-written __init__.py files are untouched."""
    changed = 0
    for folder, guide in guides.items():
        init = Path(root) / folder / "__init__.py"
        if not init.exists():
            continue
        text = init.read_text(encoding="utf-8")
        leaf = PurePosixPath(folder).name
        placeholder = f'"""The `{leaf}` package.'
        if not text.startswith(placeholder):
            continue
        first = re.split(r"(?<=[.!?])\s", guide.strip(), maxsplit=1)[0].replace('"""', "'''")
        init.write_text('"""' + first + text[len(placeholder):], encoding="utf-8")
        changed += 1
    return changed


__all__ = ["DeepDocs", "build_prompt", "fact_check", "architecture_page", "improve_package_docstrings",
           "ARCHITECTURE_DOC", "DEEP_THINKING", "DEEP_EXPECTED_OUTPUT", "CheckedDocs", "known_names",
           "unknown_names", "module_name_for"]
