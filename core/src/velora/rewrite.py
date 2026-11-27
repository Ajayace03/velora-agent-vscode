"""Keeps a restructured project working: rewrites everything that refers to moved files.

- Python imports (absolute, relative, `import a.b` together with its `a.b.x` uses)
- string literals naming moved data files (`pd.read_csv("sales.csv")`)
- imports and data paths inside Jupyter notebooks
- paths and `module:function` entry points in config files (pyproject, Dockerfile, CI...)

Rewrites happen on a temporary copy; anything that cannot be rewritten confidently is
left as it is and reported.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import libcst as cst
from libcst.helpers import get_full_name_for_node

from velora.common import (
    import_package_parts, module_name_for, module_names_for_existing, newline_of, read_exact, read_source,
    write_exact, write_source,
)

# Calls whose first string argument names a module (or something inside one).
MODULE_STRING_CALLS = {"patch", "dict", "import_module", "reload", "find_spec", "__import__"}
# Imports by a computed name: they cannot be rewritten, so each one is reported.
DYNAMIC_IMPORT_CALLS = {"import_module", "__import__"}

# Config files whose text may name moved files or modules.
CONFIG_FILE_NAMES = {"pyproject.toml", "setup.cfg", "setup.py", "tox.ini", "makefile", "dockerfile",
                     "procfile", "docker-compose.yml", "docker-compose.yaml", "noxfile.py",
                     ".pre-commit-config.yaml", "justfile"}


def build_module_mapping(file_mapping: dict) -> dict:
    """Map each internal module's old dotted name(s) to its new dotted name.

    New names follow the src layout (src/pkg/mod.py -> pkg.mod). Old modules under
    src/ are reachable by both `src.pkg.mod` and `pkg.mod`; a name that belongs to
    another module exactly (e.g. a root-level module) takes precedence.
    """
    exact, alternates = {}, {}
    for src, dst in file_mapping.items():
        new = module_name_for(dst)
        names = module_names_for_existing(src)
        if not new or not names:
            continue
        exact[names[0]] = new
        for alt in names[1:]:
            alternates.setdefault(alt, new)
    return {**alternates, **exact}


def build_data_mapping(file_mapping: dict) -> dict:
    """Moved non-Python files: old relative path -> new relative path."""
    return {src: dst for src, dst in file_mapping.items() if not src.endswith(".py") and src != dst}


def _dotted_node(name: str):
    """Build the LibCST node for a dotted module name such as 'pkg.utils'."""
    parts = name.split(".")
    node = cst.Name(parts[0])
    for part in parts[1:]:
        node = cst.Attribute(value=node, attr=cst.Name(part))
    return node


def _normalize_path(value: str) -> str:
    return value.replace("\\", "/").removeprefix("./")


class ImportRefactorTransformer(cst.CSTTransformer):
    """
    Rewrites a file's references to other project files after the move.

    Imports: absolute (`import utils`, `from utils import x`), relative (`from .utils
    import x`) and dotted without alias (`import pkg.mod` plus every `pkg.mod.x` use).
    New absolute imports follow the src layout (`from pkg.utils import x`).

    Data paths: string literals equal to a moved file's path are replaced by its new
    path — relative to the project root for scripts, or to the file's own new folder
    when `paths_relative_to_file` is set (notebooks run from their own folder).
    Anything it cannot resolve confidently is left untouched and reported in `warnings`.
    """
    def __init__(self, current_file_rel_path: str, file_mapping: dict, module_mapping: dict,
                 data_mapping: dict | None = None, paths_relative_to_file: bool = False):
        self.current_file_rel_path = current_file_rel_path
        self.module_mapping = module_mapping
        self.data_mapping = data_mapping or {}
        self.paths_relative_to_file = paths_relative_to_file
        # The package containing a file is its directory (also true for __init__.py).
        self.old_package = current_file_rel_path.split("/")[:-1]
        new_path = file_mapping.get(current_file_rel_path, current_file_rel_path)
        self.new_dir = PurePosixPath(new_path).parent
        # New imports are written in src-layout terms (src/ is not a package).
        self.new_package = import_package_parts(new_path)
        self.attribute_renames: dict[str, str] = {}   # `import a.b` -> uses of a.b.* become new.b.*
        self.warnings: list[str] = []
        self.data_rewrites: list[tuple[str, str]] = []
        self.module_rewrites: list[tuple[str, str]] = []   # module names in mock.patch(...) etc.

    def _absolute_candidates(self, name: str):
        """Old dotted names an absolute import could refer to.

        Run from the project root, `import utils` finds the root-level `utils`; run as a
        script, it finds `utils` next to the script. Root-level wins when both exist.
        """
        candidates = [name]
        if self.old_package:
            candidates.append(".".join(self.old_package + [name]))
        return candidates

    # --- `import a`, `import a.b as c`, `import a.b` -----------------------------------
    def leave_Import(self, original_node: cst.Import, updated_node: cst.Import) -> cst.Import:
        new_names = []
        changed = False
        for alias in updated_node.names:
            full = get_full_name_for_node(alias.name)
            new = next((self.module_mapping[c] for c in self._absolute_candidates(full)
                        if c in self.module_mapping), None)
            if new is None or new == full:
                new_names.append(alias)
                continue
            if alias.asname is None and "." in full:
                # `import a.b` binds `a` and code uses `a.b.x`: import the new dotted name
                # and rewrite those uses (see leave_Attribute).
                self.attribute_renames[full] = new
                new_names.append(alias.with_changes(name=_dotted_node(new)))
                changed = True
                continue
            asname = alias.asname or cst.AsName(name=cst.Name(full))
            new_names.append(alias.with_changes(name=_dotted_node(new), asname=asname))
            changed = True
        return updated_node.with_changes(names=new_names) if changed else updated_node

    def leave_Attribute(self, original_node: cst.Attribute, updated_node: cst.Attribute):
        if self.attribute_renames:
            full = get_full_name_for_node(updated_node)
            if full in self.attribute_renames:
                return _dotted_node(self.attribute_renames[full])
        return updated_node

    # --- module names in strings: mock.patch("pkg.mod.x"), import_module("pkg.mod") -----
    def module_string(self, value: str) -> str | None:
        """The new spelling of a dotted name that starts with a moved module, or None."""
        if not value or value.startswith(".") or not all(p.isidentifier() for p in value.split(".")):
            return None
        parts = value.split(".")
        for i in range(len(parts), 0, -1):
            prefix = ".".join(parts[:i])
            new = next((self.module_mapping[c] for c in self._absolute_candidates(prefix) if c in self.module_mapping), None)
            if new is not None:
                result = ".".join([new] + parts[i:])
                return result if result != value else None
        return None

    def leave_Call(self, original_node: cst.Call, updated_node: cst.Call) -> cst.Call:
        name = get_full_name_for_node(updated_node.func) or ""
        last = name.rsplit(".", 1)[-1]
        if name in ("sys.path.insert", "sys.path.append"):
            self.warnings.append(f"changes sys.path ({_snippet(updated_node)}); check that the path still "
                                 "points at the right folder after the move")
            return updated_node
        if last not in MODULE_STRING_CALLS or (last == "dict" and not name.endswith("patch.dict")):
            return updated_node
        if not updated_node.args or updated_node.args[0].keyword is not None:
            return updated_node
        arg = updated_node.args[0]
        if not isinstance(arg.value, cst.SimpleString):
            if last in DYNAMIC_IMPORT_CALLS:
                self.warnings.append(f"imports a module by a computed name ({_snippet(updated_node)}); "
                                     "Velora cannot rewrite it, so check the module names after the move")
            return updated_node
        try:
            value = arg.value.evaluated_value
        except Exception:  # noqa: BLE001 - unusual escapes: leave alone
            return updated_node
        new = self.module_string(value) if isinstance(value, str) else None
        if new is None:
            return updated_node
        quote = arg.value.quote
        literal = arg.value.with_changes(value=f"{arg.value.prefix}{quote}{new}{quote}")
        self.module_rewrites.append((value, new))
        return updated_node.with_changes(args=[arg.with_changes(value=literal), *updated_node.args[1:]])

    # --- data-file paths in string literals --------------------------------------------
    def leave_SimpleString(self, original_node: cst.SimpleString, updated_node: cst.SimpleString):
        if not self.data_mapping:
            return updated_node
        try:
            value = updated_node.evaluated_value
        except Exception:  # noqa: BLE001 - unusual escapes: leave alone
            return updated_node
        if not isinstance(value, str) or len(value) > 260 or "\n" in value:
            return updated_node
        new = self.data_mapping.get(_normalize_path(value))
        if not new:
            return updated_node
        if self.paths_relative_to_file:
            old_rel = _normalize_path(value)
            new = os.path.relpath(new, self.new_dir.as_posix() or ".").replace("\\", "/")
            if new == old_rel:
                return updated_node
        quote = updated_node.quote
        prefix = updated_node.prefix
        body = new if "r" in prefix.lower() else new.replace("\\", "\\\\").replace(quote, "\\" + quote)
        self.data_rewrites.append((value, new))
        return updated_node.with_changes(value=f"{prefix}{quote}{body}{quote}")

    # --- `from a import b`, `from .a import b` ----------------------------------------
    def leave_ImportFrom(self, original_node: cst.ImportFrom, updated_node: cst.ImportFrom) -> cst.ImportFrom:
        module = get_full_name_for_node(updated_node.module) if updated_node.module else ""
        is_relative = bool(updated_node.relative)

        if is_relative:
            level = len(updated_node.relative)
            if level - 1 > len(self.old_package):
                return updated_node  # Points above the project root; leave it alone.
            base_parts = self.old_package[:len(self.old_package) - (level - 1)]
            if module:
                base_parts = base_parts + module.split(".")
            old_bases = [".".join(base_parts)]
        else:
            old_bases = self._absolute_candidates(module)

        resolved = None
        for base in old_bases:
            resolved = self._resolve_from(base, updated_node.names)
            if resolved:
                break
        if not resolved:
            return updated_node  # External library or unresolvable: leave as is.

        new_from, new_names = resolved
        if not new_from:
            self.warnings.append(
                f"left `{cst.Module([]).code_for_node(original_node)}` unchanged; "
                "its target moved to the project root")
            return updated_node

        if is_relative:
            target = new_from.split(".")
            common = 0
            while (common < len(self.new_package) and common < len(target)
                   and self.new_package[common] == target[common]):
                common += 1
            if common > 0:
                rest = target[common:]
                return updated_node.with_changes(
                    relative=[cst.Dot() for _ in range(len(self.new_package) - common + 1)],
                    module=_dotted_node(".".join(rest)) if rest else None,
                    names=new_names,
                )
            # No shared package any more, so a relative import cannot express it.

        if not is_relative and new_from == module and new_names is updated_node.names:
            return updated_node
        return updated_node.with_changes(relative=[], module=_dotted_node(new_from), names=new_names)

    def _resolve_from(self, base: str, names):
        """Find where `from <base> import <names>` must point after the move.

        Returns (new_from_module, new_names) or None if `base` is not a project module.
        Each imported name may itself be a submodule (`from pkg import mod`).
        """
        if isinstance(names, cst.ImportStar):
            return (self.module_mapping[base], names) if base in self.module_mapping else None

        new_from = None
        new_names = []
        names_changed = False
        for alias in names:
            name = get_full_name_for_node(alias.name)
            submodule = f"{base}.{name}" if base else name
            if submodule in self.module_mapping:
                new_module = self.module_mapping[submodule]
                target_from, _, new_name = new_module.rpartition(".")
                asname = alias.asname
                if new_name != name and asname is None:
                    asname = cst.AsName(name=cst.Name(name))  # Keep the name the code uses.
                if new_name != name or asname is not alias.asname:
                    alias = alias.with_changes(name=cst.Name(new_name), asname=asname)
                    names_changed = True
            elif base in self.module_mapping:
                target_from = self.module_mapping[base]
            else:
                return None
            if new_from is None:
                new_from = target_from
            elif new_from != target_from:
                self.warnings.append(f"names imported from '{base}' now live in different modules; "
                                     "split that import by hand")
                return None
            new_names.append(alias)
        return new_from, (new_names if names_changed else names)


# ---------------------------------------------------------------------------
# Applying rewrites to files
# ---------------------------------------------------------------------------
@dataclass
class RewriteReport:
    python_files: list[str] = field(default_factory=list)     # old paths of rewritten .py files
    notebooks: list[str] = field(default_factory=list)
    config_files: list[str] = field(default_factory=list)
    data_paths: list[str] = field(default_factory=list)       # "file: 'old' -> 'new'"
    warnings: list[str] = field(default_factory=list)

    @property
    def changed_files(self) -> list[str]:
        return sorted(set(self.python_files + self.notebooks + self.config_files))

    def as_dict(self) -> dict:
        return {"pythonFiles": len(self.python_files), "notebooks": len(self.notebooks),
                "configFiles": len(self.config_files), "dataPaths": len(self.data_paths),
                "warnings": self.warnings}


def rewrite_python(source: str, rel_path: str, file_mapping: dict, module_mapping: dict,
                   data_mapping: dict, paths_relative_to_file: bool = False):
    """Returns (new_source, transformer). A byte-order mark (U+FEFF, which LibCST drops)
    is kept, so an unchanged file comes back identical."""
    bom = "﻿" if source.startswith("﻿") else ""
    tree = cst.parse_module(source[len(bom):])
    transformer = ImportRefactorTransformer(rel_path, file_mapping, module_mapping, data_mapping,
                                            paths_relative_to_file)
    return bom + tree.visit(transformer).code, transformer


_MAGIC = re.compile(r"^(\s*)([%!?].*)$")


_REWRITE_HINTS = ("import", "patch", "reload", "find_spec")


def _may_need_rewrite(source: str, data_names: set[str]) -> bool:
    """False when a file cannot contain anything the rewrite changes (no import statement or
    call, no patch/reload/find_spec string, no moved data file's name): it is not parsed.
    Generated modules with no imports, megabytes long, were the slowest part of a run."""
    return any(hint in source for hint in _REWRITE_HINTS) or any(name in source for name in data_names)


def _rewrite_magic(magic: str, rel_path: str, file_mapping: dict) -> str:
    """Paths in a notebook magic (`%run helpers.py`, `!python scripts/x.py data.csv`) that name
    project files, relative to the notebook: rewritten for the new places of both."""
    old_dir = PurePosixPath(rel_path).parent.as_posix()
    new_dir = PurePosixPath(file_mapping.get(rel_path, rel_path)).parent.as_posix()

    def fix(match: re.Match) -> str:
        token = match.group(0)
        bare = token.strip("'\"")
        if not bare or bare.startswith(("-", "%", "!", "$")) or not ("/" in bare or "." in bare):
            return token
        target = os.path.normpath(os.path.join(old_dir, bare)).replace("\\", "/")
        new = file_mapping.get(target)
        if new is None:
            return token
        moved = os.path.relpath(new, new_dir).replace("\\", "/")
        return token if moved == bare else token.replace(bare, moved)
    return re.sub(r"\S+", fix, magic)


def _snippet(node: cst.CSTNode, limit: int = 80) -> str:
    code = " ".join(cst.Module(body=[]).code_for_node(node).split())
    return code if len(code) <= limit else code[:limit - 1] + "…"


def rewrite_notebook(text: str, rel_path: str, file_mapping: dict, module_mapping: dict,
                     data_mapping: dict, report: RewriteReport) -> str | None:
    """Rewrites imports and data paths in a notebook's code cells. None if unchanged."""
    try:
        notebook = json.loads(text)
    except json.JSONDecodeError:
        report.warnings.append(f"{rel_path}: not valid notebook JSON; left unchanged")
        return None
    changed = False
    for index, cell in enumerate(notebook.get("cells", [])):
        if cell.get("cell_type") != "code":
            continue
        source = cell.get("source", "")
        code = "".join(source) if isinstance(source, list) else source
        # IPython magics (%matplotlib, !pip) are not Python: swap them for placeholders.
        magics: dict[str, str] = {}
        lines = []
        for i, line in enumerate(code.split("\n")):
            match = _MAGIC.match(line)
            if match:
                key = f"__velora_magic_{i}__"
                magics[key] = match.group(2)
                lines.append(f"{match.group(1)}{key} = 0")
            else:
                lines.append(line)
        try:
            new_code, transformer = rewrite_python("\n".join(lines), rel_path, file_mapping, module_mapping,
                                                   data_mapping, paths_relative_to_file=True)
        except Exception:  # noqa: BLE001 - one odd cell must not stop the rest
            report.warnings.append(f"{rel_path}: cell {index + 1} could not be parsed; left unchanged")
            continue
        for key, magic in magics.items():
            fixed = _rewrite_magic(magic, rel_path, file_mapping)
            if fixed != magic:
                report.data_paths.append(f"{rel_path}: '{magic.strip()}' -> '{fixed.strip()}'")
            new_code = new_code.replace(f"{key} = 0", fixed)
        report.data_paths += [f"{rel_path}: '{o}' -> '{n}'" for o, n in transformer.data_rewrites]
        if new_code != code:
            changed = True
            parts = new_code.split("\n")
            cell["source"] = [p + "\n" for p in parts[:-1]] + ([parts[-1]] if parts[-1] else [])
    if not changed:
        return None
    return json.dumps(notebook, indent=1, ensure_ascii=False) + "\n"


def _is_config_file(rel_path: str) -> bool:
    p = PurePosixPath(rel_path)
    name = p.name.lower()
    return (name in CONFIG_FILE_NAMES or name.startswith("dockerfile")
            or (p.parts[0] == ".github" and p.suffix in (".yml", ".yaml")))


def rewrite_config_text(text: str, path_mapping: dict, module_mapping: dict) -> str:
    """Updates moved file paths (whole paths only) and `module:attr` / `-m module` references."""
    for old, new in sorted(path_mapping.items(), key=lambda kv: -len(kv[0])):
        if old == new:
            continue
        text = re.sub(rf"(?<![\w./\-]){re.escape(old)}(?![\w/\-])", new.replace("\\", "\\\\"), text)
    for old, new in sorted(module_mapping.items(), key=lambda kv: -len(kv[0])):
        if old == new:
            continue
        text = re.sub(rf"(?<![\w.]){re.escape(old)}(?=:[A-Za-z_])", new, text)      # entry points
        text = re.sub(rf"(-m\s+){re.escape(old)}(?![\w.])", rf"\g<1>{new}", text)   # python -m
    return text


def rewrite_project_copy(copy_root: Path, file_mapping: dict) -> RewriteReport:
    """Rewrites every file in the temporary copy (paths are the original ones)."""
    module_mapping = build_module_mapping(file_mapping)
    data_mapping = build_data_mapping(file_mapping)
    moved_paths = {s: d for s, d in file_mapping.items() if s != d}
    data_names = {PurePosixPath(old).name for old in data_mapping}
    report = RewriteReport()
    for rel in file_mapping:
        path = copy_root / rel
        try:
            # Files are read and written exactly (read_exact/write_exact): line endings and a
            # byte-order mark stay as they were, so only rewritten lines change.
            if rel.endswith(".py"):
                source = read_source(path)            # in its declared encoding (PEP 263)
                if not _may_need_rewrite(source, data_names) and not _is_config_file(rel):
                    continue                          # nothing in it can name a moved file: skip parsing
                new, transformer = rewrite_python(source, rel, file_mapping, module_mapping, data_mapping)
                if _is_config_file(rel):  # setup.py / noxfile.py: entry-point strings too
                    new = rewrite_config_text(new, moved_paths, module_mapping)
                report.warnings += [f"{rel}: {w}" for w in transformer.warnings]
                report.data_paths += [f"{rel}: '{o}' -> '{n}'" for o, n in transformer.data_rewrites]
                if new != source:
                    write_source(path, new)
                    report.python_files.append(rel)
            elif rel.endswith(".ipynb"):
                text = read_exact(path)
                bom = "﻿" if text.startswith("﻿") else ""
                body = text[len(bom):]
                new = rewrite_notebook(body, rel, file_mapping, module_mapping, data_mapping, report)
                if new is not None:
                    if newline_of(body) == "\r\n":
                        new = new.replace("\n", "\r\n")    # json.dumps writes LF; keep the file's endings
                    write_exact(path, bom + new)
                    report.notebooks.append(rel)
            elif _is_config_file(rel):
                text = read_exact(path)
                new = rewrite_config_text(text, moved_paths, module_mapping)
                if new != text:
                    write_exact(path, new)
                    report.config_files.append(rel)
        except (UnicodeDecodeError, cst.ParserSyntaxError) as e:
            report.warnings.append(f"{rel}: could not be parsed ({type(e).__name__}); left unchanged")
        except OSError as e:
            report.warnings.append(f"{rel}: could not be read ({e}); left unchanged")
    return report
