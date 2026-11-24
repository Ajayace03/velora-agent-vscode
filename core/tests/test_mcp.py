"""M6: the MCP server (host-agent mode), the OpenAI-compatible and editor providers,
and core -> extension requests."""
import asyncio
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from helpers import SRC, write_files
from test_ai_planner import big_project

from velora import llm
from velora.ai_planner import GroupPlan
from velora.mcp_server import SUPPORTED_VERSIONS, TOOLS, McpServer
from velora.providers.base import ProviderError
from velora.providers.editor import EditorProvider
from velora.providers.openai_compat import OpenAICompatibleProvider, extract_json
from velora.rpc import RpcServer

CORPUS = Path(__file__).resolve().parents[2] / "corpus"


class Session:
    """An in-process MCP session: requests in, every output line checked as JSON-RPC."""

    def __init__(self):
        self.out = io.StringIO()
        self.server = McpServer(io.StringIO(), self.out, log=io.StringIO())
        self.next_id = 0

    def raw(self, line: str) -> list[dict]:
        start = self.out.tell()
        self.server.handle(line)
        self.out.seek(start)
        messages = [json.loads(line) for line in self.out.read().splitlines()]
        assert all(m.get("jsonrpc") == "2.0" for m in messages)
        return messages

    def request(self, method: str, params: dict | None = None) -> dict:
        self.next_id += 1
        messages = self.raw(json.dumps({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}))
        return next(m for m in messages if m.get("id") == self.next_id)

    def call(self, name: str, arguments: dict) -> dict:
        return self.request("tools/call", {"name": name, "arguments": arguments})["result"]


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.s = Session()

    def test_initialize_negotiates_the_version(self):
        result = self.s.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                               "clientInfo": {"name": "t", "version": "1"}})["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertEqual(result["serverInfo"]["name"], "velora")
        self.assertEqual(result["capabilities"], {"tools": {"listChanged": False}})
        self.assertIn("velora_analyze", result["instructions"])
        newer = self.s.request("initialize", {"protocolVersion": "2099-01-01"})["result"]
        self.assertEqual(newer["protocolVersion"], SUPPORTED_VERSIONS[0])

    def test_modern_probe_gets_method_not_found_so_clients_fall_back(self):
        self.assertEqual(self.s.request("server/discover")["error"]["code"], -32601)

    def test_tools_list_and_errors(self):
        tools = self.s.request("tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], [t["name"] for t in TOOLS])
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertIn("projectPath", tool["inputSchema"]["required"])
        self.assertEqual(self.s.request("ping")["result"], {})
        self.assertEqual(self.s.raw('{"jsonrpc": "2.0", "method": "notifications/initialized"}'), [])
        self.assertEqual(self.s.raw("{not json")[0]["error"]["code"], -32700)
        self.assertEqual(self.s.request("tools/call", {"name": "nope"})["error"]["code"], -32602)
        bad = self.s.call("velora_analyze", {"projectPath": "relative"})
        self.assertTrue(bad["isError"])
        self.assertIn("absolute", bad["content"][0]["text"])


class HostModeTests(unittest.TestCase):
    """The calling agent plans and writes prose; Velora spends no tokens."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        env = mock.patch.dict(os.environ, {"TMP": str(self.base), "TEMP": str(self.base), "GOOGLE_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        tempfile.tempdir = None   # work folders follow TMP, inside this test's folder
        self.addCleanup(setattr, tempfile, "tempdir", None)
        self.s = Session()

    def tearDown(self):
        llm.configure(None)
        self._tmp.cleanup()

    def test_analyze_plan_apply_undo(self):
        project = self.base / "shop"
        big_project(project, clusters=3, per_cluster=4)
        analyzed = self.s.call("velora_analyze", {"projectPath": str(project), "goals": "messy"})
        self.assertFalse(analyzed.get("isError"), analyzed["content"][0]["text"])
        a = analyzed["structuredContent"]
        self.assertTrue(a["planningPrompt"], "this project has folder decisions to make")
        self.assertNotIn("def work_", a["planningPrompt"])        # never file contents
        self.assertIn("folders", a["answerSchema"]["properties"])
        self.assertIn("description", a["docsSchema"]["properties"])
        self.assertEqual(json.loads(analyzed["content"][0]["text"])["planId"], a["planId"])  # text mirrors data

        planned = self.s.call("velora_plan", {"projectPath": str(project), "folders": [
            {"folder": "src/shop/cluster_zero", "groups": ["g1"], "reason": "First cluster."}]})["structuredContent"]
        self.assertEqual(planned["source"], "host")
        self.assertTrue(any(dst.startswith("src/shop/cluster_zero/") for dst in planned["moveList"].values()),
                        planned["moveList"])

        bad = self.s.call("velora_plan", {"projectPath": str(project), "folders": [{"groups": ["g1"]}]})
        self.assertTrue(bad["isError"])

        docs = {"description": "A shop. It sells things.", "features": ["Sells"], "folder_purposes": [],
                "workflow_overview": "Orders flow through services."}
        applied = self.s.call("velora_apply", {"projectPath": str(project), "planId": planned["planId"], "docs": docs})
        self.assertFalse(applied.get("isError"), applied["content"][0]["text"])
        r = applied["structuredContent"]
        self.assertEqual(r["tokensUsedByVelora"], 0)
        self.assertTrue(r["verification"]["passed"], r["verification"])
        out = Path(r["outputPath"])
        self.assertIn("A shop. It sells things.", (out / "README.md").read_text(encoding="utf-8"))
        self.assertIn("pyproject.toml", r["generated"])

        (out / "newmod.py").write_text("X = 1\n", encoding="utf-8")
        synced = self.s.call("velora_sync", {"projectPath": str(out), "dryRun": True})["structuredContent"]
        self.assertEqual(list(synced["placements"]), ["newmod.py"])
        self.assertFalse(synced["applied"])
        updated = self.s.call("velora_update_docs", {"projectPath": str(out), "docs": dict(
            docs, description="A shop, now documented again.")})["structuredContent"]
        self.assertIn("README.md", updated["updated"])
        self.assertEqual(updated["usage"]["calls"], 0)
        self.assertIn("now documented again", (out / "README.md").read_text(encoding="utf-8"))
        self.s.call("velora_undo", {"projectPath": str(out)})
        self.assertIn("A shop. It sells things.", (out / "README.md").read_text(encoding="utf-8"))

        bad_docs = self.s.call("velora_apply", {"projectPath": str(project), "planId": planned["planId"],
                                                "docs": {"features": "not a list"}})
        self.assertTrue(bad_docs["isError"])
        self.assertTrue(self.s.call("velora_verify", {"projectPath": str(project)})["structuredContent"]["passed"])
        history = self.s.call("velora_history", {"projectPath": str(project)})["structuredContent"]["runs"]
        self.assertEqual([run["status"] for run in history], ["applied"])
        self.s.call("velora_undo", {"projectPath": str(project)})
        self.assertFalse(out.exists())


class SdkInteropTests(unittest.TestCase):
    """The official MCP Python SDK client talks to `velora mcp` (stdio subprocess)."""

    def test_official_client(self):
        try:
            from mcp import Client, StdioServerParameters
        except ImportError:
            self.skipTest("the MCP Python SDK is not installed")

        async def session(project: Path) -> tuple:
            params = StdioServerParameters(command=sys.executable, args=["-m", "velora", "mcp"],
                                           env={"PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8",
                                                "TMP": str(project.parent), "TEMP": str(project.parent)})
            async with Client(params) as client:
                tools = await client.list_tools()
                analyzed = await client.call_tool("velora_analyze", {"projectPath": str(project)})
                return client.protocol_version, [t.name for t in tools.tools], analyzed

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "flat_scripts"
            shutil.copytree(CORPUS / "flat_scripts", project)
            version, names, analyzed = asyncio.run(session(project))
        self.assertIn(version, SUPPORTED_VERSIONS)
        self.assertEqual(names, [t["name"] for t in TOOLS])
        self.assertFalse(analyzed.is_error)
        self.assertTrue(analyzed.structured_content["planId"])


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code: int, body: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x/chat/completions", code, "err", {}, io.BytesIO(body.encode()))


class OpenAICompatibleTests(unittest.TestCase):
    def provider(self, replies):
        calls = []

        def opener(request, timeout):
            calls.append(json.loads(request.data))
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return FakeResponse(json.dumps(reply).encode())
        return OpenAICompatibleProvider("http://localhost:11434/v1/", "llama4", None, opener=opener,
                                        sleep=lambda s: None), calls

    @staticmethod
    def reply(content: str, prompt_tokens=10, completion_tokens=5):
        return {"choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}}

    def test_structured_answer_and_usage(self):
        answer = '```json\n{"folders": [{"folder": "src/a", "groups": ["g1"], "reason": "x"}]}\n```'
        provider, calls = self.provider([self.reply(answer)])
        result = provider.complete("Plan this.", schema=GroupPlan)
        self.assertEqual(result.parsed.folders[0].folder, "src/a")
        self.assertEqual((result.usage.input_tokens, result.usage.output_tokens, result.usage.calls), (10, 5, 1))
        self.assertEqual(calls[0]["model"], "llama4")
        self.assertEqual(calls[0]["response_format"]["type"], "json_schema")
        self.assertIn("JSON schema", calls[0]["messages"][0]["content"])

    def test_server_without_structured_output_and_retries(self):
        provider, calls = self.provider([http_error(400, "response_format is not supported"), http_error(503, "busy"),
                                         self.reply("not json"), self.reply('{"folders": []}')])
        result = provider.complete("Plan.", schema=GroupPlan)
        self.assertEqual(result.parsed.folders, [])
        self.assertNotIn("response_format", calls[-1])
        self.assertEqual(result.usage.calls, 2)

    def test_friendly_errors(self):
        provider, _ = self.provider([http_error(401, "bad key")])
        with self.assertRaisesRegex(ProviderError, "rejected the API key"):
            provider.complete("x")
        provider, _ = self.provider([urllib.error.URLError("connection refused")])
        with self.assertRaisesRegex(ProviderError, "Is the server running"):
            provider.complete("x")
        with self.assertRaises(ProviderError):
            OpenAICompatibleProvider("localhost:11434", "m")

    def test_configured_from_environment(self):
        env = {"VELORA_PROVIDER": "openaiCompatible", "VELORA_OPENAI_BASE_URL": "http://localhost:1234/v1",
               "VELORA_MODEL": "qwen", "VELORA_OPENAI_API_KEY": "test-key"}
        with mock.patch.dict(os.environ, env):
            llm.configure(None)
            llm.configure_from_env()
            try:
                self.assertEqual(llm.describe(), "openai-compatible (qwen)")
            finally:
                llm.configure(None)
        self.assertIsNone(extract_json("no json here", GroupPlan))


class EditorProviderTests(unittest.TestCase):
    def test_core_asks_the_extension_and_handles_other_messages_later(self):
        reply = {"jsonrpc": "2.0", "id": "core-1",
                 "result": {"text": 'Sure: {"folders": []}', "model": "copilot-gpt", "inputTokens": 7, "outputTokens": 3}}
        later = {"jsonrpc": "2.0", "id": 9, "method": "history", "params": {}}
        stdin = io.StringIO(json.dumps(later) + "\n" + json.dumps(reply) + "\n")
        stdout = io.StringIO()
        server = RpcServer(stdin, stdout)
        provider = EditorProvider(server.request_client)
        result = provider.complete("Plan.", schema=GroupPlan)
        self.assertEqual(result.parsed.folders, [])
        self.assertEqual(provider.model, "copilot-gpt")
        self.assertEqual(result.usage.total_tokens, 10)
        sent = json.loads(stdout.getvalue().splitlines()[0])
        self.assertEqual(sent["method"], "llm/complete")
        self.assertIn("JSON schema", sent["params"]["prompt"])
        self.assertEqual(len(server._deferred), 1)              # the other request waits its turn

    def test_editor_errors_become_provider_errors(self):
        error = {"jsonrpc": "2.0", "id": "core-1", "error": {"code": -32000, "message": "No language model available."}}
        server = RpcServer(io.StringIO(json.dumps(error) + "\n"), io.StringIO())
        with self.assertRaisesRegex(ProviderError, "No language model"):
            EditorProvider(server.request_client).complete("x")
        server = RpcServer(io.StringIO(""), io.StringIO())
        with self.assertRaisesRegex(ProviderError, "closed"):
            EditorProvider(server.request_client).complete("x")


if __name__ == "__main__":
    unittest.main()
