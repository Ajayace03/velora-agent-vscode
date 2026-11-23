"""M7: the evaluation harness (`velora eval`)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import SRC

from velora import llm
from velora.evaluation import (
    LARGE_NAME, RunResult, configure_model, load_manifest, markdown_report, recommend, run_eval, summarize,
    synthetic_project,
)

CORPUS = Path(__file__).resolve().parents[2] / "corpus"


class ModelSpecTests(unittest.TestCase):
    def tearDown(self):
        llm.configure(None)

    def test_specs(self):
        self.assertTrue(configure_model("offline"))
        self.assertFalse(configure_model("openai:qwen3@http://localhost:11434/v1"))
        self.assertEqual(llm.describe(), "openai-compatible (qwen3)")
        with mock.patch.dict(os.environ, {"GOOGLE_API_KEY": ""}):
            with self.assertRaisesRegex(ValueError, "GOOGLE_API_KEY"):
                configure_model("gemini:gemini-4-hydrogen")
        for bad in ("openai:qwen3", "claude:x"):
            with self.assertRaises(ValueError):
                configure_model(bad)


class SummaryTests(unittest.TestCase):
    @staticmethod
    def run_result(model, project="p", tokens=1000, imports=0, tests=None, seconds=5.0, ok=True):
        return RunResult(project=project, model=model, ok=ok, tokens=tokens, new_unresolved_imports=imports,
                         has_tests=tests is not None, tests_still_pass=tests, seconds=seconds)

    def test_rates_targets_and_recommendation(self):
        cheap = [self.run_result("gemini:lite", tokens=900, tests=True) for _ in range(19)] + \
                [self.run_result("gemini:lite", project=LARGE_NAME, tokens=2000, seconds=40)]
        better = [self.run_result("gemini:big", tokens=2500, tests=True) for _ in range(20)]
        broken = [self.run_result("openai:x", imports=1, tests=False) for _ in range(5)]
        failed = [self.run_result("openai:y", ok=False, imports=None)]
        summaries = [summarize("gemini:lite", cheap), summarize("gemini:big", better),
                     summarize("openai:x", broken), summarize("openai:y", failed)]
        self.assertEqual(summaries[0].large_project_seconds, 40)
        self.assertEqual(summaries[0].median_tokens, 900)
        self.assertTrue(all(summaries[0].targets_met.values()))
        self.assertFalse(summaries[2].targets_met["noNewUnresolvedImports"])
        self.assertEqual(summaries[3].no_new_unresolved_imports, 0.0)       # a failed run is a failure
        # Same success rates: fewer tokens wins. A model missing a target is never recommended.
        self.assertEqual(recommend(summaries), "gemini:lite")
        self.assertIsNone(recommend([summaries[2], summarize("offline", cheap)]))


class HarnessTests(unittest.TestCase):
    def test_manifest_covers_the_corpus(self):
        manifest = load_manifest(CORPUS)
        folders = {p.name for p in CORPUS.iterdir() if p.is_dir()}
        self.assertEqual(set(manifest), folders)
        self.assertGreaterEqual(len(manifest), 15)

    def test_synthetic_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            synthetic_project(Path(tmp) / "big", 200)
            files = list((Path(tmp) / "big").rglob("*.*"))
            self.assertGreaterEqual(len(files), 200)
            self.assertTrue(any(f.suffix == ".ipynb" for f in files))
            self.assertTrue(any(f.name.startswith("test_") for f in files))

    def test_offline_eval_meets_the_targets(self):
        lines = []
        report = run_eval(CORPUS, ["offline"], large_files=150, only=["cli_tool", "existing_errors", "mixed_packages"],
                          progress=lines.append)
        model = report["models"][0]
        self.assertEqual((model["runs"], model["finished"]), (4, 4), lines)
        self.assertEqual(model["no_new_unresolved_imports"], 1.0, lines)
        self.assertEqual(model["tests_still_pass"], 1.0, lines)     # incl. module names in mock.patch strings
        self.assertTrue(all(model["targets_met"].values()), model)
        self.assertIsNone(report["recommended"])                    # offline is never "the default model"
        markdown = markdown_report(report)
        self.assertIn("| offline | 4/4 | 100% | 100% |", markdown)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, "-m", "velora", "eval", "--corpus", str(CORPUS), "--project",
                                     "flat_scripts", "--large", "0", "--no-tests", "--out", tmp],
                                    capture_output=True, text=True, encoding="utf-8",
                                    env={**os.environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"})
            self.assertEqual(result.returncode, 0, result.stderr[-800:])
            report = json.loads((Path(tmp) / "report.json").read_text(encoding="utf-8"))
            self.assertEqual([r["project"] for r in report["runs"]], ["flat_scripts"])
            self.assertTrue((Path(tmp) / "report.md").exists())


if __name__ == "__main__":
    unittest.main()
