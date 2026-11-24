"""The public API of each module: classes, functions and constants with signatures,
first docstring paragraphs and line numbers (for the reference docs)."""
from __future__ import annotations

import ast
from dataclasses import dataclass, field

from velora.common import module_name_for
from velora.facts.common import Trees, dotted, first_paragraph, literal, source


@dataclass
class Symbol:
    kind: str                        # class, function, async function, method, property, constant
    name: str
    signature: str = ""              # "(user_id: int, *, limit: int = 20) -> list[User]"
    doc: str = ""
    line: int = 0
    bases: list[str] = field(default_factory=list)
    decorators: list[str] = field(default_factory=list)
    raises: list[str] = field(default_factory=list)
    value: str = ""                  # constants: their literal value when short
    members: list["Symbol"] = field(default_factory=list)


@dataclass
class ModuleApi:
    module: str                      # dotted name ("shop.billing")
    path: str
    doc: str
    symbols: list[Symbol]
    explicit_all: bool = False       # names come from __all__
    is_test: bool = False


def _arg(arg: ast.arg, default: ast.AST | None) -> str:
    text = arg.arg + (f": {source(arg.annotation, 50)}" if arg.annotation is not None else "")
    if default is not None:
        text += f" = {source(default, 40)}" if arg.annotation is not None else f"={source(default, 40)}"
    return text


def signature(node: ast.FunctionDef | ast.AsyncFunctionDef, drop_self: bool = False) -> str:
    a = node.args
    positional = a.posonlyargs + a.args
    defaults = [None] * (len(positional) - len(a.defaults)) + list(a.defaults)
    parts = []
    for i, (arg, default) in enumerate(zip(positional, defaults)):
        if drop_self and i == 0 and arg.arg in ("self", "cls"):
            continue
        parts.append(_arg(arg, default))
        if a.posonlyargs and i == len(a.posonlyargs) - 1:
            parts.append("/")
    if a.vararg:
        parts.append("*" + _arg(a.vararg, None))
    elif a.kwonlyargs:
        parts.append("*")
    parts += [_arg(arg, default) for arg, default in zip(a.kwonlyargs, a.kw_defaults)]
    if a.kwarg:
        parts.append("**" + _arg(a.kwarg, None))
    returns = f" -> {source(node.returns, 50)}" if node.returns is not None else ""
    return f"({', '.join(parts)}){returns}"


def _raises(node: ast.AST) -> list[str]:
    names = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.Raise) and sub.exc is not None:
            exc = sub.exc.func if isinstance(sub.exc, ast.Call) else sub.exc
            name = dotted(exc)
            if name and name not in names:
                names.append(name)
    return names[:6]


def _function(node: ast.FunctionDef | ast.AsyncFunctionDef, method: bool = False) -> Symbol:
    decorators = [dotted(d.func if isinstance(d, ast.Call) else d) for d in node.decorator_list]
    kind = "property" if "property" in decorators else (
        "method" if method else ("async function" if isinstance(node, ast.AsyncFunctionDef) else "function"))
    return Symbol(kind, node.name, signature(node, drop_self=method), first_paragraph(ast.get_docstring(node)),
                  node.lineno, decorators=[d for d in decorators if d], raises=_raises(node))


def _public(name: str) -> bool:
    return not name.startswith("_")


def module_api(path: str, tree: ast.Module, is_test: bool = False) -> ModuleApi:
    explicit = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets):
            value = literal(node.value)
            if isinstance(value, list):
                explicit = set(map(str, value))
    wanted = (lambda n: n in explicit) if explicit is not None else _public
    symbols = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and wanted(node.name):
            symbols.append(_function(node))
        elif isinstance(node, ast.ClassDef) and wanted(node.name):
            members = [_function(n, method=True) for n in node.body
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and (_public(n.name) or n.name == "__init__")]
            fields = [Symbol("field", n.target.id, source(n.annotation, 50), line=n.lineno,
                             value=source(n.value, 40) if n.value is not None else "")
                      for n in node.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
                      and _public(n.target.id)]
            init = next((m for m in members if m.name == "__init__"), None)
            symbols.append(Symbol(
                "class", node.name, init.signature if init else "", first_paragraph(ast.get_docstring(node)),
                node.lineno, bases=[source(b, 50) for b in node.bases],
                decorators=[dotted(d.func if isinstance(d, ast.Call) else d) for d in node.decorator_list],
                members=fields + [m for m in members if m.name != "__init__"]))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and target.id.isupper() and wanted(target.id) and node.value is not None:
                    symbols.append(Symbol("constant", target.id, line=node.lineno, value=source(node.value, 60)))
    return ModuleApi(module_name_for(path) or path, path, first_paragraph(ast.get_docstring(tree)), symbols,
                     explicit is not None, is_test)


def find_api(trees: Trees) -> list[ModuleApi]:
    kinds = trees.analysis.inventory.kinds()
    result = []
    for path, tree in trees.modules():
        leaf = path.rsplit("/", 1)[-1]
        if leaf.startswith("_") and leaf != "__init__.py":
            continue                              # private modules
        api = module_api(path, tree, is_test=kinds.get(path) == "test")
        if api.symbols or api.doc:
            result.append(api)
    return result
