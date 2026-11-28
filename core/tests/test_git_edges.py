"""Git-mode edge cases from the test plan: monorepo subfolder (D-07), core.autocrlf (D-10),
case-only renames (D-11), a failing pre-commit hook (D-14), a file that cannot be moved
(R-03, R-06) and the core killed half-way (R-01)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import SRC, write_files

from velora import gitops, llm
from velora.gitops import GitError
from velora.pipeline import (
    PipelineError,
    RunOptions,
    apply_plan,
    create_plan,
    list_runs,
    undo_run,
)

GIT_ENV = {"GIT_AUTHOR_NAME": "Velora Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "Velora Test", "GIT_COMMITTER_EMAIL": "test@example.invalid", "GOOGLE_API_KEY": ""}
FAST = {"typeChecker": "off", "lint": False}
SMALL = {"main.py": "import util\nprint(util.X)\n", "util.py": "X = 1\n", "extra.py": "", "more.py": ""}


def git(root, *args, check=True):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=check).stdout.strip()


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(root).parts}


def quiet(entry):
    pass


class GitCase(unittest.TestCase):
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

    def repo(self, root: Path, files: dict, autocrlf="false") -> Path:
        write_files(root, files)
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "core.autocrlf", autocrlf)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "initial")
        return root

    def plan(self, root: Path):
        options = RunOptions(project_path=str(root), persona="Developer", pain_points="", use_cases="",
                             work_dir=str(self.work), offline=True)
        return create_plan(options, quiet)

    def apply(self, root: Path, edits: dict | None = None):
        plan = self.plan(root)
        mapping = dict(plan["fileMapping"], **edits) if edits else None
        return apply_plan(self.work, plan["planId"], quiet, file_mapping=mapping, mode="git", verify=FAST)


class EditorTests(GitCase):
    """git's core.editor (e.g. "code --wait") must never open from Velora: it would pop up a window
    and make the run wait for it to close."""

    def test_velora_never_opens_the_git_editor(self):
        root = self.repo(self.base / "editor", SMALL)
        marker = self.base / "editor-was-opened.txt"
        editor = self.base / "fake-editor.sh"
        editor.write_text(f"#!/bin/sh\necho opened > '{marker.as_posix()}'\nexit 1\n", newline="\n")
        editor.chmod(0o755)
        git(root, "config", "core.editor", editor.as_posix())
        with mock.patch.dict(os.environ):
            os.environ.pop("GIT_EDITOR", None)                          # as in a normal editor session
            with self.assertRaises(GitError):                           # a commit without -m wants an editor
                gitops.git(root, "commit", "--allow-empty")
            result = self.apply(root)                                    # and a whole git-mode run
            undo_run(self.work)
        self.assertFalse(marker.exists(), "Velora opened the git editor")
        self.assertTrue(result["commit"])


class RepositoryShapeTests(GitCase):
    def test_monorepo_subfolder_changes_only_the_subfolder(self):
        mono = self.repo(self.base / "mono", {"README.md": "x\n", "web/app.js": "1\n",
                                              **{f"services/api/{k}": v for k, v in SMALL.items()}})
        (mono / "web" / "dirty.js").write_text("2\n")                    # dirty outside: does not block
        result = self.apply(mono / "services" / "api")
        changed = git(mono, "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertTrue(changed and all(path.startswith("services/api/") for path in changed), changed)
        self.assertEqual(git(mono, "status", "--porcelain"), "?? web/dirty.js")
        self.assertTrue(result["verification"]["passed"])
        undo_run(self.work)
        self.assertEqual(git(mono, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertTrue((mono / "services/api/main.py").exists())

    def test_autocrlf_true_commits_only_the_changed_lines(self):
        root = self.repo(self.base / "crlf", {"main.py": "import util\n\n\ndef run():\n    return util.X\n",
                                               "util.py": "X = 1\n", "extra.py": "", "more.py": ""}, autocrlf="true")
        if sys.platform == "win32":                                     # checkout as Windows users have it
            for path in root.glob("*.py"):
                path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self.apply(root)
        stat = git(root, "diff", "--numstat", "-M", "HEAD~1", "HEAD")
        rows = {line.split("\t")[2]: line.split("\t")[:2] for line in stat.splitlines()}
        main = next(v for k, v in rows.items() if "main.py" in k)
        self.assertEqual(main, ["1", "1"], stat)                         # only the import line
        self.assertEqual(git(root, "status", "--porcelain"), "")

    def test_case_only_rename_is_committed(self):
        root = self.repo(self.base / "case", {"Utils.py": "X = 1\n", "main.py": "import Utils\nprint(Utils.X)\n"})
        self.apply(root, {"Utils.py": "utils.py", "main.py": "main.py"})
        tracked = git(root, "ls-files").splitlines()
        self.assertIn("utils.py", tracked)
        self.assertNotIn("Utils.py", tracked)
        self.assertIn("import utils as Utils", (root / "main.py").read_text())
        self.assertEqual(git(root, "status", "--porcelain"), "")


class FailureTests(GitCase):
    def assert_rolled_back(self, root: Path, original: dict):
        self.assertEqual(git(root, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertEqual(git(root, "branch", "--list", "velora/*"), "")
        self.assertEqual(git(root, "status", "--porcelain"), "")
        self.assertEqual(snapshot(root), original)
        self.assertEqual(list_runs(self.work)[-1]["status"], "failed")

    def test_failing_pre_commit_hook_rolls_back_with_its_message(self):
        root = self.repo(self.base / "hook", SMALL)
        hook = root / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho 'style check failed: line too long' >&2\nexit 1\n", newline="\n")
        hook.chmod(0o755)
        original = snapshot(root)
        with self.assertRaises(GitError) as caught:
            self.apply(root)
        self.assertIn("style check failed", str(caught.exception))       # the hook's own message
        self.assertIn("pre-commit hook rejected", str(caught.exception))
        self.assert_rolled_back(root, original)

    def test_commit_stuck_waiting_is_stopped_and_rolled_back(self):
        root = self.repo(self.base / "stuck", SMALL)
        hook = root / ".git" / "hooks" / "pre-commit"                    # like a signing prompt nobody answers
        hook.write_text("#!/bin/sh\nsleep 4\nexit 0\n", newline="\n")
        hook.chmod(0o755)
        original = snapshot(root)
        with mock.patch.object(gitops, "COMMIT_TIMEOUT", 1), self.assertRaises(GitError) as caught:
            self.apply(root)
        self.assertIn("did not finish within 1 s", str(caught.exception))
        time.sleep(4)                                                   # let the hook's shell exit
        self.assert_rolled_back(root, original)

    def test_file_that_cannot_be_moved_rolls_back(self):
        root = self.repo(self.base / "denied", SMALL)
        original = snapshot(root)
        real_unlink = Path.unlink

        def unlink(path, *args, **kwargs):
            if path.name == "util.py" and path.parent.resolve() == root.resolve():
                raise PermissionError(13, "Permission denied", str(path))
            return real_unlink(path, *args, **kwargs)
        with mock.patch.object(Path, "unlink", unlink), self.assertRaises(PipelineError):
            self.apply(root)
        self.assert_rolled_back(root, original)

    @unittest.skipUnless(sys.platform == "win32", "Windows keeps open files from being deleted")
    def test_file_held_open_by_another_program_rolls_back(self):
        root = self.repo(self.base / "locked", SMALL)
        original = snapshot(root)
        with open(root / "util.py", "rb"):                              # another program (an editor, antivirus) holding it
            with self.assertRaises(PipelineError):
                self.apply(root)
        self.assert_rolled_back(root, original)


class KillTests(GitCase):
    """R-01: the core process is killed half-way (VS Code closed, power cut); undo recovers."""

    def kill_mid_run(self, root: Path, mode: str) -> None:
        env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"}
        process = subprocess.Popen(
            [sys.executable, "-m", "velora", "run", "--project-path", str(root), "--persona", "Developer",
             "--offline", "--mode", mode, "--type-checker", "off", "--no-lint", "--work-dir", str(self.work)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", env=env)
        try:
            for line in process.stdout or []:
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(entry, dict) and str(entry.get("message", "")).startswith("Restructuring"):
                    time.sleep(0.05)
                    break
        finally:
            process.kill()
            process.wait(timeout=30)
            process.stdout.close()

    def project(self, name: str) -> Path:
        files = {f"c{c}_m{i}.py": (f"import c{c}_m{i - 1}\n" if i else "") + "X = 1\n"
                 for c in range(6) for i in range(30)}
        return self.repo(self.base / name, files)

    def test_killed_git_run_is_undone(self):
        root = self.project("killed_git")
        original = snapshot(root)
        self.kill_mid_run(root, "git")
        runs = list_runs(self.work)
        self.assertTrue(runs and runs[-1]["status"] in ("applying", "applied"), runs)
        undo_run(self.work)
        self.assertEqual(git(root, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertEqual(git(root, "status", "--porcelain"), "")
        self.assertEqual(snapshot(root), original)

    def test_killed_copy_run_is_undone(self):
        root = self.project("killed_copy")
        self.kill_mid_run(root, "copy")
        undo_run(self.work)
        self.assertFalse((root / "structured_project").exists())
        self.assertEqual(git(root, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
