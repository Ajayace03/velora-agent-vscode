"""The lower-priority (P2/P3) cases from docs/TEST_PLAN.md: odd repositories, notebooks,
docs, sync, undo and history, providers, MCP, the command line and robustness.

The stress test (A-11 and the performance targets) is opt-in: set VELORA_STRESS=1.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

from helpers import SRC, FakeProvider, smart_responder, write_files
from test_deepdocs import deep_responder

from velora import gitops, llm, mcp_server
from velora.docs_update import update_docs
from velora.pipeline import (
    PipelineError,
    RunOptions,
    apply_plan,
    create_plan,
    list_runs,
    undo_run,
    verify_run,
)
from velora.providers.base import ProviderError
from velora.runlock import ProjectBusy, project_lock
from velora.sync import apply_sync, plan_sync

CORPUS = Path(__file__).resolve().parents[2] / "corpus"
GIT_ENV = {"GIT_AUTHOR_NAME": "Velora Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "Velora Test", "GIT_COMMITTER_EMAIL": "test@example.invalid", "GOOGLE_API_KEY": ""}
FAST = {"typeChecker": "off", "lint": False}
SMALL = {"main.py": "import util\nprint(util.X)\n", "util.py": "X = 1\n", "extra.py": "", "more.py": ""}


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def quiet(entry):
    pass


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        env = mock.patch.dict(os.environ, GIT_ENV)
        env.start()
        self.addCleanup(env.stop)
        llm.configure(None)
        self.work = self.base / "work"

    def tearDown(self):
        llm.configure(None)
        self._tmp.cleanup()

    def project(self, name, files, repo=False):
        root = self.base / name
        write_files(root, files)
        if repo:
            git(root, "init", "-q", "-b", "main")
            git(root, "config", "core.autocrlf", "false")
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "initial")
        return root

    def plan(self, root, persona="Developer", offline=True):
        options = RunOptions(project_path=str(root), persona=persona, pain_points="", use_cases="",
                             work_dir=str(self.work), offline=offline)
        return create_plan(options, quiet)

    def apply(self, root, persona="Developer", mode="copy", offline=True, **kwargs):
        plan = self.plan(root, persona, offline)
        return apply_plan(self.work, plan["planId"], quiet, mode=mode, verify=FAST, **kwargs)

    def moved(self, result):
        return {c["from"]: c["to"] for c in result["changes"] if c["from"] != c["to"]}


# ---------------------------------------------------------------------------
# Repositories and files (C-06, D-06, D-08, D-09, D-15, R-07)
# ---------------------------------------------------------------------------
class RepositoryTests(Case):
    def test_big_ignored_file_is_not_copied(self):
        root = self.project("big", {**SMALL, ".gitignore": "data/\n"})
        (root / "data").mkdir()
        with open(root / "data" / "huge.parquet", "wb") as f:          # 1 GB, sparse: instant to create
            f.seek(1024 ** 3 - 1)
            f.write(b"\0")
        result = self.apply(root)
        self.assertFalse((Path(result["outputPath"]) / "data" / "huge.parquet").exists())
        self.assertGreaterEqual(result["gitignored"], 1)

    def test_detached_head_and_no_commits_are_refused(self):
        root = self.project("detached", SMALL, repo=True)
        git(root, "checkout", "-q", "--detach")
        self.assertIn("detached", self.plan(root)["git"]["reason"])
        with self.assertRaises(PipelineError):
            self.apply(root, mode="git")
        empty = self.project("nocommits", SMALL)
        git(empty, "init", "-q", "-b", "main")
        self.assertFalse(self.plan(empty)["git"]["clean"])

    def test_branch_name_already_taken_changes_nothing(self):
        root = self.project("taken", SMALL, repo=True)
        with mock.patch("velora.pipeline._stamp", return_value="20260101-000000-000"):
            git(root, "branch", "velora/restructure-20260101-000000")
            with self.assertRaises(gitops.GitError):
                self.apply(root, mode="git")
        self.assertEqual(git(root, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertEqual(git(root, "status", "--porcelain"), "")

    def test_nested_repository_is_left_alone(self):
        root = self.project("nested", {**SMALL, "vendor/lib/core.py": "Y = 1\n", "vendor/lib/other.py": ""})
        git(root / "vendor" / "lib", "init", "-q")
        plan = self.plan(root)
        self.assertFalse([p for p in plan["fileMapping"] if p.startswith("vendor/")])

    def test_commit_signing_that_waits_is_stopped(self):
        root = self.project("signed", SMALL, repo=True)
        signer = self.base / "slow-gpg.sh"
        signer.write_text("#!/bin/sh\nsleep 4\nexit 1\n", newline="\n")
        signer.chmod(0o755)
        git(root, "config", "commit.gpgsign", "true")
        git(root, "config", "gpg.program", signer.as_posix())
        with mock.patch.object(gitops, "COMMIT_TIMEOUT", 1), self.assertRaises(gitops.GitError) as caught:
            self.apply(root, mode="git")
        message = str(caught.exception)
        self.assertTrue("did not finish" in message or "gpg" in message.lower(), message)
        time.sleep(4)
        self.assertEqual(git(root, "rev-parse", "--abbrev-ref", "HEAD"), "main")

    @unittest.skipUnless(sys.platform == "win32", "the 260-character limit is a Windows thing")
    def test_paths_too_long_for_windows_fail_cleanly(self):
        depth = 230 - len(str(self.base))
        folder = self.base / "/".join(["d" * 50] * (depth // 51)) if depth > 51 else self.base
        root = folder / "proj"
        try:
            write_files(root, {"main.py": "import helper_module_with_a_long_name\n",
                               "helper_module_with_a_long_name.py": "X = 1\n", "other.py": ""})
        except OSError:
            self.skipTest("cannot create the project itself here")
        try:
            result = self.apply(root)
        except PipelineError as e:
            self.assertIn("Restructuring", str(e))
            self.assertIn("Error", str(e))                               # the reason, not just "see above"
            self.assertFalse((root / "structured_project").exists())
        else:                                                           # long paths enabled: it just works
            self.assertTrue(result["verification"]["passed"])


# ---------------------------------------------------------------------------
# Rewriting (E-07, E-08)
# ---------------------------------------------------------------------------
class RewriteTests(Case):
    def test_notebook_magics_follow_the_move(self):
        cell = {"cell_type": "code", "metadata": {}, "outputs": [], "execution_count": None,
                "source": ["%run helpers.py\n", "!python helpers.py --rows 5 data.csv\n", "%matplotlib inline\n"]}
        notebook = json.dumps({"cells": [cell], "metadata": {}, "nbformat": 4, "nbformat_minor": 5})
        root = self.project("magics", {"explore.ipynb": notebook, "helpers.py": "X = 1\n", "data.csv": "a\n",
                                       "main.py": "import helpers\n", "more.py": ""})
        result = self.apply(root, "Data Scientist")
        source = json.loads((Path(result["outputPath"]) / "notebooks/explore.ipynb").read_text())["cells"][0]["source"]
        helper = os.path.relpath(self.moved(result)["helpers.py"], "notebooks").replace("\\", "/")
        data = os.path.relpath(self.moved(result)["data.csv"], "notebooks").replace("\\", "/")
        self.assertEqual(source, [f"%run {helper}\n", f"!python {helper} --rows 5 {data}\n", "%matplotlib inline\n"])

    def test_comments_and_docstrings_are_not_rewritten(self):
        main = ('"""Uses helpers and util; see util.py."""\n# import util  (old way)\nimport util\n'
                'print("util")\n')
        root = self.project("comments", {"main.py": main, "util.py": "X = 1\n", "a.py": "", "b.py": ""})
        result = self.apply(root)
        text = (Path(result["outputPath"]) / self.moved(result)["main.py"]).read_text()
        self.assertIn('"""Uses helpers and util; see util.py."""', text)
        self.assertIn("# import util  (old way)", text)
        self.assertIn('print("util")', text)
        self.assertIn("import comments.util as util", text)


# ---------------------------------------------------------------------------
# Verification (F-08, F-09)
# ---------------------------------------------------------------------------
class VerifyTests(Case):
    def test_tests_that_change_directory_and_write_stay_in_the_scratch_copy(self):
        root = self.project("chdir", {**SMALL, "tests/test_cd.py": (
            "import os\nimport pathlib\n\n\ndef test_cd():\n    os.chdir('..')\n"
            "    pathlib.Path('leak.txt').write_text('x')\n    pathlib.Path('../leak2.txt').write_text('x')\n")})
        options = {"typeChecker": "off", "lint": False, "runTests": True}
        plan = self.plan(root)
        result = apply_plan(self.work, plan["planId"], quiet, verify=options)
        tests = next(c for c in result["verification"]["checks"] if c["name"] == "pytest")
        self.assertNotEqual(tests["status"], "skipped", tests)
        leaks = list(self.base.glob("**/leak*.txt"))
        self.assertTrue(all(self.work in leak.parents for leak in leaks), leaks)   # only Velora's scratch copies
        self.assertFalse(any(root in leak.parents or leak.parent == self.base for leak in leaks))

    def test_verify_asks_to_switch_back_to_velora_branch(self):
        root = self.project("switched", SMALL, repo=True)
        result = self.apply(root, mode="git")
        git(root, "checkout", "-q", "main")
        with self.assertRaisesRegex(ValueError, "switch to branch"):
            verify_run(self.work)
        git(root, "checkout", "-q", result["branch"])
        self.assertTrue(verify_run(self.work)["passed"])


# ---------------------------------------------------------------------------
# Docs (H-07, I-07, I-08, I-10)
# ---------------------------------------------------------------------------
class DocsTests(Case):
    def test_300_modules_and_unicode_names_get_clean_docs(self):
        files = {f"src/big/m{i:03}.py": f'"""Module {i}."""\n\n\ndef f{i}():\n    return {i}\n' for i in range(300)}
        files.update({"pyproject.toml": "[project]\nname = 'big'\n", "src/big/__init__.py": "",
                      "src/big/données.py": '"""Données."""\n\n\ndef lire():\n    return 1\n'})
        root = self.project("big", files)
        result = update_docs(str(root), offline=True, work_dir=str(self.work))
        self.assertEqual(result["docsCheck"]["problems"], [])
        reference = (root / "docs/reference/big.md").read_text(encoding="utf-8")
        self.assertIn("`f299", reference)
        self.assertIn("`lire", reference)

    def test_hand_written_reference_page_keeps_the_folder(self):
        root = self.project("refmine", {"pyproject.toml": "[project]\nname = 'refmine'\n",
                                        "src/refmine/__init__.py": "", "src/refmine/a.py": "def f():\n    pass\n",
                                        "docs/reference/guide.md": "# My guide\n"})
        result = update_docs(str(root), offline=True, work_dir=str(self.work))
        self.assertIn("docs/reference/", result["kept"])
        self.assertEqual(sorted(p.name for p in (root / "docs/reference").iterdir()), ["guide.md"])

    def test_deep_depth_through_update_docs(self):
        llm.configure(FakeProvider(deep_responder))
        root = self.base / "deep"
        shutil.copytree(CORPUS / "fastapi_service", root)
        result = update_docs(str(root), offline=False, deep=True, work_dir=str(self.work))
        self.assertTrue(result["deep"])
        self.assertIn("docs/ARCHITECTURE.md", result["created"])

    def test_folder_without_python_files(self):
        root = self.project("nopy", {"README.md": "# x\n", "data.csv": "a\n"})
        with self.assertRaisesRegex(ValueError, "no Python files"):
            update_docs(str(root), offline=True, work_dir=str(self.work))
        self.assertEqual(sorted(p.name for p in root.iterdir()), ["README.md", "data.csv"])


# ---------------------------------------------------------------------------
# Sync (J-11 to J-14)
# ---------------------------------------------------------------------------
class SyncTests(Case):
    def restructured(self, name="shop", corpus="ml_pipeline", persona="Data Scientist", repo=True):
        root = self.base / name
        shutil.copytree(CORPUS / corpus, root)
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "core.autocrlf", "false")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "initial")
        self.apply(root, persona, mode="git")
        if not repo:
            shutil.rmtree(root / ".git", onexc=lambda f, path, e: (os.chmod(path, 0o700), f(path)))
        return root

    def test_ignored_and_hand_moved_files_are_not_new(self):
        root = self.restructured()
        (root / ".gitignore").write_text((root / ".gitignore").read_text() + "\nscratch_*.py\n")
        write_files(root, {"scratch_try.py": "X = 1\n"})
        (root / "src/shop/core").mkdir()
        (root / "src/shop/core/__init__.py").write_text("")
        shutil.move(str(root / "src/shop/model.py"), str(root / "src/shop/core/model.py"))
        self.assertEqual(plan_sync(root, self.work).placements, {})

    def test_undo_refuses_to_lose_changes_made_after_an_in_place_sync(self):
        root = self.restructured(repo=False)
        write_files(root, {"helpers.py": "def tidy(x):\n    return x\n"})
        result = apply_sync(str(root), quiet, work_dir=str(self.work), verify=FAST)
        moved = root / result["placements"]["helpers.py"]
        moved.write_text(moved.read_text() + "\n\ndef more():\n    return 2\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed after the sync"):
            undo_run(self.work)
        self.assertIn("def more", moved.read_text())                       # nothing was touched
        self.assertEqual(list_runs(self.work)[-1]["status"], "applied")

    def test_failed_verification_keeps_the_run_and_undo_works(self):
        root = self.restructured()
        write_files(root, {"helpers.py": "X = 1\n"})
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "new file")
        failing = {"passed": False, "newErrors": 1, "newWarnings": 0, "fixed": 0, "checks": [], "notes": [],
                   "repairs": [], "newProblems": [
                       {"check": "imports", "code": "x", "path": "a.py", "line": 1, "message": "broken", "symbol": "x",
                        "severity": "error"}]}
        with mock.patch("velora.verification.verify_result", return_value=(failing, [], {})):
            result = apply_sync(str(root), quiet, work_dir=str(self.work), verify=FAST)
        self.assertTrue(result["applied"])
        self.assertFalse(result["verification"]["passed"])
        self.assertEqual(list_runs(self.work)[-1]["verification"]["passed"], False)
        undo_run(self.work)
        self.assertTrue((root / "helpers.py").exists())

    def test_django_python_files_never_move(self):
        root = self.restructured("site", "django_site", "Developer")
        write_files(root, {"tasks.py": "X = 1\n", "test_tasks.py": "def test_x():\n    pass\n"})
        placements = plan_sync(root, self.work).placements
        self.assertNotIn("tasks.py", placements)
        self.assertEqual(placements.get("test_tasks.py"), "tests/test_tasks.py")


# ---------------------------------------------------------------------------
# Undo and history (K-03 to K-05), providers (L-07), locking (M-07, R-05), plans (R-09)
# ---------------------------------------------------------------------------
class HistoryTests(Case):
    def test_older_run_cannot_be_undone_before_a_newer_one(self):
        root = self.project("twice", SMALL)
        first = self.apply(root)
        second = self.apply(root)
        with self.assertRaisesRegex(ValueError, f"Undo the newer run {second['runId']} first"):
            undo_run(self.work, first["runId"])
        self.assertTrue((root / "structured_project").exists())
        undo_run(self.work, second["runId"])
        self.assertTrue(undo_run(self.work)["runId"], first["runId"])

    def test_damaged_or_missing_history(self):
        root = self.project("history", SMALL)
        self.apply(root)
        (self.work / "runs.json").write_text("[{broken", encoding="utf-8")
        self.assertEqual(list_runs(self.work), [])
        with self.assertRaisesRegex(ValueError, "no run to undo"):
            undo_run(self.work)
        shutil.rmtree(self.work)                                         # temp folder cleaned
        with self.assertRaisesRegex(ValueError, "no run to undo"):
            undo_run(self.work)
        self.assertTrue((root / "structured_project" / ".velora-output").exists())   # still removable by hand

    def test_damaged_plan_file(self):
        root = self.project("damaged", SMALL)
        plan = self.plan(root)
        (self.work / "plans" / f"{plan['planId']}.json").write_text("{not json", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "is damaged"):
            apply_plan(self.work, plan["planId"], quiet, verify=FAST)

    def test_model_failing_half_way_still_finishes(self):
        calls = []

        def flaky(prompt, schema):
            calls.append(getattr(schema, "__name__", ""))
            if len(calls) > 1:
                raise ProviderError("The connection was reset.")
            return smart_responder(prompt, schema)
        llm.configure(FakeProvider(flaky))
        root = self.project("flaky", {f"c{c}_m{i}.py": (f"import c{c}_m{i - 1}\n" if i else "") + "X = 1\n"
                                      for c in range(2) for i in range(4)})
        result = self.apply(root, offline=False)
        self.assertGreaterEqual(len(calls), 2)
        self.assertTrue(result["verification"]["passed"])
        self.assertTrue((Path(result["outputPath"]) / "README.md").exists())

    def test_a_second_run_on_the_same_project_is_refused(self):
        root = self.project("busy", SMALL)
        plan = self.plan(root)
        with project_lock(self.work):
            with self.assertRaises(ProjectBusy):
                apply_plan(self.work, plan["planId"], quiet, verify=FAST)
            with self.assertRaises(ProjectBusy):
                update_docs(str(root), offline=True, work_dir=str(self.work))
            with self.assertRaises(ProjectBusy):
                apply_sync(str(root), quiet, work_dir=str(self.work), dry_run=True)
        self.assertFalse((root / "structured_project").exists())
        apply_plan(self.work, plan["planId"], quiet, verify=FAST)          # free again afterwards


# ---------------------------------------------------------------------------
# MCP (M-06) and the command line (N-01, N-03)
# ---------------------------------------------------------------------------
class InterfaceTests(Case):
    def test_mcp_tools_reject_bad_arguments_clearly(self):
        root = self.project("mcp", SMALL)
        for tool, args, expected in (
                (mcp_server.tool_apply, {"projectPath": "relative/path", "planId": "x"}, "absolute"),
                (mcp_server.tool_apply, {"projectPath": str(root), "planId": 5}, "planId"),
                (mcp_server.tool_apply, {"projectPath": str(root), "planId": "p", "mode": "zip"}, "mode"),
                (mcp_server.tool_apply, {"projectPath": str(root), "planId": "p", "fileMapping": ["a"]}, "fileMapping"),
                (mcp_server.tool_sync, {"projectPath": str(root), "placements": {"a.py": 3}}, "placements"),
                (mcp_server.tool_update_docs, {"projectPath": str(root), "docs": "text"}, "docs")):
            with self.assertRaisesRegex(mcp_server.ToolError, expected):
                tool(args, quiet)
        plan = mcp_server.tool_analyze({"projectPath": str(root)}, quiet)
        huge = {f"invented_{i}.py": f"src/x_{i}.py" for i in range(5000)} | {"main.py": "src/app/main.py"}
        with mock.patch.object(mcp_server, "work_dir_for", return_value=self.work):
            pass
        result = mcp_server.tool_apply({"projectPath": str(root), "planId": plan["planId"], "fileMapping": huge}, quiet)
        self.assertTrue(result["verification"]["passed"] in (True, None))

    def velora(self, *args):
        env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8", "GOOGLE_API_KEY": ""}
        return subprocess.run([sys.executable, "-m", "velora", *args], capture_output=True, text=True,
                              encoding="utf-8", env=env, timeout=300)

    def test_every_command_has_help(self):
        for command in ("run", "plan", "apply", "verify", "undo", "history", "docs", "sync", "estimate", "eval",
                        "facts", "rpc", "mcp", "version"):
            result = self.velora(command, "--help")
            self.assertEqual(result.returncode, 0, f"{command}: {result.stderr}")

    def test_the_whole_workflow_through_the_command_line(self):
        root = self.project("cli", SMALL)
        work = str(self.work)
        last = lambda result: json.loads(result.stdout.strip().splitlines()[-1])   # noqa: E731
        plan = last(self.velora("plan", "--project-path", str(root), "--persona", "Developer", "--offline",
                                "--work-dir", work))
        mapping = dict(plan["fileMapping"], **{"extra.py": "src/cli/tools/extra.py"})
        mapping_file = self.base / "mapping.json"
        mapping_file.write_text(json.dumps(mapping), encoding="utf-8")
        applied = self.velora("apply", "--work-dir", work, "--plan-id", plan["planId"], "--mapping-file",
                              str(mapping_file), "--type-checker", "off", "--no-lint")
        self.assertEqual(applied.returncode, 0, applied.stderr[-500:])
        output = Path(last(applied)["outputPath"])
        self.assertTrue((output / "src/cli/tools/extra.py").exists())
        history = json.loads(self.velora("history", "--work-dir", work).stdout)["runs"]
        self.assertEqual([r["status"] for r in history], ["applied"])
        self.assertEqual(self.velora("verify", "--work-dir", work, "--type-checker", "off").returncode, 0)
        docs = self.velora("docs", "--project-path", str(output), "--offline", "--work-dir", str(self.base / "w2"))
        self.assertEqual(docs.returncode, 0, docs.stderr[-500:])
        dry = self.velora("sync", "--project-path", str(output), "--dry-run", "--work-dir", str(self.base / "w2"))
        self.assertEqual(last(dry)["applied"], False)
        facts = json.loads(self.velora("facts", "--project-path", str(output)).stdout)
        self.assertIn("api", facts)
        self.assertEqual(self.velora("undo", "--work-dir", work).returncode, 0)
        self.assertFalse(output.exists())


class PerformanceGuardTests(Case):
    """Fast checks that keep the big-file fixes in place (the stress tests below are opt-in)."""

    def test_files_with_nothing_to_rewrite_are_not_parsed(self):
        from velora.rewrite import _may_need_rewrite
        self.assertFalse(_may_need_rewrite("VALUE_1 = 1\nVALUE_2 = 2\n", {"sales.csv"}))
        for source in ("import x\n", "from a import b\n", "m = __import__('x')\n", "mock.patch('a.b')\n",
                       "pd.read_csv('sales.csv')\n"):
            self.assertTrue(_may_need_rewrite(source, {"sales.csv"}), source)

    def test_docs_check_is_linear_in_the_number_of_names(self):
        names = "".join(f"def f{i}():\n    pass\n\n\n" for i in range(20_000))
        root = self.project("many_names", {"pyproject.toml": "[project]\nname = 'many'\n",
                                           "src/many/__init__.py": "", "src/many/api.py": names})
        started = time.perf_counter()
        result = update_docs(str(root), offline=True, work_dir=str(self.work))
        self.assertLess(time.perf_counter() - started, 60)
        self.assertEqual(result["docsCheck"]["problems"], [])

    def test_generated_modules_stay_out_of_the_reference(self):
        big = "".join(f"VALUE_{i} = {i}\n" for i in range(70_000))      # over 1 MB
        root = self.project("gen", {"pyproject.toml": "[project]\nname = 'gen'\n", "src/gen/__init__.py": "",
                                    "src/gen/table.py": big, "src/gen/core.py": "def run():\n    pass\n"})
        update_docs(str(root), offline=True, work_dir=str(self.work))
        reference = "\n".join(p.read_text(encoding="utf-8") for p in (root / "docs/reference").glob("*.md"))
        self.assertIn("`run", reference)
        self.assertNotIn("VALUE_1", reference)


# ---------------------------------------------------------------------------
# A-11 and the performance targets (opt-in: VELORA_STRESS=1)
# ---------------------------------------------------------------------------
@unittest.skipUnless(os.environ.get("VELORA_STRESS"), "stress test: set VELORA_STRESS=1")
class StressTests(Case):
    def test_5000_files(self):
        files = {f"pkg{c}/m{i}.py": (f"from pkg{c} import m{i - 1}\n" if i else "") + f"X = {i}\n"
                 for c in range(50) for i in range(99)}
        files.update({f"pkg{c}/__init__.py": "" for c in range(50)})
        root = self.project("stress", files)
        started = time.perf_counter()
        result = self.apply(root)
        seconds = time.perf_counter() - started
        print(f"\n5,000 files: {seconds:.0f} s")
        self.assertLess(seconds, 300)
        self.assertTrue(result["verification"]["passed"] is not False)

    def test_20mb_generated_module(self):
        files = {**SMALL, "generated.py": "".join(f"VALUE_{i} = {i}\n" for i in range(1_000_000))}   # ~20 MB
        root = self.project("generated", files)
        tracemalloc.start()
        started = time.perf_counter()
        result = self.apply(root)
        seconds = time.perf_counter() - started
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        print(f"\n20 MB module: {seconds:.0f} s, peak Python memory {peak / 2 ** 20:.0f} MB")
        self.assertLess(seconds, 300)
        self.assertLess(peak, 2 ** 30)                                   # under 1 GB
        self.assertTrue(result["verification"]["passed"] is not False)
        moved = Path(result["outputPath"]) / self.moved(result)["generated.py"]
        self.assertEqual(moved.stat().st_size, (root / "generated.py").stat().st_size)   # really moved
        reference = Path(result["outputPath"]) / "docs" / "reference"
        self.assertFalse(any("VALUE_99" in p.read_text(encoding="utf-8") for p in reference.glob("*.md")))

    def test_sync_on_a_700_file_project(self):
        files = {f"c{c}_m{i}.py": (f"import c{c}_m{i - 1}\n" if i else "") + "X = 1\n"
                 for c in range(35) for i in range(20)}
        root = self.project("sync700", files, repo=True)
        self.apply(root, mode="git")
        write_files(root, {"new_helper.py": "Y = 1\n"})
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "new")
        started = time.perf_counter()
        result = apply_sync(str(root), quiet, work_dir=str(self.work), verify=FAST)
        seconds = time.perf_counter() - started
        print(f"\nsync on 700 files: {seconds:.0f} s")
        self.assertLess(seconds, 30)
        self.assertEqual(list(result["placements"]), ["new_helper.py"])


if __name__ == "__main__":
    unittest.main()
