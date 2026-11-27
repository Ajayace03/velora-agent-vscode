"""Local code analysis: per-module facts, the internal import graph, cycles and frameworks.

Everything here is computed from the source with `ast`; nothing is sent anywhere.
"""
from __future__ import annotations

import ast
import functools
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import networkx as nx

from velora.common import GENERATED_MODULE_BYTES, module_names_for_existing, parse_python, read_source
from velora.scan import ASSET_SUFFIXES, DATA_SUFFIXES, MODEL_SUFFIXES, Inventory, scan_project

_FILE_SUFFIXES = DATA_SUFFIXES | MODEL_SUFFIXES | ASSET_SUFFIXES | {".json", ".yaml", ".yml", ".txt", ".ipynb"}

# Calls whose first string argument is usually a file path.
_PATH_CALLS = {"open", "Path", "read_csv", "read_parquet", "read_excel", "read_json", "read_table",
               "read_feather", "read_pickle", "load", "loadtxt", "genfromtxt", "imread", "to_csv",
               "to_parquet", "savefig", "load_workbook", "connect"}
# Calls whose first string argument names a module.
_MODULE_STRING_CALLS = {"patch", "dict", "import_module", "reload", "find_spec"}  # dict: mock.patch.dict
_STDLIB = set(sys.stdlib_module_names) | {"__future__"}

FRAMEWORK_IMPORTS = {
    "django": "django", "flask": "flask", "fastapi": "fastapi", "streamlit": "streamlit",
    "pandas": "data-science", "numpy": "data-science", "sklearn": "data-science", "scipy": "data-science",
    "torch": "data-science", "tensorflow": "data-science", "keras": "data-science",
    "matplotlib": "data-science", "seaborn": "data-science", "xgboost": "data-science",
    "pytest": "pytest",
}


@dataclass(frozen=True)
class ImportRef:
    module: str           # as written ("" for `from . import x`)
    names: tuple[str, ...]  # imported names for `from` imports; () for `import x`
    level: int            # number of leading dots
    line: int


@dataclass
class ModuleFacts:
    path: str
    doc: str = ""
    classes: list[str] = field(default_factory=list)
    functions: list[str] = field(default_factory=list)
    imports: list[ImportRef] = field(default_factory=list)
    is_entry_point: bool = False
    data_paths: list[str] = field(default_factory=list)
    module_strings: list[str] = field(default_factory=list)
    env_vars: list[str] = field(default_factory=list)
    creates_flask_app: bool = False
    parse_error: str | None = None


@dataclass
class ProjectAnalysis:
    root: Path
    inventory: Inventory
    modules: dict[str, ModuleFacts]          # path -> facts (Python files, tests included)
    graph: nx.DiGraph                        # path -> internal paths it imports
    unresolved: dict[str, list[str]]         # path -> internal-looking imports that resolve nowhere
    third_party: set[str]                    # top-level names of external imports
    frameworks: list[str]
    cycles: list[list[str]]
    unresolved_refs: dict[str, list[ImportRef]] = field(default_factory=dict)  # same, with lines
    index: "ModuleIndex | None" = None

    def importers(self, path: str) -> set[str]:
        return set(self.graph.predecessors(path)) if path in self.graph else set()

    def env_vars(self) -> list[str]:
        return sorted({v for m in self.modules.values() for v in m.env_vars})


# ---------------------------------------------------------------------------
# Per-file facts
# ---------------------------------------------------------------------------
def _first_line(text: str | None, limit: int = 160) -> str:
    text = (text or "").strip()
    return text.splitlines()[0][:limit] if text else ""


def _call_name(func: ast.expr) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _is_main_guard(node: ast.If) -> bool:
    test = node.test
    return (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id == "__name__"
            and any(isinstance(c, ast.Constant) and c.value == "__main__" for c in test.comparators))


def _env_var_name(node: ast.AST) -> str | None:
    """`os.getenv("X")`, `os.environ.get("X")`, `os.environ["X"]` -> "X"."""
    if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) \
            and isinstance(node.args[0].value, str):
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "getenv":
            return node.args[0].value
        if isinstance(func, ast.Attribute) and func.attr == "get" and isinstance(func.value, ast.Attribute) \
                and func.value.attr == "environ":
            return node.args[0].value
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "environ" \
            and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
        return node.slice.value
    return None


def _looks_like_file(value: str) -> bool:
    """A short string naming a data, model or asset file, such as "data/sales.csv"."""
    if not value or len(value) > 200 or any(c in value for c in "\n\t{}%<>*?|\"'") or " " in value.strip():
        return False
    suffix = PurePosixPath(value.replace("\\", "/")).suffix.lower()
    return suffix in _FILE_SUFFIXES


@functools.lru_cache(maxsize=4)
def _big_module_facts(source: str, path: str) -> "ModuleFacts":
    """module_facts for big files, remembered: a run analyses the project several times, and
    walking a multi-megabyte module's tree each time dominated the run. Nothing changes a
    ModuleFacts after it is built, so sharing one is safe."""
    if len(source) > GENERATED_MODULE_BYTES:
        return generated_module_facts(source, path)
    return module_facts(source, path)


_IMPORT_LINE = re.compile(r"^[ \t]*(?:from[ \t]+\.*[\w.]*[ \t]+import\b|import[ \t]+[\w.])", re.M)
_TOP_DEF = re.compile(r"^(class|def|async[ \t]+def)[ \t]+([A-Za-z_]\w*)", re.M)


def _statement_at(source: str, start: int) -> str:
    """The import statement starting at `start`: one line, plus continuation lines for a
    trailing backslash or an open parenthesis."""
    end = source.find("\n", start)
    end = len(source) if end < 0 else end
    statement = source[start:end]
    while statement.rstrip().endswith("\\") or statement.count("(") > statement.count(")"):
        if end >= len(source):
            break
        nxt = source.find("\n", end + 1)
        nxt = len(source) if nxt < 0 else nxt
        statement += "\n" + source[end + 1:nxt]
        end = nxt
    return statement


def generated_module_facts(source: str, path: str) -> ModuleFacts:
    """Facts of a generated module (over GENERATED_MODULE_BYTES) from its import lines and
    top-level definitions, without parsing the whole file: the syntax tree of a 20 MB module
    takes gigabytes of memory, and generated code needs only its imports checked."""
    facts = ModuleFacts(path=path)
    line, last = 1, 0
    for match in _IMPORT_LINE.finditer(source):
        line += source.count("\n", last, match.start())
        last = match.start()
        try:
            node = ast.parse(_statement_at(source, match.start()).strip()).body[0]
        except (SyntaxError, ValueError, IndexError):
            continue
        if isinstance(node, ast.Import):
            facts.imports += [ImportRef(alias.name, (), 0, line) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            facts.imports.append(ImportRef(node.module or "", tuple(a.name for a in node.names), node.level or 0, line))
    for kind, name in _TOP_DEF.findall(source):
        if not name.startswith("_"):
            (facts.classes if kind == "class" else facts.functions).append(name)
    facts.is_entry_point = bool(re.search(r"^if[ \t]+__name__[ \t]*==", source, re.M))
    return facts


def module_facts(source: str, path: str) -> ModuleFacts:
    facts = ModuleFacts(path=path)
    try:
        tree = parse_python(source)
    except (SyntaxError, ValueError) as e:
        facts.parse_error = f"{type(e).__name__}: {e}"
        return facts

    facts.doc = _first_line(ast.get_docstring(tree))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            facts.classes.append(node.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            facts.functions.append(node.name)
        elif isinstance(node, ast.If) and _is_main_guard(node):
            facts.is_entry_point = True

    env, data_paths, module_strings = set(), [], []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                facts.imports.append(ImportRef(alias.name, (), 0, node.lineno))
        elif isinstance(node, ast.ImportFrom):
            names = tuple(a.name for a in node.names)
            facts.imports.append(ImportRef(node.module or "", names, node.level or 0, node.lineno))
        elif isinstance(node, ast.Call):
            name = _call_name(node.func)
            if name == "Flask":
                facts.creates_flask_app = True
            first = node.args[0] if node.args else None
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                value = first.value
                if name in _PATH_CALLS and ("/" in value or "." in PurePosixPath(value).name) \
                        and "\n" not in value and len(value) < 260:
                    data_paths.append(value)
                elif name in _MODULE_STRING_CALLS and value.replace(".", "").replace("_", "").isalnum():
                    module_strings.append(value)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and _looks_like_file(node.value):
            data_paths.append(node.value)  # e.g. default arguments: def load(path="sales.csv")
        var = _env_var_name(node)
        if var:
            env.add(var)
    facts.env_vars = sorted(env)
    facts.data_paths = sorted(set(data_paths))
    facts.module_strings = sorted(set(module_strings))
    return facts


# ---------------------------------------------------------------------------
# Import resolution and the project graph
# ---------------------------------------------------------------------------
class ModuleIndex:
    """Maps importable dotted names to file paths, with the same rules the import
    rewriter uses: root-level names first, then names next to the importing script."""

    def __init__(self, python_paths: Iterable[str]):
        self.by_name: dict[str, str] = {}
        self.top_level: set[str] = set()
        alternates: dict[str, str] = {}
        for path in python_paths:
            names = module_names_for_existing(path)
            if not names:
                continue
            self.by_name[names[0]] = path
            for alt in names[1:]:
                alternates.setdefault(alt, path)
        for name, path in alternates.items():
            self.by_name.setdefault(name, path)
        self.top_level = {name.split(".")[0] for name in self.by_name}
        # Folders that hold modules are importable as namespace packages too.
        self.namespaces = {".".join(name.split(".")[:i]) for name in self.by_name
                           for i in range(1, name.count(".") + 1)}

    def _candidates(self, package: list[str], name: str) -> list[str]:
        return [name] + ([".".join(package + [name])] if package else [])

    def resolve(self, importer: str, ref: ImportRef) -> tuple[list[str], bool]:
        """Returns (internal paths the import refers to, looks_internal)."""
        package = importer.split("/")[:-1]
        if ref.level:
            if ref.level - 1 > len(package):
                return [], True
            base = package[:len(package) - (ref.level - 1)]
            bases = [".".join(base + (ref.module.split(".") if ref.module else []))]
        else:
            bases = self._candidates(package, ref.module)

        for base in bases:
            found = []
            if ref.names and ref.names != ("*",):
                for n in ref.names:
                    sub = f"{base}.{n}" if base else n
                    if sub in self.by_name:
                        found.append(self.by_name[sub])
                    elif base in self.by_name:
                        found.append(self.by_name[base])
            elif base in self.by_name:
                found.append(self.by_name[base])
            if found:
                return sorted(set(found)), True
            if base in self.namespaces and not ref.names:
                return [], True

        top = (ref.module or "").split(".")[0]
        looks_internal = bool(ref.level) or (top in self.top_level and top not in _STDLIB)
        return [], looks_internal


def detect_frameworks(inventory: Inventory, third_party: set[str]) -> list[str]:
    found = {FRAMEWORK_IMPORTS[name] for name in third_party if name in FRAMEWORK_IMPORTS}
    paths = set(inventory.paths())
    if "manage.py" in paths:
        found.add("django")
    if inventory.paths("notebook") and len(inventory.paths("notebook")) >= 2:
        found.add("data-science")
    return sorted(found)


def analyze_project(root: Path, extra_ignored: Iterable[Path] = (), inventory: Inventory | None = None,
                    internal_hint: Iterable[str] = ()) -> ProjectAnalysis:
    """Analyzes a project. `internal_hint` adds top-level names that should count as
    internal (used to judge a restructured project against its original)."""
    root = Path(root).resolve()
    inventory = inventory or scan_project(root, extra_ignored)
    python_paths = [f.path for f in inventory.files if f.kind in ("python", "test") or
                    (f.kind == "root" and f.path.endswith(".py"))]

    modules: dict[str, ModuleFacts] = {}
    for path in python_paths:
        try:
            source = read_source(root / path)
        except (OSError, UnicodeDecodeError) as e:
            modules[path] = ModuleFacts(path=path, parse_error=str(e))
            continue
        modules[path] = _big_module_facts(source, path) if len(source) > 100_000 else module_facts(source, path)

    index = ModuleIndex(python_paths)
    index.top_level |= set(internal_hint)
    graph = nx.DiGraph()
    graph.add_nodes_from(python_paths)
    unresolved: dict[str, list[str]] = {}
    unresolved_refs: dict[str, list[ImportRef]] = {}
    third_party: set[str] = set()
    for path, facts in modules.items():
        for ref in facts.imports:
            targets, looks_internal = index.resolve(path, ref)
            for target in targets:
                if target != path:
                    graph.add_edge(path, target)
            if not targets:
                top = ref.module.split(".")[0] if ref.module else ""
                if looks_internal:
                    written = "." * ref.level + ref.module
                    unresolved.setdefault(path, []).append(written or ".")
                    unresolved_refs.setdefault(path, []).append(ref)
                elif top and top not in _STDLIB:
                    third_party.add(top)

    cycles = [sorted(c) for c in nx.strongly_connected_components(graph) if len(c) > 1]
    return ProjectAnalysis(root=root, inventory=inventory, modules=modules, graph=graph,
                           unresolved=unresolved, third_party=third_party,
                           frameworks=detect_frameworks(inventory, third_party), cycles=sorted(cycles),
                           unresolved_refs=unresolved_refs, index=index)
