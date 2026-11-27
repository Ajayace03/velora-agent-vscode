"""Built-in checks: no external tools, no code executed.

- syntax:  every Python file compiles
- imports: internal imports resolve to a project module
- names:   `from module import name` finds `name` in that module
"""
from __future__ import annotations

import ast
import re
import warnings

from velora.analysis import ImportRef, ProjectAnalysis
from velora.common import GENERATED_MODULE_BYTES, parse_python, read_source
from velora.verify.model import CheckRun, Finding


def check_syntax(analysis: ProjectAnalysis) -> CheckRun:
    run = CheckRun("syntax")
    for path in sorted(analysis.modules):
        try:
            source = read_source(analysis.root / path)
        except (OSError, UnicodeDecodeError) as e:
            run.findings.append(Finding("syntax", "unreadable", path, 0, f"Cannot read {path}: {e}",
                                        symbol=type(e).__name__))
            continue
        facts = analysis.modules.get(path)
        if len(source) > GENERATED_MODULE_BYTES and facts is not None:
            # A generated module: the analysis has parsed it already; compiling it again would
            # build another multi-gigabyte tree. Use what the analysis found.
            if facts.parse_error:
                run.findings.append(Finding("syntax", "syntax-error", path, 0, f"{path}: {facts.parse_error}",
                                            symbol=facts.parse_error))
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # e.g. invalid escape sequences
                compile(source, path, "exec", dont_inherit=True)
        except SyntaxError as e:
            run.findings.append(Finding("syntax", "syntax-error", path, e.lineno or 0,
                                        f"{path}:{e.lineno or 0}: {e.msg}", symbol=e.msg))
        except (ValueError, TypeError) as e:  # e.g. null bytes
            run.findings.append(Finding("syntax", "syntax-error", path, 0, f"{path}: {e}", symbol=str(e)))
    return run


def written_name(ref: ImportRef) -> str:
    return "." * ref.level + ref.module or "."


def check_imports(analysis: ProjectAnalysis, expected: dict[str, set[str]] | None = None) -> CheckRun:
    """Imports that look internal but resolve nowhere. `expected` lists, per file, the
    imports that resolved to a project module in the original project: one of those that
    now resolves nowhere is broken even if it looks like a third-party name (e.g. a
    script's `import helpers` that found helpers.py next to it before the move).

    The run's `data["resolved"]` lists this tree's internally resolved imports per file."""
    run = CheckRun("imports")
    resolved: dict[str, list[str]] = {}
    expected = expected or {}
    for path, facts in sorted(analysis.modules.items()):
        unresolved = set(analysis.unresolved_refs.get(path, []))
        for ref in facts.imports:
            written = written_name(ref)
            if ref in unresolved:
                broken = True
            elif analysis.index is not None and analysis.index.resolve(path, ref)[0]:
                resolved.setdefault(path, []).append(written)
                continue
            else:
                broken = written in expected.get(path, ())
            if broken:
                names = f" (importing {', '.join(ref.names)})" if ref.names else ""
                run.findings.append(Finding(
                    "imports", "unresolved-import", path, ref.line,
                    f"{path}:{ref.line}: '{written}'{names} does not resolve to a project module",
                    symbol=written))
    # Module names in strings (mock.patch("pkg.mod.x"), import_module("pkg.mod")).
    for path, facts in sorted(analysis.modules.items()):
        for value in facts.module_strings:
            if value.startswith(".") or not all(p.isidentifier() for p in value.split(".")):
                continue
            key = f"str:{value}"
            parts = value.split(".")
            found = analysis.index is not None and any(
                analysis.index.resolve(path, ImportRef(".".join(parts[:i]), (), 0, 0))[0]
                for i in range(len(parts), 0, -1))
            if found:
                resolved.setdefault(path, []).append(key)
            elif key in expected.get(path, ()):
                run.findings.append(Finding(
                    "imports", "unresolved-module-string", path, 0,
                    f"{path}: the module named in the string '{value}' (mock.patch, import_module...) no longer exists",
                    symbol=key))
    run.data = {"resolved": {p: sorted(set(v)) for p, v in resolved.items()}}
    return run


# ---------------------------------------------------------------------------
# Names imported from project modules
# ---------------------------------------------------------------------------
def _bind_target(node: ast.AST, names: set[str]) -> None:
    if isinstance(node, ast.Name):
        names.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for element in node.elts:
            _bind_target(element, names)
    elif isinstance(node, ast.Starred):
        _bind_target(node.value, names)


def top_level_names(source: str) -> tuple[set[str], bool]:
    """Names a module defines at import time, and whether it is dynamic (star
    imports, module __getattr__, globals() writes) so missing names can't be judged."""
    if len(source) > GENERATED_MODULE_BYTES:
        return _generated_top_level_names(source)
    try:
        tree = parse_python(source)
    except (SyntaxError, ValueError):
        return set(), True
    names: set[str] = set()
    dynamic = False

    def visit(statements: list[ast.stmt]) -> None:
        nonlocal dynamic
        for node in statements:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
                if node.name == "__getattr__":
                    dynamic = True
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    _bind_target(target, names)
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                _bind_target(node.target, names)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    names.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name == "*":
                        dynamic = True
                    else:
                        names.add(alias.asname or alias.name)
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                _bind_target(node.target, names)
                visit(node.body)
                visit(node.orelse)
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if item.optional_vars is not None:
                        _bind_target(item.optional_vars, names)
                visit(node.body)
            elif isinstance(node, (ast.If, ast.While)):
                visit(node.body)
                visit(node.orelse)
            elif isinstance(node, (ast.Try, ast.TryStar)):
                visit(node.body)
                for handler in node.handlers:
                    if handler.name:
                        names.add(handler.name)
                    visit(handler.body)
                visit(node.orelse)
                visit(node.finalbody)
            elif isinstance(node, ast.Match):
                for case in node.cases:
                    visit(case.body)
            for sub in ast.walk(node):
                if isinstance(sub, ast.NamedExpr):
                    _bind_target(sub.target, names)
    visit(tree.body)
    # Modules that write their own namespace (globals()[...] = ..., setattr(sys.modules...)).
    dynamic = dynamic or any(isinstance(n, ast.Name) and n.id in ("globals", "vars") or
                             isinstance(n, ast.Attribute) and n.attr == "__dict__" for n in ast.walk(tree))
    return names, dynamic


def _bases(importer: str, ref: ImportRef) -> list[str]:
    package = importer.split("/")[:-1]
    if ref.level:
        if ref.level - 1 > len(package):
            return []
        base = package[:len(package) - (ref.level - 1)]
        return [".".join(base + (ref.module.split(".") if ref.module else []))]
    return [ref.module] + ([".".join(package + [ref.module])] if package else [])


_TOP_BINDING = re.compile(r"^(?:(?:class|def|async[ \t]+def)[ \t]+([A-Za-z_]\w*)|([A-Za-z_]\w*)[ \t]*(?::[^=\n]*)?=(?!=))",
                          re.M)


def _generated_top_level_names(source: str) -> tuple[set[str], bool]:
    """top_level_names for a generated module, from its column-0 definitions, assignments and
    import statements (no full parse: see analysis.generated_module_facts)."""
    from velora.analysis import _IMPORT_LINE, _statement_at
    names = {a or b for a, b in _TOP_BINDING.findall(source)}
    dynamic = bool(re.search(r"^def[ \t]+__getattr__|globals\(\)", source, re.M))
    for match in _IMPORT_LINE.finditer(source):
        if source[match.start()] in " \t":
            continue                                    # nested imports bind nothing at module level
        try:
            node = ast.parse(_statement_at(source, match.start()).strip()).body[0]
        except (SyntaxError, ValueError, IndexError):
            continue
        for alias in getattr(node, "names", []):
            if alias.name == "*":
                dynamic = True
            elif isinstance(node, ast.Import):
                names.add(alias.asname or alias.name.split(".")[0])
            else:
                names.add(alias.asname or alias.name)
    return names, dynamic


def check_names(analysis: ProjectAnalysis) -> CheckRun:
    run = CheckRun("names")
    index = analysis.index
    if index is None:
        run.skipped = "no module index"
        return run
    cache: dict[str, tuple[set[str], bool]] = {}

    def defined(path: str) -> tuple[set[str], bool]:
        if path not in cache:
            try:
                cache[path] = top_level_names(read_source(analysis.root / path))
            except (OSError, UnicodeDecodeError):
                cache[path] = (set(), True)
        return cache[path]

    for path, facts in sorted(analysis.modules.items()):
        for ref in facts.imports:
            if not ref.names or ref.names == ("*",):
                continue
            for base in _bases(path, ref):
                if base not in index.by_name and not any(f"{base}.{n}" in index.by_name for n in ref.names):
                    continue
                target = index.by_name.get(base)
                for name in ref.names:
                    if f"{base}.{name}" in index.by_name or target is None:
                        continue
                    names, dynamic = defined(target)
                    if not dynamic and name not in names:
                        run.findings.append(Finding(
                            "names", "missing-name", path, ref.line,
                            f"{path}:{ref.line}: '{name}' is not defined in {base} ({target})", symbol=name))
                break
    return run


def static_checks(analysis: ProjectAnalysis, expected_imports: dict[str, set[str]] | None = None) -> list[CheckRun]:
    return [check_syntax(analysis), check_imports(analysis, expected_imports), check_names(analysis)]

