"""Findings and the baseline comparison.

Every check produces Findings for the original project (the baseline) and for the
result. Only findings the result has *more of* than the baseline count: problems
the project already had are not Velora's doing and never fail a run.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field

ERROR = "error"
WARNING = "warning"


@dataclass(frozen=True)
class Finding:
    check: str                 # "syntax", "imports", "names", "ruff", "pyright", "smoke", "pytest"
    code: str                  # e.g. "unresolved-import", "F821", "reportMissingImports"
    path: str                  # project-relative, forward slashes ("" when unknown)
    line: int                  # 1-based, 0 when unknown
    message: str
    symbol: str = ""           # what the finding is about, stable across moves (import name...)
    severity: str = ERROR
    keyed_by_path: bool = True  # False: matched by symbol only (e.g. test ids)

    def key(self, path: str | None = None) -> tuple:
        where = (self.path if path is None else path) if self.keyed_by_path else ""
        return (self.check, self.code, where, self.symbol or self.message)

    def as_dict(self) -> dict:
        data = asdict(self)
        data.pop("keyed_by_path")
        return data

    @staticmethod
    def from_dict(data: dict) -> "Finding":
        return Finding(**{k: data[k] for k in ("check", "code", "path", "line", "message", "symbol", "severity")
                          if k in data}, keyed_by_path=data.get("keyedByPath", True))


@dataclass
class CheckRun:
    """One check on one tree: what it found, or why it did not run."""
    name: str
    findings: list[Finding] = field(default_factory=list)
    skipped: str | None = None   # reason, when the check did not run
    data: dict = field(default_factory=dict)  # check-specific extras (e.g. resolved imports)

    def as_dict(self) -> dict:
        return {"name": self.name, "skipped": self.skipped, "data": self.data,
                "findings": [dict(f.as_dict(), keyedByPath=f.keyed_by_path) for f in self.findings]}

    @staticmethod
    def from_dict(data: dict) -> "CheckRun":
        return CheckRun(data["name"], [Finding.from_dict(f) for f in data.get("findings", [])],
                        data.get("skipped"), data.get("data") or {})


def compare(baseline: list[Finding], after: list[Finding], file_mapping: dict) -> tuple[list[Finding], list[Finding]]:
    """Returns (new findings, fixed findings). Baseline paths are mapped to their new
    locations first, so a moved file's existing problems still match."""
    before = Counter(f.key(file_mapping.get(f.path, f.path)) for f in baseline)
    now = Counter(f.key() for f in after)
    new, seen = [], Counter()
    for f in after:
        k = f.key()
        seen[k] += 1
        if seen[k] > before.get(k, 0):
            new.append(f)
    fixed, seen = [], Counter()
    for f in baseline:
        k = f.key(file_mapping.get(f.path, f.path))
        seen[k] += 1
        if seen[k] > now.get(k, 0):
            fixed.append(f)
    return new, fixed
