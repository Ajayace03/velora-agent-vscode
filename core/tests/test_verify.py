"""M4: verification against the original (baseline) and repair of broken imports."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers
from helpers import SRC, FakeProvider, write_files

from velora import gitops, llm, pipeline
from velora.analysis import analyze_project
from velora.common import module_name_for
from velora.pipeline import RunOptions, apply_plan, create_plan, verify_run
from velora.repair import RepairAnswer
from velora.verification import baseline, verify_result
from velora.verify import VerifyOptions, build_report, run_checks, tools
from velora.verify.model import Finding, compare
from velora.verify.runtime import find_project_python, run_import_smoke, run_pytest
from velora.verify.static import check_imports, check_names, check_syntax, top_level_names

OFF = VerifyOptions(type_checker="off", lint=False)
GIT_ENV = {"GIT_AUTHOR_NAME": "Velora Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "Velora Test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}


def quiet(entry):
    pass


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(root).parts}


class TempCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        llm.configure(None)
        llm.reset_usage()

    def tearDown(self):
        llm.configure(None)
        llm.reset_usage()
        self._tmp.cleanup()


class CompareTests(unittest.TestCase):
    def test_only_new_findings_count_and_moved_files_still_match(self):
        old = Finding("imports", "unresolved-import", "app.py", 3, "msg", symbol="ghost")
        moved = Finding("imports", "unresolved-import", "src/pkg/app.py", 4, "msg", symbol="ghost")
        new = Finding("imports", "unresolved-import", "src/pkg/app.py", 5, "msg", symbol="helpers")
        gone = Finding("names", "missing-name", "lib.py", 1, "msg", symbol="x")
        added, fixed = compare([old, gone], [moved, new], {"app.py": "src/pkg/app.py", "lib.py": "src/pkg/lib.py"})
        self.assertEqual(added, [new])
        self.assertEqual(fixed, [gone])

    def test_counts_duplicates(self):
        f = Finding("ruff", "F821", "a.py", 1, "m", symbol="x")
        added, _ = compare([f], [f, f], {})
        self.assertEqual(len(added), 1)

    def test_ruff_unused_import_symbol_ignores_the_moved_module_path(self):
        self.assertEqual(tools._ruff_symbol("F401", "`utils.helper` imported but unused"), "helper")
        self.assertEqual(tools._ruff_symbol("F401", "`app.utils.helper` imported but unused"), "helper")
        self.assertEqual(tools._ruff_symbol("F821", "Undefined name `helpers`"), "helpers")

    def test_report_status(self):
        from velora.verify.model import CheckRun
        base = [CheckRun("imports"), CheckRun("ruff", skipped="ruff is not installed")]
        after = [CheckRun("imports", [Finding("imports", "unresolved-import", "a.py", 1, "m", symbol="x")]),
                 CheckRun("ruff")]
        report = build_report(base, after, {})
        self.assertFalse(report["passed"])
        self.assertEqual(report["newErrors"], 1)
        statuses = {c["name"]: c["status"] for c in report["checks"]}
        self.assertEqual(statuses, {"imports": "failed", "ruff": "skipped"})


class StaticCheckTests(TempCase):
    def analysis(self, files):
        write_files(self.base, files)
        return analyze_project(self.base)

    def test_syntax(self):
        found = check_syntax(self.analysis({"ok.py": "x = 1\n", "bad.py": "def f(:\n", "ret.py": "return 1\n"}))
        self.assertEqual(sorted(f.path for f in found.findings), ["bad.py", "ret.py"])

    def test_names(self):
        analysis = self.analysis({
            "lib.py": "import os\nVALUE = 1\ndef helper(): pass\nif True:\n    LATE = 2\n"
                      "try:\n    import json as fast\nexcept ImportError:\n    fast = None\n",
            "star.py": "from lib import *\n",
            "pkg/__init__.py": "", "pkg/sub.py": "",
            "use.py": "from lib import VALUE, helper, LATE, fast, os, missing\nfrom star import anything\n"
                      "from pkg import sub\n",
        })
        found = check_names(analysis)
        self.assertEqual([(f.path, f.symbol) for f in found.findings], [("use.py", "missing")])

    def test_top_level_names_dynamic(self):
        self.assertTrue(top_level_names("def __getattr__(name): ...\n")[1])
        self.assertTrue(top_level_names("globals()['x'] = 1\n")[1])
        self.assertFalse(top_level_names("x = 1\n")[1])

    def test_sibling_import_that_resolved_before_counts_as_broken(self):
        analysis = self.analysis({"src/app/main.py": "import helpers\nimport requests\n", "src/app/lib/helpers.py": ""})
        self.assertEqual(check_imports(analysis).findings, [])   # looks like a third-party name...
        found = check_imports(analysis, {"src/app/main.py": {"helpers"}})
        self.assertEqual([f.symbol for f in found.findings], ["helpers"])   # ...but it resolved in the original


def broken_restructure(base: Path):
    """An original project and a result whose imports were not rewritten."""
    original, result = base / "original", base / "result"
    write_files(original, {
        "app/main.py": "import helpers\nfrom config import load\n\nprint(helpers.VALUE, load())\n",
        "app/helpers.py": "VALUE = 1\n",
        "app/config.py": "def load():\n    return 2\n",
    })
    write_files(result, {
        "src/app/main.py": (original / "app/main.py").read_text(),
        "src/app/lib/helpers.py": "VALUE = 1\n",
        "src/app/settings/config.py": "def load():\n    return 2\n",
    })
    mapping = {"app/main.py": "src/app/main.py", "app/helpers.py": "src/app/lib/helpers.py",
               "app/config.py": "src/app/settings/config.py"}
    return original, result, mapping


class RepairTests(TempCase):
    def verify(self, original, result, mapping, offline=True, options=OFF):
        before = baseline(original, options, self.base / "scratch", [], sys.executable)
        return verify_result(result, before, mapping, options, self.base / "scratch", [], ["app"],
                             sys.executable, offline)

    def test_local_repair_from_the_original_project(self):
        original, result, mapping = broken_restructure(self.base)
        report, applied, backups = self.verify(original, result, mapping)
        self.assertTrue(report["passed"], report["newProblems"])
        self.assertEqual(sorted(r["target"] for r in applied), ["app.lib.helpers", "app.settings.config"])
        self.assertTrue(all(r["source"] == "local" for r in applied))
        code = (result / "src/app/main.py").read_text()
        self.assertIn("import app.lib.helpers as helpers", code)
        self.assertIn("from app.settings.config import load", code)
        self.assertIn("src/app/main.py", backups)
        self.assertEqual(report["repairs"], applied)

    def test_repair_without_mapping_uses_the_one_module_that_defines_the_names(self):
        original, result, mapping = broken_restructure(self.base)
        report, applied, _ = self.verify(original, result, {"app/main.py": "src/app/main.py"})
        self.assertTrue(report["passed"], report["newProblems"])
        self.assertEqual(len(applied), 2)

    def ambiguous(self):
        original, result = self.base / "original", self.base / "result"
        write_files(original, {"main.py": "from config import load\nload()\n", "config.py": "def load(): pass\n"})
        write_files(result, {"src/app/main.py": "from config import load\nload()\n",
                             "src/app/a/config.py": "def load(): pass\n",
                             "src/app/b/config.py": "def load(): pass\n"})
        return original, result, {"main.py": "src/app/main.py"}

    def test_ambiguous_import_is_decided_by_one_ai_call_choosing_a_candidate(self):
        provider = FakeProvider(lambda prompt, schema: {"choices": [{"item": 1, "module": "app.b.config"}]})
        llm.configure(provider)
        report, applied, _ = self.verify(*self.ambiguous(), offline=False)
        self.assertEqual(len(provider.calls), 1)
        call = provider.calls[0]
        self.assertIs(call["schema"], RepairAnswer)
        self.assertIn("app.a.config, app.b.config", call["prompt"])
        self.assertNotIn("def load", call["prompt"])          # no file contents are sent
        self.assertEqual([(r["target"], r["source"]) for r in applied], [("app.b.config", "ai")])
        self.assertTrue(report["passed"])

    def test_ai_answer_outside_the_candidates_is_ignored(self):
        llm.configure(FakeProvider(lambda prompt, schema: {"choices": [{"item": 1, "module": "os"}]}))
        report, applied, _ = self.verify(*self.ambiguous(), offline=False)
        self.assertEqual(applied, [])
        self.assertFalse(report["passed"])
        self.assertEqual(report["newProblems"][0]["symbol"], "config")

    def test_offline_and_over_budget_skip_the_ai(self):
        report, applied, _ = self.verify(*self.ambiguous(), offline=True)
        self.assertEqual(applied, [])
        self.assertTrue(any("offline" in n for n in report["notes"]))
        provider = FakeProvider(lambda prompt, schema: {"choices": []})
        llm.configure(provider)
        llm.reset_usage(limit=5)
        report, _, _ = self.verify(*self.ambiguous(), offline=False)
        self.assertEqual(provider.calls, [])
        self.assertTrue(any("budget" in n for n in report["notes"]))


class ToolTests(TempCase):
    def test_ruff_finds_undefined_names(self):
        if tools.ruff_command() is None:
            self.skipTest("ruff is not installed")
        write_files(self.base, {"a.py": "import os\nprint(undefined_x)\n"})
        run = tools.run_ruff(self.base, ["a.py"])
        self.assertIsNone(run.skipped)
        self.assertEqual(sorted((f.code, f.severity) for f in run.findings), [("F401", "warning"), ("F821", "error")])

    def test_pyright_finds_missing_imports(self):
        if helpers.REAL_PYRIGHT_COMMAND() is None:
            self.skipTest("pyright is not installed")
        project, scratch = self.base / "proj", self.base / "scratch"
        write_files(project, {"src/pkg/main.py": "from pkg.util import helper, missing\nimport nothere\n",
                              "src/pkg/util.py": "def helper(): pass\n", "top.py": "import pkg.util\n"})
        with mock.patch.object(tools, "pyright_command", helpers.REAL_PYRIGHT_COMMAND):
            run = tools.run_pyright(project, scratch, [])
        self.assertIsNone(run.skipped, run.skipped)
        self.assertEqual(sorted((f.code, f.symbol) for f in run.findings),
                         [("reportAttributeAccessIssue", "missing"), ("reportMissingImports", "nothere")])

    def test_missing_pyright_is_skipped(self):
        run = tools.run_pyright(self.base, self.base / "scratch", [])
        self.assertIn("not installed", run.skipped)


class RuntimeTests(TempCase):
    def test_import_smoke(self):
        write_files(self.base / "tree", {"good.py": "X = 1\n", "bad.py": "raise ValueError('boom')\n",
                                         "quits.py": "import sys\nsys.exit(3)\n", "needs.py": "import not_installed_pkg\n",
                                         "tests/test_x.py": "raise RuntimeError\n", "setup.py": "raise RuntimeError\n"})
        files = ["bad.py", "good.py", "needs.py", "quits.py", "setup.py", "tests/test_x.py"]
        run = run_import_smoke(self.base / "tree", files, sys.executable)
        self.assertEqual(sorted((f.path, f.symbol) for f in run.findings),
                         [("bad.py", "ValueError"), ("needs.py", "ModuleNotFoundError: not_installed_pkg"),
                          ("quits.py", "SystemExit")])

    def test_import_smoke_timeout(self):
        write_files(self.base / "tree", {"a_hang.py": "while True:\n    pass\n", "b_ok.py": ""})
        run = run_import_smoke(self.base / "tree", ["a_hang.py", "b_ok.py"], sys.executable, timeout=3)
        self.assertEqual([(f.code, f.severity) for f in run.findings], [("import-timeout", "warning")])

    def test_pytest(self):
        if subprocess.run([sys.executable, "-c", "import pytest"], capture_output=True).returncode:
            self.skipTest("pytest is not installed")
        write_files(self.base / "tree", {"tests/test_a.py": "def test_ok():\n    pass\n\ndef test_bad():\n    assert 1 == 2\n"})
        run = run_pytest(self.base / "tree", ["tests/test_a.py"], sys.executable)
        self.assertIsNone(run.skipped, run.skipped)
        self.assertEqual([(f.symbol, f.path) for f in run.findings], [("test_a::test_bad", "tests/test_a.py")])

    def test_project_python_is_found(self):
        venv_python = self.base / ".venv" / "Scripts" / "python.exe"
        venv_python.parent.mkdir(parents=True)
        venv_python.write_text("")
        self.assertEqual(find_project_python(self.base), (str(venv_python), ".venv/"))
        self.assertEqual(find_project_python(self.base / "nowhere")[0], sys.executable)

    def test_runtime_checks_never_write_into_the_project(self):
        write_files(self.base / "proj", {"writer.py": "open('created_by_import.txt', 'w').write('x')\n"})
        before = snapshot(self.base / "proj")
        options = VerifyOptions(import_smoke=True, type_checker="off", lint=False)
        runs, _ = run_checks(self.base / "proj", options, self.base / "scratch", python=sys.executable)
        self.assertEqual(snapshot(self.base / "proj"), before)
        self.assertEqual({r.name for r in runs if not r.skipped}, {"syntax", "imports", "names", "docs", "smoke"})


class PipelineVerifyTests(TempCase):
    """End to end: a missed rewrite is caught by verification and repaired."""

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {**GIT_ENV, "GOOGLE_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)

    def project(self, git=False) -> Path:
        root = self.base / "proj"
        write_files(root, {
            "main.py": "import helpers\nfrom store import save\n\nif __name__ == '__main__':\n    save(helpers.VALUE)\n",
            "helpers.py": '"""Helpers."""\nVALUE = 1\n',
            "store.py": '"""Storage."""\ndef save(value):\n    return value\n',
            "report.py": '"""Reports."""\nfrom store import save\n',
            "tests/test_store.py": "from store import save\n\ndef test_save():\n    assert save(1) == 1\n",
        })
        if git:
            for args in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-q", "-m", "initial")):
                subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
        return root

    def plan(self, root):
        options = RunOptions(project_path=str(root), persona="Developer", pain_points="x", use_cases="y",
                             work_dir=str(self.base / "work"), offline=True)
        return create_plan(options, quiet), Path(options.work_dir)

    @staticmethod
    def edited(plan):
        """main.py goes to scripts/, away from helpers.py, so its old imports break."""
        return dict(plan["fileMapping"], **{"main.py": "scripts/main.py"})

    def missed_rewrite(self):
        """Makes the rewriter skip main.py (as if it had missed its imports)."""
        from velora import restructure
        real = restructure.rewrite_project_copy

        def wrapper(temp, file_mapping):
            original = (temp / "main.py").read_text(encoding="utf-8")
            report = real(temp, file_mapping)
            (temp / "main.py").write_text(original, encoding="utf-8")
            return report
        return mock.patch.object(restructure, "rewrite_project_copy", wrapper)

    def check_repaired(self, result):
        verification = result["verification"]
        self.assertTrue(verification["passed"], verification["newProblems"])
        main = next(c for c in result["changes"] if c["from"] == "main.py")
        self.assertNotEqual(main["to"], "main.py")
        self.assertEqual({r["path"] for r in verification["repairs"]}, {main["to"]})
        self.assertTrue(main["repaired"])
        self.assertTrue(Path(main["original"]).exists())
        self.assertIn("import helpers", Path(main["original"]).read_text())

    def test_copy_mode_repairs_a_missed_rewrite(self):
        root = self.project()
        plan, work = self.plan(root)
        with self.missed_rewrite():
            result = apply_plan(work, plan["planId"], quiet, mode="copy", verify=OFF,
                                file_mapping=self.edited(plan))
        self.check_repaired(result)
        # `velora verify` later: still clean; break a file and it reports it.
        self.assertTrue(verify_run(work)["passed"])
        output = Path(result["outputPath"])
        main_new = output / next(c["to"] for c in result["changes"] if c["from"] == "main.py")
        store = module_name_for(next(c["to"] for c in result["changes"] if c["from"] == "store.py"))
        main_new.write_text(main_new.read_text() + f"from {store} import does_not_exist\n")
        rechecked = verify_run(work)
        self.assertFalse(rechecked["passed"])
        self.assertEqual(rechecked["newProblems"][0]["symbol"], "does_not_exist")
        self.assertFalse(pipeline.list_runs(work)[-1]["verification"]["passed"])
        cli = subprocess.run([sys.executable, "-m", "velora", "verify", "--work-dir", str(work), "--type-checker", "off"],
                             capture_output=True, text=True, encoding="utf-8",
                             env={**os.environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"})
        self.assertEqual(cli.returncode, pipeline.EXIT_CODE_VERIFY_FAILED, cli.stderr)
        self.assertFalse(json.loads(cli.stdout.strip().splitlines()[-1])["passed"])

    def test_git_mode_commits_the_repair(self):
        root = self.project(git=True)
        plan, work = self.plan(root)
        with self.missed_rewrite():
            result = apply_plan(work, plan["planId"], quiet, mode="git", verify=OFF,
                                file_mapping=self.edited(plan))
        self.check_repaired(result)
        self.assertFalse(gitops.is_dirty(root))
        message = gitops.git(root, "log", "-1", "--format=%B")
        self.assertIn("Verification: no new problems. Repaired", message)
        gitops.switch(root, "main")
        with self.assertRaisesRegex(ValueError, "switch to branch"):
            verify_run(work)

    def test_runtime_checks_in_git_mode_leave_the_commit_clean(self):
        if subprocess.run([sys.executable, "-c", "import pytest"], capture_output=True).returncode:
            self.skipTest("pytest is not installed")
        root = self.project(git=True)
        plan, work = self.plan(root)
        options = VerifyOptions(import_smoke=True, run_tests=True, type_checker="off", python=sys.executable)
        result = apply_plan(work, plan["planId"], quiet, mode="git", verify=options)
        statuses = {c["name"]: c["status"] for c in result["verification"]["checks"]}
        self.assertEqual(statuses["pytest"], "passed")
        self.assertEqual(statuses["smoke"], "passed")
        self.assertFalse(gitops.is_dirty(root))
        files = gitops.git(root, "show", "--name-only", "--format=", "HEAD")
        self.assertNotIn("__pycache__", files)
        self.assertNotIn(".pytest_cache", files)


if __name__ == "__main__":
    unittest.main()


class ModuleStringCheckTests(TempCase):
    def test_a_patch_string_that_stops_resolving_is_new(self):
        original, result = self.base / "original", self.base / "result"
        write_files(original, {"jobs.py": "def run(): pass\n",
                               "test_jobs.py": "from unittest import mock\n\nmock.patch('jobs.run')\n"})
        write_files(result, {"src/app/jobs.py": "def run(): pass\n",
                             "tests/test_jobs.py": "from unittest import mock\n\nmock.patch('jobs.run')\n"})
        mapping = {"jobs.py": "src/app/jobs.py", "test_jobs.py": "tests/test_jobs.py"}
        before = baseline(original, OFF, self.base / "scratch", [], sys.executable)
        report, _, _ = verify_result(result, before, mapping, OFF, self.base / "scratch", [], ["jobs"],
                                     sys.executable, True, allow_repair=False)
        self.assertFalse(report["passed"])
        self.assertEqual(report["newProblems"][0]["code"], "unresolved-module-string")
