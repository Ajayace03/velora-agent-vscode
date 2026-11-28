"""External static checkers: ruff (bundled) and pyright/basedpyright (used when installed).

Both only read the code. Their findings are filtered to the rules a restructure can
break, so unrelated style or typing issues never show up.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from velora.common import IGNORED_DIRS
from velora.verify.model import ERROR, WARNING, CheckRun, Finding

RUFF_RULES = {"F821": ERROR, "F822": ERROR, "F811": WARNING, "F401": WARNING}
PYRIGHT_RULES = {"reportMissingImports": ERROR, "reportAttributeAccessIssue": ERROR,
                 "reportUndefinedVariable": ERROR}
_CHUNK = 150          # files per ruff call (keeps Windows command lines short)
_BACKTICKED = re.compile(r"`([^`]+)`")
_QUOTED = re.compile(r'"([^"]+)"')


def _relative(root: Path, filename: str | None) -> str:
    if not filename:
        return ""
    try:
        return Path(filename).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return Path(filename).as_posix()


# ---------------------------------------------------------------------------
# ruff
# ---------------------------------------------------------------------------
def ruff_command() -> list[str] | None:
    if importlib.util.find_spec("ruff") is not None:
        return [sys.executable, "-m", "ruff"]
    exe = shutil.which("ruff")
    return [exe] if exe else None


def _ruff_symbol(code: str, message: str) -> str:
    match = _BACKTICKED.search(message)
    if not match:
        return message
    name = match.group(1)
    # "`pkg.util.helper` imported but unused": the module part changes when files move.
    return name.rsplit(".", 1)[-1] if code == "F401" else name


def run_ruff(root: Path, files: list[str], timeout: int = 120) -> CheckRun:
    run = CheckRun("ruff")
    command = ruff_command()
    if command is None:
        run.skipped = "ruff is not installed"
        return run
    base = command + ["check", "--isolated", "--no-cache", "--exit-zero", "--output-format", "json",
                      "--select", ",".join(RUFF_RULES)]
    for start in range(0, len(files), _CHUNK):
        chunk = files[start:start + _CHUNK]
        try:
            result = subprocess.run(base + ["--", *chunk], cwd=root, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=timeout,
                                    stdin=subprocess.DEVNULL)
            items = json.loads(result.stdout or "[]")
        except subprocess.TimeoutExpired:
            run.skipped = f"ruff took longer than {timeout} s"
            return run
        except (OSError, json.JSONDecodeError) as e:
            run.skipped = f"ruff failed: {e}"
            return run
        for item in items:
            code = item.get("code")
            if code not in RUFF_RULES:
                continue  # syntax errors (code null) are reported by the syntax check
            path = _relative(root, item.get("filename"))
            line = (item.get("location") or {}).get("row") or 0
            message = item.get("message", "")
            run.findings.append(Finding("ruff", code, path, line, f"{path}:{line}: {code} {message}",
                                        symbol=_ruff_symbol(code, message), severity=RUFF_RULES[code]))
    return run


# ---------------------------------------------------------------------------
# pyright / basedpyright
# ---------------------------------------------------------------------------
def pyright_command() -> list[str] | None:
    scripts = Path(sys.executable).parent
    for name in ("basedpyright", "pyright"):
        for candidate in (scripts / name, scripts / f"{name}.exe"):
            if candidate.exists():
                return [str(candidate)]
        exe = shutil.which(name)
        if exe:
            return [exe]
    return None


def _pyright_symbol(message: str) -> str:
    quoted = _QUOTED.findall(message)
    return quoted[0] if quoted else message


def run_pyright(root: Path, scratch: Path, exclude: list[Path], python: str | None = None,
                timeout: int = 180) -> CheckRun:
    run = CheckRun("pyright")
    command = pyright_command()
    if command is None:
        run.skipped = "pyright is not installed (optional: pip install basedpyright)"
        return run
    scratch.mkdir(parents=True, exist_ok=True)
    try:
        rel_root = os.path.relpath(root, scratch).replace("\\", "/")
        rel_excludes = [os.path.relpath(p, scratch).replace("\\", "/") for p in exclude if Path(p).exists()]
    except ValueError:  # different drives on Windows: pyright needs relative paths
        run.skipped = "pyright needs the work folder on the same drive as the project"
        return run
    config = {
        "include": [rel_root],
        "exclude": rel_excludes + [f"{rel_root}/**/{name}" for name in sorted(IGNORED_DIRS)],
        "extraPaths": [rel_root, f"{rel_root}/src"],
        "typeCheckingMode": "basic",
        **{rule: "error" for rule in PYRIGHT_RULES},
    }
    config_path = scratch / "pyrightconfig.json"
    config_path.write_text(json.dumps(config, indent=1), encoding="utf-8")
    args = command + ["-p", str(config_path), "--outputjson"]
    if python:
        args += ["--pythonpath", python]
    try:
        result = subprocess.run(args, cwd=scratch, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        run.skipped = f"pyright took longer than {timeout} s"
        return run
    except OSError as e:
        run.skipped = f"pyright failed: {e}"
        return run
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError:
        tail = (result.stderr or result.stdout).strip().splitlines()[-1:] or [""]
        run.skipped = f"pyright failed (exit code {result.returncode}): {tail[0][:200]}"
        return run
    for item in report.get("generalDiagnostics", []):
        rule = item.get("rule")
        if rule not in PYRIGHT_RULES or item.get("severity") != "error":
            continue
        path = _relative(root, item.get("file"))
        line = ((item.get("range") or {}).get("start") or {}).get("line", -1) + 1
        message = item.get("message", "").splitlines()[0] if item.get("message") else ""
        run.findings.append(Finding("pyright", rule, path, line, f"{path}:{line}: {message}",
                                    symbol=_pyright_symbol(message), severity=PYRIGHT_RULES[rule]))
    return run
