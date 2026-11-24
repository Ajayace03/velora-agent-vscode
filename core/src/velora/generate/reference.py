"""API reference (docs/reference/) and package docstrings, from the fact sheet.

Pure functions of the FactSheet: no AI, no I/O except writing the result. Every item
links to its source line, undocumented items are shown as such, and nothing is listed
that isn't in the code.
"""
from __future__ import annotations

import posixpath
from collections import defaultdict
from pathlib import Path

from velora.common import module_name_for
from velora.facts import CliCommand, FactSheet, ModuleApi, Symbol
from velora.generate.templates import GENERATED_MARK

REFERENCE_DIR = "docs/reference"
PLACEHOLDER_SUFFIX = ' package."""\n'        # what Velora writes into a new __init__.py


def _link(path: str, line: int = 0, text: str | None = None) -> str:
    """A link from docs/reference/ to a source file (GitHub-style line anchor)."""
    target = posixpath.relpath(path, REFERENCE_DIR)
    return f"[{text or path}]({target}{f'#L{line}' if line else ''})"


def _md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _anchor(text: str) -> str:
    keep = "".join(c for c in text.lower().replace(" ", "-") if c.isalnum() or c in "-_")
    return keep


def package_of(api: ModuleApi) -> str:
    return api.module.split(".")[0] if "." in api.module or api.path.endswith("__init__.py") else "modules"


def pages(sheet: FactSheet) -> dict[str, list[ModuleApi]]:
    grouped: dict[str, list[ModuleApi]] = defaultdict(list)
    for api in sheet.api:
        if not api.is_test:
            grouped[package_of(api)].append(api)
    return {name: sorted(mods, key=lambda m: m.module) for name, mods in sorted(grouped.items())}


def coverage(sheet: FactSheet) -> tuple[int, int]:
    items = [s for m in sheet.api if not m.is_test for s in m.symbols if s.kind != "constant"]
    return sum(1 for s in items if s.doc), len(items)


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
def _symbol(sym: Symbol, path: str, level: str = "###") -> list[str]:
    out = []
    if sym.kind == "class":
        bases = f"({', '.join(sym.bases)})" if sym.bases else ""
        out.append(f"{level} class `{sym.name}{bases}`")
    elif sym.kind == "constant":
        return []
    else:
        prefix = "async " if sym.kind == "async function" else ""
        out.append(f"{level} `{prefix}{sym.name}{sym.signature}`")
    out.append("")
    meta = [_link(path, sym.line, f"{path.rsplit('/', 1)[-1]}:{sym.line}")]
    decorators = [d for d in sym.decorators if d]
    if decorators:
        meta.append("decorators: " + ", ".join(f"`@{d}`" for d in decorators))
    out += [" · ".join(meta), "", sym.doc or "_No docstring._", ""]
    if sym.kind == "class":
        if sym.signature:
            out += [f"Constructor: `{sym.name}{sym.signature}`", ""]
        fields = [m for m in sym.members if m.kind == "field"]
        methods = [m for m in sym.members if m.kind != "field"]
        if fields:
            out += ["| Field | Type | Default |", "|---|---|---|"]
            out += [f"| `{f.name}` | `{_md(f.signature)}` | {f'`{_md(f.value)}`' if f.value else ''} |" for f in fields]
            out.append("")
        for method in methods:
            label = "property" if method.kind == "property" else "method"
            out.append(f"- `{method.name}{'' if label == 'property' else method.signature}` "
                       f"({label}, {_link(path, method.line, f'line {method.line}')}): {method.doc or '_No docstring._'}"
                       + (f" Raises {', '.join(f'`{r}`' for r in method.raises)}." if method.raises else ""))
        if methods:
            out.append("")
    elif sym.raises:
        out += ["Raises " + ", ".join(f"`{r}`" for r in sym.raises) + ".", ""]
    return out


def package_page(name: str, modules: list[ModuleApi], summaries: dict[str, str] | None = None) -> str:
    title = "Top-level modules" if name == "modules" else f"`{name}`"
    out = [GENERATED_MARK, f"# {title}", "", f"[← Reference index](index.md)", ""]
    if len(modules) > 1:
        out += ["| Module | Summary |", "|---|---|"]
        out += [f"| [`{m.module}`](#{_anchor(m.module)}) | {_md(m.doc) or '–'} |" for m in modules]
        out.append("")
    for api in modules:
        out += [f"## {api.module}", "", f"Source: {_link(api.path)}", "", api.doc or "_No module docstring._", ""]
        if summaries and api.module in summaries:
            out += [f"> {summaries[api.module]} _(AI-written, fact-checked)_", ""]
        constants = [s for s in api.symbols if s.kind == "constant"]
        if constants:
            out += ["| Constant | Value |", "|---|---|"]
            out += [f"| `{c.name}` | `{_md(c.value)}` |" for c in constants]
            out.append("")
        for sym in api.symbols:
            out += _symbol(sym, api.path)
        if not api.symbols:
            out += ["_No public names._", ""]
    return "\n".join(out).rstrip() + "\n"


def endpoints_page(sheet: FactSheet) -> str:
    out = [GENERATED_MARK, "# Endpoints", "", "[← Reference index](index.md)", "",
           f"{len(sheet.routes)} endpoint(s), found in the code.", "",
           "| Method | Path | Handler | Source | Description |", "|---|---|---|---|---|"]
    for r in sheet.routes:
        out.append(f"| `{r.method}` | `{_md(r.path)}` | `{_md(r.handler)}` | "
                   f"{_link(r.file, r.line, f'{r.file.rsplit(chr(47), 1)[-1]}:{r.line}')} | {_md(r.doc) or '–'} |")
    servers = [c for c in sheet.run_commands if c.kind == "server"]
    if servers:
        out += ["", "Start the server:", "", "```bash"] + [c.command for c in servers] + ["```"]
    return "\n".join(out) + "\n"


def program_name(command: CliCommand, sheet: FactSheet) -> str:
    """How the user types the command: console script, `python -m`, or `python file`."""
    module = module_name_for(command.file) or ""
    for run in sheet.run_commands:
        if run.kind == "console-script" and run.target.split(":")[0] == module:
            return run.command
    for run in sheet.run_commands:
        if run.target == command.file and run.kind in ("module", "script"):
            return run.command
    return f"python {command.file}"


def cli_page(sheet: FactSheet) -> str:
    out = [GENERATED_MARK, "# Command line", "", "[← Reference index](index.md)", ""]
    for command in sorted(sheet.cli, key=lambda c: (c.file, c.name)):
        program = program_name(command, sheet)
        usage = f"{program} {command.name}".strip()
        arguments = " ".join(o.name.split(",")[0] if o.required else f"[{o.name.split(',')[0]}]"
                             for o in command.options if o.kind == "argument" or o.required)
        if any(o.kind != "argument" and not o.required for o in command.options):
            arguments = (arguments + " [options]").strip()
        out += [f"## `{usage}`", "", f"{_link(command.file, command.line)} · {command.framework}", "",
                command.help or "_No help text._", "", "```bash", f"{usage} {arguments}".strip(), "```", ""]
        if command.options:
            out += ["| Option | Kind | Type | Default | Required | Help |", "|---|---|---|---|---|---|"]
            for o in command.options:
                choices = f" (one of {', '.join(o.choices)})" if o.choices else ""
                out.append(f"| `{_md(o.name)}` | {o.kind} | {f'`{_md(o.type)}`' if o.type else ''} | "
                           f"{f'`{_md(o.default)}`' if o.default else ''} | {'yes' if o.required else ''} | "
                           f"{(_md(o.help) + choices).strip()} |")
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def configuration_page(sheet: FactSheet) -> str:
    out = [GENERATED_MARK, "# Configuration", "", "[← Reference index](index.md)", ""]
    if sheet.env_vars:
        out += ["## Environment variables", "",
                "Set them in the environment or in a `.env` file (see `.env.example` when there is one).", "",
                "| Variable | Default | Required | Read in |", "|---|---|---|---|"]
        for v in sheet.env_vars:
            places = ", ".join(_link(u.rsplit(":", 1)[0], int(u.rsplit(":", 1)[1]), u.rsplit("/", 1)[-1])
                               for u in v.used_in[:4]) + (f" and {len(v.used_in) - 4} more" if len(v.used_in) > 4 else "")
            default = f"`{_md(v.default)}`" if v.default is not None else "–"
            out.append(f"| `{v.name}` | {default} | {'**yes**' if v.required else 'no'} | {places} |")
        out.append("")
    if sheet.config_files:
        out += ["## Configuration files", "", "| File | Format | Keys | Read by |", "|---|---|---|---|"]
        for c in sheet.config_files:
            keys = ", ".join(f"`{k}`" for k in c.keys[:12]) + (" …" if len(c.keys) > 12 else "")
            readers = ", ".join(_link(r) for r in c.read_by) or "–"
            out.append(f"| {_link(c.path)} | {c.format} | {keys or '–'} | {readers} |")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def index_page(sheet: FactSheet, package_pages: dict[str, list[ModuleApi]]) -> str:
    documented, total = coverage(sheet)
    out = [GENERATED_MARK, "# Reference", "",
           "Generated by Velora from the code: every item links to its source. Re-run Velora after big changes.", ""]
    if package_pages:
        out += ["## Code", "", "| Page | Modules | Public names |", "|---|---|---|"]
        for name, modules in package_pages.items():
            title = "Top-level modules" if name == "modules" else f"`{name}`"
            out.append(f"| [{title}]({name}.md) | {len(modules)} | {sum(len(m.symbols) for m in modules)} |")
        out.append("")
        if total:
            out += [f"Docstring coverage: {documented} of {total} public classes and functions "
                    f"({documented * 100 // total}%).", ""]
    extra = []
    if sheet.routes:
        extra.append(f"- [Endpoints](endpoints.md): {len(sheet.routes)} web endpoint(s)")
    if sheet.cli:
        extra.append(f"- [Command line](cli.md): {len(sheet.cli)} command(s)")
    if sheet.env_vars or sheet.config_files:
        extra.append(f"- [Configuration](configuration.md): {len(sheet.env_vars)} environment variable(s), "
                     f"{len(sheet.config_files)} config file(s)")
    if extra:
        out += ["## Interfaces", ""] + extra + [""]
    return "\n".join(out).rstrip() + "\n"


def render_reference(sheet: FactSheet, summaries: dict[str, str] | None = None) -> dict[str, str]:
    """Relative path (under docs/reference/) -> Markdown. `summaries`: module -> AI summary (deep docs)."""
    package_pages = pages(sheet)
    files = {f"{name}.md": package_page(name, modules, summaries) for name, modules in package_pages.items()}
    if sheet.routes:
        files["endpoints.md"] = endpoints_page(sheet)
    if sheet.cli:
        files["cli.md"] = cli_page(sheet)
    if sheet.env_vars or sheet.config_files:
        files["configuration.md"] = configuration_page(sheet)
    if files:
        files["index.md"] = index_page(sheet, package_pages)
    return files


# ---------------------------------------------------------------------------
# Package docstrings
# ---------------------------------------------------------------------------
def package_docstring(package: str, sheet: FactSheet, importers: list[str]) -> str:
    """A docstring for a package's __init__.py: what it holds and who uses it."""
    members = [m for m in sheet.api if m.module.startswith(package + ".") and m.module.count(".") == package.count(".") + 1
               and not m.path.endswith("__init__.py")]
    subpackages = sorted({m.module.split(".")[package.count(".") + 1] for m in sheet.api
                          if m.module.startswith(package + ".") and m.module.count(".") > package.count(".") + 1})
    docs = [m.doc for m in members if m.doc]
    leaf = package.rsplit(".", 1)[-1]
    # A one-module package can borrow its module's description; otherwise say what it is.
    summary = docs[0].split(". ", 1)[0].rstrip(".") + "." if len(members) == 1 and docs else f"The `{leaf}` package."
    lines = [summary, ""]
    if members:
        lines.append("Modules:")
        for m in members:
            names = [s.name for s in m.symbols][:5]
            more = ", …" if len(m.symbols) > 5 else ""
            lines.append(f"    {m.module.rsplit('.', 1)[-1]}: {', '.join(names) + more if names else m.doc or '-'}")
    if subpackages:
        lines.append("Subpackages: " + ", ".join(subpackages))
    if importers:
        lines.append("Used by: " + ", ".join(importers[:6]) + (", …" if len(importers) > 6 else ""))
    body = "\n".join(lines).rstrip().replace('"""', "'''")
    return f'"""{body}\n"""\n'


def write_package_docstrings(root: Path, sheet: FactSheet, graph) -> list[str]:
    """Replaces the one-line placeholder Velora puts in new __init__.py files with a
    docstring describing the package. Files with any other content are left alone."""
    root = Path(root)
    updated = []
    for init in sorted(root.rglob("__init__.py")):
        rel = init.relative_to(root).as_posix()
        try:
            text = init.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if not (text.startswith('"""') and text.endswith(PLACEHOLDER_SUFFIX) and text.count("\n") == 1):
            continue
        package = module_name_for(rel)
        if not package:
            continue
        inside = [p for p in graph.nodes if (module_name_for(p) or "").startswith(package + ".")]
        importers = sorted({module_name_for(src) or src for target in inside for src in graph.predecessors(target)
                            if not (module_name_for(src) or "").startswith(package + ".")})
        init.write_text(package_docstring(package, sheet, importers), encoding="utf-8")
        updated.append(rel)
    return updated
