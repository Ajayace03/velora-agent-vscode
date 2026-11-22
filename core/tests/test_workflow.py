"""Plan -> apply -> undo, in copy mode and git-branch mode, on real git repositories.

M3 exit criterion: every corpus project applies and undoes cleanly in both modes.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401 - import path

from velora import gitops, llm
from velora import pipeline
from velora.pipeline import RunOptions, apply_plan, create_plan, list_runs, undo_run

CORPUS = Path(__file__).resolve().parents[2] / "corpus"
PERSONAS = {"flat_scripts": "Student", "data_science": "Data Scientist", "package_app": "Developer",
            "flask_api": "Developer", "django_site": "Developer", "src_cycle": "Developer"}
GIT_ENV = {"GIT_AUTHOR_NAME": "Velora Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "Velora Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
           "GOOGLE_API_KEY": ""}


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(root).parts}


def quiet(entry):
    pass


class WorkflowCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        env = mock.patch.dict(os.environ, GIT_ENV)
        env.start()
        self.addCleanup(env.stop)
        llm.configure(None)

    def tearDown(self):
        self._tmp.cleanup()

    def project(self, name: str, with_git: bool = True) -> Path:
        root = self.base / name
        shutil.copytree(CORPUS / name, root)
        if with_git:
            git(root, "init", "-q", "-b", "main")
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "initial")
        return root

    def plan(self, root: Path, persona="Developer"):
        options = RunOptions(project_path=str(root), persona=persona, pain_points="messy", use_cases="clean",
                             work_dir=str(self.base / f"{root.name}-work"), offline=True)
        return create_plan(options, quiet), Path(options.work_dir)


class CorpusApplyUndoTests(WorkflowCase):
    def assert_verified(self, result):
        """M4 exit criterion: no new unresolved imports (and no other new errors)."""
        verification = result["verification"]
        statuses = {c["name"]: c["status"] for c in verification["checks"]}
        self.assertEqual(statuses["imports"], "passed", verification["newProblems"])
        self.assertEqual(statuses["syntax"], "passed")
        self.assertTrue(verification["passed"], verification["newProblems"])

    def test_every_project_in_both_modes(self):
        for name, persona in PERSONAS.items():
            with self.subTest(project=name):
                root = self.project(name)
                original = snapshot(root)

                # copy mode: project untouched, output created, undo removes it.
                plan, work = self.plan(root, persona)
                self.assertIn(plan["git"]["clean"], (True,))
                result = apply_plan(work, plan["planId"], quiet, mode="copy")
                self.assert_verified(result)
                self.assertEqual(snapshot(root) | {}, {**original, **{k: v for k, v in snapshot(root).items()
                                                                     if k.startswith("structured_project/")}})
                self.assertEqual(result["health"]["metrics"]["unresolvedImports"]["after"], 0)
                undo_run(work, result["runId"])
                self.assertEqual(snapshot(root), original)

                # git mode: branch with one commit, original branch untouched, undo restores everything.
                plan, work = self.plan(root, persona)
                result = apply_plan(work, plan["planId"], quiet, mode="git")
                self.assert_verified(result)
                self.assertEqual(gitops.current_branch(root), result["branch"])
                self.assertEqual(git(root, "rev-list", "--count", "main..HEAD"), "1")
                self.assertFalse(gitops.is_dirty(root))
                self.assertEqual(result["health"]["metrics"]["unresolvedImports"]["after"], 0)
                self.assertFalse((root / "structured_project").exists())
                undo_run(work, result["runId"])
                self.assertEqual(gitops.current_branch(root), "main")
                self.assertNotIn(result["branch"], git(root, "branch", "--list"))
                self.assertEqual(snapshot(root), original)
                self.assertEqual([r["status"] for r in list_runs(work)], ["undone", "undone"])


class GitModeTests(WorkflowCase):
    def test_moves_are_renames_in_history(self):
        root = self.project("data_science")
        plan, work = self.plan(root, "Data Scientist")
        result = apply_plan(work, plan["planId"], quiet, mode="git")
        renames = git(root, "show", "--name-status", "-M", "--format=", "HEAD")
        # git sees moves (even with rewritten imports) as renames, so file history follows them.
        self.assertRegex(renames, r"(?m)^R\d+\tmodel_utils\.py\tsrc/data_science/model_utils\.py$")
        self.assertRegex(renames, r"(?m)^R\d+\tfeatures\.py\tsrc/data_science/features\.py$")
        self.assertTrue(result["commit"])
        self.assertGreater(result["rewrites"]["pythonFiles"], 0)
        self.assertGreater(result["rewrites"]["dataPaths"], 0)   # e.g. "sales.csv" -> "data/raw/sales.csv"
        # Original files are saved for diffs.
        rewritten = [c for c in result["changes"] if c["rewritten"]]
        self.assertTrue(rewritten)
        self.assertTrue(all(Path(c["original"]).exists() for c in rewritten))

    def test_refuses_dirty_tree_and_non_repo(self):
        root = self.project("flat_scripts")
        (root / "new_file.py").write_text("x = 1\n")
        plan, work = self.plan(root, "Student")
        self.assertFalse(plan["git"]["clean"])
        with self.assertRaises(pipeline.PipelineError):
            apply_plan(work, plan["planId"], quiet, mode="git")
        self.assertEqual(gitops.current_branch(root), "main")

        plain = self.project("package_app", with_git=False)
        plan, work = self.plan(plain)
        self.assertFalse(plan["git"]["isRepo"])
        with self.assertRaises(pipeline.PipelineError):
            apply_plan(work, plan["planId"], quiet, mode="git")

    def test_failure_rolls_back(self):
        root = self.project("package_app")
        original = snapshot(root)
        plan, work = self.plan(root)
        with mock.patch.object(pipeline, "execute_phase3", side_effect=RuntimeError("boom")):
            with self.assertRaises(pipeline.PipelineError):
                apply_plan(work, plan["planId"], quiet, mode="git")
        self.assertEqual(gitops.current_branch(root), "main")
        self.assertNotIn("velora/", git(root, "branch", "--list"))
        self.assertEqual(snapshot(root), original)
        self.assertEqual(list_runs(work)[-1]["status"], "failed")

    def test_interrupted_run_can_be_undone(self):
        root = self.project("package_app")
        original = snapshot(root)
        plan, work = self.plan(root)
        # Simulate a process killed mid-apply: branch created, files half-moved, run marked "applying".
        branch = "velora/restructure-interrupted"
        git(root, "switch", "-q", "-c", branch)
        (root / "app.py").unlink()
        (root / "half_written.py").write_text("partial\n")
        pipeline._update_run(work, {"runId": "r1", "planId": plan["planId"], "mode": "git", "status": "applying",
                                    "projectRoot": str(root), "outputPath": str(root), "branch": branch,
                                    "originalBranch": "main"})
        undo_run(work)
        self.assertEqual(gitops.current_branch(root), "main")
        self.assertEqual(snapshot(root), original)

    def test_undo_refused_after_merge(self):
        root = self.project("flat_scripts")
        plan, work = self.plan(root, "Student")
        result = apply_plan(work, plan["planId"], quiet, mode="git")
        git(root, "switch", "-q", "main")
        git(root, "merge", "-q", "--ff-only", result["branch"])
        with self.assertRaisesRegex(ValueError, "already part of"):
            undo_run(work)


class EditedPlanTests(WorkflowCase):
    def test_edited_mapping_is_applied_and_checked(self):
        root = self.project("flat_scripts", with_git=False)
        plan, work = self.plan(root, "Student")
        mapping = dict(plan["fileMapping"])
        mapping["notes.md"] = "notes.md"                 # user keeps it in place
        mapping["calc.py"] = "src/maths/calc.py"         # user renames a folder
        result = apply_plan(work, plan["planId"], quiet, file_mapping=mapping, mode="copy")
        out = Path(result["outputPath"])
        self.assertTrue((out / "notes.md").exists())
        self.assertTrue((out / "src/maths/calc.py").exists())
        self.assertIn("from maths.calc import add, mul", (out / "src/main.py").read_text(encoding="utf-8"))

        bad = dict(plan["fileMapping"], **{"calc.py": "src/main.py"})   # clashes with main.py
        bad["main.py"] = "src/main.py"
        result = apply_plan(work, plan["planId"], quiet, file_mapping={**bad, "utils.py": "../outside.py"}, mode="copy")
        self.assertFalse((self.base / "outside.py").exists())           # unsafe edit rejected, kept in place

    def test_unknown_plan_and_mode(self):
        root = self.project("flat_scripts", with_git=False)
        _, work = self.plan(root, "Student")
        with self.assertRaises(ValueError):
            apply_plan(work, "p-does-not-exist", quiet)
        with self.assertRaises(ValueError):
            apply_plan(work, "../escape", quiet)
        with self.assertRaises(ValueError):
            undo_run(work)


if __name__ == "__main__":
    unittest.main()
