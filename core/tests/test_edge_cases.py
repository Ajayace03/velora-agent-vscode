"""Edge-case projects from the test plan (docs/TEST_PLAN.md): each one breaks one assumption.

A-08 empty / odd projects, A-09 names (unicode, case, stdlib shadowing), E-05 dynamic and
unusual imports, E-06 source encodings, C-04 disk full, P-07 links out of the project,
R-08 a core crash, R-11 the model unreachable.
"""
import errno
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeProvider

from velora import llm, restructure, rpc
from velora.pipeline import (
    PipelineError,
    RunOptions,
    apply_plan,
    create_plan,
    list_runs,
)
from velora.providers.base import ProviderError

FAST = {"typeChecker": "off", "lint": False}


def quiet(entry):
    pass


class EdgeCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        llm.configure(None)

    def tearDown(self):
        self._tmp.cleanup()
        llm.configure(None)

    def project(self, name: str, files: dict) -> Path:
        root = self.base / name
        root.mkdir(parents=True, exist_ok=True)
        for rel, content in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content, encoding="utf-8", newline="\n")
        return root

    def plan(self, root: Path, persona="Developer", offline=True):
        options = RunOptions(project_path=str(root), persona=persona, pain_points="", use_cases="",
                             work_dir=str(self.base / f"{root.name}-work"), offline=offline)
        return create_plan(options, quiet), Path(options.work_dir)

    def apply(self, root: Path, persona="Developer", offline=True, **kwargs):
        plan, work = self.plan(root, persona, offline)
        result = apply_plan(work, plan["planId"], quiet, verify=FAST, **kwargs)
        return plan, result, Path(result["outputPath"])

    def moved(self, result) -> dict:
        return {c["from"]: c["to"] for c in result["changes"] if c["from"] != c["to"]}


# ---------------------------------------------------------------------------
# A-08: empty and unusual projects
# ---------------------------------------------------------------------------
class OddProjectTests(EdgeCase):
    def test_empty_project_gets_a_clear_message(self):
        root = self.project("empty", {})
        with self.assertRaisesRegex(ValueError, "no files Velora can restructure"):
            self.plan(root)
        ignored = self.project("all_ignored", {".gitignore": "*\n", "a.py": "X = 1\n"})
        with self.assertRaisesRegex(ValueError, "no files"):
            self.plan(ignored)
        with self.assertRaisesRegex(ValueError, "not found"):
            self.plan(self.base / "missing")

    def test_no_python_or_only_notebooks(self):
        _, result, out = self.apply(self.project("readme_only", {"README.md": "# x\n"}))
        self.assertEqual(self.moved(result), {})
        notebook = json.dumps({"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5})
        _, result, out = self.apply(self.project("notebooks_only", {"explore.ipynb": notebook}), "Data Scientist")
        self.assertTrue((out / "notebooks" / "explore.ipynb").exists())
        self.assertTrue(result["verification"]["passed"])

    def test_syntax_errors_are_moved_and_reported_not_new(self):
        root = self.project("syntax", {"main.py": "import util\nprint(util.X)\n", "util.py": "X = 1\n",
                                       "broken.py": "import util\ndef f(:\n", "py2.py": "print 'hi'\n"})
        _, result, out = self.apply(root)
        self.assertTrue(result["verification"]["passed"])               # broken before too: not new
        self.assertEqual(len(self.moved(result)), 4)
        # It names a moved module but can't be parsed: left unchanged, and the result says so.
        self.assertTrue(any("broken.py" in w and "left unchanged" in w for w in result["rewrites"]["warnings"]))
        self.assertEqual((out / self.moved(result)["broken.py"]).read_text(), "import util\ndef f(:\n")
        # py2.py has nothing to rewrite, so it is moved as it is without being parsed.
        self.assertEqual((out / self.moved(result)["py2.py"]).read_text(), "print 'hi'\n")

    def test_namespace_packages_and_main_module(self):
        root = self.project("namespace", {"main.py": "import ns.mod\nprint(ns.mod.X)\n", "ns/mod.py": "X = 1\n",
                                          "app/__init__.py": "", "app/__main__.py": "print(1)\n"})
        _, result, out = self.apply(root)
        self.assertTrue(result["verification"]["passed"], result["verification"].get("newProblems"))
        self.assertTrue((out / self.moved(result)["app/__main__.py"]).exists())

    def test_already_clean_project_moves_nothing(self):
        root = self.project("clean", {"pyproject.toml": "[project]\nname = 'clean'\n", "src/clean/__init__.py": "",
                                      "src/clean/core.py": "X = 1\n",
                                      "tests/test_core.py": "from clean.core import X\n\n\ndef test_x():\n    assert X\n"})
        _, result, _ = self.apply(root)
        self.assertEqual(self.moved(result), {})
        self.assertTrue(result["verification"]["passed"])


# ---------------------------------------------------------------------------
# A-09: names
# ---------------------------------------------------------------------------
class NameTests(EdgeCase):
    def test_unicode_and_spaces(self):
        root = self.project("unicode", {"main.py": "import données\nprint(données.X)\n", "données.py": "X = 1\n",
                                        "my scripts/run.py": "print(1)\n", "data/ventes 😀.csv": "a\n1\n"})
        _, result, out = self.apply(root)
        self.assertTrue(result["verification"]["passed"], result["verification"].get("newProblems"))
        for dst in self.moved(result).values():
            if dst.endswith(".py"):
                self.assertTrue(all(part.isidentifier() for part in dst[:-3].split("/")[1:]), dst)
        self.assertTrue((out / "data" / "ventes 😀.csv").exists())

    def test_names_that_differ_only_in_case_never_share_a_path(self):
        root = self.project("case", {"x/Helpers.py": "A = 1\n", "y/helpers.py": "B = 1\n", "main.py": "print(1)\n"})
        _, result, out = self.apply(root)
        destinations = [d.lower() for d in self.moved(result).values()]
        self.assertEqual(len(destinations), len(set(destinations)))
        self.assertEqual(len(list(out.rglob("*elpers.py"))), 2)        # both files exist

    def test_module_named_like_the_standard_library_keeps_meaning(self):
        root = self.project("shadow", {"main.py": "import logging\nimport random\nprint(logging.X, random.Y)\n",
                                       "logging.py": "X = 1\n", "random.py": "Y = 2\n", "other.py": ""})
        _, result, out = self.apply(root)
        main = (out / self.moved(result)["main.py"]).read_text()
        self.assertIn("import shadow.logging as logging", main)         # still the sibling file, as before
        self.assertIn("import shadow.random as random", main)
        self.assertTrue(result["verification"]["passed"])


# ---------------------------------------------------------------------------
# E-05: dynamic and unusual imports; E-06: encodings
# ---------------------------------------------------------------------------
class ImportTests(EdgeCase):
    def test_dynamic_imports_are_rewritten_or_reported(self):
        root = self.project("dynamic", {
            "main.py": "import importlib\nimport sys\nsys.path.insert(0, 'plugins')\nname = 'a'\n"
                       "mod = importlib.import_module(f'plugins.{name}')\nm2 = __import__('util')\n"
                       "try:\n    import util\nexcept ImportError:\n    util = None\n",
            "util.py": "X = 1\n", "plugins/a.py": "Y = 1\n"})
        _, result, out = self.apply(root)
        main = (out / self.moved(result)["main.py"]).read_text()
        self.assertIn("__import__('dynamic.util')", main)               # a literal name: rewritten
        self.assertIn("import dynamic.util as util", main)              # inside try/except too
        warnings = " ".join(result["rewrites"]["warnings"])
        self.assertIn("computed name", warnings)                        # f-string: reported
        self.assertIn("sys.path", warnings)

    def test_star_type_checking_and_deep_relative_imports(self):
        root = self.project("star", {
            "main.py": "from typing import TYPE_CHECKING\nfrom util import *\nif TYPE_CHECKING:\n"
                       "    from helper import H\nprint(X)\n",
            "util.py": "__all__ = ['X']\nX = 1\n", "helper.py": "H = 1\n",
            "pkg/__init__.py": "", "pkg/a/__init__.py": "", "pkg/a/b.py": "from ... import outside\nfrom .. import c\n",
            "pkg/c.py": ""})
        _, result, out = self.apply(root)
        main = (out / self.moved(result)["main.py"]).read_text()
        self.assertIn("from pkg.util import *", main)                    # loose modules join the one package
        self.assertIn("    from pkg.helper import H", main)
        self.assertIn("from .. import c", (out / "src/pkg/a/b.py").read_text())   # relative: still valid
        self.assertTrue(result["verification"]["passed"])

    def test_source_in_a_declared_encoding_is_rewritten_in_that_encoding(self):
        root = self.project("latin1", {"main.py": "import util\nprint(util.X)\n", "util.py": "X = 1\n",
                                       "old.py": "# -*- coding: latin-1 -*-\nimport util\nNAME = 'caf\xe9'\n"
                                                 .encode("latin-1")})
        _, result, out = self.apply(root)
        data = (out / self.moved(result)["old.py"]).read_bytes()
        self.assertEqual(data, b"# -*- coding: latin-1 -*-\nimport latin1.util as util\nNAME = 'caf\xe9'\n")
        self.assertEqual(result["rewrites"]["warnings"], [])
        imports = next(c for c in result["verification"]["checks"] if c["name"] == "imports")
        self.assertEqual(imports["new"], 0)

    def test_undecodable_file_is_left_with_a_warning(self):
        root = self.project("bad_bytes", {"main.py": "import util\n", "util.py": "X = 1\n",
                                          "junk.py": b"X = '\xff\xfe'\n"})
        _, result, _ = self.apply(root)
        self.assertTrue(any("junk.py" in w and "left unchanged" in w for w in result["rewrites"]["warnings"]))


# ---------------------------------------------------------------------------
# C-04: disk full; P-07: links; R-08: crash; R-11: model unreachable
# ---------------------------------------------------------------------------
class FailureTests(EdgeCase):
    def test_disk_full_half_way_removes_the_output(self):
        root = self.project("full", {f"m{i}.py": f"X{i} = {i}\n" for i in range(8)})
        plan, work = self.plan(root)
        real_copy, calls = shutil.copy2, []

        def failing_copy(src, dst, *args, **kwargs):
            calls.append(dst)
            if len(calls) > 10:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real_copy(src, dst, *args, **kwargs)
        with mock.patch.object(restructure.shutil, "copy2", side_effect=failing_copy):
            with self.assertRaises(PipelineError):
                apply_plan(work, plan["planId"], quiet, verify=FAST)
        self.assertFalse((root / "structured_project").exists())
        self.assertEqual(list_runs(work)[-1]["status"], "failed")
        self.assertEqual(sorted(p.name for p in root.iterdir()), sorted(f"m{i}.py" for i in range(8)))

    def test_links_out_of_the_project_are_not_followed(self):
        root = self.project("links", {"main.py": "print(1)\n"})
        outside = self.project("outside", {"secret.py": "S = 1\n", "data.csv": "a\n"})
        made = []
        try:
            os.symlink(outside, root / "linked_dir", target_is_directory=True)
            os.symlink(outside / "secret.py", root / "secret_link.py")
            made += ["linked_dir", "secret_link.py"]
        except (OSError, NotImplementedError):
            pass
        if sys.platform == "win32":                                     # junctions need no privilege
            done = subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "junction"), str(outside)],
                                  capture_output=True)
            if done.returncode == 0:
                made.append("junction")
        if not made:
            self.skipTest("cannot create links here")
        plan, _ = self.plan(root)
        self.assertEqual(sorted(plan["fileMapping"]), ["main.py"])
        _, result, out = self.apply(root)
        self.assertFalse(any("secret" in p.name or p.suffix == ".csv" for p in out.rglob("*")))
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["data.csv", "secret.py"])  # untouched

    def test_a_core_crash_is_one_short_message(self):
        out = io.StringIO()
        server = rpc.RpcServer(io.StringIO(), out)
        stderr = io.StringIO()
        with mock.patch.object(rpc, "create_plan", side_effect=RuntimeError("disk exploded")), \
                mock.patch("sys.stderr", stderr):
            server.handle(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "plan", "params": {
                "projectPath": str(self.base), "persona": "Developer", "painPoints": "", "useCases": ""}}))
        error = json.loads(out.getvalue())["error"]
        self.assertEqual(error["message"], "RuntimeError: disk exploded")
        self.assertNotIn("\n", error["message"])
        self.assertIn("Traceback", stderr.getvalue())                    # details go to the log

    def test_model_unreachable_falls_back_and_still_finishes(self):
        def offline_network(prompt, schema):
            raise ProviderError("Could not reach the model: network is unreachable.")
        provider = FakeProvider(offline_network)
        llm.configure(provider)
        root = self.project("netdown", {f"c{c}_m{i}.py": (f"import c{c}_m{i - 1}\n" if i else "") + "X = 1\n"
                                        for c in range(2) for i in range(4)})
        plan, result, out = self.apply(root, offline=False)
        self.assertGreater(len(provider.calls), 0)                       # it did try
        self.assertTrue(result["verification"]["passed"])
        self.assertTrue((out / "README.md").exists())                    # docs from templates
        self.assertEqual(result["usage"].get("totalTokens", 0), 0)


if __name__ == "__main__":
    unittest.main()
