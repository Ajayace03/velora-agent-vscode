"""Tests for the Velora pipeline. Run from the core folder:

    python -m unittest discover -s tests -v

No network access or real API key is needed: AI calls go to a fake provider.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeProvider, smart_responder, write_files

import libcst as cst  # noqa: E402

from velora import common, llm  # noqa: E402
from velora import discovery as p1  # noqa: E402
from velora import documentation as p3  # noqa: E402
from velora import restructure as p2  # noqa: E402


def rewrite(source: str, current: str, file_mapping: dict):
    transformer = p2.ImportRefactorTransformer(current, file_mapping, p2.build_module_mapping(file_mapping))
    return cst.parse_module(source).visit(transformer).code, transformer.warnings


class CommonTests(unittest.TestCase):
    def test_module_name_for(self):
        self.assertEqual(common.module_name_for("src/pkg/mod.py"), "pkg.mod")  # src layout
        self.assertEqual(common.module_name_for("src/pkg/__init__.py"), "pkg")
        self.assertEqual(common.module_name_for("pkg/mod.py"), "pkg.mod")
        self.assertEqual(common.module_names_for_existing("src/pkg/mod.py"), ["src.pkg.mod", "pkg.mod"])
        self.assertIsNone(common.module_name_for("my-script.py"))
        self.assertIsNone(common.module_name_for("data.csv"))

    def test_strip_url_credentials(self):
        self.assertEqual(common.strip_url_credentials("origin https://ghp_secret@github.com/a/b.git (fetch)"),
                         "origin https://github.com/a/b.git (fetch)")
        self.assertEqual(common.strip_url_credentials("https://user:pw@host/x"), "https://host/x")
        self.assertEqual(common.strip_url_credentials("git@github.com:a/b.git"), "git@github.com:a/b.git")

    def test_iter_project_files_skips_ignored_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_files(root, {"a.py": "", "venv/lib.py": "", "node_modules/x.js": "", ".git/HEAD": "",
                               "pkg/__pycache__/m.pyc": "", "pkg/m.py": "", "custom_out/z.py": ""})
            found = {p.relative_to(root).as_posix()
                     for p in common.iter_project_files(root, extra_ignored=[root / "custom_out"])}
            self.assertEqual(found, {"a.py", "pkg/m.py"})


class DependencyParsingTests(unittest.TestCase):
    def parse(self, files: dict):
        with tempfile.TemporaryDirectory() as tmp:
            write_files(Path(tmp), files)
            return p1.parse_existing_dependencies(Path(tmp))

    def test_requirements_txt(self):
        self.assertEqual(self.parse({"requirements.txt": "# c\nflask\n\nrequests>=2\n"}), ["flask", "requests>=2"])

    def test_pyproject_pep621_and_poetry(self):
        pyproject = ('[project]\nname = "x"\ndependencies = ["numpy>=1.26", "pandas"]\n\n'
                     '[tool.poetry.dependencies]\npython = "^3.11"\nrich = "^13.0"\nclick = "*"\n')
        self.assertEqual(self.parse({"pyproject.toml": pyproject}),
                         ["numpy>=1.26", "pandas", "rich ^13.0", "click"])

    def test_invalid_pyproject(self):
        self.assertEqual(self.parse({"pyproject.toml": "not [valid toml"}), ["No common dependency file found."])


class ImportRewriteTests(unittest.TestCase):
    MAPPING = {
        "main.py": "src/main.py",
        "utils.py": "src/core/utils.py",
        "helpers.py": "src/core/greeting.py",
        "pkg/__init__.py": "src/pkg/__init__.py",
        "pkg/a.py": "src/pkg/a.py",
        "pkg/b.py": "src/pkg/renamed_b.py",
        "pkg/sub/c.py": "lib/c.py",
        "scripts/run.py": "scripts/run.py",
        "scripts/local.py": "src/core/local.py",
    }

    def test_absolute_imports(self):
        code, _ = rewrite("import utils\nfrom helpers import greet\nimport os, utils as u\n", "main.py", self.MAPPING)
        self.assertEqual(code, "import core.utils as utils\nfrom core.greeting import greet\n"
                               "import os, core.utils as u\n")

    def test_submodule_and_renamed_module_imports(self):
        code, _ = rewrite("from pkg import b\nfrom pkg import a\n", "main.py", self.MAPPING)
        self.assertEqual(code, "from pkg import renamed_b as b\nfrom pkg import a\n")

    def test_relative_imports(self):
        source = "from . import b\nfrom .b import thing\nfrom .b import *\nfrom .sub.c import f\n"
        code, _ = rewrite(source, "pkg/a.py", self.MAPPING)
        self.assertEqual(code, "from . import renamed_b as b\nfrom .renamed_b import thing\n"
                               "from .renamed_b import *\nfrom lib.c import f\n")

    def test_script_directory_import(self):
        code, _ = rewrite("import local\n", "scripts/run.py", self.MAPPING)
        self.assertEqual(code, "import core.local as local\n")

    def test_external_imports_untouched(self):
        source = "import os\nfrom os.path import join\nimport numpy as np\nfrom __future__ import annotations\n"
        code, warnings = rewrite(source, "main.py", self.MAPPING)
        self.assertEqual(code, source)
        self.assertEqual(warnings, [])

    def test_dotted_import_without_alias_and_its_uses(self):
        # `import pkg.b` binds `pkg`; the statement and every `pkg.b.x` use are rewritten.
        source = "import pkg.b\nimport pkg.a as pa\n\nvalue = pkg.b.thing(pkg.b.CONST)\nother = self.pkg.b\n"
        code, warnings = rewrite(source, "main.py", self.MAPPING)
        self.assertEqual(code, "import pkg.renamed_b\nimport pkg.a as pa\n\n"
                               "value = pkg.renamed_b.thing(pkg.renamed_b.CONST)\nother = self.pkg.b\n")
        self.assertEqual(warnings, [])


class MappingValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def test_cleans_unsafe_missing_invented_and_duplicate_entries(self):
        discovered = ["a.py", "b.py", "c.py", "d.csv", "e.txt"]
        mapping = {
            "a.py": "src/a.py",
            "b.py": "src/a.py",            # duplicate destination
            "d.csv": "../../escape.csv",   # escapes the output folder
            "e.txt": "C:/Windows/e.txt",   # absolute
            "ghost.py": "src/ghost.py",    # not a real file
            # c.py left out
        }
        clean, notes = p2.validate_file_mapping(mapping, discovered, self.out)
        self.assertEqual(clean, {"a.py": "src/a.py", "b.py": "b.py", "c.py": "c.py",
                                 "d.csv": "d.csv", "e.txt": "e.txt"})
        self.assertEqual(len(notes), 5)

    def test_rejects_file_and_folder_clash(self):
        clean, _ = p2.validate_file_mapping({"a.py": "src", "b.py": "src/b.py"}, ["a.py", "b.py"], self.out)
        self.assertIsNone(clean)


class RequirementsTests(unittest.TestCase):
    def test_clean_requirements_dedupes_and_keeps_debug_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp) / "requirements.txt"
            req.write_text("# comment\nFlask==3.0\nflask\nflask-debugtoolbar\n\nrequests >= 2  # http\n", encoding="utf-8")
            p2.clean_requirements(req)
            self.assertEqual(req.read_text(encoding="utf-8"), "Flask==3.0\nflask-debugtoolbar\nrequests>=2\n")


class DocsPromptTests(unittest.TestCase):
    def test_docs_prompt_stays_small_for_large_projects(self):
        from velora.docs_writer import build_context, build_prompt
        metadata = {f"src/pkg/f{i % 40}/m{i}.py": {"role": "function_module", "docstring": "x" * 200,
                                                   "classes": [], "functions": [{"name": f"f{j}"} for j in range(40)]}
                    for i in range(600)}
        analysis = {"detailed_metadata": metadata, "dependency_graph": {}, "entry_points": ["src/pkg/f0/m0.py"]}
        with tempfile.TemporaryDirectory() as tmp:
            ctx = build_context(Path(tmp), analysis, {"persona": "Developer"}, "big", "python -m pkg", "tree")
        prompt = build_prompt(ctx)
        self.assertLessEqual(len(prompt), 4000)
        self.assertNotIn("x" * 50, prompt)  # docstrings are never sent


class EndToEndTests(unittest.TestCase):
    """Runs Phases 2 and 3 on a messy sample project with fake AI responses."""

    PROJECT = {
        "main.py": "import utils\nfrom helpers import greet\nfrom models import user\n\n"
                   "if __name__ == '__main__':\n    print('MAIN', utils.add(2, 3), greet(), type(user.User()).__name__)\n",
        "utils.py": "def add(a, b):\n    return a + b\n",
        "helpers.py": "from utils import add\n\ndef greet():\n    return f'hi{add(1, 1)}'\n",
        "models/__init__.py": "",
        "models/base.py": "class Base:\n    pass\n",
        "models/user.py": "from .base import Base\n\nclass User(Base):\n    pass\n",
        "requirements.txt": "requests\n",
        "README.md": "# my original readme\n",
        "venv/lib/site.py": "should never be copied\n",
    }
    PLAN = {
        "file_mapping": {
            "main.py": "src/main.py",
            "utils.py": "src/core/utils.py",
            "helpers.py": "src/core/greeting.py",
            "models/__init__.py": "src/models/__init__.py",
            "models/base.py": "src/models/base_model.py",
            "models/user.py": "src/models/user.py",
            "requirements.txt": "requirements.txt",
            "README.md": "../outside.md",
        },
        "placement_reasons": {},
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.project = base / "messy"
        self.work = base / "work"
        self.out = self.project / common.OUTPUT_DIR_NAME
        write_files(self.project, self.PROJECT)
        self.work.mkdir()
        (self.work / common.PHASE1_METADATA_FILE).write_text(json.dumps(
            {"metadata": {"project_root": str(self.project), "persona": "Developer"}}), encoding="utf-8")
        self.provider = FakeProvider(smart_responder)
        llm.configure(self.provider)

    def tearDown(self):
        llm.configure(None)
        self.tmp.cleanup()

    def run_phase2(self):
        failing_pipreqs = mock.Mock(side_effect=subprocess.CalledProcessError(1, "pipreqs", stderr="offline"))
        with mock.patch.object(p2, "generate_ai_structure", return_value=json.loads(json.dumps(self.PLAN))), \
                mock.patch.object(p2.subprocess, "run", failing_pipreqs):
            return p2.execute_phase2(self.work, self.out, auto_confirm=True)

    def test_phase2_and_phase3(self):
        self.assertTrue(self.run_phase2())

        files = {p.relative_to(self.out).as_posix() for p in self.out.rglob("*") if p.is_file()}
        self.assertIn("src/core/greeting.py", files)
        self.assertIn("README.md", files)                 # unsafe destination -> original path
        self.assertNotIn("venv/lib/site.py", files)       # ignored folder
        self.assertFalse((self.project / "outside.md").exists())
        self.assertFalse(any(self.project.glob("phase*")))  # no work files in the project
        self.assertFalse((self.work / "temp_project_for_refactor").exists())
        self.assertEqual((self.out / "requirements.txt").read_text(encoding="utf-8"), "requests\n")

        env = {**os.environ, "PYTHONPATH": str(self.out / "src")}  # src layout
        result = subprocess.run([sys.executable, "-m", "main"], cwd=self.out, capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "MAIN 5 hi2 User")

        issues = []
        self.assertTrue(p3.execute_phase3(self.work, self.out, run_entry_points=True, issues_out=issues))
        self.assertEqual(issues, [])
        # Exactly one docs call, low thinking, structured short prose.
        self.assertEqual([(c["schema"].__name__, c["thinking"]) for c in self.provider.calls], [("DocsProse", "low")])
        self.assertEqual((self.out / "README.original.md").read_text(encoding="utf-8"), "# my original readme\n")
        readme = (self.out / "README.md").read_text(encoding="utf-8")
        self.assertIn("AI-written description of the project.", readme)   # prose from the AI
        self.assertIn("pip install -e .", readme)                          # facts from the template
        self.assertIn("python -m main", readme)
        self.assertIn("AI-written overview.", (self.out / "PROJECT_WORKFLOW.md").read_text(encoding="utf-8"))
        init = (self.out / "src" / "core" / "__init__.py").read_text(encoding="utf-8")
        self.assertNotIn("import", init)
        self.assertFalse((self.out / "__init__.py").exists())
        self.assertIn("'requests'", (self.out / "setup.py").read_text(encoding="utf-8"))
        self.assertIn("name='messy'", (self.out / "setup.py").read_text(encoding="utf-8"))

    def test_rerun_replaces_previous_output(self):
        self.assertTrue(self.run_phase2())
        self.assertTrue(self.run_phase2())  # the earlier output must not be scanned or kept

    def test_refuses_to_delete_folder_not_created_by_velora(self):
        write_files(self.out, {"precious.txt": "keep me"})
        self.assertFalse(self.run_phase2())
        self.assertEqual((self.out / "precious.txt").read_text(encoding="utf-8"), "keep me")


if __name__ == "__main__":
    unittest.main()
