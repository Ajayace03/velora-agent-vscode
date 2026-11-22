"""Runs the real `python -m velora` entry point, as the extension and users do."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import SRC

CORPUS = Path(__file__).resolve().parents[2] / "corpus"


def velora(*args: str, cwd: str | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8", "GOOGLE_API_KEY": ""}
    return subprocess.run([sys.executable, "-m", "velora", *args], capture_output=True, text=True,
                          encoding="utf-8", env=env, cwd=cwd, timeout=300)


class CliTests(unittest.TestCase):
    def test_version_and_help(self):
        from velora import __version__
        self.assertEqual(velora("version").stdout.strip(), __version__)
        for command in ("run", "estimate"):
            result = velora(command, "--help")
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--max-tokens", velora("run", "--help").stdout)

    def test_estimate(self):
        result = velora("estimate", "--project-path", str(CORPUS / "flask_api"), "--persona", "Developer")
        self.assertEqual(result.returncode, 0, result.stderr)
        estimate = json.loads(result.stdout)
        self.assertEqual(estimate["aiCalls"], 2)
        self.assertGreater(estimate["plan"], 0)
        self.assertLess(estimate["total"], 10000)

    def test_offline_run_and_missing_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "flat"
            shutil.copytree(CORPUS / "flat_scripts", project)
            result = velora("run", "--project-path", str(project), "--persona", "Student", "--offline",
                            "--work-dir", str(Path(tmp) / "work"))
            self.assertEqual(result.returncode, 0, result.stderr)
            final = json.loads(result.stdout.strip().splitlines()[-1])
            self.assertEqual(final["type"], "result")
            self.assertEqual(final["usage"]["calls"], 0)

            # AI mode without a key fails fast with Phase 1's exit code.
            result = velora("run", "--project-path", str(project), "--persona", "Student",
                            "--work-dir", str(Path(tmp) / "work"))
            self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
