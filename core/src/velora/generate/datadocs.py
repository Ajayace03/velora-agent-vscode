"""Data, notebook and model docs: a data dictionary, a notebook index and a model card
skeleton, from the files themselves and the code that uses them (no AI).

Privacy: the data dictionary lists column names, inferred types and how many values are
empty; it never copies values out of the data (they may be personal data, and these
docs are committed).
"""
from __future__ import annotations

import ast
import csv
import posixpath
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from velora.analysis import ProjectAnalysis
from velora.facts import FactSheet
from velora.facts.common import Trees
from velora.facts.running import data_flow
from velora.generate.templates import GENERATED_MARK

MAX_READ_BYTES = 50 * 1024 * 1024        # count rows and read columns only for files up to this size
SAMPLE_ROWS = 1000
FILL_IN = "_fill in_"
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?)?|^\d{1,2}/\d{1,2}/\d{2,4}$")
_TABULAR = {".csv": ",", ".tsv": "\t"}
_NUMBERED = re.compile(r"^(\d+)[_\-. ]")


@dataclass
class Column:
    name: str
    type: str
    empty: float          # share of empty values in the sample (0..1)


@dataclass
class DataFile:
    path: str
    size: int
    rows: int | None = None
    columns: list[Column] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)      # JSON objects
    note: str = ""
    read_by: list[str] = field(default_factory=list)
    written_by: list[str] = field(default_factory=list)


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def _type_of(values: list[str]) -> str:
    present = [v.strip() for v in values if v.strip()]
    if not present:
        return "empty"

    def all_match(check) -> bool:
        try:
            return all(check(v) for v in present)
        except ValueError:
            return False

    if all_match(lambda v: int(v) is not None):
        return "integer"
    if all_match(lambda v: float(v) is not None):
        return "number"
    if all(v.lower() in ("true", "false") for v in present):
        return "boolean"
    if all(_DATE.match(v) for v in present):
        return "date"
    return "text"


def describe_tabular(path: Path, delimiter: str) -> tuple[int | None, list[Column]]:
    size = path.stat().st_size
    with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
        sample = handle.read(min(size, 2_000_000))
    reader = csv.reader(io.StringIO(sample), delimiter=delimiter)
    try:
        header = next(reader)
    except StopIteration:
        return 0, []
    rows = [row for _, row in zip(range(SAMPLE_ROWS), reader)]
    columns = []
    for i, name in enumerate(header):
        values = [row[i] if i < len(row) else "" for row in rows]
        empty = sum(1 for v in values if not v.strip()) / len(values) if values else 0.0
        columns.append(Column(name.strip() or f"column {i + 1}", _type_of(values), round(empty, 2)))
    count = None
    if size <= MAX_READ_BYTES:
        with path.open("rb") as handle:
            count = max(0, sum(1 for _ in handle) - 1)
    return count, columns


def describe_file(root: Path, rel: str) -> DataFile:
    path = root / rel
    info = DataFile(rel, path.stat().st_size)
    suffix = path.suffix.lower()
    try:
        if suffix in _TABULAR:
            info.rows, info.columns = describe_tabular(path, _TABULAR[suffix])
        elif suffix == ".json" and info.size <= MAX_READ_BYTES:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, list):
                info.rows = len(data)
                info.keys = sorted({k for item in data[:SAMPLE_ROWS] if isinstance(item, dict) for k in item})[:40]
            elif isinstance(data, dict):
                info.keys = list(data)[:40]
        elif suffix in (".parquet", ".feather", ".xlsx", ".xls", ".pkl", ".pickle", ".h5", ".hdf5", ".npy", ".npz",
                        ".db", ".sqlite"):
            info.note = "binary format: columns not read"
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, csv.Error) as e:
        info.note = f"could not be read ({type(e).__name__})"
    return info


def _normalize(value: str, module_dir: str, root: Path) -> list[str]:
    value = value.replace("\\", "/").removeprefix("./")
    candidates = [value, (PurePosixPath(module_dir) / value).as_posix()]
    out = []
    for candidate in candidates:
        parts = []
        for part in candidate.split("/"):
            if part == "..":
                if parts:
                    parts.pop()
            elif part and part != ".":
                parts.append(part)
        out.append("/".join(parts))
    return out


def usage_map(trees: Trees, files: set[str]) -> dict[str, dict[str, set[str]]]:
    """data file -> {"read": modules, "write": modules}, from the code's literal paths."""
    root = trees.root
    usage: dict[str, dict[str, set[str]]] = {f: {"read": set(), "write": set()} for f in files}
    for path in trees.analysis.modules:
        flow = data_flow(trees, path)
        module_dir = PurePosixPath(path).parent.as_posix()
        for kind, values in (("read", flow["reads"]), ("write", flow["writes"])):
            for value in values:
                for candidate in _normalize(value, module_dir, root):
                    if candidate in usage:
                        usage[candidate][kind].add(path)
                        break
    return usage


def data_files(analysis: ProjectAnalysis, trees: Trees) -> tuple[list[DataFile], list[str]]:
    """(described data files, gitignored data paths)."""
    paths = analysis.inventory.paths("data")
    usage = usage_map(trees, set(paths))
    described = []
    for rel in sorted(paths):
        info = describe_file(analysis.root, rel)
        info.read_by = sorted(usage[rel]["read"])
        info.written_by = sorted(usage[rel]["write"])
        described.append(info)
    data_suffixes = {".csv", ".tsv", ".json", ".parquet", ".xlsx", ".xls", ".feather", ".h5", ".npy", ".zip", ".gz"}
    ignored = sorted(p for p in analysis.inventory.gitignored if PurePosixPath(p).suffix.lower() in data_suffixes)
    return described, ignored


def data_dictionary(files: list[DataFile], ignored: list[str], doc_dir: str) -> str:
    def rel(path: str) -> str:
        return posixpath.relpath(path, doc_dir) if doc_dir else path

    out = [GENERATED_MARK, "# Data", "",
           f"{len(files)} data file(s) in the repository. Generated by Velora from the files and the code that uses "
           "them; columns and types come from the first rows. Fill in the provenance below.", "",
           "| File | Size | Rows | Read by | Written by |", "|---|---|---|---|---|"]
    for f in files:
        readers = ", ".join(f"`{PurePosixPath(m).name}`" for m in f.read_by) or "–"
        writers = ", ".join(f"`{PurePosixPath(m).name}`" for m in f.written_by) or "–"
        rows = f"{f.rows:,}" if f.rows is not None else "–"
        out.append(f"| [`{f.path}`]({rel(f.path)}) | {human_size(f.size)} | {rows} | {readers} | {writers} |")
    for f in files:
        out += ["", f"## `{f.path}`", ""]
        if f.columns:
            out += ["| Column | Type | Empty |", "|---|---|---|"]
            out += [f"| `{c.name.replace('|', '/')}` | {c.type} | {c.empty:.0%} |" for c in f.columns]
        elif f.keys:
            out.append("Keys: " + ", ".join(f"`{k}`" for k in f.keys))
        elif f.note:
            out.append(f"_{f.note}._")
        out += ["", f"- **Source:** {FILL_IN}", f"- **License / terms of use:** {FILL_IN}",
                f"- **Collected / last updated:** {FILL_IN}", f"- **Notes:** {FILL_IN}"]
    if ignored:
        out += ["", "## Not in the repository", "",
                "These files are ignored by git (often because they are large). Describe where to get them:", ""]
        out += [f"- `{p}`: download from {FILL_IN}" for p in ignored[:50]]
    out += ["", "_Structure follows the \"Datasheets for Datasets\" questions: motivation, composition, collection, "
                "uses, distribution and maintenance._"]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# Notebooks
# ---------------------------------------------------------------------------
@dataclass
class NotebookInfo:
    path: str
    title: str
    code_cells: int
    markdown_cells: int
    modules: list[str]
    data: list[str]


def notebook_info(root: Path, rel: str, internal: set[str], data_paths: set[str]) -> NotebookInfo:
    try:
        notebook = json.loads((root / rel).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return NotebookInfo(rel, PurePosixPath(rel).stem, 0, 0, [], [])
    title, code, markdown, modules, data = "", 0, 0, set(), set()
    module_dir = PurePosixPath(rel).parent.as_posix()
    for cell in notebook.get("cells", []):
        source = cell.get("source", "")
        text = "".join(source) if isinstance(source, list) else str(source)
        if cell.get("cell_type") == "markdown":
            markdown += 1
            heading = re.search(r"^#+\s+(.+)$", text, flags=re.M)
            if heading and not title:
                title = heading.group(1).strip()
        elif cell.get("cell_type") == "code":
            code += 1
            cleaned = "\n".join("" if l.lstrip().startswith(("%", "!", "?")) else l for l in text.split("\n"))
            try:
                tree = ast.parse(cleaned)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules |= {a.name for a in node.names if a.name.split(".")[0] in internal}
                elif isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in internal:
                    modules.add(node.module)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) < 260:
                    for candidate in _normalize(node.value, module_dir, root):
                        if candidate in data_paths:
                            data.add(candidate)
    return NotebookInfo(rel, title or PurePosixPath(rel).stem.replace("_", " "), code, markdown,
                        sorted(modules), sorted(data))


def notebook_index(infos: list[NotebookInfo], doc_dir: str) -> str:
    numbered = all(_NUMBERED.match(PurePosixPath(i.path).name) for i in infos)
    ordered = sorted(infos, key=lambda i: (int(_NUMBERED.match(PurePosixPath(i.path).name).group(1))
                                           if numbered else 0, i.path))

    def rel(path: str) -> str:
        return posixpath.relpath(path, doc_dir) if doc_dir else path

    out = [GENERATED_MARK, "# Notebooks", "",
           f"{len(infos)} notebook(s)" + (", in the order their numbers suggest." if numbered else "."), "",
           "| Notebook | Title | Cells (code / text) | Project modules | Data |", "|---|---|---|---|---|"]
    for i in ordered:
        modules = ", ".join(f"`{m}`" for m in i.modules) or "–"
        data = ", ".join(f"`{PurePosixPath(d).name}`" for d in i.data) or "–"
        out.append(f"| [`{PurePosixPath(i.path).name}`]({rel(i.path)}) | {i.title.replace('|', '/')} | "
                   f"{i.code_cells} / {i.markdown_cells} | {modules} | {data} |")
    out += ["", "Open them from the project root with `jupyter lab` after installing the project "
                "(`pip install -e .`), so the project modules import."]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
def model_card(analysis: ProjectAnalysis, trees: Trees, doc_dir: str) -> str | None:
    models = analysis.inventory.paths("model_artifact")
    if not models:
        return None
    usage = usage_map(trees, set(models))

    def rel(path: str) -> str:
        return posixpath.relpath(path, doc_dir) if doc_dir else path

    out = [GENERATED_MARK, "# Models", "", "| File | Size | Written by | Loaded by |", "|---|---|---|---|"]
    for m in sorted(models):
        size = human_size((analysis.root / m).stat().st_size)
        writers = ", ".join(f"`{p}`" for p in sorted(usage[m]["write"])) or "–"
        readers = ", ".join(f"`{p}`" for p in sorted(usage[m]["read"])) or "–"
        out.append(f"| [`{PurePosixPath(m).name}`]({rel(m)}) | {size} | {writers} | {readers} |")
    for heading, hint in (("Intended use", "What the model is for, and what it must not be used for."),
                          ("Training data", "Which data (see the data docs), how it was split, any filtering."),
                          ("Evaluation", "Metrics, on which data, and the results."),
                          ("Limitations", "Where it is known to perform badly."),
                          ("Ethical considerations", "Risks, affected groups, mitigations."),
                          ("How to reproduce", "The commands that train and evaluate it.")):
        out += ["", f"## {heading}", "", f"{FILL_IN}: {hint}"]
    out += ["", "_Headings follow the model card practice (Mitchell et al., 2019; Hugging Face model cards)._"]
    return "\n".join(out) + "\n"


def doc_location(paths: list[str], folder: str, fallback: str) -> str:
    """Where a doc goes: README.md inside `folder` when the files live there, else `fallback`."""
    inside = [p for p in paths if p.startswith(folder + "/")]
    return f"{folder}/README.md" if paths and len(inside) == len(paths) else fallback


def render_data_docs(analysis: ProjectAnalysis, sheet: FactSheet) -> dict[str, str]:
    """Relative path -> Markdown, for the docs that apply to this project."""
    trees = Trees(analysis)
    out: dict[str, str] = {}
    files, ignored = data_files(analysis, trees)
    if files or ignored:
        location = doc_location([f.path for f in files], "data", "docs/DATA.md")
        out[location] = data_dictionary(files, ignored, PurePosixPath(location).parent.as_posix())
    notebooks = analysis.inventory.paths("notebook")
    if notebooks:
        internal = analysis.index.top_level if analysis.index else set()
        infos = [notebook_info(analysis.root, n, internal, set(analysis.inventory.paths("data"))) for n in notebooks]
        location = doc_location(notebooks, "notebooks", "docs/NOTEBOOKS.md")
        out[location] = notebook_index(infos, PurePosixPath(location).parent.as_posix())
    models = analysis.inventory.paths("model_artifact")
    location = doc_location(models, "models", "docs/MODELS.md")
    card = model_card(analysis, trees, PurePosixPath(location).parent.as_posix())
    if card:
        out[location] = card
    return out
