"""Tests for rewriting data-file paths, notebooks and config files after a move."""
import json
import tempfile
import unittest
from pathlib import Path

from helpers import write_files

from velora.rewrite import (
    build_data_mapping, build_module_mapping, rewrite_config_text, rewrite_notebook, rewrite_project_copy,
    rewrite_python, RewriteReport,
)

MAPPING = {
    "load.py": "src/app/load.py",
    "train.py": "scripts/train.py",
    "features.py": "src/app/features.py",
    "sales.csv": "data/raw/sales.csv",
    "model.pkl": "models/model.pkl",
    "notes.md": "docs/notes.md",
    "explore.ipynb": "notebooks/explore.ipynb",
    "Dockerfile": "Dockerfile",
    "pyproject.toml": "pyproject.toml",
}


def py(source, path="load.py"):
    code, transformer = rewrite_python(source, path, MAPPING, build_module_mapping(MAPPING),
                                       build_data_mapping(MAPPING))
    return code, transformer


class DataPathTests(unittest.TestCase):
    def test_literals_naming_moved_files_are_rewritten(self):
        code, t = py('import pandas as pd\n\ndef load(path="sales.csv"):\n    return pd.read_csv(path)\n'
                     'M = "./model.pkl"\nR = r"sales.csv"\nKEEP = "sales"\nOTHER = "unknown.csv"\n')
        self.assertIn('def load(path="data/raw/sales.csv")', code)
        self.assertIn('M = "models/model.pkl"', code)
        self.assertIn('R = r"data/raw/sales.csv"', code)
        self.assertIn('KEEP = "sales"', code)
        self.assertIn('OTHER = "unknown.csv"', code)
        self.assertEqual(len(t.data_rewrites), 3)

    def test_quote_style_is_kept(self):
        code, _ = py("x = 'sales.csv'\n")
        self.assertEqual(code, "x = 'data/raw/sales.csv'\n")


class NotebookTests(unittest.TestCase):
    def notebook(self, *cells):
        return json.dumps({"cells": [{"cell_type": "code", "metadata": {}, "outputs": [], "execution_count": None,
                                      "source": c} for c in cells] + [
            {"cell_type": "markdown", "metadata": {}, "source": ["# sales.csv"]}],
            "metadata": {}, "nbformat": 4, "nbformat_minor": 5})

    def test_imports_and_paths_relative_to_notebook(self):
        text = self.notebook(["%matplotlib inline\n", "import pandas as pd\n", "from features import build\n",
                              "df = pd.read_csv('sales.csv')\n", "!pip list"])
        report = RewriteReport()
        new = rewrite_notebook(text, "explore.ipynb", MAPPING, build_module_mapping(MAPPING),
                               build_data_mapping(MAPPING), report)
        cells = json.loads(new)["cells"]
        code = "".join(cells[0]["source"])
        self.assertIn("%matplotlib inline", code)          # magics survive
        self.assertIn("!pip list", code)
        self.assertIn("from app.features import build", code)
        self.assertIn("pd.read_csv('../data/raw/sales.csv')", code)  # notebooks run from their own folder
        self.assertEqual(cells[1]["source"], ["# sales.csv"])        # markdown untouched
        self.assertEqual(len(report.data_paths), 1)

    def test_unchanged_notebook_returns_none_and_bad_cells_are_skipped(self):
        report = RewriteReport()
        self.assertIsNone(rewrite_notebook(self.notebook(["print(1)"]), "explore.ipynb", MAPPING, {}, {}, report))
        bad = self.notebook(["def broken(:\n"], ["import features\n"])
        new = rewrite_notebook(bad, "explore.ipynb", MAPPING, build_module_mapping(MAPPING), {}, report)
        self.assertIn("import app.features as features", "".join(json.loads(new)["cells"][1]["source"]))
        self.assertTrue(any("could not be parsed" in w for w in report.warnings))


class ConfigTests(unittest.TestCase):
    def test_paths_and_entry_points(self):
        moved = {s: d for s, d in MAPPING.items() if s != d}
        text = ('[project.scripts]\ntrain = "train:main"\nload = "load:run"\n'
                'CMD ["python", "train.py"]\nCOPY sales.csv /app/\nRUN python -m train\n'
                'keep = "mytrain.py and old/train.py and trainer:x"\n')
        new = rewrite_config_text(text, moved, build_module_mapping(MAPPING))
        self.assertIn('train = "scripts.train:main"', new)
        self.assertIn('load = "app.load:run"', new)
        self.assertIn('CMD ["python", "scripts/train.py"]', new)
        self.assertIn("COPY data/raw/sales.csv /app/", new)
        self.assertIn("RUN python -m scripts.train", new)
        self.assertIn("mytrain.py and old/train.py and trainer:x", new)  # no partial matches


class ProjectCopyTests(unittest.TestCase):
    def test_rewrite_project_copy_reports_everything(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_files(root, {
                "load.py": 'def load(p="sales.csv"):\n    return p\n',
                "train.py": "from load import load\n", "features.py": "x = 1\n",
                "sales.csv": "a\n", "model.pkl": "", "notes.md": "sales.csv\n",
                "explore.ipynb": json.dumps({"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}),
                "Dockerfile": "CMD python train.py\n", "pyproject.toml": "[project]\nname='x'\n",
            })
            report = rewrite_project_copy(root, MAPPING)
            self.assertEqual(sorted(report.python_files), ["load.py", "train.py"])
            self.assertEqual(report.config_files, ["Dockerfile"])
            self.assertEqual(len(report.data_paths), 1)
            self.assertEqual((root / "notes.md").read_text(), "sales.csv\n")   # docs are not rewritten
            self.assertEqual((root / "Dockerfile").read_text(), "CMD python scripts/train.py\n")


if __name__ == "__main__":
    unittest.main()


class ModuleStringTests(unittest.TestCase):
    """Module names inside strings follow the move (found by the M7 evaluation)."""

    def test_patch_and_import_module_strings(self):
        code, t = py('from unittest import mock\nimport importlib\n\n'
                     'with mock.patch("features.build") as b, mock.patch.dict("features.CACHE", {}):\n    pass\n'
                     'importlib.import_module("load")\nmock.patch("os.path.join")\nmock.patch(".relative")\n'
                     'dict("features")\nmock.patch(target="features.x")\n', path="tests/test_x.py")
        self.assertIn('mock.patch("app.features.build")', code)
        self.assertIn('mock.patch.dict("app.features.CACHE", {})', code)
        self.assertIn('importlib.import_module("app.load")', code)
        self.assertIn('mock.patch("os.path.join")', code)       # not a project module
        self.assertIn('mock.patch(".relative")', code)
        self.assertIn('dict("features")', code)                 # the builtin dict, not patch.dict
        self.assertIn('target="features.x"', code)              # keyword arguments are left alone
        self.assertEqual(sorted(t.module_rewrites), [("features.CACHE", "app.features.CACHE"),
                                                     ("features.build", "app.features.build"), ("load", "app.load")])


class KeywordNameTests(unittest.TestCase):
    def test_destinations_never_use_python_keywords(self):
        from velora.common import without_keywords
        from velora.grouping import label_for
        from velora.restructure import validate_file_mapping
        self.assertEqual(without_keywords("src/pkg/import/import_1.py"), "src/pkg/import_/import_1.py")
        self.assertEqual(without_keywords("src/class.py"), "src/class_.py")
        self.assertEqual(without_keywords("data/import/x.csv"), "data/import/x.csv")
        with tempfile.TemporaryDirectory() as tmp:
            clean, notes = validate_file_mapping({"a.py": "src/pkg/import/a.py"}, ["a.py"], Path(tmp))
        self.assertEqual(clean, {"a.py": "src/pkg/import_/a.py"})
        self.assertIn("keyword", notes[0])

        class NoImports:
            def importers(self, path):
                return set()
        self.assertEqual(label_for(["import_0.py", "import_1.py"], NoImports()), "import_")
