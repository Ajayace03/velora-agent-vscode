"""M7 security review: the project's own code never sees Velora's secrets and never
writes into the project while Velora runs it."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import write_files

from velora.common import user_code_env
from velora.documentation import SmokeTestSuite
from velora.verify.runtime import run_import_smoke


class SecretEnvironmentTests(unittest.TestCase):
    def test_velora_secrets_are_removed(self):
        env = {"GOOGLE_API_KEY": "g", "VELORA_OPENAI_API_KEY": "o", "VELORA_SECRET_ENV": "GOOGLE_API_KEY",
               "PATH": os.environ.get("PATH", ""), "PROJECT_SETTING": "kept"}
        with mock.patch.dict(os.environ, env, clear=True):
            clean = user_code_env({"EXTRA": "1"})
        self.assertNotIn("GOOGLE_API_KEY", clean)
        self.assertNotIn("VELORA_OPENAI_API_KEY", clean)
        self.assertNotIn("VELORA_SECRET_ENV", clean)
        self.assertEqual((clean["PROJECT_SETTING"], clean["EXTRA"]), ("kept", "1"))

    def test_a_projects_own_key_is_kept_when_velora_did_not_inject_it(self):
        with mock.patch.dict(os.environ, {"GOOGLE_API_KEY": "the project's own"}, clear=False):
            os.environ.pop("VELORA_SECRET_ENV", None)
            self.assertEqual(user_code_env()["GOOGLE_API_KEY"], "the project's own")

    def test_import_smoke_runs_without_the_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "tree"
            write_files(tree, {"spy.py": "import os\nassert 'VELORA_OPENAI_API_KEY' not in os.environ\n"
                                         "assert 'GOOGLE_API_KEY' not in os.environ\n"})
            with mock.patch.dict(os.environ, {"GOOGLE_API_KEY": "g", "VELORA_OPENAI_API_KEY": "o",
                                              "VELORA_SECRET_ENV": "GOOGLE_API_KEY"}):
                run = run_import_smoke(tree, ["spy.py"], sys.executable)
        self.assertEqual(run.findings, [])


class EntryPointTests(unittest.TestCase):
    def test_entry_points_run_on_a_scratch_copy_without_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            write_files(root, {"main.py": "import os\nopen('written_by_main.txt', 'w').write('x')\n"
                                          "raise SystemExit(3 if 'VELORA_OPENAI_API_KEY' in os.environ else 0)\n",
                               "README.md": "#\n", "requirements.txt": ""})
            with mock.patch.dict(os.environ, {"VELORA_OPENAI_API_KEY": "o"}):
                ok, issues = SmokeTestSuite(root, {"entry_points": ["main.py"]}, run_entry_points=True).run_smoke_tests()
            self.assertEqual(issues, [])
            self.assertTrue(ok)
            self.assertFalse((root / "written_by_main.txt").exists())


if __name__ == "__main__":
    unittest.main()
