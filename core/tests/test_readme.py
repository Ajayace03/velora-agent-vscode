"""G3: a README shaped to the project (from the fact sheet, plus optional AI prose)."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeProvider, smart_responder, write_files

from velora import llm
from velora.facts import build_fact_sheet
from velora.generate.readme import (
    ReadmeInputs, facts_for_prompt, fallback_description, fallback_features, github_repo, license_name,
    original_parts, render_project_readme,
)
from velora.pipeline import RunOptions, run_pipeline

CORPUS = Path(__file__).resolve().parents[2] / "corpus"

WEB = {
    "pyproject.toml": "[project]\nname = 'shop'\nrequires-python = '>=3.11'\n",
    "requirements.txt": "fastapi\n",
    "LICENSE": "MIT License\n\nCopyright (c) 2026\n",
    ".github/workflows/ci.yml": "name: CI\n",
    ".env.example": "DATABASE_URL=\n",
    "src/shop/__init__.py": "",
    "src/shop/app.py": "import os\nfrom fastapi import FastAPI\nURL = os.getenv('DATABASE_URL', 'sqlite:///shop.db')\n"
                       "app = FastAPI()\n\n@app.get('/items')\ndef items():\n    '''List the items.'''\n",
    "tests/test_app.py": "def test_x():\n    pass\n",
}


class TempCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "proj"

    def tearDown(self):
        self._tmp.cleanup()

    def readme(self, files, persona=None, **extra):
        write_files(self.root, files)
        sheet = build_fact_sheet(self.root, persona=persona)
        inputs = ReadmeInputs(name="proj", description=extra.pop("description", fallback_description("proj", sheet)),
                              features=extra.pop("features", fallback_features(sheet)), folder_purposes={}, tree="",
                              links=[], sheet=sheet, root=self.root, **extra)
        return render_project_readme(inputs), inputs


class WebTests(TempCase):
    def test_web_service(self):
        text, inputs = self.readme(WEB, remote="origin\thttps://github.com/acme/shop.git (fetch)")
        self.assertIn("[![CI](https://github.com/acme/shop/actions/workflows/ci.yml/badge.svg)]", text)
        self.assertIn("python-3.11%2B-blue", text)
        self.assertIn("[![License: MIT]", text)
        self.assertIn("`proj` is a FastAPI service with 1 endpoint(s).", text)
        self.assertIn("pip install -r requirements.txt\npip install -e .\nuvicorn shop.app:app --reload", text)
        self.assertIn("Starts the API at http://127.0.0.1:8000", text)
        self.assertIn("| `GET` | `/items` | `items` | List the items. |", text)
        self.assertIn("Environment variables (see [`.env.example`](.env.example)):", text)
        self.assertIn("| `DATABASE_URL` | `sqlite:///shop.db` | no |", text)
        self.assertIn("pytest                                   # run the tests", text)
        self.assertIn("MIT: see [LICENSE](LICENSE).", text)
        self.assertEqual(inputs.sections, ["Features", "Quick start", "Usage", "Configuration", "Project structure",
                                           "Development", "License"])
        self.assertIn("## Contents", text)                       # more than 6 sections


class OtherKindsTests(TempCase):
    def test_cli_tool(self):
        text, _ = self.readme({
            "pyproject.toml": "[project]\nname='t'\n[project.scripts]\ntool = 'tool.cli:main'\n",
            "src/tool/__init__.py": "",
            "src/tool/cli.py": "import argparse\n\ndef main():\n    p = argparse.ArgumentParser(description='Do things.')\n"
                               "    p.add_argument('mode', choices=['fast', 'slow'])\n    p.add_argument('--dry-run', action='store_true')\n"
                               "\nif __name__ == '__main__':\n    main()\n"})
        self.assertIn("- `tool {fast|slow}`: Do things. Options: `--dry-run`.", text)
        self.assertNotIn("### Scripts", text)                    # the CLI is not listed again as a script
        self.assertIn("pip install -e .\ntool\n", text)

    def test_data_pipeline(self):
        text, _ = self.readme({
            "pyproject.toml": "[project]\nname='d'\n",
            "fetch_data.py": "import pandas as pd\nif __name__ == '__main__':\n    pd.read_csv('in.csv').to_csv('raw.csv')\n",
            "train.py": "import pandas as pd\nfrom store import save\nif __name__ == '__main__':\n"
                        "    pd.read_csv('raw.csv')\n    save()\n",
            "store.py": "import pickle\ndef save(path='model.pkl'):\n    with open(path, 'wb') as f:\n        pickle.dump(1, f)\n"
                        "def load(path='model.pkl'):\n    return open(path, 'rb')\n",
        }, persona="Data Scientist")
        self.assertIn("1. `python fetch_data.py` (reads `in.csv`; writes `raw.csv`)", text)
        self.assertIn("2. `python train.py` (reads `raw.csv`; writes `model.pkl`)", text)  # not store.load's read
        self.assertIn("Run the steps in this order (data flow):", text)

    def test_library(self):
        text, _ = self.readme({"pyproject.toml": "[project]\nname='lib'\n", "src/lib/__init__.py": "",
                               "src/lib/core.py": "class Engine:\n    '''Runs.'''\n"})
        self.assertIn("```python\nfrom lib.core import Engine\n```", text)
        self.assertIn("No license file yet.", text)


class OriginalReadmeTests(TempCase):
    ORIGINAL = ("# Shop\n\n[![build](x.svg)](y)\n\nA tiny shop that sells socks.\nIt runs anywhere.\n\n"
                "## Install\n\npip install it\n\n## Usage\n\nRun `python app.py` and open the page.\n\n### Tips\n\nBe kind.\n\n"
                "## License\n\nMIT\n")

    def test_parts(self):
        first, usage = original_parts(self.ORIGINAL)
        self.assertEqual(first, "A tiny shop that sells socks. It runs anywhere.")
        self.assertEqual(usage, "Run `python app.py` and open the page.\n\n### Tips\n\nBe kind.")
        self.assertEqual(original_parts("# x\n\nhi\n\n---\n\n*Restructured and documented by Velora.*\n"), ("", ""))

    def test_carried_into_the_readme(self):
        text, _ = self.readme(WEB, original=self.ORIGINAL)
        self.assertIn("> A tiny shop that sells socks. It runs anywhere.\n>\n> — from the project's original README", text)
        self.assertIn("### From the original README", text)
        self.assertIn("Run `python app.py` and open the page.", text)
        self.assertIn("[MIGRATION.md](MIGRATION.md)", text)


class HelperTests(TempCase):
    def test_license_and_remote(self):
        write_files(self.root, {"COPYING": "GNU GENERAL PUBLIC LICENSE\nVersion 3, 29 June 2007\n"})
        self.assertEqual(license_name(self.root), ("GPL-3.0", "COPYING"))
        self.assertEqual(github_repo("git@github.com:acme/tool.git"), "https://github.com/acme/tool")
        self.assertEqual(github_repo("origin\thttps://github.com/acme/tool (fetch)"), "https://github.com/acme/tool")
        self.assertIsNone(github_repo("https://gitlab.com/acme/tool"))

    def test_facts_reach_the_prompt(self):
        write_files(self.root, WEB)
        lines = facts_for_prompt(build_fact_sheet(self.root))
        self.assertIn("KIND: web", lines)
        self.assertIn("ENDPOINTS: GET /items", lines)
        self.assertIn("SETTINGS: DATABASE_URL", lines)


class PipelineTests(unittest.TestCase):
    def run_corpus(self, name, persona, provider=None):
        llm.configure(provider)
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.addCleanup(llm.configure, None)
        shutil.copytree(CORPUS / name, Path(tmp) / name)
        with mock.patch.dict(os.environ, {"GOOGLE_API_KEY": ""}):
            result = run_pipeline(RunOptions(project_path=str(Path(tmp) / name), persona=persona, pain_points="x",
                                             use_cases="y", work_dir=str(Path(tmp) / "work"),
                                             offline=provider is None, max_tokens=0),
                                  lambda e: None, verify={"typeChecker": "off"})
        return result, (Path(result["outputPath"]) / "README.md").read_text(encoding="utf-8")

    def test_offline_corpus_readme(self):
        result, text = self.run_corpus("fastapi_service", "Developer")
        self.assertIn("uvicorn fastapi_service.app:app --reload", text)
        self.assertIn("| `GET` | `/users/` |", text)
        self.assertIn("| `PAGE_LIMIT` | `20` | no |", text)
        self.assertTrue(result["verification"]["passed"])

    def test_ai_prose_is_used_and_grounded(self):
        provider = FakeProvider(smart_responder)
        _, text = self.run_corpus("fastapi_service", "Developer", provider)
        self.assertIn("AI-written description of the project.", text)
        self.assertIn("- Does one thing well", text)
        docs_prompt = next(c["prompt"] for c in provider.calls if getattr(c["schema"], "__name__", "") == "DocsProse")
        self.assertIn("ENDPOINTS: GET /items/; GET /users/", docs_prompt)
        self.assertNotIn("def list_users", docs_prompt)                # still no file contents


if __name__ == "__main__":
    unittest.main()
