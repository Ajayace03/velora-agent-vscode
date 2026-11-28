"""Tests for local intelligence: scanning, analysis, rules, grouping, planning, health."""
import tempfile
import unittest
from pathlib import Path

from helpers import write_files

from velora.analysis import analyze_project, module_facts
from velora.grouping import group_modules, primary_category
from velora.health import health_report
from velora.planner import offline_plan
from velora.rules import load_persona, package_name
from velora.scan import classify, scan_project


class TempProject(unittest.TestCase):
    def make(self, files: dict) -> Path:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name) / "my-project"
        write_files(root, files)
        return root


class ScanTests(TempProject):
    def test_classify(self):
        cases = {
            "main.py": "python", "pkg/mod.py": "python", "test_x.py": "test", "tests/helpers.py": "test",
            "conftest.py": "root", "a.ipynb": "notebook", "sales.csv": "data", "data/x.json": "data",
            "settings.json": "config", "model.pkl": "model_artifact", "config.yaml": "config",
            ".env.example": "config", "README.md": "root", "docs/guide.md": "docs", "notes.md": "docs",
            "requirements.txt": "root", "requirements-dev.txt": "root", ".github/workflows/ci.yml": "ci",
            "logo.png": "asset", "Dockerfile": "root", "weird.xyz": "other",
        }
        for path, kind in cases.items():
            self.assertEqual(classify(path), kind, path)

    def test_respects_nested_gitignore_and_reports_skipped(self):
        root = self.make({
            ".gitignore": "data/\n*.log\n",
            "a.py": "", "debug.log": "", "data/big.csv": "", "data/raw/x.csv": "",
            "sub/.gitignore": "secret.txt\n", "sub/secret.txt": "", "sub/ok.py": "",
            "venv/lib.py": "",
        })
        inventory = scan_project(root)
        self.assertEqual(sorted(inventory.paths()), [".gitignore", "a.py", "sub/.gitignore", "sub/ok.py"])
        self.assertEqual(sorted(inventory.gitignored), ["data/big.csv", "data/raw/x.csv", "debug.log", "sub/secret.txt"])

    def test_gitignore_can_be_disabled(self):
        root = self.make({".gitignore": "*.log\n", "a.log": ""})
        self.assertIn("a.log", scan_project(root, respect_gitignore=False).paths())


class AnalysisTests(TempProject):
    def test_module_facts(self):
        facts = module_facts(
            '"""Loads data.\n\nMore."""\nimport os\nimport pandas as pd\nfrom .x import y\n'
            'KEY = os.getenv("API_KEY")\nURL = os.environ["DB_URL"]\nT = os.environ.get("TIMEOUT")\n'
            'def load(path="data/sales.csv"):\n    return pd.read_csv(path)\n'
            'def _private(): pass\nclass Loader: pass\n'
            'mock_target = __import__("unittest.mock").mock.patch("pkg.mod.func")\n'
            'from flask import Flask\napp = Flask(__name__)\n'
            'if __name__ == "__main__":\n    load()\n', "loader.py")
        self.assertEqual(facts.doc, "Loads data.")
        self.assertEqual(facts.functions, ["load"])
        self.assertEqual(facts.classes, ["Loader"])
        self.assertTrue(facts.is_entry_point)
        self.assertTrue(facts.creates_flask_app)
        self.assertEqual(facts.env_vars, ["API_KEY", "DB_URL", "TIMEOUT"])
        self.assertIn("data/sales.csv", facts.data_paths)
        self.assertEqual(facts.module_strings, ["pkg.mod.func"])
        self.assertIn(("x", ("y",), 1), [(r.module, r.names, r.level) for r in facts.imports])

    def test_graph_unresolved_cycles_and_frameworks(self):
        root = self.make({
            "a.py": "import b\nimport flask\n", "b.py": "from a import x\n",
            # `from pkg import name` may name something defined in pkg/__init__.py, so it
            # resolves; `from pkg.nothere import x` cannot.
            "c.py": "import missing_internal\nfrom pkg.nothere import gone\nfrom pkg import maybe_in_init\n"
                    "import os\nimport numpy\n",
            "pkg/__init__.py": "", "pkg/real.py": "from . import other\n", "pkg/other.py": "",
            "scripts/run.py": "import helper\n", "scripts/helper.py": "",
        })
        a = analyze_project(root, internal_hint=["missing_internal"])
        self.assertIn(("a.py", "b.py"), a.graph.edges)
        self.assertIn(("pkg/real.py", "pkg/other.py"), a.graph.edges)
        self.assertIn(("scripts/run.py", "scripts/helper.py"), a.graph.edges)  # script-dir import
        self.assertEqual(a.cycles, [["a.py", "b.py"]])
        self.assertEqual(sorted(a.unresolved["c.py"]), ["missing_internal", "pkg.nothere"])
        self.assertEqual(a.third_party, {"flask", "numpy"})
        self.assertEqual(a.frameworks, ["data-science", "flask"])

    def test_src_package_imports_resolve_both_ways(self):
        root = self.make({"src/engine.py": "from src import parts\n", "src/parts.py": "",
                          "run.py": "from src.engine import x\nimport engine\n"})
        a = analyze_project(root)
        self.assertEqual(a.unresolved, {})
        self.assertIn(("src/engine.py", "src/parts.py"), a.graph.edges)


class RulesAndGroupingTests(TempProject):
    def test_personas_load(self):
        for name in ("Developer", "Data Scientist", "Researcher", "Student"):
            persona = load_persona(name)
            self.assertEqual(persona.name, name)
            self.assertIn("test", persona.folders)

    def test_package_name(self):
        self.assertEqual(package_name(Path("My-Cool Project")), "my_cool_project")
        self.assertEqual(package_name(Path("2048")), "p_2048")
        self.assertEqual(package_name(Path("json")), "json_app")  # would shadow the stdlib
        self.assertEqual(package_name(Path("class")), "class_app")

    def test_primary_category(self):
        self.assertEqual(primary_category("routes"), "api")
        self.assertEqual(primary_category("model_utils"), "models")  # specific beats utils
        self.assertEqual(primary_category("db_helpers"), "db")
        self.assertIsNone(primary_category("engine"))

    def test_grouping_by_name_then_graph(self):
        root = self.make({
            "routes.py": "import db\n", "views.py": "", "db.py": "", "schema.py": "import db\n",
            "engine.py": "import gears\n", "gears.py": "", "lonely.py": "",
            "helpers.py": "", "utils.py": "",
        })
        a = analyze_project(root)
        groups = {g.label: [Path(m).stem for m in g.modules]
                  for g in group_modules(a, sorted(a.inventory.paths("python")))}
        self.assertEqual(groups["api"], ["routes", "views"])
        self.assertEqual(groups["db"], ["db", "schema"])
        self.assertEqual(groups["utils"], ["helpers", "utils"])
        self.assertEqual(sorted(groups["gears"]), ["engine", "gears"])  # graph cluster, named by most imported
        self.assertEqual(groups["lonely"], ["lonely"])


class PlannerTests(TempProject):
    def test_every_file_is_placed_once(self):
        root = self.make({"main.py": "import util\n", "util.py": "", "x.csv": "", "README.md": "",
                          "notes.md": "", "test_main.py": "import main\n"})
        a = analyze_project(root)
        plan = offline_plan(a, "Developer", root)
        self.assertEqual(sorted(plan.file_mapping), sorted(a.inventory.paths()))
        self.assertEqual(len(set(plan.file_mapping.values())), len(plan.file_mapping))
        self.assertEqual(plan.file_mapping["x.csv"], "data/x.csv")
        self.assertEqual(plan.file_mapping["test_main.py"], "tests/test_main.py")
        self.assertEqual(plan.file_mapping["main.py"], "src/my_project/main.py")
        self.assertEqual(plan.file_mapping["README.md"], "README.md")

    def test_same_file_name_from_two_folders(self):
        root = self.make({"a/utils.py": "", "b/utils.py": ""})
        plan = offline_plan(analyze_project(root), "Student", root)
        self.assertEqual(sorted(plan.file_mapping.values()), ["src/b_utils.py", "src/utils.py"])

    def test_data_scientist_scripts_and_data_stages(self):
        root = self.make({"train.py": 'import prep\nif __name__ == "__main__":\n    pass\n', "prep.py": "",
                          "raw/x.csv": "", "data/processed/y.csv": "", "model.joblib": ""})
        plan = offline_plan(analyze_project(root), "Data Scientist", root)
        m = plan.file_mapping
        self.assertEqual(m["train.py"], "scripts/train.py")
        self.assertEqual(m["prep.py"], "src/my_project/prep.py")
        self.assertEqual(m["raw/x.csv"], "data/raw/x.csv")
        self.assertEqual(m["data/processed/y.csv"], "data/processed/y.csv")
        self.assertEqual(m["model.joblib"], "models/model.joblib")


class HealthTests(TempProject):
    def test_score_and_deductions(self):
        root = self.make({"a.py": "import b\n", "b.py": "import a\n", "c.py": "def broken(:\n"})
        report = health_report(analyze_project(root))
        reasons = " | ".join(d["reason"] for d in report["deductions"])
        self.assertIn("circular import", reasons)
        self.assertIn("syntax error", reasons)
        self.assertIn("no README", reasons)
        self.assertIn("no tests", reasons)
        self.assertLess(report["score"], 70)

    def test_clean_project_scores_high(self):
        root = self.make({"README.md": "", "requirements.txt": "", ".gitignore": "",
                          "src/app/__init__.py": '"""App."""\n', "src/app/core.py": '"""Core."""\n',
                          "tests/test_core.py": ""})
        self.assertEqual(health_report(analyze_project(root))["score"], 100)


if __name__ == "__main__":
    unittest.main()
