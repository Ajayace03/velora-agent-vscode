"""Helpers shared by the fact extractors: parsed trees, names, literals, imports."""
from __future__ import annotations

import ast
from pathlib import Path

from velora.common import GENERATED_MODULE_BYTES, parse_python, read_source
from velora.analysis import ImportRef, ProjectAnalysis


class Trees:
    """Parsed modules of one project (each file parsed once)."""

    def __init__(self, analysis: ProjectAnalysis):
        self.analysis = analysis
        self.root = Path(analysis.root)
        self._cache: dict[str, ast.Module | None] = {}

    def get(self, path: str) -> ast.Module | None:
        if path not in self._cache:
            try:
                source = read_source(self.root / path)
                # A generated multi-megabyte module would add thousands of names to the docs.
                self._cache[path] = None if len(source) > GENERATED_MODULE_BYTES else parse_python(source)
            except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
                self._cache[path] = None
        return self._cache[path]

    def modules(self) -> list[tuple[str, ast.Module]]:
        result = []
        for path in sorted(self.analysis.modules):
            tree = self.get(path)
            if tree is not None:
                result.append((path, tree))
        return result


def dotted(node: ast.AST) -> str:
    """'a.b.c' for Name/Attribute chains, '' otherwise."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def literal(node: ast.AST | None):
    """The value of a constant (str, number, bool, None) or a list/tuple of them; else None."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple)):
        values = [literal(e) for e in node.elts]
        return values if all(v is not None for v in values) else None
    return None


def source(node: ast.AST | None, limit: int = 60) -> str:
    if node is None:
        return ""
    try:
        text = ast.unparse(node)
    except Exception:  # noqa: BLE001
        return ""
    return text if len(text) <= limit else text[:limit - 1] + "…"


def keyword(call: ast.Call, name: str) -> ast.AST | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def first_paragraph(doc: str | None, limit: int = 300) -> str:
    if not doc:
        return ""
    text = doc.strip().split("\n\n", 1)[0]
    text = " ".join(line.strip() for line in text.splitlines())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def first_line(doc: str | None, limit: int = 160) -> str:
    text = first_paragraph(doc, limit * 2)
    sentence = text.split(". ", 1)[0]
    return sentence if len(sentence) <= limit else sentence[:limit - 1] + "…"


def bases(importer: str, module: str, level: int) -> list[str]:
    package = importer.split("/")[:-1]
    if level:
        if level - 1 > len(package):
            return []
        base = package[:len(package) - (level - 1)]
        return [".".join(base + (module.split(".") if module else []))]
    return [module] + ([".".join(package + [module])] if package else [])


class ImportMap:
    """Local names of one module -> (file path of a project module, attribute or '')."""

    def __init__(self, analysis: ProjectAnalysis, path: str, tree: ast.Module):
        self.names: dict[str, tuple[str, str]] = {}
        index = analysis.index
        if index is None:
            return
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    target = self._module(index, path, alias.name, 0)
                    if target:
                        self.names[alias.asname or alias.name.split(".")[0]] = (target, "")
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    local = alias.asname or alias.name
                    sub = self._module(index, path, f"{node.module}.{alias.name}" if node.module else alias.name,
                                       node.level)
                    if sub:
                        self.names[local] = (sub, "")
                        continue
                    owner = self._module(index, path, node.module or "", node.level)
                    if owner:
                        self.names[local] = (owner, alias.name)

    @staticmethod
    def _module(index, importer: str, module: str, level: int) -> str | None:
        for base in bases(importer, module, level):
            if base in index.by_name:
                return index.by_name[base]
        return None

    def resolve(self, node: ast.AST) -> tuple[str, str] | None:
        """`router` -> (file, 'router' attr); `users.router` -> (users file, 'router')."""
        name = dotted(node)
        if not name:
            return None
        head, _, rest = name.partition(".")
        if head not in self.names:
            return None
        target, attr = self.names[head]
        if attr and not rest:
            return target, attr
        if not attr and rest and "." not in rest:
            return target, rest
        return None


def import_ref(module: str, level: int = 0) -> ImportRef:
    return ImportRef(module, (), level, 0)
