"""How the project is run: entry points, console scripts, server commands per framework,
and the order of a script pipeline (data flow first, then stage names)."""
from __future__ import annotations

import ast
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import networkx as nx

from velora.common import module_name_for
from velora.facts.common import Trees, dotted, first_line, keyword, literal

STAGES = ["download", "fetch", "collect", "ingest", "load", "prepare", "clean", "preprocess", "process",
          "feature", "split", "train", "fit", "tune", "evaluate", "eval", "validate", "score", "predict", "infer",
          "plot", "visual", "report", "summar", "export", "deploy", "serve"]
_READ_CALLS = {"read_csv", "read_parquet", "read_excel", "read_json", "read_table", "read_feather", "read_pickle",
               "loadtxt", "genfromtxt", "imread", "load_workbook", "read_text", "read_bytes"}
_WRITE_CALLS = {"to_csv", "to_parquet", "to_excel", "to_json", "to_pickle", "to_feather", "savefig", "savetxt",
                "imwrite", "write_text", "write_bytes", "save"}
_NUMBERED = re.compile(r"^(\d+)[_\-. ]")


@dataclass
class RunCommand:
    command: str               # "uvicorn shop.app:app --reload"
    kind: str                  # script, module, console-script, server
    target: str                # the file (or module:object) it runs
    description: str = ""


@dataclass
class Pipeline:
    steps: list[str] = field(default_factory=list)      # entry-point files in order
    reason: str = ""                                    # "numbered", "data flow", "stage names"
    data: dict[str, dict] = field(default_factory=dict)  # file -> {"reads": [...], "writes": [...]}


def _is_installed_module(path: str, root: Path) -> bool:
    """A module importable as a dotted name: under src/, or inside a package."""
    parts = path.split("/")
    if parts[0] == "src":
        return True
    return len(parts) > 1 and (root / "/".join(parts[:-1]) / "__init__.py").exists()


def console_scripts(root: Path) -> dict[str, str]:
    try:
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    scripts = (data.get("project") or {}).get("scripts") or {}
    return {str(k): str(v) for k, v in scripts.items()}


def find_run_commands(trees: Trees, web_objects: dict) -> list[RunCommand]:
    analysis = trees.analysis
    root = trees.root
    commands: list[RunCommand] = []
    for name, target in sorted(console_scripts(root).items()):
        commands.append(RunCommand(name, "console-script", target))
    if (root / "manage.py").exists():
        commands.append(RunCommand("python manage.py runserver", "server", "manage.py", "Django development server"))
    for (path, var), obj in sorted(web_objects.items()):
        if obj.kind != "app":
            continue
        module = module_name_for(path) or path
        if obj.framework == "fastapi":
            commands.append(RunCommand(f"uvicorn {module}:{var} --reload", "server", f"{module}:{var}",
                                       "FastAPI development server"))
        elif obj.framework == "flask":
            app = module if var == "app" else f"{module}:{var}"
            commands.append(RunCommand(f"flask --app {app} run --debug", "server", app, "Flask development server"))
    for path, facts in sorted(analysis.modules.items()):
        imported = {ref.module.split(".")[0] for ref in facts.imports}
        if "streamlit" in imported and not facts.is_entry_point:
            commands.append(RunCommand(f"streamlit run {path}", "server", path, "Streamlit app"))
    for path, facts in sorted(analysis.modules.items()):
        if not facts.is_entry_point or path == "manage.py":
            continue
        module = module_name_for(path)
        if module and _is_installed_module(path, root):
            commands.append(RunCommand(f"python -m {module}", "module", path, first_line(facts.doc)))
        else:
            commands.append(RunCommand(f"python {path}", "script", path, first_line(facts.doc)))
    return commands


def _data_arg(call: ast.Call, params: dict[str, str]) -> str | None:
    arg = call.args[0] if call.args else keyword(call, "path") or keyword(call, "fname") or keyword(call, "file")
    value = literal(arg)
    if isinstance(value, str):
        return value
    if isinstance(arg, ast.Name) and arg.id in params:
        return params[arg.id]
    return None


def data_flow(trees: Trees, path: str) -> dict[str, list[str]]:
    """Files a module reads and writes, from calls with literal paths (or parameter defaults)."""
    tree = trees.get(path)
    reads, writes = [], []
    if tree is None:
        return {"reads": reads, "writes": writes}
    params: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = node.args
            for arg, default in zip(a.args[len(a.args) - len(a.defaults):], a.defaults):
                if isinstance(literal(default), str):
                    params[arg.arg] = literal(default)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        leaf = dotted(node.func).rsplit(".", 1)[-1] or (node.func.attr if isinstance(node.func, ast.Attribute) else "")
        target = None
        if leaf == "open":
            target = _data_arg(node, params)
            mode = literal(node.args[1]) if len(node.args) > 1 else literal(keyword(node, "mode"))
            bucket = writes if isinstance(mode, str) and any(c in mode for c in "wax") else reads
        elif leaf in _READ_CALLS or leaf == "load" and node.args:
            target, bucket = _data_arg(node, params), reads
        elif leaf in _WRITE_CALLS:
            target, bucket = _data_arg(node, params), writes
        else:
            continue
        if target and PurePosixPath(target).suffix and target not in bucket:
            bucket.append(target)
    return {"reads": reads, "writes": writes}


def find_pipeline(trees: Trees) -> Pipeline:
    analysis = trees.analysis
    entries = sorted(p for p, f in analysis.modules.items() if f.is_entry_point and p != "manage.py"
                     and not p.rsplit("/", 1)[-1].startswith("test_"))
    if len(entries) < 2:
        return Pipeline()
    names = {p: PurePosixPath(p).stem for p in entries}
    numbers = {p: m.group(1) for p, n in names.items() if (m := _NUMBERED.match(n))}
    if len(numbers) == len(entries):
        return Pipeline(sorted(entries, key=lambda p: int(numbers[p])), "numbered")

    flows = {}
    for path in entries:   # a script and the project modules it imports
        reads, writes = [], []
        for module in [path] + sorted(nx.descendants(analysis.graph, path) if path in analysis.graph else []):
            flow = data_flow(trees, module)
            reads += [r for r in flow["reads"] if r not in reads]
            writes += [w for w in flow["writes"] if w not in writes]
        flows[path] = {"reads": reads, "writes": writes}
    graph = nx.DiGraph()
    graph.add_nodes_from(entries)
    for a in entries:
        for b in entries:
            if a != b and set(flows[a]["writes"]) & (set(flows[b]["reads"]) - set(flows[b]["writes"])):
                graph.add_edge(a, b)

    def stage(path: str) -> tuple[int, str]:
        stem = names[path].lower()
        return next((i for i, s in enumerate(STAGES) if s in stem), len(STAGES)), stem

    if graph.number_of_edges() and nx.is_directed_acyclic_graph(graph):
        order = list(nx.lexicographical_topological_sort(graph, key=lambda p: stage(p)))
        return Pipeline(order, "data flow", flows)
    staged = [p for p in entries if stage(p)[0] < len(STAGES)]
    if len(staged) >= 2:   # e.g. train.py, evaluate.py; one "cleanup.py" alone is no pipeline
        return Pipeline(sorted(staged, key=stage), "stage names", {p: flows[p] for p in staged})
    return Pipeline()
