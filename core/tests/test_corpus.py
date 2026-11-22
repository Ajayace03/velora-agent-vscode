"""Runs the whole pipeline offline (no AI) on every project in corpus/.

M1 exit criterion: the corpus restructures with zero AI calls, no new unresolved
imports, and the runnable projects still run.
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401 - import path

from velora import llm
from velora.pipeline import RunOptions, run_pipeline

CORPUS = Path(__file__).resolve().parents[2] / "corpus"

# project -> (persona, run entry points?)
PROJECTS = {
    "flat_scripts": ("Student", True),
    "data_science": ("Data Scientist", False),   # needs pandas; reads data at run time
    "package_app": ("Developer", True),
    "flask_api": ("Developer", False),          # needs flask
    "django_site": ("Developer", False),        # needs django
    "src_cycle": ("Developer", True),
}


class CorpusTests(unittest.TestCase):
    results: dict = {}

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        base = Path(cls._tmp.name)
        llm.configure(None)
        with mock.patch.dict(os.environ, {"GOOGLE_API_KEY": ""}):
            for project, (persona, run_entries) in PROJECTS.items():
                source = base / project
                shutil.copytree(CORPUS / project, source)
                result = run_pipeline(RunOptions(
                    project_path=str(source), persona=persona, pain_points="messy", use_cases="clean layout",
                    work_dir=str(base / f"{project}-work"), run_entry_points=run_entries, offline=True,
                ), emit=lambda entry: None)
                cls.results[project] = (source, Path(result["outputPath"]), result)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def files(self, project):
        out = self.results[project][1]
        return {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}

    def test_no_ai_calls_and_no_unresolved_imports(self):
        for project, (_, _, result) in self.results.items():
            with self.subTest(project=project):
                self.assertTrue(result["offline"])
                self.assertEqual(result["usage"]["calls"], 0)
                health = result["health"]
                self.assertEqual(health["metrics"]["unresolvedImports"]["after"], 0, health)
                self.assertGreaterEqual(health["after"], health["before"], health)

    def test_runnable_projects_still_run(self):
        for project, (_, run_entries) in PROJECTS.items():
            if run_entries:
                with self.subTest(project=project):
                    self.assertEqual(self.results[project][2]["issues"], [])

    def test_every_original_file_is_in_the_output(self):
        for project in PROJECTS:
            with self.subTest(project=project):
                originals = {p.relative_to(CORPUS / project) for p in (CORPUS / project).rglob("*") if p.is_file()}
                out = self.results[project][1]
                count = sum(1 for p in out.rglob("*") if p.is_file()
                            and not p.relative_to(out).as_posix().startswith("_refactor_report"))
                self.assertGreaterEqual(count, len(originals))

    def test_flat_scripts_student_layout(self):
        files = self.files("flat_scripts")
        self.assertTrue({"src/main.py", "src/utils.py", "src/calc.py", "data/scores.csv", "docs/notes.md",
                         "README.txt", "README.md"} <= files)

    def test_data_science_layout_and_warnings(self):
        files = self.files("data_science")
        self.assertTrue({"scripts/train_model.py", "src/data_science/features.py", "notebooks/analysis.ipynb",
                         "data/raw/sales.csv", "models/model.pkl"} <= files)
        warnings = " ".join(self.results["data_science"][2]["warnings"])
        self.assertIn("sales.csv", warnings)
        self.assertIn("model.pkl", warnings)

    def test_package_kept_intact_under_src(self):
        files = self.files("package_app")
        self.assertTrue({"src/shop/__init__.py", "src/shop/services/billing.py", "tests/test_billing.py"} <= files)
        billing = (self.results["package_app"][1] / "src/shop/services/billing.py").read_text(encoding="utf-8")
        self.assertIn("from ..models import Item", billing)  # relative import unchanged

    def test_flask_templates_move_with_the_app(self):
        files = self.files("flask_api")
        app = next(f for f in files if f.endswith("/app.py"))
        app_dir = app.rsplit("/", 1)[0]
        self.assertIn(f"{app_dir}/templates/index.html", files)
        self.assertIn(f"{app_dir}/static/style.css", files)
        self.assertIn(f"{app_dir}/routes.py", files)  # routes join the app's group, not db

    def test_django_packages_stay_in_place(self):
        files = self.files("django_site")
        self.assertTrue({"manage.py", "mysite/settings.py", "blog/views.py", "seed_data.py"} <= files)
        self.assertFalse(any(f.startswith("src/") for f in files))

    def test_src_package_imports_become_src_layout(self):
        out = self.results["src_cycle"][1]
        run = next(out.rglob("run.py")).read_text(encoding="utf-8")
        self.assertIn("from src_cycle.engine import run", run)


if __name__ == "__main__":
    unittest.main()
