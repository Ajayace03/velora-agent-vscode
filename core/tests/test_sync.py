"""M8: `velora sync` places new files in a project Velora already restructured."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import write_files

from velora import llm
from velora.pipeline import (
    RunOptions,
    apply_plan,
    create_plan,
    list_runs,
    undo_run,
    verify_run,
)
from velora.sync import apply_sync, plan_sync

CORPUS = Path(__file__).resolve().parents[2] / "corpus"
GIT_ENV = {"GIT_AUTHOR_NAME": "Velora Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "Velora Test", "GIT_COMMITTER_EMAIL": "test@example.invalid", "GOOGLE_API_KEY": ""}
FAST = {"typeChecker": "off", "lint": False}
NEW_FILES = {
    "metrics.py": "from shop.model import predict\n\n\ndef f1(xs, ys):\n    return len(predict(xs)) + len(ys)\n",
    "test_metrics.py": "from metrics import f1\n\n\ndef test_f1():\n    assert f1([1], [1]) >= 0\n",
    "report.py": "import metrics\n\nif __name__ == '__main__':\n    print(metrics.f1([1], [1]))\n",
    "extra.csv": "a,b\n1,2\n",
    "src/shop/helpers.py": "def helper():\n    return 1\n",          # already in the layout
}


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(root).parts}


def quiet(entry):
    pass


class SyncCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        env = mock.patch.dict(os.environ, GIT_ENV)
        env.start()
        self.addCleanup(env.stop)
        llm.configure(None)
        self.work = self.base / "work"

    def tearDown(self):
        self._tmp.cleanup()

    def restructured(self, with_git=True, new_files: dict | None = None) -> Path:
        """The ml_pipeline corpus project, restructured (Data Scientist) in git mode, plus new files."""
        root = self.base / "shop"
        shutil.copytree(CORPUS / "ml_pipeline", root)
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "core.autocrlf", "false")      # the bytes on disk are the bytes in git
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "initial")
        options = RunOptions(project_path=str(root), persona="Data Scientist", pain_points="", use_cases="",
                             work_dir=str(self.work), offline=True)
        plan = create_plan(options, quiet)
        apply_plan(self.work, plan["planId"], quiet, mode="git", verify=FAST)
        write_files(root, NEW_FILES if new_files is None else new_files)
        if with_git:
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "new files")
        else:
            shutil.rmtree(root / ".git", onexc=lambda f, path, e: (os.chmod(path, 0o700), f(path)))
        return root


class PlanTests(SyncCase):
    def test_new_files_go_to_the_layout(self):
        root = self.restructured()
        plan = plan_sync(root, self.work)
        self.assertEqual(plan.persona, "Data Scientist")          # from the earlier run
        self.assertTrue(plan.history)
        self.assertEqual(plan.placements, {"extra.csv": "data/raw/extra.csv", "metrics.py": "src/shop/metrics.py",
                                           "report.py": "scripts/report.py", "test_metrics.py": "tests/test_metrics.py"})
        self.assertIn("Runnable script", plan.reasons["report.py"])

    def test_existing_destination_is_left(self):
        root = self.restructured()
        write_files(root, {"tests/test_metrics.py": "def test_x():\n    pass\n"})
        plan = plan_sync(root, self.work)
        self.assertNotIn("test_metrics.py", plan.placements)
        self.assertEqual(plan.left, [{"path": "test_metrics.py", "why": "tests/test_metrics.py already exists"}])

    def test_project_never_restructured(self):
        root = self.base / "flat"
        write_files(root, {"main.py": "import util\n", "util.py": "X = 1\n"})
        plan = plan_sync(root, self.work)
        self.assertEqual(plan.placements, {})
        self.assertIn("restructure it first", plan.note)
        self.assertEqual(apply_sync(str(root), quiet, work_dir=str(self.work))["applied"], False)

    def test_dry_run_changes_nothing(self):
        root = self.restructured()
        before = snapshot(root)
        result = apply_sync(str(root), quiet, dry_run=True, work_dir=str(self.work), verify=FAST)
        self.assertFalse(result["applied"])
        self.assertEqual(len(result["placements"]), 4)
        self.assertEqual(snapshot(root), before)


class ApplyTests(SyncCase):
    def test_git_mode_commits_and_undoes(self):
        root = self.restructured()
        branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
        result = apply_sync(str(root), quiet, work_dir=str(self.work), verify=FAST)
        self.assertEqual(result["mode"], "git")
        self.assertTrue(result["verification"]["passed"])
        self.assertTrue(result["branch"].startswith("velora/sync-"))
        self.assertIn("from shop.metrics import f1", (root / "tests/test_metrics.py").read_text())
        self.assertIn("shop.metrics", (root / "scripts/report.py").read_text())
        self.assertFalse((root / "metrics.py").exists())
        self.assertEqual(git(root, "status", "--porcelain"), "")
        self.assertTrue(verify_run(self.work)["passed"])          # a sync run can be verified again
        undo_run(self.work)
        self.assertEqual(git(root, "rev-parse", "--abbrev-ref", "HEAD"), branch)
        self.assertTrue((root / "metrics.py").exists())

    def test_in_place_with_backups_undoes_exactly(self):
        root = self.restructured(with_git=False)
        before = snapshot(root)
        result = apply_sync(str(root), quiet, work_dir=str(self.work), verify=FAST)
        self.assertEqual(result["mode"], "inplace")
        self.assertEqual(sorted(result["rewritten"]), ["report.py", "test_metrics.py"])
        self.assertTrue((root / "src/shop/metrics.py").exists())
        self.assertEqual(list_runs(self.work)[-1]["status"], "applied")
        undo_run(self.work)
        self.assertEqual(snapshot(root), before)

    def test_edited_placements(self):
        root = self.restructured(with_git=False)
        result = apply_sync(str(root), quiet, work_dir=str(self.work), verify=FAST,
                            placements={"metrics.py": "src/shop/stats/metrics.py"})
        self.assertEqual(result["placements"], {"metrics.py": "src/shop/stats/metrics.py"})
        self.assertTrue((root / "test_metrics.py").exists())       # not chosen: stays
        self.assertIn("shop.stats.metrics", (root / "test_metrics.py").read_text())
        for bad in ({"nope.py": "src/x.py"}, {"metrics.py": "../x.py"}, {"metrics.py": "src/shop/metrics.txt"},
                    {"metrics.py": "src/shop/model.py"}):
            with self.assertRaises(ValueError):
                apply_sync(str(root), quiet, work_dir=str(self.work), placements=bad, dry_run=True)

    def test_mode_git_needs_a_clean_tree(self):
        root = self.restructured()
        (root / "metrics.py").write_text("X = 2\n")
        from velora.pipeline import PipelineError
        with self.assertRaises(PipelineError):
            apply_sync(str(root), quiet, mode="git", work_dir=str(self.work), verify=FAST)
        self.assertTrue((root / "metrics.py").exists())

    def test_run_is_recorded_for_history(self):
        root = self.restructured()
        apply_sync(str(root), quiet, work_dir=str(self.work), verify=FAST)
        run = list_runs(self.work)[-1]
        self.assertEqual((run["mode"], run["syncMode"], run["persona"]), ("sync", "git", "Data Scientist"))
        mapping = json.loads((self.work / "runs" / run["runId"] / "mapping.json").read_text())
        self.assertEqual(mapping["metrics.py"], "src/shop/metrics.py")
        self.assertEqual(plan_sync(root, self.work).placements, {})   # synced files are now known


class MoreSyncTests(SyncCase):
    """Test plan J-08 to J-10 and K-02."""

    def test_new_package_unknown_folder_and_notebook(self):
        notebook = json.dumps({"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5})
        root = self.restructured(new_files={"newpkg/__init__.py": "", "newpkg/core.py": "Y = 1\n",
                                            "utils/helper.py": "def tidy(x):\n    return x\n",
                                            "explore.ipynb": notebook})
        plan = plan_sync(root, self.work)
        self.assertEqual(plan.placements, {"explore.ipynb": "notebooks/explore.ipynb",
                                           "newpkg/__init__.py": "src/newpkg/__init__.py",
                                           "newpkg/core.py": "src/newpkg/core.py",
                                           "utils/helper.py": "src/shop/helper.py"})
        result = apply_sync(str(root), quiet, work_dir=str(self.work), verify=FAST)
        self.assertTrue(result["verification"]["passed"], result["verification"].get("newProblems"))
        self.assertFalse((root / "newpkg").exists())
        self.assertFalse((root / "utils").exists())                   # emptied folders are removed

    def test_existing_code_that_imports_a_new_file_is_rewritten(self):
        root = self.restructured(new_files={"helpers.py": "def tidy(x):\n    return x\n"})
        predict = root / "scripts" / "predict.py"
        predict.write_text("from helpers import tidy\n" + predict.read_text(), encoding="utf-8")
        git(root, "commit", "-qam", "use helpers")
        result = apply_sync(str(root), quiet, work_dir=str(self.work), verify=FAST)
        self.assertEqual(result["placements"], {"helpers.py": "src/shop/helpers.py"})
        self.assertIn("from shop.helpers import tidy", predict.read_text())
        self.assertIn("scripts/predict.py", result["rewritten"])
        self.assertTrue(result["verification"]["passed"])

    def test_data_file_opened_by_path_is_rewritten(self):
        root = self.restructured(new_files={
            "scores.csv": "a,b\n1,2\n",
            "src/shop/report.py": "import csv\n\n\ndef rows():\n    with open('scores.csv') as f:\n"
                                  "        return list(csv.reader(f))\n"})
        result = apply_sync(str(root), quiet, work_dir=str(self.work), verify=FAST)
        self.assertEqual(result["placements"], {"scores.csv": "data/raw/scores.csv"})
        self.assertIn("open('data/raw/scores.csv')", (root / "src/shop/report.py").read_text())

    def test_restructure_sync_and_docs_undo_newest_first(self):
        from velora.docs_update import update_docs
        root = self.restructured()
        restructure_branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
        apply_sync(str(root), quiet, work_dir=str(self.work), verify=FAST)
        sync_tree = snapshot(root)
        (root / "src/shop/model.py").write_text((root / "src/shop/model.py").read_text() + "\n\ndef score():\n"
                                                "    return 1\n", encoding="utf-8")
        git(root, "commit", "-qam", "more code")
        committed = snapshot(root)
        update_docs(str(root), offline=True, work_dir=str(self.work))
        self.assertEqual([r["mode"] for r in list_runs(self.work)], ["git", "sync", "docs"])

        self.assertEqual(undo_run(self.work)["mode"], "docs")
        self.assertEqual(snapshot(root), committed)
        git(root, "reset", "-q", "--hard", "HEAD~1")                  # drop the user's own commit
        self.assertEqual(snapshot(root), sync_tree)
        self.assertEqual(undo_run(self.work)["mode"], "sync")
        self.assertEqual(git(root, "rev-parse", "--abbrev-ref", "HEAD"), restructure_branch)
        self.assertEqual(undo_run(self.work)["mode"], "git")
        self.assertEqual(git(root, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertEqual([r["status"] for r in list_runs(self.work)], ["undone"] * 3)
        with self.assertRaises(ValueError):
            undo_run(self.work)                                       # nothing left to undo


if __name__ == "__main__":
    unittest.main()
