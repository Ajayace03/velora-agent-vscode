"""Talks to the JSON-RPC server as the extension does: a child process over stdio."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import SRC, write_files

HARNESS = Path(__file__).resolve().parent / "rpc_harness.py"


class RpcSession:
    def __init__(self):
        self.proc = subprocess.Popen(
            [sys.executable, str(HARNESS)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
            env={**__import__("os").environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"})
        self.next_id = 1
        self.notifications = []

    def send_raw(self, line: str):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def read_until_response(self, request_id):
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise AssertionError("server exited: " + self.proc.stderr.read())
            message = json.loads(line)  # every stdout line must be valid JSON-RPC
            self.assert_jsonrpc(message)
            if "method" in message and "id" not in message:
                self.notifications.append(message)
            elif message.get("id") == request_id:
                return message

    @staticmethod
    def assert_jsonrpc(message):
        assert message.get("jsonrpc") == "2.0", message

    def request(self, method, params=None):
        request_id = self.next_id
        self.next_id += 1
        self.send_raw(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}))
        return self.read_until_response(request_id)

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            stream.close()


class RpcTests(unittest.TestCase):
    def setUp(self):
        self.session = RpcSession()

    def tearDown(self):
        self.session.close()

    def test_initialize(self):
        result = self.session.request("initialize", {"model": "anything"})["result"]
        self.assertEqual(result["name"], "velora")
        self.assertEqual(result["protocolVersion"], 1)
        self.assertEqual(result["model"], "fake (fake-model)")

    def test_full_run_streams_progress_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            write_files(project, {"app.py": "from lib import f\n\nif __name__ == '__main__':\n    print(f())\n",
                                  "lib.py": "def f():\n    return 'ok'\n"})
            self.session.request("initialize")
            response = self.session.request("run", {
                "projectPath": str(project), "workDir": str(Path(tmp) / "work"), "persona": "Developer",
                "painPoints": "messy code, no docs", "useCases": "src layout", "runEntryPoints": True})

            self.assertNotIn("error", response, response)
            result = response["result"]
            self.assertEqual(result["issues"], [])
            # Two modules: no layout decision for the AI, so only the docs call is made.
            self.assertEqual(result["usage"]["calls"], 1)
            self.assertEqual(result["budget"]["limit"], 10000)
            self.assertLessEqual(result["budget"]["used"], result["budget"]["limit"])
            # resolve(): CI temp folders have two spellings (RUNNER~1 on Windows, /private/var on macOS)
            self.assertEqual(Path(result["outputPath"]).resolve(), (project / "structured_project").resolve())
            app = (project / "structured_project" / "src" / "proj" / "app.py").read_text(encoding="utf-8")
            self.assertIn("from proj.lib import f", app)  # src layout: src/proj/ is the package

            methods = {n["method"] for n in self.session.notifications}
            self.assertEqual(methods, {"progress", "log"})
            statuses = [(n["params"]["phase"], n["params"]["status"])
                        for n in self.session.notifications if n["method"] == "progress"]
            self.assertIn((3, "Success"), statuses)
            self.assertEqual(statuses[-1], (0, "Complete"))

        self.assertEqual(self.session.request("shutdown")["result"], {})
        self.assertEqual(self.session.proc.wait(timeout=10), 0)

    def test_plan_apply_history_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            write_files(project, {"app.py": "import lib\n", "lib.py": "", "data.csv": "a\n"})
            work = str(Path(tmp) / "work")
            self.session.request("initialize")
            plan = self.session.request("plan", {"projectPath": str(project), "workDir": work,
                                                 "persona": "Developer", "painPoints": "x", "useCases": "y",
                                                 "offline": True})["result"]
            self.assertFalse((project / "structured_project").exists())   # planning writes nothing
            self.assertFalse(plan["git"]["isRepo"])
            mapping = dict(plan["fileMapping"], **{"data.csv": "data/input/data.csv"})   # user edit
            bad_verify = self.session.request("apply", {"planId": plan["planId"], "workDir": work,
                                                        "verify": {"pyright": True}})
            self.assertEqual(bad_verify["error"]["code"], -32602)
            applied = self.session.request("apply", {"planId": plan["planId"], "workDir": work,
                                                     "fileMapping": mapping, "mode": "copy",
                                                     "verify": {"typeChecker": "off"}})["result"]
            self.assertTrue((Path(applied["outputPath"]) / "data/input/data.csv").exists())
            self.assertTrue(applied["verification"]["passed"])
            self.assertIn("imports", [c["name"] for c in applied["verification"]["checks"]])
            checked = self.session.request("verify", {"workDir": work})["result"]
            self.assertEqual(checked["runId"], applied["runId"])
            self.assertTrue(checked["passed"])
            runs = self.session.request("history", {"workDir": work})["result"]["runs"]
            self.assertEqual([r["status"] for r in runs], ["applied"])
            self.assertTrue(runs[0]["verification"]["passed"])
            undone = self.session.request("undo", {"workDir": work})["result"]
            self.assertEqual(undone["runId"], applied["runId"])
            self.assertFalse((project / "structured_project").exists())
            bad = self.session.request("apply", {"planId": "nope", "workDir": work})
            self.assertEqual(bad["error"]["code"], -32602)

    def test_sync_and_update_docs_on_a_copy_mode_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            write_files(project, {"app.py": "import lib\nimport extra\n", "lib.py": "", "extra.py": "", "other.py": ""})
            work, out_work = str(Path(tmp) / "work"), str(Path(tmp) / "out-work")
            self.session.request("initialize")
            plan = self.session.request("plan", {"projectPath": str(project), "workDir": work, "persona": "Developer",
                                                 "painPoints": "", "useCases": "", "offline": True})["result"]
            output = Path(self.session.request("apply", {"planId": plan["planId"], "workDir": work,
                                                         "verify": {"typeChecker": "off"}})["result"]["outputPath"])
            write_files(output, {"newmod.py": "X = 1\n"})
            dry = self.session.request("sync", {"projectPath": str(output), "workDir": out_work, "dryRun": True})["result"]
            self.assertEqual(list(dry["placements"]), ["newmod.py"])
            self.assertFalse(dry["applied"])
            synced = self.session.request("sync", {"projectPath": str(output), "workDir": out_work,
                                                   "verify": {"typeChecker": "off", "lint": False}})["result"]
            self.assertEqual(synced["mode"], "inplace")
            self.assertTrue((output / synced["placements"]["newmod.py"]).exists())
            docs = self.session.request("updateDocs", {"projectPath": str(output), "workDir": out_work,
                                                       "offline": True})["result"]
            self.assertIn("README.md", docs["updated"])
            runs = self.session.request("history", {"workDir": out_work})["result"]["runs"]
            self.assertEqual([r["mode"] for r in runs], ["sync", "docs"])
            self.session.request("undo", {"workDir": out_work})
            self.session.request("undo", {"workDir": out_work})
            self.assertTrue((output / "newmod.py").exists())
            bad = self.session.request("sync", {"projectPath": str(output), "workDir": out_work, "mode": "copy"})
            self.assertEqual(bad["error"]["code"], -32602)
            bad = self.session.request("updateDocs", {"projectPath": str(output), "turnedOff": "x"})
            self.assertEqual(bad["error"]["code"], -32602)

    def test_errors(self):
        self.assertEqual(self.session.request("nope")["error"]["code"], -32601)
        bad = self.session.request("run", {"projectPath": ".", "persona": "Wizard", "painPoints": "x", "useCases": "y"})
        self.assertEqual(bad["error"]["code"], -32602)
        unknown = self.session.request("run", {"surprise": 1})
        self.assertEqual(unknown["error"]["code"], -32602)
        self.session.send_raw("{not json")
        self.assertEqual(self.session.read_until_response(None)["error"]["code"], -32700)

    def test_pipeline_failure_reports_phase(self):
        self.session.request("initialize")
        missing = self.session.request("run", {"projectPath": str(Path(tempfile.gettempdir()) / "velora-missing-dir"),
                                               "persona": "Student", "painPoints": "x", "useCases": "y"})
        self.assertEqual(missing["error"]["code"], -32602)               # bad input, not a phase failure
        self.assertIn("not found", missing["error"]["message"])
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            write_files(project, {"app.py": "import lib\n", "lib.py": ""})
            plan = self.session.request("plan", {"projectPath": str(project), "workDir": str(Path(tmp) / "work"),
                                                 "persona": "Student", "painPoints": "", "useCases": "",
                                                 "offline": True})["result"]
            response = self.session.request("apply", {"planId": plan["planId"], "workDir": str(Path(tmp) / "work"),
                                                      "mode": "git"})          # not a git repository
        self.assertEqual(response["error"]["code"], -32000)
        self.assertEqual(response["error"]["data"], {"phase": 2, "exitCode": 3})


if __name__ == "__main__":
    unittest.main()
