"""F1: rewriting a file changes only what was rewritten. Line endings (LF, CRLF, mixed) and a
UTF-8 byte-order mark stay as they were, on every OS, through the move, repair and sync."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401 - import path

from velora import llm
from velora.common import newline_of, read_exact, write_exact
from velora.pipeline import RunOptions, apply_plan, create_plan
from velora.repair import RepairItem, apply_repairs, revert
from velora.rewrite import rewrite_project_copy

BOM = b"\xef\xbb\xbf"
GIT_ENV = {"GIT_AUTHOR_NAME": "Velora Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "Velora Test", "GIT_COMMITTER_EMAIL": "test@example.invalid", "GOOGLE_API_KEY": ""}


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


class TempCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def put(self, files: dict[str, bytes]) -> None:
        for rel, data in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def get(self, rel: str) -> bytes:
        return (self.root / rel).read_bytes()


class HelperTests(TempCase):
    def test_exact_round_trip(self):
        for data in (b"a\nb\n", b"a\r\nb\r\n", b"a\r\nb\n", BOM + b"a\r\n", b"no newline"):
            self.put({"f.txt": data})
            text = read_exact(self.root / "f.txt")
            write_exact(self.root / "g.txt", text)
            self.assertEqual(self.get("g.txt"), data)

    def test_newline_of(self):
        self.assertEqual(newline_of("a\nb\n"), "\n")
        self.assertEqual(newline_of("a\r\nb\r\n"), "\r\n")
        self.assertEqual(newline_of("a\r\nb\r\nc\n"), "\r\n")     # mostly CRLF
        self.assertEqual(newline_of("one line"), "\n")


class RewriteTests(TempCase):
    def rewrite(self, files: dict[str, bytes]):
        self.put(files | {"b.py": b"X = 1\n"})
        return rewrite_project_copy(self.root, {**{rel: rel for rel in files}, "b.py": "pkg/b.py"})

    def test_python_files_keep_their_endings(self):
        report = self.rewrite({"lf.py": b"import b\nprint(b.X)\n", "crlf.py": b"import b\r\nprint(b.X)\r\n",
                               "mixed.py": b"import b\r\nprint(b.X)\n"})
        self.assertEqual(self.get("lf.py"), b"import pkg.b as b\nprint(b.X)\n")
        self.assertEqual(self.get("crlf.py"), b"import pkg.b as b\r\nprint(b.X)\r\n")
        self.assertEqual(self.get("mixed.py"), b"import pkg.b as b\r\nprint(b.X)\n")
        self.assertEqual(sorted(report.python_files), ["crlf.py", "lf.py", "mixed.py"])

    def test_bom_is_kept_and_untouched_files_are_not_rewritten(self):
        report = self.rewrite({"bom.py": BOM + b"import b\r\n", "plain.py": BOM + b"x = 1\r\n"})
        self.assertEqual(self.get("bom.py"), BOM + b"import pkg.b as b\r\n")
        self.assertEqual(self.get("plain.py"), BOM + b"x = 1\r\n")
        self.assertEqual(report.python_files, ["bom.py"])          # plain.py did not change

    def test_notebook_and_config_keep_their_endings(self):
        cell = {"cell_type": "code", "source": ["import b\n"], "metadata": {}, "outputs": [], "execution_count": None}
        notebook = json.dumps({"cells": [cell], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}, indent=1)
        crlf_notebook = BOM + notebook.replace("\n", "\r\n").encode()
        config = b"[project.scripts]\r\nrun = \"b:main\"\r\n"
        report = self.rewrite({"nb.ipynb": crlf_notebook, "pyproject.toml": config})
        nb = self.get("nb.ipynb")
        self.assertTrue(nb.startswith(BOM))
        self.assertNotIn(b"\n", nb.replace(b"\r\n", b""))         # every line ending is still CRLF
        self.assertIn("import pkg.b as b", json.loads(nb[3:].decode())["cells"][0]["source"][0])
        self.assertEqual(self.get("pyproject.toml"), b"[project.scripts]\r\nrun = \"pkg.b:main\"\r\n")
        self.assertEqual((report.notebooks, report.config_files), (["nb.ipynb"], ["pyproject.toml"]))


class RepairTests(TempCase):
    def test_repair_and_revert_keep_bytes(self):
        original = BOM + b"import old\r\nprint(old.X)\r\n"
        self.put({"a.py": original})
        item = RepairItem(path="a.py", line=1, statement="import old", mapping={"old": "pkg.new"})
        applied, backups = apply_repairs(self.root, [item])
        self.assertEqual(len(applied), 1)
        self.assertEqual(self.get("a.py"), BOM + b"import pkg.new as old\r\nprint(old.X)\r\n")
        revert(self.root, backups)
        self.assertEqual(self.get("a.py"), original)


class GitModeTests(TempCase):
    """End to end: a git-mode restructure commits only the lines that changed."""

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, GIT_ENV)
        env.start()
        self.addCleanup(env.stop)
        llm.configure(None)

    def test_commit_has_no_line_ending_churn(self):
        project = self.root / "proj"
        files = {"app.py": b"import util\r\n\r\n\r\ndef main():\r\n    return util.VALUE\r\n",
                 "cli.py": b"import util\n\nprint(util.VALUE)\n", "util.py": b"VALUE = 1\n",
                 "lib/__init__.py": b"", "lib/core.py": b"from util import VALUE\n"}
        for rel, data in files.items():
            (project / rel).parent.mkdir(parents=True, exist_ok=True)
            (project / rel).write_bytes(data)
        git(project, "init", "-q", "-b", "main")
        git(project, "config", "core.autocrlf", "false")          # store bytes as they are
        git(project, "add", "-A")
        git(project, "commit", "-q", "-m", "initial")
        work = self.root / "work"
        options = RunOptions(project_path=str(project), persona="Developer", pain_points="", use_cases="",
                             work_dir=str(work), offline=True)
        plan = create_plan(options, lambda entry: None)
        result = apply_plan(work, plan["planId"], lambda entry: None, mode="git",
                            verify={"typeChecker": "off", "lint": False})
        moved = {c["from"]: c["to"] for c in result["changes"]}
        for source, data in files.items():
            if not source.endswith(".py") or not data:
                continue
            new = (project / moved[source]).read_bytes()
            self.assertEqual(b"\r\n" in new, b"\r\n" in data, f"{source} changed its line endings")
            committed = subprocess.run(["git", "-C", str(project), "show", f"HEAD:{moved[source]}"],
                                       capture_output=True, check=True).stdout
            self.assertEqual(committed.replace(b"\r\n", b"\n"), new.replace(b"\r\n", b"\n"))
            changed = [(a, b) for a, b in zip(data.splitlines(keepends=True), new.splitlines(keepends=True)) if a != b]
            self.assertLessEqual(len(changed), 1, f"{source}: {changed}")   # only the import line
            self.assertEqual(len(data.splitlines()), len(new.splitlines()))
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
