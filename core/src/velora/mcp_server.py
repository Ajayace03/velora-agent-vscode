"""MCP server (`velora mcp`): Velora's tools for any AI agent, over stdio.

Speaks the initialize-based MCP protocol (2024-11-05 to 2025-11-25). Clients of the
stateless 2026 versions probe with `server/discover`, get "method not found" and fall
back to `initialize`, as the specification requires; older clients start there.

Host-agent mode: Velora never calls a model here. The agent's own model answers the
compact planning prompt (and may write the README prose), so a run costs Velora zero
tokens. Tools are local and deterministic; every change can be undone.
"""
from __future__ import annotations

import io
import json
import sys
import threading
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from velora import __version__, llm
from velora.common import PERSONAS
from velora.gitops import GitError
from velora.host import docs_schema, plan_with_answer, planning_request
from velora.pipeline import (
    PipelineError, RunOptions, apply_plan, create_plan, list_runs, undo_run, verify_run, work_dir_for,
)

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_LISTED_MOVES = 150

INSTRUCTIONS = """Velora restructures and documents Python projects; it never writes application code.
Workflow: velora_analyze -> (optional) answer its planningPrompt with velora_plan -> velora_apply -> check the
verification -> velora_undo if needed. Later: velora_sync places new files, velora_update_docs refreshes the docs. Planning, rewriting imports, verification and generated files are local
and cost no tokens; only you think about folder names and README prose. Prefer mode "git" in a clean git repository
(one commit on a new branch), otherwise "copy" (writes <project>/structured_project, the original is untouched)."""

_PROJECT = {"type": "string", "description": "Absolute path to the Python project folder."}
_PERSONA = {"type": "string", "enum": list(PERSONAS), "default": "Developer",
            "description": "Layout style: Developer (src layout), Data Scientist (data/, notebooks/), Researcher, Student."}
_GOALS = {"type": "string", "description": "Optional: what is wrong and what the user wants, in a sentence or two."}
_FOLDERS = {"type": "array", "description": "Your answer to velora_analyze's planningPrompt.",
            "items": {"type": "object", "required": ["folder", "groups"], "properties": {
                "folder": {"type": "string"}, "groups": {"type": "array", "items": {"type": "string"}},
                "reason": {"type": "string"}}}}

TOOLS = [
    {"name": "velora_analyze", "title": "Analyze and plan a restructure",
     "description": "Analyzes a Python project locally and plans a new layout (nothing is changed). Returns the plan "
                    "summary, health score, git state, and - when there are folder decisions to make - a compact "
                    "planningPrompt with an answerSchema: answer it with velora_plan to choose the folders yourself, "
                    "or apply this plan as is with velora_apply. Also returns docsSchema for velora_apply's docs.",
     "inputSchema": {"type": "object", "required": ["projectPath"], "additionalProperties": False,
                     "properties": {"projectPath": _PROJECT, "persona": _PERSONA, "goals": _GOALS}},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "velora_plan", "title": "Plan with your folder choices",
     "description": "Builds a plan from your answer to velora_analyze's planningPrompt (which folder each group of "
                    "modules goes in). Velora checks it with the same rules as its own AI planner; groups you leave "
                    "out or folders that break the rules fall back to the offline rules (see notes). Nothing changes yet.",
     "inputSchema": {"type": "object", "required": ["projectPath", "folders"], "additionalProperties": False,
                     "properties": {"projectPath": _PROJECT, "persona": _PERSONA, "goals": _GOALS, "folders": _FOLDERS}},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "velora_apply", "title": "Apply a plan",
     "description": "Applies a plan: moves files, rewrites imports and paths, generates pyproject.toml, CI, AGENTS.md, "
                    "MIGRATION.md and docs, then verifies the result against the original (only new problems count) "
                    "and repairs broken imports. mode 'copy' writes <project>/structured_project; mode 'git' commits "
                    "on a new branch (needs a clean working tree). Undo with velora_undo.",
     "inputSchema": {"type": "object", "required": ["projectPath", "planId"], "additionalProperties": False,
                     "properties": {
                         "projectPath": _PROJECT, "planId": {"type": "string"},
                         "mode": {"type": "string", "enum": ["copy", "git"], "default": "copy"},
                         "fileMapping": {"type": "object", "additionalProperties": {"type": "string"},
                                         "description": "Optional edited plan: every planned file -> its new path."},
                         "docs": {"type": "object", "description": "Optional README prose you wrote, matching "
                                                                    "docsSchema from velora_analyze."},
                         "runTests": {"type": "boolean", "default": False,
                                      "description": "Also run pytest before and after (executes the project's tests)."},
                         "importSmoke": {"type": "boolean", "default": False,
                                         "description": "Also import every module before and after (executes code)."}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}},
    {"name": "velora_verify", "title": "Verify a run again",
     "description": "Checks a run's result again against the original project (after edits). Read-only.",
     "inputSchema": {"type": "object", "required": ["projectPath"], "additionalProperties": False,
                     "properties": {"projectPath": _PROJECT, "runId": {"type": "string"}}},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "velora_undo", "title": "Undo a run",
     "description": "Undoes a run (the last one by default): deletes the copy-mode output folder, or switches back "
                    "to the original branch and deletes Velora's branch.",
     "inputSchema": {"type": "object", "required": ["projectPath"], "additionalProperties": False,
                     "properties": {"projectPath": _PROJECT, "runId": {"type": "string"}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False}},
    {"name": "velora_update_docs", "title": "Update the docs",
     "description": "Rebuilds Velora's docs from the code as it is now, without moving files: README.md, "
                    "PROJECT_WORKFLOW.md, docs/reference/, data/notebook/model docs and package docstrings. Only "
                    "files Velora wrote are refreshed (docs written by people are kept). Runs the docs check and "
                    "returns its problems. Pass docs (matching docsSchema) to write the README prose yourself. "
                    "Undo with velora_undo.",
     "inputSchema": {"type": "object", "required": ["projectPath"], "additionalProperties": False,
                     "properties": {"projectPath": _PROJECT,
                                    "docs": {"type": "object", "description": "Optional README prose you wrote, "
                                                                              "matching docsSchema."}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}},
    {"name": "velora_sync", "title": "Place new files",
     "description": "For a project Velora already restructured: finds new files that are out of place (loose "
                    "modules, tests, notebooks, data) and moves them into the existing layout, rewriting imports, "
                    "then verifies and repairs like velora_apply. Files already in the layout never move. Use "
                    "dryRun to see the placements first. Undo with velora_undo.",
     "inputSchema": {"type": "object", "required": ["projectPath"], "additionalProperties": False,
                     "properties": {
                         "projectPath": _PROJECT,
                         "dryRun": {"type": "boolean", "default": False, "description": "Only list the placements."},
                         "mode": {"type": "string", "enum": ["auto", "git", "inplace"], "default": "auto",
                                  "description": "auto: a commit on a new branch in a clean git repository, "
                                                 "else in place with backups."},
                         "placements": {"type": "object", "additionalProperties": {"type": "string"},
                                        "description": "Optional edited placements: new file -> destination."}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}},
    {"name": "velora_history", "title": "List runs",
     "description": "Lists Velora's runs for a project (applied, undone, failed).",
     "inputSchema": {"type": "object", "required": ["projectPath"], "additionalProperties": False,
                     "properties": {"projectPath": _PROJECT}},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
]


class ToolError(Exception):
    """A problem the calling agent can fix; returned as an isError tool result."""


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------
def _project(args: dict) -> Path:
    raw = args.get("projectPath")
    if not isinstance(raw, str) or not raw.strip():
        raise ToolError("projectPath is required.")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ToolError(f"projectPath must be an absolute path (got {raw!r}).")
    if not path.is_dir():
        raise ToolError(f"{path} is not a folder.")
    return path.resolve()


def _options(args: dict, project: Path) -> RunOptions:
    persona = args.get("persona") or "Developer"
    if persona not in PERSONAS:
        raise ToolError(f"persona must be one of: {', '.join(PERSONAS)}.")
    goals = str(args.get("goals") or "")
    return RunOptions(project_path=str(project), persona=persona, pain_points=goals, use_cases=goals,
                      work_dir=str(work_dir_for(str(project), None)), offline=True)


def _plan_summary(plan: dict) -> dict:
    moves = {src: dst for src, dst in plan["fileMapping"].items() if src != dst}
    folders: dict[str, int] = {}
    for dst in plan["fileMapping"].values():
        folder = dst.rsplit("/", 1)[0] if "/" in dst else "."
        folders[folder] = folders.get(folder, 0) + 1
    summary = {
        "planId": plan["planId"], "source": plan.get("source"), "persona": plan.get("persona"),
        "files": len(plan["fileMapping"]), "moves": len(moves), "folders": dict(sorted(folders.items())),
        "reasons": plan.get("reasons", {}), "warnings": plan.get("warnings", []), "notes": plan.get("notes", []),
        "healthBefore": (plan.get("healthBefore") or {}).get("score"), "git": plan.get("git"),
    }
    if len(moves) <= MAX_LISTED_MOVES:
        summary["moveList"] = moves
    else:
        summary["moveList"] = dict(list(sorted(moves.items()))[:MAX_LISTED_MOVES])
        summary["moveListTruncated"] = f"{len(moves) - MAX_LISTED_MOVES} more moves not listed"
    return summary


def tool_analyze(args: dict, emit) -> dict:
    project = _project(args)
    options = _options(args, project)
    plan = create_plan(options, emit)
    summary = _plan_summary(plan)
    request = planning_request(Path(options.work_dir), plan["planId"])
    summary["planningPrompt"] = request["prompt"] if request else None
    summary["answerSchema"] = request["answerSchema"] if request else None
    summary["docsSchema"] = docs_schema()
    summary["next"] = (
        "Answer planningPrompt with velora_plan (folders) to choose the layout yourself, or call velora_apply "
        f"with planId {plan['planId']} to use this plan." if request else
        f"The rules decide every folder. Call velora_apply with planId {plan['planId']}.")
    return summary


def tool_plan(args: dict, emit) -> dict:
    project = _project(args)
    if not isinstance(args.get("folders"), list):
        raise ToolError("folders must be a list of {folder, groups, reason}.")
    try:
        plan = plan_with_answer(_options(args, project), args["folders"], emit)
    except ValueError as e:
        raise ToolError(str(e)) from e
    summary = _plan_summary(plan)
    summary["next"] = f"Review the moves, then call velora_apply with planId {plan['planId']}."
    return summary


def tool_apply(args: dict, emit) -> dict:
    project = _project(args)
    plan_id = args.get("planId")
    if not isinstance(plan_id, str) or not plan_id:
        raise ToolError("planId is required (from velora_analyze or velora_plan).")
    mode = args.get("mode") or "copy"
    if mode not in ("copy", "git"):
        raise ToolError("mode must be 'copy' or 'git'.")
    mapping = args.get("fileMapping")
    if mapping is not None and not (isinstance(mapping, dict) and all(isinstance(v, str) for v in mapping.values())):
        raise ToolError("fileMapping must map each planned file to a new path.")
    docs = args.get("docs")
    if docs is not None and not isinstance(docs, dict):
        raise ToolError("docs must be an object matching docsSchema.")
    verify = {"importSmoke": bool(args.get("importSmoke")), "runTests": bool(args.get("runTests"))}
    result = apply_plan(work_dir_for(str(project), None), plan_id, emit, file_mapping=mapping, mode=mode,
                        verify=verify, docs_prose=docs)
    v = result.get("verification") or {}
    return {
        "runId": result["runId"], "mode": result["mode"], "outputPath": result["outputPath"],
        "branch": result.get("branch"), "commit": result.get("commit"), "health": result.get("health"),
        "moved": sum(1 for c in result["changes"] if c["from"] != c["to"]), "rewrites": result.get("rewrites"),
        "generated": [g["path"] for g in result.get("generated", []) if g["status"] == "created"],
        "verification": {"passed": v.get("passed"), "newErrors": v.get("newErrors", 0),
                         "newProblems": (v.get("newProblems") or [])[:20], "repairs": v.get("repairs", []),
                         "checks": {c["name"]: c["status"] for c in v.get("checks", [])}},
        "tokensUsedByVelora": (result.get("usage") or {}).get("totalTokens", 0),
        "next": "If verification failed, fix the listed problems or call velora_undo.",
    }


def tool_verify(args: dict, emit) -> dict:
    project = _project(args)
    report = verify_run(work_dir_for(str(project), None), args.get("runId"))
    return {"runId": report["runId"], "passed": report["passed"], "newErrors": report["newErrors"],
            "newProblems": report["newProblems"][:30], "checks": {c["name"]: c["status"] for c in report["checks"]}}


def tool_undo(args: dict, emit) -> dict:
    project = _project(args)
    return undo_run(work_dir_for(str(project), None), args.get("runId"))


def tool_update_docs(args: dict, emit) -> dict:
    from velora.docs_update import update_docs
    project = _project(args)
    docs = args.get("docs")
    if docs is not None and not isinstance(docs, dict):
        raise ToolError("docs must be an object matching docsSchema.")
    try:
        result = update_docs(str(project), emit, offline=True, prose=docs)
    except ValueError as e:
        raise ToolError(str(e)) from e
    return {**result, "docsSchema": docs_schema() if docs is None else None,
            "next": "Fix the docsCheck problems, or call velora_undo to restore the previous docs."}


def tool_sync(args: dict, emit) -> dict:
    from velora.sync import apply_sync
    project = _project(args)
    placements = args.get("placements")
    if placements is not None and not (isinstance(placements, dict) and all(isinstance(v, str) for v in placements.values())):
        raise ToolError("placements must map new files to paths.")
    try:
        result = apply_sync(str(project), emit, mode=args.get("mode") or "auto", placements=placements,
                            dry_run=bool(args.get("dryRun")), offline=True)
    except ValueError as e:
        raise ToolError(str(e)) from e
    v = result.get("verification") or {}
    out = {k: result.get(k) for k in ("placements", "reasons", "left", "note", "applied", "runId", "mode", "branch",
                                      "commit", "rewritten")}
    if result.get("applied"):
        out["verification"] = {"passed": v.get("passed"), "newErrors": v.get("newErrors", 0),
                               "newProblems": (v.get("newProblems") or [])[:20], "repairs": v.get("repairs", [])}
    return out


def tool_history(args: dict, emit) -> dict:
    project = _project(args)
    return {"runs": list_runs(work_dir_for(str(project), None))}


HANDLERS: dict[str, Callable[[dict, Any], dict]] = {
    "velora_analyze": tool_analyze, "velora_plan": tool_plan, "velora_apply": tool_apply,
    "velora_verify": tool_verify, "velora_undo": tool_undo, "velora_history": tool_history,
    "velora_update_docs": tool_update_docs, "velora_sync": tool_sync,
}


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------
class McpServer:
    def __init__(self, stdin: TextIO, stdout: TextIO, log: TextIO | None = None):
        self._in, self._out = stdin, stdout
        self._log = log or sys.stderr
        self._lock = threading.Lock()
        self.protocol_version = SUPPORTED_VERSIONS[0]

    def send(self, message: dict) -> None:
        with self._lock:
            self._out.write(json.dumps(message, ensure_ascii=False) + "\n")
            self._out.flush()

    def _error(self, request_id, code: int, message: str) -> None:
        self.send({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})

    def _initialize(self, params: dict) -> dict:
        requested = params.get("protocolVersion")
        self.protocol_version = requested if requested in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
        return {"protocolVersion": self.protocol_version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "velora", "title": "Velora", "version": __version__},
                "instructions": INSTRUCTIONS}

    def _call_tool(self, params: dict) -> dict:
        name = params.get("name")
        handler = HANDLERS.get(str(name))
        if handler is None:
            raise KeyError(name)
        args = params.get("arguments") or {}
        token = (params.get("_meta") or {}).get("progressToken")
        steps = {"n": 0}

        def emit(entry: dict) -> None:
            if token is not None and entry.get("type") == "progress":
                steps["n"] += 1
                self.send({"jsonrpc": "2.0", "method": "notifications/progress",
                           "params": {"progressToken": token, "progress": steps["n"],
                                      "message": str(entry.get("message", ""))}})

        real_stdout = sys.stdout
        sys.stdout = self._log      # the pipeline's prints must never reach the protocol stream
        llm.configure(None)         # host-agent mode: Velora calls no model
        try:
            result = handler(args if isinstance(args, dict) else {}, emit)
            text = json.dumps(result, ensure_ascii=False, indent=1)
            return {"content": [{"type": "text", "text": text}], "structuredContent": result}
        except (ToolError, ValueError, PipelineError, GitError) as e:
            return {"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True}
        except Exception as e:  # noqa: BLE001 - the agent sees the failure and can react
            traceback.print_exc(file=self._log)
            return {"content": [{"type": "text", "text": f"Velora failed: {type(e).__name__}: {e}"}], "isError": True}
        finally:
            sys.stdout.flush()
            sys.stdout = real_stdout

    def handle(self, line: str) -> None:
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            self._error(None, -32700, "Parse error")
            return
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            self._error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid request")
            return
        method, request_id = message.get("method"), message.get("id")
        if method is None or request_id is None:
            return   # a notification (initialized, cancelled...) or a response: nothing to answer
        params = message.get("params") or {}
        try:
            if method == "initialize":
                result = self._initialize(params)
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                result = self._call_tool(params)
            else:
                self._error(request_id, -32601, f"Method not found: {method}")
                return
        except KeyError as e:
            self._error(request_id, -32602, f"Unknown tool: {e.args[0]}")
            return
        self.send({"jsonrpc": "2.0", "id": request_id, "result": result})

    def serve(self) -> None:
        for line in self._in:
            if line.strip():
                self.handle(line)


def serve_stdio() -> None:
    stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")
    stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n")
    log = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace", line_buffering=True)
    McpServer(stdin, stdout, log).serve()
