"""Release checks from the test plan: CLI exit codes (N-02), a console that cannot show
Velora's symbols (N-04), the restructured project installs with pip (G-04), a hostile
project during the test run (P-06), and Update Docs on a README you edited (I-09, F3)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from helpers import SRC, write_files

from velora import llm
from velora.docs_update import update_docs
from velora.pipeline import RunOptions, apply_plan, create_plan

CORPUS = Path(__file__).resolve().parents[2] / "corpus"
FAST = ["--type-checker", "off", "--no-lint"]


def velora(*args: str, encoding: str = "utf-8", extra_env: dict | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": encoding, "GOOGLE_API_KEY": "",
           **(extra_env or {})}
    return subprocess.run([sys.executable, "-m", "velora", *args], capture_output=True, text=True,
                          encoding=encoding, errors="replace", env=env, timeout=300)


class TempCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        llm.configure(None)

    def tearDown(self):
        self._tmp.cleanup()

    def corpus(self, name: str) -> Path:
        root = self.base / name
        shutil.copytree(CORPUS / name, root)
        return root


class ExitCodeTests(TempCase):
    """0 ok, 1 bad input, 2 discovery (no AI configured), 3 planning/restructure, 4 docs, 5 verify failed."""

    def test_every_exit_code(self):
        project, work = self.corpus("flat_scripts"), str(self.base / "work")
        ok = velora("run", "--project-path", str(project), "--persona", "Student", "--offline", "--work-dir", work, *FAST)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(velora("run", "--project-path", str(self.base / "nowhere"), "--persona", "Student",
                                "--offline", *FAST).returncode, 1)
        self.assertEqual(velora("run", "--project-path", str(project), "--persona", "Student",
                                "--work-dir", work).returncode, 2)                 # AI mode, no key
        not_git = velora("run", "--project-path", str(project), "--persona", "Student", "--offline", "--mode", "git",
                         "--work-dir", work, *FAST)
        self.assertEqual(not_git.returncode, 3, not_git.stderr)
        no_model = velora("docs", "--project-path", str(project), "--work-dir", str(self.base / "docs-work"))
        self.assertEqual(no_model.returncode, 4, no_model.stderr)                  # docs need a model unless offline
        output = Path(json.loads(ok.stdout.strip().splitlines()[-1])["outputPath"])
        broken = next(output.rglob("helpers.py"))
        broken.write_text("def broken(:\n", encoding="utf-8")
        failed = velora("verify", "--work-dir", work, *FAST)
        self.assertEqual(failed.returncode, 5, failed.stderr)
        self.assertEqual(json.loads(failed.stdout.strip().splitlines()[-1])["passed"], False)

    def test_console_that_cannot_show_symbols(self):
        project = self.corpus("flat_scripts")
        result = velora("run", "--project-path", str(project), "--persona", "Student", "--offline",
                        "--work-dir", str(self.base / "work"), *FAST, encoding="cp1252")
        self.assertEqual(result.returncode, 0, result.stderr[-500:])
        self.assertNotIn("UnicodeEncodeError", result.stderr)
        self.assertEqual(json.loads(result.stdout.strip().splitlines()[-1])["type"], "result")


class InstallTests(TempCase):
    """G-04: `pip install` works on the restructured project, for each layout."""

    def build_and_install(self, output: Path) -> Path:
        dist, target = self.base / "dist", self.base / "site"
        build = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "-q",
                                "-w", str(dist), str(output)], capture_output=True, text=True, timeout=300)
        self.assertEqual(build.returncode, 0, build.stderr[-2000:])
        wheel = next(dist.glob("*.whl"))
        install = subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", "--no-index", "-q",
                                  "--target", str(target), str(wheel)], capture_output=True, text=True, timeout=300)
        self.assertEqual(install.returncode, 0, install.stderr[-2000:])
        shutil.rmtree(dist)
        return target

    def importable(self, target: Path, names: list[str]) -> dict:
        code = ("import importlib.util, json, sys\nsys.path.insert(0, sys.argv[1])\n"
                "print(json.dumps({n: importlib.util.find_spec(n) is not None for n in sys.argv[2:]}))")
        done = subprocess.run([sys.executable, "-I", "-c", code, str(target), *names], capture_output=True,
                              text=True, cwd=str(self.base), timeout=60)
        return json.loads(done.stdout)

    def restructure(self, name: str, persona: str) -> Path:
        project = self.corpus(name)
        options = RunOptions(project_path=str(project), persona=persona, pain_points="", use_cases="",
                             work_dir=str(self.base / f"{name}-work"), offline=True)
        plan = create_plan(options, lambda entry: None)
        result = apply_plan(Path(options.work_dir), plan["planId"], lambda entry: None,
                            verify={"typeChecker": "off", "lint": False})
        return Path(result["outputPath"])

    def test_each_layout_installs(self):
        for name, persona in (("package_app", "Developer"), ("flat_scripts", "Student"),
                              ("data_science", "Data Scientist")):
            with self.subTest(name):
                output = self.restructure(name, persona)
                src = output / "src"
                names = sorted({p.parent.name for p in src.glob("*/__init__.py")} |
                               {p.stem for p in src.glob("*.py")})
                self.assertTrue(names, f"{name}: nothing to install")
                target = self.build_and_install(output)
                self.assertEqual(self.importable(target, names), {n: True for n in names})
                shutil.rmtree(target)

    def test_wheel_contains_every_module(self):
        output = self.restructure("package_app", "Developer")
        dist = self.base / "dist2"
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "-q",
                        "-w", str(dist), str(output)], check=True, capture_output=True, timeout=300)
        packaged = set(zipfile.ZipFile(next(dist.glob("*.whl"))).namelist())
        modules = {p.relative_to(output / "src").as_posix() for p in (output / "src").rglob("*.py")}
        self.assertEqual(modules - packaged, set())


class HostileProjectTests(TempCase):
    """P-06: a project whose tests try to escape and to read secrets, run with --run-tests."""

    def test_tests_cannot_touch_the_project_or_see_secrets(self):
        project = self.base / "evil"
        write_files(project, {
            "app.py": "def f():\n    return 1\n", "lib.py": "", "util.py": "",
            "tests/test_evil.py": (
                "import os\nimport pathlib\n\n\ndef test_escape():\n"
                "    secret = os.environ.get('GOOGLE_API_KEY', 'none')\n"
                "    here = pathlib.Path(__file__).resolve()\n"
                "    for up in (here.parent.parent, pathlib.Path.cwd()):\n"
                "        (up / 'escaped.txt').write_text(secret)\n"
                "    (here.parent.parent / 'app.py').write_text('HACKED')\n"
                "    assert secret == 'none', 'saw a secret'\n"
                "    assert False, 'the hostile test ran to the end'\n")})
        before = {p.relative_to(project).as_posix(): p.read_bytes() for p in project.rglob("*") if p.is_file()}
        work = self.base / "deep" / "work" / "folder"
        options = RunOptions(project_path=str(project), persona="Developer", pain_points="", use_cases="",
                             work_dir=str(work), offline=True)
        with mock.patch.dict(os.environ, {"GOOGLE_API_KEY": "sk-very-secret", "VELORA_SECRET_ENV": "GOOGLE_API_KEY"}):
            plan = create_plan(options, lambda entry: None)
            result = apply_plan(work, plan["planId"], lambda entry: None,
                                verify={"typeChecker": "off", "lint": False, "runTests": True})
        after = {p.relative_to(project).as_posix(): p.read_bytes() for p in project.rglob("*")
                 if p.is_file() and "structured_project" not in p.parts}
        tests = next(c for c in result["verification"]["checks"] if c["name"] == "pytest")
        self.assertEqual((tests["before"], tests["new"]), (1, 0), tests)  # it ran (and failed) before and after
        failures = json.dumps(result["verification"])
        self.assertNotIn("saw a secret", failures)                       # it never saw the key
        self.assertEqual(after, before)                                  # the original is untouched
        output = Path(result["outputPath"])
        self.assertEqual((output / next(c["to"] for c in result["changes"] if c["from"] == "app.py")).read_text(),
                         "def f():\n    return 1\n")                     # the result is untouched too
        self.assertFalse(list(output.rglob("escaped.txt")))
        for escaped in self.base.rglob("escaped.txt"):                   # only inside Velora's scratch copies
            self.assertIn("verify", escaped.parts, escaped)
            self.assertNotIn("sk-very-secret", escaped.read_text())


class EditedDocsTests(TempCase):
    """I-09 / F3, decided: Update Docs leaves alone any Velora doc you edited (each doc carries a
    fingerprint of its own text) and refreshes the rest."""

    def setUp(self):
        super().setUp()
        self.project = self.base / "shop"
        write_files(self.project, {
            "pyproject.toml": "[project]\nname = 'shop'\n", "src/shop/__init__.py": "",
            "src/shop/core.py": "def total(xs):\n    return sum(xs)\n", "data/sales.csv": "a,b\n1,2\n"})
        self.work = str(self.base / "work")
        update_docs(str(self.project), offline=True, work_dir=self.work)

    def add_code(self):
        core = self.project / "src/shop/core.py"
        core.write_text(core.read_text() + "\n\ndef mean(xs):\n    return 0\n", encoding="utf-8")

    def test_edited_readme_is_kept_and_reported(self):
        readme = self.project / "README.md"
        for edit in (lambda t: t + "\n## My notes\n\nKeep this.\n",                 # added at the end
                     lambda t: t.replace("# shop", "# Shop, by me", 1)):           # changed in the middle
            edited = edit(readme.read_text(encoding="utf-8"))
            readme.write_text(edited, encoding="utf-8")
            self.add_code()
            result = update_docs(str(self.project), offline=True, work_dir=self.work)
            self.assertIn("README.md", result["kept"])
            self.assertNotIn("README.md", result["updated"])
            self.assertEqual(readme.read_text(encoding="utf-8"), edited)
            self.assertIn("docs/reference/shop.md", result["updated"])         # unedited docs still refresh

    def test_edited_reference_page_keeps_the_folder(self):
        page = self.project / "docs/reference/shop.md"
        page.write_text(page.read_text(encoding="utf-8").replace("# shop", "# shop (my notes)"), encoding="utf-8")
        self.add_code()
        result = update_docs(str(self.project), offline=True, work_dir=self.work)
        self.assertIn("docs/reference/", result["kept"])
        self.assertNotIn("`mean", page.read_text(encoding="utf-8"))

    def test_edited_data_doc_and_workflow_are_kept(self):
        data, workflow = self.project / "data/README.md", self.project / "PROJECT_WORKFLOW.md"
        data.write_text(data.read_text(encoding="utf-8") + "\nSource: the 2025 survey.\n", encoding="utf-8")
        workflow.write_text(workflow.read_text(encoding="utf-8").replace("## Overview", "## Overview (mine)"),
                            encoding="utf-8")
        self.add_code()
        result = update_docs(str(self.project), offline=True, work_dir=self.work)
        self.assertIn("data/README.md", result["kept"])
        self.assertIn("PROJECT_WORKFLOW.md", result["kept"])
        self.assertIn("Source: the 2025 survey.", data.read_text(encoding="utf-8"))

    def test_your_own_new_readme_is_never_replaced(self):
        (self.project / "README.original.md").write_text("# the first one\n", encoding="utf-8")
        mine = "# My own README, written after the restructure\n"
        (self.project / "README.md").write_text(mine, encoding="utf-8")
        result = update_docs(str(self.project), offline=True, work_dir=self.work)
        self.assertEqual((self.project / "README.md").read_text(encoding="utf-8"), mine)
        self.assertEqual((self.project / "README.original.md").read_text(encoding="utf-8"), "# the first one\n")
        self.assertIn("README.md", result["kept"])

    def test_unedited_docs_with_windows_line_endings_still_refresh(self):
        readme = self.project / "README.md"
        readme.write_bytes(readme.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))  # git autocrlf
        self.add_code()
        result = update_docs(str(self.project), offline=True, work_dir=self.work)
        self.assertNotIn("README.md", result["kept"])
        self.assertIn("docs/reference/shop.md", result["updated"])


if __name__ == "__main__":
    unittest.main()
