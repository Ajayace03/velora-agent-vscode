"""M5: generated project files (no AI) and local dependency detection."""
import json
import os
import shutil
import sysconfig
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from helpers import write_files

from velora import llm
from velora.analysis import analyze_project
from velora.generate import (
    GenerateOptions, GenerationContext, detect_dependencies, distribution_name, fill_description,
    generate_project_files,
)
from velora.generate.deps import dist_for_import, read_requirements, third_party_imports
from velora.pipeline import RunOptions, apply_plan, create_plan

CORPUS = Path(__file__).resolve().parents[2] / "corpus"
PERSONAS = {"flat_scripts": "Student", "data_science": "Data Scientist", "package_app": "Developer",
            "flask_api": "Developer", "django_site": "Developer", "src_cycle": "Developer"}
SCRIPTS = Path(sysconfig.get_path("scripts"))   # console scripts (not always next to python.exe)


def quiet(entry):
    pass


def statuses(results):
    return {r["path"]: r["status"] for r in results}


class TempCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "proj"
        llm.configure(None)

    def tearDown(self):
        self._tmp.cleanup()


class DependencyTests(TempCase):
    def test_import_names_map_to_distributions(self):
        self.assertEqual(dist_for_import("sklearn"), "scikit-learn")
        self.assertEqual(dist_for_import("yaml"), "PyYAML")
        self.assertEqual(dist_for_import("google.cloud.storage"), "google-cloud-storage")
        self.assertEqual(dist_for_import("google.genai"), "google-genai")
        self.assertEqual(dist_for_import("azure.storage.blob"), "azure-storage-blob")
        self.assertEqual(dist_for_import("some_lib"), "some-lib")

    def test_runtime_dev_and_notebook_imports(self):
        write_files(self.root, {
            "src/app/core.py": "import os\nimport pandas as pd\nfrom sklearn.linear_model import Ridge\nfrom . import util\n",
            "src/app/util.py": "import requests\n",
            "tests/test_core.py": "import pytest\nimport hypothesis\nimport pandas\n",
            "notebooks/a.ipynb": json.dumps({"cells": [{"cell_type": "code", "source": ["%matplotlib inline\n",
                                                                                         "import seaborn as sns\n"]}]}),
        })
        analysis = analyze_project(self.root)
        runtime, dev = third_party_imports(analysis)
        self.assertEqual(runtime, {"pandas", "sklearn", "requests", "seaborn"})
        self.assertEqual(dev, {"pytest", "hypothesis"})
        deps = detect_dependencies(analysis)
        self.assertEqual(deps.runtime, ["pandas", "requests", "scikit-learn", "seaborn"])
        self.assertEqual(deps.dev, ["hypothesis", "import-linter", "pre-commit", "pytest", "ruff"])
        self.assertIsNone(deps.pinned_from)

    def test_versions_come_from_the_projects_environment(self):
        write_files(self.root, {"app.py": "import pydantic\nimport not_installed_anywhere\n"})
        deps = detect_dependencies(analyze_project(self.root), sys.executable)
        import pydantic
        self.assertIn(f"pydantic=={pydantic.VERSION}", deps.runtime)
        self.assertIn("not-installed-anywhere", deps.runtime)
        self.assertEqual(deps.pinned_from, sys.executable)

    def test_read_requirements(self):
        write_files(self.root, {"requirements.txt": "# c\nflask==3.0  # web\n-r other.txt\n-e .\nrequests>=2\n\n"})
        self.assertEqual(read_requirements(self.root / "requirements.txt"), ["flask==3.0", "requests>=2"])

    def test_distribution_name(self):
        self.assertEqual(distribution_name("My Project_v2"), "my-project-v2")
        self.assertEqual(distribution_name("..."), "project")


LAYERED = {
    "src/shop/__init__.py": "", "src/shop/api/__init__.py": "", "src/shop/services/__init__.py": "",
    "src/shop/db/__init__.py": "",
    "src/shop/api/routes.py": "from shop.services import orders\n\ndef main():\n    pass\n\nif __name__ == '__main__':\n    main()\n",
    "src/shop/services/orders.py": "import os\nfrom shop.db import models\nTOKEN = os.getenv('SHOP_TOKEN')\n",
    "src/shop/db/models.py": "import sqlalchemy\nURL = os.environ['DATABASE_URL']\nimport os\n",
    "README.md": "# shop\n",
}


class GenerateTests(TempCase):
    def generate(self, files, options=None, **context):
        write_files(self.root, files)
        context.setdefault("project_name", "Shop")
        return generate_project_files(self.root, GenerationContext(**context), options)

    def test_generates_every_file_for_a_layered_package(self):
        results, facts = self.generate(LAYERED, file_mapping={"routes.py": "src/shop/api/routes.py"},
                                       module_mapping={"routes": "shop.api.routes"})
        self.assertEqual(statuses(results), {
            "pyproject.toml": "created", "tests/test_smoke.py": "created", ".github/workflows/ci.yml": "created",
            ".pre-commit-config.yaml": "created", ".env.example": "created", "MIGRATION.md": "created",
            "AGENTS.md": "created", "docs/reference/": "created",
            "__init__.py docstrings": "skipped",   # the fixture's __init__.py files are the user's (empty)
            "data docs": "skipped", "CHANGELOG.md": "created", "CONTRIBUTING.md": "created"})
        pyproject = tomllib.loads((self.root / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"]["name"], "shop")
        self.assertEqual(pyproject["project"]["dependencies"], ["SQLAlchemy"])
        self.assertEqual(pyproject["project"]["scripts"], {"routes": "shop.api.routes:main"})
        self.assertEqual(pyproject["tool"]["setuptools"]["package-dir"], {"": "src"})
        self.assertEqual(pyproject["tool"]["pytest"]["ini_options"]["pythonpath"], ["src"])
        contract = pyproject["tool"]["importlinter"]["contracts"][0]
        self.assertEqual(contract["layers"], ["shop.api", "shop.services", "shop.db"])
        env = (self.root / ".env.example").read_text(encoding="utf-8")
        self.assertIn("DATABASE_URL=", env)
        self.assertIn("SHOP_TOKEN=", env)
        smoke = (self.root / "tests/test_smoke.py").read_text(encoding="utf-8")
        self.assertIn('"shop.api"', smoke)
        ci = (self.root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("actions/checkout@v7", ci)
        self.assertIn("run: lint-imports", ci)
        self.assertIn("run: pytest", ci)
        self.assertNotIn("requirements.txt", ci)          # the project has none
        agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`shop.api` → `shop.services` → `shop.db`", agents)
        self.assertIn("python -m shop.api.routes", agents)
        migration = (self.root / "MIGRATION.md").read_text(encoding="utf-8")
        self.assertIn("| `routes.py` | `src/shop/api/routes.py` |", migration)
        self.assertIn("| `python routes.py` | `python -m shop.api.routes` |", migration)
        self.assertIn("| `routes` | `shop.api.routes` |", migration)

    def test_import_cycles_get_no_contract(self):
        files = dict(LAYERED, **{"src/shop/db/models.py": "from shop.api import routes\n"})
        self.generate(files)
        self.assertNotIn("importlinter", (self.root / "pyproject.toml").read_text(encoding="utf-8"))

    def test_existing_files_are_never_overwritten(self):
        existing = {"setup.py": "from setuptools import setup\nsetup()\n", "AGENTS.md": "mine\n",
                    ".github/workflows/build.yml": "name: mine\n", ".pre-commit-config.yaml": "repos: []\n",
                    ".env.sample": "X=\n", "MIGRATION.md": "my notes\n", "tests/test_a.py": "def test(): pass\n"}
        results, _ = self.generate(dict(LAYERED, **existing), file_mapping={"a.py": "src/shop/a.py"})
        self.assertEqual(statuses(results), {
            "pyproject.toml": "skipped", "tests/test_smoke.py": "skipped", ".github/workflows/build.yml": "kept",
            ".pre-commit-config.yaml": "kept", ".env.sample": "kept", "MIGRATION.md": "kept", "AGENTS.md": "kept",
            "docs/reference/": "created", "__init__.py docstrings": "skipped",
            "data docs": "skipped", "CHANGELOG.md": "created", "CONTRIBUTING.md": "created"})
        for rel, text in existing.items():
            self.assertEqual((self.root / rel).read_text(encoding="utf-8"), text)
        self.assertFalse((self.root / "pyproject.toml").exists())

    def test_velora_migration_guide_is_refreshed(self):
        self.generate(LAYERED, file_mapping={"a.py": "src/shop/a.py"})
        results, _ = generate_project_files(self.root, GenerationContext("Shop", file_mapping={"b.py": "src/shop/b.py"}))
        self.assertEqual(statuses(results)["MIGRATION.md"], "created")
        self.assertIn("`b.py`", (self.root / "MIGRATION.md").read_text(encoding="utf-8"))

    def test_options_turn_files_off(self):
        options = GenerateOptions.from_dict({"pyproject": False, "ci": False, "preCommit": False, "envExample": False,
                                             "agentsMd": False, "testSkeleton": False, "migration": False,
                                             "reference": False, "packageDocstrings": False,
                                             "dataDocs": False, "projectDocs": False})
        results, _ = self.generate(LAYERED, options, file_mapping={"a.py": "src/shop/a.py"})
        self.assertEqual(set(statuses(results).values()), {"skipped"})
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["README.md", "src"])
        with self.assertRaises(ValueError):
            GenerateOptions.from_dict({"surprise": True})
        self.assertFalse(GenerateOptions.from_dict({"pre_commit": False}).pre_commit)

    def test_flat_layout_and_requirements_pins(self):
        files = {"app/__init__.py": "", "app/views.py": "import flask\n", "manage.py": "", "tool.py": "",
                 "scripts/run.py": "", "requirements.txt": "flask==3.1.0\n"}
        self.generate(files)
        pyproject = tomllib.loads((self.root / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"]["dependencies"], ["flask==3.1.0"])   # the project's pins win
        self.assertEqual(pyproject["tool"]["setuptools"]["py-modules"], ["tool"])
        self.assertEqual(pyproject["tool"]["setuptools"]["packages"]["find"]["include"], ["app", "app.*"])
        self.assertIn("pip install -r requirements.txt", (self.root / ".github/workflows/ci.yml").read_text())

    def test_fill_description(self):
        self.generate(LAYERED)
        fill_description(self.root, "Sells things online. It also ships them.")
        pyproject = tomllib.loads((self.root / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"]["description"], "Sells things online.")

    def test_yaml_files_parse(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is not installed")
        self.generate(LAYERED)
        workflow = yaml.safe_load((self.root / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
        self.assertEqual(workflow["jobs"]["check"]["steps"][0]["uses"], "actions/checkout@v7")
        hooks = yaml.safe_load((self.root / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(hooks["repos"][0]["hooks"][0]["id"], "ruff-check")


def run_workflow(root: Path) -> list[tuple[str, int, str]]:
    """Runs the generated CI workflow's check steps locally (the install step aside)."""
    results = []
    env = dict(os.environ, PYTHONPATH=str(root / "src") if (root / "src").is_dir() else str(root))
    for line in (root / ".github/workflows/ci.yml").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line.startswith("run: ") or line.endswith("|"):
            continue
        argv = line[5:].replace('"', "").split()
        if argv[0] in ("ruff", "pytest"):
            argv = [sys.executable, "-m", argv[0]] + (["-p", "no:cacheprovider"] if argv[0] == "pytest" else []) + argv[1:]
        else:   # a console script next to the interpreter (lint-imports.exe on Windows)
            argv = [shutil.which(argv[0], path=str(SCRIPTS)) or shutil.which(argv[0]) or argv[0]] + argv[1:]
        r = subprocess.run(argv, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        results.append((line[5:], r.returncode, (r.stdout + r.stderr)[-400:]))
    return results


class CorpusCiTests(unittest.TestCase):
    """M5 exit criterion: generated projects pass their own CI config (and build)."""

    def test_generated_projects_pass_their_own_ci(self):
        tools = [subprocess.run([sys.executable, "-c", f"import {m}"], capture_output=True).returncode == 0
                 for m in ("ruff", "pytest", "importlinter", "setuptools")]
        if not all(tools):
            self.skipTest("needs ruff, pytest, import-linter and setuptools in the test environment")
        for name, persona in PERSONAS.items():
            with self.subTest(project=name), tempfile.TemporaryDirectory() as tmp:
                project = Path(tmp) / name
                shutil.copytree(CORPUS / name, project)
                options = RunOptions(project_path=str(project), persona=persona, pain_points="x", use_cases="y",
                                     work_dir=str(Path(tmp) / "work"), offline=True)
                plan = create_plan(options, quiet)
                result = apply_plan(Path(options.work_dir), plan["planId"], quiet, verify={"typeChecker": "off"})
                out = Path(result["outputPath"])
                self.assertEqual(statuses(result["generated"])["pyproject.toml"], "created")
                ran = run_workflow(out)
                self.assertTrue(any(cmd.startswith("ruff") for cmd, _, _ in ran))
                for cmd, code, output in ran:
                    self.assertEqual(code, 0, f"{name}: `{cmd}` failed:\n{output}")
                build = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-build-isolation", "--no-deps",
                                        "-q", "-w", str(Path(tmp) / "dist"), str(out)],
                                       capture_output=True, text=True, encoding="utf-8", errors="replace")
                self.assertEqual(build.returncode, 0, build.stderr[-600:])
                self.assertTrue(list((Path(tmp) / "dist").glob("*.whl")))


if __name__ == "__main__":
    unittest.main()
