"""G4: data dictionary, notebook index, model card, CHANGELOG, CONTRIBUTING, CITATION."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from helpers import write_files

from velora.analysis import analyze_project
from velora.facts import build_fact_sheet
from velora.generate import GenerateOptions, GenerationContext, generate_project_files
from velora.generate.datadocs import render_data_docs


def nb(*cells):
    return json.dumps({"cells": [{"cell_type": kind, "source": [text]} for kind, text in cells],
                       "metadata": {}, "nbformat": 4, "nbformat_minor": 5})


DATA_PROJECT = {
    ".gitignore": "data/big/\n",
    "data/raw/people.csv": "id,name,joined,score,active\n1,Ana Silva,2024-01-05,3.5,true\n2,,2024-02-01,,false\n",
    "data/raw/events.json": json.dumps([{"kind": "a", "at": 1}, {"kind": "b", "user": 2}]),
    "data/big/huge.csv": "x\n1\n",
    "models/model.pkl": "binary",
    "src/proj/__init__.py": "",
    "src/proj/io.py": "import pandas as pd\nimport pickle\n\ndef load(path='data/raw/people.csv'):\n"
                      "    return pd.read_csv(path)\n\ndef save(m, path='models/model.pkl'):\n"
                      "    with open(path, 'wb') as f:\n        pickle.dump(m, f)\n\ndef restore(path='models/model.pkl'):\n"
                      "    return pickle.load(open(path, 'rb'))\n",
    "notebooks/02_model.ipynb": nb(("markdown", "# Train the model\n"), ("code", "%matplotlib inline\nfrom proj.io import load\n")),
    "notebooks/01_explore.ipynb": nb(("code", "import pandas as pd\ndf = pd.read_csv('../data/raw/people.csv')\n")),
}


class TempCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "proj"

    def tearDown(self):
        self._tmp.cleanup()

    def docs(self, files):
        write_files(self.root, files)
        analysis = analyze_project(self.root)
        return render_data_docs(analysis, build_fact_sheet(self.root, analysis))


class DataDictionaryTests(TempCase):
    def test_columns_types_usage_and_no_values(self):
        text = self.docs(DATA_PROJECT)["data/README.md"]
        size = (self.root / "data/raw/people.csv").stat().st_size   # 81 B with LF endings, 84 B with CRLF
        self.assertIn(f"| [`data/raw/people.csv`](raw/people.csv) | {size} B | 2 | `io.py` | – |", text)
        self.assertIn("| `id` | integer | 0% |", text)
        self.assertIn("| `name` | text | 50% |", text)
        self.assertIn("| `joined` | date | 0% |", text)
        self.assertIn("| `score` | number | 50% |", text)
        self.assertIn("| `active` | boolean | 0% |", text)
        self.assertIn("Keys: `at`, `kind`, `user`", text)
        self.assertNotIn("Ana Silva", text)                       # values are never copied out of the data
        self.assertIn("- `data/big/huge.csv`: download from _fill in_", text)
        self.assertIn("- **Source:** _fill in_", text)

    def test_data_outside_data_folder_goes_to_docs(self):
        docs = self.docs({"scores.csv": "a\n1\n", "main.py": "open('scores.csv')\n"})
        self.assertIn("docs/DATA.md", docs)
        self.assertIn("[`scores.csv`](../scores.csv)", docs["docs/DATA.md"])


class NotebookAndModelTests(TempCase):
    def test_notebook_index_and_model_card(self):
        docs = self.docs(DATA_PROJECT)
        index = docs["notebooks/README.md"]
        self.assertLess(index.index("01_explore"), index.index("02_model"))      # numbered order
        self.assertIn("| [`02_model.ipynb`](02_model.ipynb) | Train the model | 1 / 1 | `proj.io` | – |", index)
        self.assertIn("| [`01_explore.ipynb`](01_explore.ipynb) | 01 explore | 1 / 0 | – | `people.csv` |", index)
        card = docs["models/README.md"]
        self.assertIn("| [`model.pkl`](model.pkl) | 6 B | `src/proj/io.py` | `src/proj/io.py` |", card)
        for heading in ("Intended use", "Training data", "Evaluation", "Limitations", "Ethical considerations"):
            self.assertIn(f"## {heading}", card)


class GenerationTests(TempCase):
    def generate(self, files, persona="Data Scientist", mapping=None, options=None):
        write_files(self.root, files)
        context = GenerationContext("proj", persona=persona, file_mapping=mapping or {"a.py": "src/proj/a.py"},
                                    remote="origin\thttps://github.com/acme/proj (fetch)")
        return {r["path"]: r["status"] for r in generate_project_files(self.root, context, options)[0]}

    def test_data_project(self):
        results = self.generate(DATA_PROJECT | {"LICENSE": "MIT License\n"})
        for path in ("data/README.md", "notebooks/README.md", "models/README.md", "CHANGELOG.md", "CONTRIBUTING.md"):
            self.assertEqual(results[path], "created", path)
        self.assertNotIn("CITATION.cff", results)
        changelog = (self.root / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("1 file(s) moved", changelog)
        self.assertIn("- `data/README.md`", changelog)
        self.assertNotIn("docstrings", changelog)
        contributing = (self.root / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertIn("pip install -e .", contributing)
        self.assertIn("ruff check --select E9,F63,F7,F82 .", contributing)
        self.assertIn("licensed under the project's license (MIT)", contributing)

    def test_research_gets_a_citation(self):
        results = self.generate({"exp.py": "if __name__ == '__main__':\n    pass\n", "LICENSE": "MIT License\n"},
                                persona="Researcher")
        self.assertEqual(results["CITATION.cff"], "created")
        cff = (self.root / "CITATION.cff").read_text(encoding="utf-8")
        self.assertIn("cff-version: 1.2.0", cff)
        self.assertIn('repository-code: "https://github.com/acme/proj"', cff)
        self.assertIn('license: "MIT"', cff)
        self.assertIn('family-names: "Fill in"', cff)           # no names taken from anywhere

    def test_student_existing_and_options(self):
        results = self.generate({"main.py": "print(1)\n"}, persona="Student")
        self.assertEqual(results["CHANGELOG.md, CONTRIBUTING.md"], "skipped")
        self.assertFalse((self.root / "CONTRIBUTING.md").exists())

    def test_user_docs_are_kept_and_velora_docs_refreshed(self):
        files = DATA_PROJECT | {"data/README.md": "# My data notes\n", "HISTORY.md": "old\n"}
        results = self.generate(files)
        self.assertEqual(results["data/README.md"], "kept")
        self.assertEqual(results["HISTORY.md"], "kept")
        self.assertEqual((self.root / "data/README.md").read_text(encoding="utf-8"), "# My data notes\n")
        (self.root / "data/raw/extra.csv").write_text("q\n1\n", encoding="utf-8")
        self.generate({})                                        # notebooks/README.md is Velora's: refreshed
        self.assertTrue((self.root / "notebooks/README.md").exists())

    def test_turned_off(self):
        results = self.generate(DATA_PROJECT, options=GenerateOptions.from_dict({"dataDocs": False, "projectDocs": False}))
        self.assertEqual(results["data docs"], "skipped")
        self.assertFalse((self.root / "data/README.md").exists())
        self.assertFalse((self.root / "CHANGELOG.md").exists())

    def test_links_resolve(self):
        self.generate(DATA_PROJECT)
        for doc in ("data/README.md", "notebooks/README.md", "models/README.md"):
            text = (self.root / doc).read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)#:]+)\)", text):
                self.assertTrue((self.root / doc).parent.joinpath(target).resolve().exists(), f"{doc}: {target}")


if __name__ == "__main__":
    unittest.main()
