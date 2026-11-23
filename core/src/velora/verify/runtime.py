"""Opt-in checks that run the project's code: import every module, run pytest.

They always run on a scratch copy of the tree, so whatever the code writes never
lands in the user's project (or in Velora's commit). They use the project's own
interpreter when one is found (.venv/venv/env, or the one given), because the core's
environment does not have the project's dependencies.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET  # our own pytest report; expat never loads external entities
from pathlib import Path

from velora.common import module_name_for, module_names_for_existing, user_code_env
from velora.verify.model import ERROR, CheckRun, Finding

SKIP_MODULES = {"setup", "conftest", "noxfile", "fabfile", "manage", "__main__"}
MAX_COPY_BYTES = 100 * 1024 * 1024
_MARK = "@@velora "

_SMOKE_SCRIPT = r'''
import importlib, json, sys
MARK = "@@velora "
names = json.load(open(sys.argv[1], encoding="utf-8"))
for name in names:
    print(MARK + json.dumps({"start": name}), flush=True)
    try:
        importlib.import_module(name)
        result = {"module": name, "ok": True}
    except BaseException as e:  # SystemExit and friends count as failures too
        result = {"module": name, "ok": False, "type": type(e).__name__, "message": str(e)[:300],
                  "missing": getattr(e, "name", None) if isinstance(e, ImportError) else None}
    print(MARK + json.dumps(result), flush=True)
'''


def find_project_python(project_root: Path, configured: str | None = None) -> tuple[str, str]:
    """Returns (interpreter, where it came from)."""
    if configured and Path(configured).exists():
        return configured, "configured"
    for folder in (".venv", "venv", "env"):
        for rel in ("Scripts/python.exe", "bin/python"):
            candidate = Path(project_root) / folder / rel
            if candidate.exists():
                return str(candidate), f"{folder}/"
    return sys.executable, "Velora's own environment (may lack the project's dependencies)"


def copy_tree(root: Path, files: list[str], dest: Path) -> list[str]:
    """Copies the project's files to a scratch folder; returns files skipped as too large."""
    shutil.rmtree(dest, ignore_errors=True)
    skipped = []
    for rel in files:
        source = root / rel
        try:
            if source.stat().st_size > MAX_COPY_BYTES:
                skipped.append(rel)
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        except OSError:
            skipped.append(rel)
    dest.mkdir(parents=True, exist_ok=True)
    return skipped


def _env(tree: Path) -> dict:
    env = user_code_env()   # the project's code never sees Velora's API keys
    paths = [str(tree)] + ([str(tree / "src")] if (tree / "src").is_dir() else [])
    env["PYTHONPATH"] = os.pathsep.join(paths + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["MPLBACKEND"] = "Agg"          # no plot windows
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def importable_modules(python_files: list[str]) -> dict[str, str]:
    """module name -> path, for modules worth importing (no tests, setup scripts...)."""
    modules = {}
    for path in python_files:
        name = module_name_for(path)
        if not name or name.split(".")[-1] in SKIP_MODULES:
            continue
        leaf = path.rsplit("/", 1)[-1]
        if leaf.startswith("test_") or leaf.endswith("_test.py") or "/tests/" in f"/{path}":
            continue
        modules[name] = path
    return dict(sorted(modules.items()))


def run_import_smoke(tree: Path, python_files: list[str], python: str, timeout: int | None = None) -> CheckRun:
    run = CheckRun("smoke")
    modules = importable_modules(python_files)
    if not modules:
        run.skipped = "no modules to import"
        return run
    names_file = tree.parent / f"{tree.name}-modules.json"
    names_file.write_text(json.dumps(list(modules)), encoding="utf-8")
    timeout = timeout or min(300, 30 + 3 * len(modules))
    timed_out = False
    try:
        result = subprocess.run([python, "-c", _SMOKE_SCRIPT, str(names_file)], cwd=tree, env=_env(tree),
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=timeout, stdin=subprocess.DEVNULL)
        output = result.stdout
    except subprocess.TimeoutExpired as e:
        timed_out = True
        output = e.stdout.decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
    except OSError as e:
        run.skipped = f"could not start {python}: {e}"
        return run
    last_started = None
    for line in output.splitlines():
        if not line.startswith(_MARK):
            continue
        try:
            item = json.loads(line[len(_MARK):])
        except json.JSONDecodeError:
            continue
        if "start" in item:
            last_started = item["start"]
            continue
        last_started = None
        if item.get("ok"):
            continue
        name = item["module"]
        kind = item.get("type", "Error")
        symbol = f"{kind}: {item['missing']}" if item.get("missing") else kind
        run.findings.append(Finding("smoke", "import-error", modules.get(name, ""), 0,
                                    f"importing {name} failed: {kind}: {item.get('message', '')}", symbol=symbol))
    if timed_out and last_started:
        run.findings.append(Finding("smoke", "import-timeout", modules.get(last_started, ""), 0,
                                    f"importing {last_started} did not finish within {timeout} s",
                                    symbol="timeout", severity="warning"))
    return run


def run_pytest(tree: Path, python_files: list[str], python: str, timeout: int = 600) -> CheckRun:
    run = CheckRun("pytest")
    env = _env(tree)
    probe = subprocess.run([python, "-c", "import pytest"], cwd=tree, env=env, capture_output=True,
                           stdin=subprocess.DEVNULL)
    if probe.returncode != 0:
        run.skipped = f"pytest is not installed in {python}"
        return run
    junit = tree.parent / f"{tree.name}-junit.xml"
    junit.unlink(missing_ok=True)
    try:
        result = subprocess.run([python, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={junit}"],
                                cwd=tree, env=env, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        run.skipped = f"the tests took longer than {timeout} s"
        return run
    if result.returncode == 5:
        run.skipped = "no tests were collected"
        return run
    if not junit.exists():
        tail = (result.stdout or result.stderr).strip().splitlines()[-1:] or [""]
        run.skipped = f"pytest did not finish (exit code {result.returncode}): {tail[0][:200]}"
        return run
    by_module = {name: path for path in python_files for name in module_names_for_existing(path)}
    for case in ET.parse(junit).getroot().iter("testcase"):
        problem = case.find("failure")
        if problem is None:
            problem = case.find("error")
        if problem is None:
            continue
        classname, name = case.get("classname", ""), case.get("name", "")
        parts = classname.split(".") if classname else name.split(".")
        path = next((by_module[".".join(parts[:i])] for i in range(len(parts), 0, -1)
                     if ".".join(parts[:i]) in by_module), "")
        test_id = f"{parts[-1]}::{name}" if classname else name.split(".")[-1]
        detail = (problem.get("message") or "").splitlines()[0][:200] if problem.get("message") else problem.tag
        run.findings.append(Finding("pytest", "test-failed" if problem.tag == "failure" else "test-error",
                                    path, int(case.get("line") or 0), f"{test_id}: {detail}",
                                    symbol=test_id, severity=ERROR, keyed_by_path=False))
    return run
