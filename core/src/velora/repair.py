"""Repair: fix imports the restructure broke, after verification found them.

1. Local, deterministic: the import is looked up in the original project (where it
   resolved) and pointed at the module's new name; failing that, at the one module
   that matches its name or defines the imported names.
2. If some imports are still ambiguous, one small AI call picks between the local
   candidates (never free text: an answer outside the candidates is ignored).
   Offline, or without budget, this step is skipped.

Fixes are applied with the same LibCST transformer that rewrites imports during the
move, so `import a.b` and its `a.b.x` uses stay consistent.
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field

from velora import llm
from velora.analysis import ImportRef, ProjectAnalysis
from velora.common import module_name_for, read_source, write_source
from velora.rewrite import rewrite_python
from velora.verify.model import Finding
from velora.verify.static import _bases, top_level_names, written_name

MAX_AI_ITEMS = 30
MAX_CANDIDATES = 5
REPAIR_THINKING = "low"


@dataclass
class RepairItem:
    path: str
    line: int
    statement: str
    mapping: dict[str, str] = field(default_factory=dict)     # transformer mapping when fixed
    candidates: list[str] = field(default_factory=list)       # for the AI when ambiguous
    key: str = ""                                             # mapping key the AI's choice fills
    source: str = ""                                          # "local" or "ai"
    reason: str = ""

    def as_dict(self) -> dict:
        target = next(iter(self.mapping.values()), "")
        return {"path": self.path, "line": self.line, "statement": self.statement, "target": target,
                "source": self.source, "reason": self.reason}


def _statement(ref: ImportRef) -> str:
    written = "." * ref.level + ref.module
    return f"from {written} import {', '.join(ref.names)}" if ref.names else f"import {written}"


def _current_base(path: str, ref: ImportRef) -> str:
    """The dotted name the rewriter computes for this import inside the result file."""
    if not ref.level:
        return ref.module
    package = path.split("/")[:-1]
    base = package[:len(package) - (ref.level - 1)]
    return ".".join(base + (ref.module.split(".") if ref.module else []))


class _Modules:
    """The result's modules by their new (src-layout) names, with lazily read names."""

    def __init__(self, analysis: ProjectAnalysis):
        self.root = analysis.root
        self.by_name = {}
        for path in analysis.modules:
            name = module_name_for(path)
            if name:
                self.by_name[name] = path
        self._defined: dict[str, tuple[set[str], bool]] = {}

    def defines(self, name: str, symbols: tuple[str, ...]) -> bool:
        path = self.by_name[name]
        if path not in self._defined:
            try:
                self._defined[path] = top_level_names((self.root / path).read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                self._defined[path] = (set(), True)
        names, _ = self._defined[path]
        return all(s in names or f"{name}.{s}" in self.by_name for s in symbols)

    def suffix_matches(self, dotted: str) -> list[str]:
        return sorted(n for n in self.by_name if n == dotted or n.endswith("." + dotted))

    def close_matches(self, dotted: str) -> list[str]:
        leaf = dotted.rsplit(".", 1)[-1]
        leaves: dict[str, list[str]] = {}
        for name in self.by_name:
            leaves.setdefault(name.rsplit(".", 1)[-1], []).append(name)
        close = difflib.get_close_matches(leaf, list(leaves), n=MAX_CANDIDATES, cutoff=0.6)
        return sorted({n for c in close for n in leaves[c]})[:MAX_CANDIDATES]


def _ref_at(analysis: ProjectAnalysis, finding: Finding) -> ImportRef | None:
    facts = analysis.modules.get(finding.path)
    for ref in facts.imports if facts else []:
        if ref.line != finding.line:
            continue
        if finding.check == "imports" and written_name(ref) == finding.symbol:
            return ref
        if finding.check == "names" and finding.symbol in ref.names:
            return ref
    return None


def plan_repairs(analysis: ProjectAnalysis, findings: list[Finding], file_mapping: dict,
                 module_mapping: dict) -> list[RepairItem]:
    """Works out a fix (or AI candidates) for each new unresolved import / missing name."""
    modules = _Modules(analysis)
    reverse = {new: old for old, new in file_mapping.items()}
    items: list[RepairItem] = []
    seen: set[tuple[str, int, str]] = set()
    for finding in findings:
        if finding.check not in ("imports", "names"):
            continue
        ref = _ref_at(analysis, finding)
        if ref is None or (finding.path, ref.line, _statement(ref)) in seen:
            continue
        seen.add((finding.path, ref.line, _statement(ref)))
        item = RepairItem(finding.path, ref.line, _statement(ref))
        base = _current_base(finding.path, ref)
        names = tuple(n for n in ref.names if n != "*")

        # 1. Where did it point in the original project?
        old_path = reverse.get(finding.path)
        if finding.check == "imports" and old_path:
            for old_base in _bases(old_path, ref):
                if names and all(f"{old_base}.{n}" in module_mapping for n in names):
                    item.mapping = {f"{base}.{n}": module_mapping[f"{old_base}.{n}"] for n in names}
                elif old_base in module_mapping:
                    item.mapping = {base: module_mapping[old_base]}
                if item.mapping:
                    item.source, item.reason = "local", "the module it imported in the original project"
                    break
        if item.mapping:
            items.append(item)
            continue

        # 2. The one module that matches by name / defines the imported names.
        own = module_name_for(finding.path)
        if ref.module and names:
            defining = [n for n in modules.by_name if n != own and modules.defines(n, names)]
            leaf = ref.module.rsplit(".", 1)[-1]
            narrowed = [n for n in defining if n.rsplit(".", 1)[-1] == leaf] if len(defining) > 1 else defining
            if len(narrowed) == 1:
                item.mapping = {base: narrowed[0]}
                item.reason = f"the only module that defines {', '.join(names)}"
            else:
                item.candidates = (narrowed or defining or modules.close_matches(ref.module))[:MAX_CANDIDATES]
                item.key = base
        elif finding.check == "imports":
            dotted = ref.module if ref.module else (names[0] if len(names) == 1 else "")
            if not dotted:
                continue
            key = base if ref.module else f"{base}.{dotted}" if base else dotted
            matches = [n for n in modules.suffix_matches(dotted) if n != own]
            if len(matches) == 1:
                item.mapping = {key: matches[0]}
                item.reason = "the only module with that name"
            else:
                item.candidates = (matches or modules.close_matches(dotted))[:MAX_CANDIDATES]
                item.key = key
        if item.mapping:
            item.source = "local"
        if item.mapping or item.candidates:
            items.append(item)
    return items


# ---------------------------------------------------------------------------
# The AI step: pick between local candidates
# ---------------------------------------------------------------------------
class RepairChoice(BaseModel):
    item: int = Field(description="Item number.")
    module: str = Field(max_length=120, description="One of the item's candidates, exactly as listed.")


class RepairAnswer(BaseModel):
    choices: list[RepairChoice] = Field(default_factory=list, max_length=MAX_AI_ITEMS)


REPAIR_INSTRUCTIONS = """A Python project was restructured and some imports no longer resolve.
For each numbered import, pick the module it should import from, choosing only from its candidates.
Leave an item out if no candidate fits.
"""


def build_repair_prompt(items: list[RepairItem]) -> str | None:
    lines = [f"{i} | {it.path}:{it.line} | {it.statement} | candidates: {', '.join(it.candidates)}"
             for i, it in enumerate(items[:MAX_AI_ITEMS], 1)]
    return REPAIR_INSTRUCTIONS + "\nIMPORTS:\n" + "\n".join(lines) if lines else None


def ai_choose(items: list[RepairItem], notes: list[str]) -> None:
    """Fills `mapping` for ambiguous items from one AI call. Never raises."""
    pending = [it for it in items if not it.mapping and it.candidates][:MAX_AI_ITEMS]
    prompt = build_repair_prompt(pending)
    if not prompt:
        return
    try:
        result = llm.complete(prompt, schema=RepairAnswer, thinking=REPAIR_THINKING,
                              expected_output=80 + 25 * len(pending), step="Repair")
        answer = result.parsed
        if not isinstance(answer, RepairAnswer):
            raise ValueError("the answer did not match the expected format")
    except llm.BudgetExceeded as e:
        notes.append(str(e))
        return
    except Exception as e:  # noqa: BLE001 - repair is best effort
        notes.append(f"The AI repair step failed ({e}); the remaining imports are listed for review.")
        return
    for choice in answer.choices:
        if 1 <= choice.item <= len(pending):
            item = pending[choice.item - 1]
            if choice.module in item.candidates and not item.mapping:
                item.mapping = {item.key: choice.module}
                item.source, item.reason = "ai", "chosen by the AI from the local candidates"


# ---------------------------------------------------------------------------
# Applying fixes
# ---------------------------------------------------------------------------
def apply_repairs(root: Path, items: list[RepairItem]) -> tuple[list[RepairItem], dict[str, str]]:
    """Rewrites the affected files. Returns (applied items, original file contents)."""
    by_file: dict[str, list[RepairItem]] = {}
    for item in items:
        if item.mapping:
            by_file.setdefault(item.path, []).append(item)
    applied, backups = [], {}
    for path, file_items in sorted(by_file.items()):
        mapping = {k: v for it in file_items for k, v in it.mapping.items()}
        target = Path(root) / path
        try:
            source = read_source(target)         # exact: encoding, line endings and BOM are kept
            new_source, _ = rewrite_python(source, path, {}, mapping, {})
        except Exception:  # noqa: BLE001 - leave the file as it is
            continue
        if new_source != source:
            backups[path] = source
            write_source(target, new_source)
            applied += file_items
    return applied, backups


def revert(root: Path, backups: dict[str, str]) -> None:
    for path, source in backups.items():
        write_source(Path(root) / path, source)
