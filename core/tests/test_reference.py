"""G2: API reference docs (docs/reference/) and package docstrings."""
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import write_files

from velora import llm
from velora.analysis import analyze_project
from velora.facts import build_fact_sheet
from velora.generate import GenerateOptions, GenerationContext, generate_project_files
from velora.generate.reference import render_reference, write_package_docstrings
from velora.pipeline import RunOptions, run_pipeline

CORPUS = Path(__file__).resolve().parents[2] / "corpus"

SHOP = {
    "pyproject.toml": "[project]\nname = 'shop'\n[project.scripts]\nshop = 'shop.cli:main'\n",
    "src/shop/__init__.py": '"""shop package."""\n',
    "src/shop/api/__init__.py": '"""api package."""\n',
    "src/shop/api/main.py": "from fastapi import FastAPI\nfrom shop.api import users\napp = FastAPI()\n"
                            "app.include_router(users.router, prefix='/api')\n",
    "src/shop/api/users.py": "from fastapi import APIRouter\nrouter = APIRouter(prefix='/users')\n\n"
                             "@router.get('/{user_id}')\ndef get_user(user_id: int):\n    '''Fetch one user.'''\n",
    "src/shop/billing.py": '"""Billing and invoices."""\nimport os\nTAX = 0.2\nTOKEN = os.environ["BILLING_TOKEN"]\n\n'
                           "class Invoice:\n    '''An invoice.'''\n    amount: float = 0.0\n"
                           "    def pay(self, method: str = 'card') -> bool:\n        raise ValueError('no')\n\n"
                           "def total(items: list[float]) -> float:\n    return sum(items)\n",
    "src/shop/cli.py": "import argparse\n\ndef main():\n    p = argparse.ArgumentParser(description='Shop tools.')\n"
                       "    p.add_argument('--limit', type=int, default=10, help='How many')\n",
    "tests/test_billing.py": "from shop.billing import total\n\ndef test_total():\n    assert total([1]) == 1\n",
}


class TempCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "shop"

    def tearDown(self):
        self._tmp.cleanup()


class RenderTests(TempCase):
    def setUp(self):
        super().setUp()
        write_files(self.root, SHOP)
        self.files = render_reference(build_fact_sheet(self.root))

    def test_pages(self):
        self.assertEqual(sorted(self.files), ["cli.md", "configuration.md", "endpoints.md", "index.md", "shop.md"])
        self.assertNotIn("tests", " ".join(self.files))            # test modules are not reference material

    def test_package_page(self):
        page = self.files["shop.md"]
        self.assertIn("### class `Invoice`", page)
        self.assertIn("| `amount` | `float` | `0.0` |", page)
        self.assertIn("- `pay(method: str = 'card') -> bool` (method, [line 9](../../src/shop/billing.py#L9)): "
                      "_No docstring._ Raises `ValueError`.", page)
        self.assertIn("### `total(items: list[float]) -> float`", page)
        self.assertIn("[billing.py:12](../../src/shop/billing.py#L12)", page)
        self.assertIn("| `TAX` | `0.2` |", page)
        self.assertIn("Billing and invoices.", page)

    def test_interfaces(self):
        self.assertIn("| `GET` | `/api/users/{user_id}` | `shop.api.users.get_user` | "
                      "[users.py:5](../../src/shop/api/users.py#L5) | Fetch one user. |", self.files["endpoints.md"])
        self.assertIn("uvicorn shop.api.main:app --reload", self.files["endpoints.md"])
        cli = self.files["cli.md"]
        self.assertIn("## `shop`", cli)                             # the console script, not `python ...`
        self.assertIn("| `--limit` | option | `int` | `10` |  | How many |", cli)
        self.assertIn("| `BILLING_TOKEN` | – | **yes** | [billing.py:4](../../src/shop/billing.py#L4) |",
                      self.files["configuration.md"])

    def test_index_and_links_resolve(self):
        index = self.files["index.md"]
        self.assertIn("[`shop`](shop.md)", index)
        self.assertRegex(index, r"Docstring coverage: \d+ of \d+")
        reference = self.root / "docs" / "reference"
        reference.mkdir(parents=True)
        for name, text in self.files.items():
            (reference / name).write_text(text, encoding="utf-8")
        for name, text in self.files.items():
            for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", text):
                self.assertTrue((reference / target).resolve().exists(), f"{name}: broken link {target}")


class DocstringTests(TempCase):
    def test_only_velora_placeholders_are_replaced(self):
        write_files(self.root, SHOP | {"src/shop/legacy/__init__.py": "from .old import X  # user code\n",
                                       "src/shop/legacy/old.py": "X = 1\n"})
        analysis = analyze_project(self.root)
        updated = write_package_docstrings(self.root, build_fact_sheet(self.root, analysis), analysis.graph)
        self.assertEqual(updated, ["src/shop/__init__.py", "src/shop/api/__init__.py"])
        shop = (self.root / "src/shop/__init__.py").read_text(encoding="utf-8")
        self.assertTrue(shop.startswith('"""The `shop` package.'))
        self.assertIn("    billing: TAX, TOKEN, Invoice, total", shop)
        self.assertIn("Subpackages: api, legacy", shop)
        self.assertIn("Used by: tests.test_billing", shop)
        api = (self.root / "src/shop/api/__init__.py").read_text(encoding="utf-8")
        self.assertIn("    users: get_user", api)
        self.assertEqual((self.root / "src/shop/legacy/__init__.py").read_text(encoding="utf-8"),
                         "from .old import X  # user code\n")
        compile(shop, "x", "exec")                                   # still valid Python


class GenerationTests(TempCase):
    def run_generate(self, options=None):
        return {r["path"]: (r["status"], r["detail"]) for r in
                generate_project_files(self.root, GenerationContext("shop"), options)[0]}

    def test_created_refreshed_and_never_overwritten(self):
        write_files(self.root, SHOP)
        results = self.run_generate()
        self.assertEqual(results["docs/reference/"], ("created", "cli, configuration, endpoints, index, shop"))
        self.assertEqual(results["__init__.py docstrings"], ("created", "2 package(s)"))
        self.assertIn("The `shop` package.", (self.root / "docs/reference/shop.md").read_text(encoding="utf-8"))

        (self.root / "src/shop/cli.py").unlink()                     # Velora's own pages are refreshed
        self.run_generate()
        self.assertFalse((self.root / "docs/reference/cli.md").exists())

        (self.root / "docs/reference/notes.md").write_text("mine\n", encoding="utf-8")
        self.assertEqual(self.run_generate()["docs/reference/"][0], "kept")
        self.assertEqual((self.root / "docs/reference/notes.md").read_text(encoding="utf-8"), "mine\n")

    def test_options_turn_them_off(self):
        write_files(self.root, SHOP)
        results = self.run_generate(GenerateOptions.from_dict({"reference": False, "packageDocstrings": False}))
        self.assertEqual(results["docs/reference/"][0], "skipped")
        self.assertFalse((self.root / "docs").exists())
        self.assertEqual((self.root / "src/shop/__init__.py").read_text(encoding="utf-8"), '"""shop package."""\n')


class PipelineTests(unittest.TestCase):
    def test_corpus_run_links_the_reference_from_the_readme(self):
        llm.configure(None)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"GOOGLE_API_KEY": ""}):
            shutil.copytree(CORPUS / "fastapi_service", Path(tmp) / "fastapi_service")
            result = run_pipeline(RunOptions(project_path=str(Path(tmp) / "fastapi_service"), persona="Developer",
                                             pain_points="x", use_cases="y", work_dir=str(Path(tmp) / "work"),
                                             offline=True), lambda e: None, verify={"typeChecker": "off"})
            out = Path(result["outputPath"])
            readme = (out / "README.md").read_text(encoding="utf-8")
            self.assertIn("[docs/reference/index.md](docs/reference/index.md)", readme)
            endpoints = (out / "docs/reference/endpoints.md").read_text(encoding="utf-8")
            self.assertIn("`/users/`", endpoints)
            self.assertTrue(result["verification"]["passed"])


if __name__ == "__main__":
    unittest.main()
