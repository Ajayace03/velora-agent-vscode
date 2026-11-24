"""JSON-RPC 2.0 server over stdio, used by the editor extension.

One JSON message per line. stdout carries only protocol messages: anything the
pipeline prints is forwarded as `log` notifications.

Methods:      initialize {model?}            -> {name, version, python, protocolVersion, model}
              estimate {projectPath, persona, painPoints?, useCases?, offline?} -> {plan, docs, total, aiCalls}
              plan {projectPath, persona, ..., offline?, maxTokens?} -> {planId, fileMapping, reasons, groups,
                                                        warnings, healthBefore, git, usage, ...}  (nothing written)
              apply {planId, projectPath | workDir, fileMapping?, mode: copy|git, runEntryPoints?}
                                              -> {runId, outputPath, branch?, commit?, health, rewrites,
                                                  changes, issues, usage, budget, ...}
              undo {projectPath | workDir, runId?} -> {runId, mode, detail}
              history {projectPath | workDir} -> {runs: [...]}
              run {projectPath, persona, ..., offline?, maxTokens?} -> plan + apply (copy mode) in one call
              shutdown                        -> {}
Notifications: progress {phase, status, message}, log {message}
"""
from __future__ import annotations

import io
import json
import platform
import sys
import threading
import traceback
from types import SimpleNamespace
from typing import Any, TextIO

from velora import __version__, llm
from velora.common import PERSONAS, resolve_locations
from velora.estimate import estimate_run
from velora.gitops import GitError
from velora.generate import GenerateOptions
from velora.verify import VerifyOptions
from velora.pipeline import (
    PipelineError, RunOptions, apply_plan, create_plan, list_runs, run_pipeline, split_list, undo_run,
    work_dir_for, verify_run,
)
from velora.providers.base import ProviderError

PROTOCOL_VERSION = 1

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
PIPELINE_ERROR = -32000  # data: {phase, exitCode}


class _LogWriter(io.TextIOBase):
    """Turns printed text into `log` notifications, one per line."""

    def __init__(self, server: RpcServer):
        self._server = server
        self._buffer = ""

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        self._buffer += text
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            self._server.notify("log", {"message": line})
        return len(text)

    def flush(self) -> None:
        if self._buffer:
            self._server.notify("log", {"message": self._buffer})
            self._buffer = ""


# camelCase protocol params -> RunOptions fields
_RUN_PARAMS = {
    "projectPath": "project_path", "persona": "persona", "painPoints": "pain_points",
    "useCases": "use_cases", "successMetrics": "success_metrics", "workDir": "work_dir",
    "outputDir": "output_dir", "runEntryPoints": "run_entry_points", "offline": "offline",
    "maxTokens": "max_tokens",
}


class RpcServer:
    def __init__(self, stdin: TextIO, stdout: TextIO):
        self._in = stdin
        self._out = stdout
        self._lock = threading.Lock()
        self._running = True
        self._next_id = 0
        self._deferred: list[str] = []   # client messages that arrived during a core->client request

    # --- transport -------------------------------------------------------------
    def send(self, message: dict) -> None:
        with self._lock:
            self._out.write(json.dumps(message) + "\n")
            self._out.flush()

    def notify(self, method: str, params: dict) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def _respond(self, request_id: Any, result: Any = None, error: dict | None = None) -> None:
        message = {"jsonrpc": "2.0", "id": request_id}
        if error is not None:
            message["error"] = error
        else:
            message["result"] = result
        self.send(message)

    def request_client(self, method: str, params: dict) -> dict:
        """Sends a request to the client (the extension) and waits for its answer.
        Used for the editor's models (`llm/complete`). Other client messages that
        arrive meanwhile are handled afterwards."""
        self._next_id += 1
        request_id = f"core-{self._next_id}"
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        for line in self._in:
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(message, dict) and message.get("id") == request_id and "method" not in message:
                if "error" in message:
                    raise ProviderError(str((message["error"] or {}).get("message") or "The editor's model failed."))
                return message.get("result") or {}
            self._deferred.append(line)
        raise ProviderError("The editor closed the connection.")

    # --- methods ---------------------------------------------------------------
    def _initialize(self, params: dict) -> dict:
        llm.configure(None)
        provider = params.get("provider") or None
        if provider == "editor":
            from velora.providers.editor import EditorProvider
            llm.configure(EditorProvider(self.request_client, params.get("model") or ""))
        else:
            llm.configure_from_env(model=params.get("model") or None, provider=provider,
                                   base_url=params.get("baseUrl") or None)
        return {"name": "velora", "version": __version__, "python": platform.python_version(),
                "protocolVersion": PROTOCOL_VERSION, "model": llm.describe()}

    def _emit(self, entry: dict) -> None:
        if entry.get("type") == "progress":
            self.notify("progress", {k: entry[k] for k in ("phase", "status", "message")})

    @staticmethod
    def _options(params: dict) -> RunOptions:
        unknown = set(params) - set(_RUN_PARAMS)
        if unknown:
            raise ValueError(f"unknown parameter(s): {', '.join(sorted(unknown))}")
        return RunOptions(**{_RUN_PARAMS[k]: v for k, v in params.items()})

    @staticmethod
    def _check(params: dict, allowed: set[str]) -> None:
        unknown = set(params) - allowed
        if unknown:
            raise ValueError(f"unknown parameter(s): {', '.join(sorted(unknown))}")
        if not params.get("projectPath") and not params.get("workDir"):
            raise ValueError("projectPath or workDir is required")

    def _run(self, params: dict) -> dict:
        return run_pipeline(self._options(params), self._emit)

    def _plan(self, params: dict) -> dict:
        return create_plan(self._options(params), self._emit)

    def _apply(self, params: dict) -> dict:
        self._check(params, {"planId", "projectPath", "workDir", "fileMapping", "mode", "runEntryPoints", "verify",
                             "generate"})
        mapping = params.get("fileMapping")
        if mapping is not None and not (isinstance(mapping, dict)
                                        and all(isinstance(k, str) and isinstance(v, str) for k, v in mapping.items())):
            raise ValueError("fileMapping must map paths to paths")
        return apply_plan(work_dir_for(params.get("projectPath"), params.get("workDir")), str(params.get("planId", "")),
                          self._emit, file_mapping=mapping, mode=params.get("mode", "copy"),
                          run_entry_points=params.get("runEntryPoints"),
                          verify=self._verify_options(params.get("verify")),
                          generate=self._generate_options(params.get("generate")))

    @staticmethod
    def _generate_options(value) -> GenerateOptions | None:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("generate must be an object")
        return GenerateOptions.from_dict(value)

    @staticmethod
    def _verify_options(value) -> VerifyOptions | None:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("verify must be an object")
        unknown = set(value) - {"importSmoke", "runTests", "typeChecker", "lint", "python"}
        if unknown:
            raise ValueError(f"unknown verify option(s): {', '.join(sorted(unknown))}")
        return VerifyOptions.from_dict(value)

    def _verify(self, params: dict) -> dict:
        self._check(params, {"projectPath", "workDir", "runId", "verify"})
        return verify_run(work_dir_for(params.get("projectPath"), params.get("workDir")), params.get("runId"),
                          self._verify_options(params.get("verify")))

    def _update_docs(self, params: dict) -> dict:
        self._check(params, {"projectPath", "workDir", "offline", "deep", "persona", "turnedOff"})
        from velora.docs_update import update_docs
        turned_off = params.get("turnedOff") or []
        if not isinstance(turned_off, list):
            raise ValueError("turnedOff must be a list")
        return update_docs(str(params.get("projectPath") or ""), self._emit, offline=bool(params.get("offline")),
                           deep=bool(params.get("deep")), persona=params.get("persona") or None,
                           turned_off=[str(k) for k in turned_off], work_dir=params.get("workDir"))

    def _sync(self, params: dict) -> dict:
        self._check(params, {"projectPath", "workDir", "mode", "persona", "placements", "verify", "dryRun", "offline"})
        from velora.sync import apply_sync
        placements = params.get("placements")
        if placements is not None and not (isinstance(placements, dict) and
                                           all(isinstance(v, str) for v in placements.values())):
            raise ValueError("placements must map new files to paths")
        return apply_sync(str(params.get("projectPath") or ""), self._emit, mode=params.get("mode") or "auto",
                          persona=params.get("persona") or None, placements=placements,
                          verify=self._verify_options(params.get("verify")),
                          offline=bool(params.get("offline", not llm.is_configured())),
                          dry_run=bool(params.get("dryRun")), work_dir=params.get("workDir"))

    def _undo(self, params: dict) -> dict:
        self._check(params, {"projectPath", "workDir", "runId"})
        return undo_run(work_dir_for(params.get("projectPath"), params.get("workDir")), params.get("runId"))

    def _history(self, params: dict) -> dict:
        self._check(params, {"projectPath", "workDir"})
        return {"runs": list_runs(work_dir_for(params.get("projectPath"), params.get("workDir")))}

    def _estimate(self, params: dict) -> dict:
        allowed = {"projectPath", "persona", "painPoints", "useCases", "workDir", "outputDir", "offline"}
        unknown = set(params) - allowed
        if unknown:
            raise ValueError(f"unknown parameter(s): {', '.join(sorted(unknown))}")
        if params.get("persona") not in PERSONAS:
            raise ValueError(f"persona must be one of: {', '.join(PERSONAS)}")
        project_root, work_dir, output_root = resolve_locations(SimpleNamespace(
            project_path=params.get("projectPath"), work_dir=params.get("workDir"),
            output_dir=params.get("outputDir")))
        if not project_root.is_dir():
            raise ValueError(f"project folder not found: {project_root}")
        return estimate_run(project_root, params["persona"], split_list(params.get("painPoints", "")),
                            split_list(params.get("useCases", "")), [work_dir, output_root],
                            bool(params.get("offline")))

    def _shutdown(self, params: dict) -> dict:
        self._running = False
        return {}

    # --- loop ------------------------------------------------------------------
    def handle(self, line: str) -> None:
        try:
            request = json.loads(line)
        except json.JSONDecodeError as e:
            self._respond(None, error={"code": PARSE_ERROR, "message": f"Parse error: {e}"})
            return
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or "method" not in request:
            self._respond(request.get("id") if isinstance(request, dict) else None,
                          error={"code": INVALID_REQUEST, "message": "Invalid request"})
            return

        request_id = request.get("id")
        params = request.get("params") or {}
        handler = {"initialize": self._initialize, "estimate": self._estimate, "run": self._run,
                   "plan": self._plan, "apply": self._apply, "undo": self._undo, "history": self._history,
                   "verify": self._verify, "updateDocs": self._update_docs, "sync": self._sync,
                   "shutdown": self._shutdown}.get(request["method"])
        if handler is None:
            if request_id is not None:
                self._respond(request_id, error={"code": METHOD_NOT_FOUND,
                                                 "message": f"Method not found: {request['method']}"})
            return
        try:
            result = handler(params)
            error = None
        except (TypeError, ValueError) as e:
            result, error = None, {"code": INVALID_PARAMS, "message": str(e)}
        except PipelineError as e:
            result, error = None, {"code": PIPELINE_ERROR, "message": str(e),
                                   "data": {"phase": e.phase, "exitCode": e.exit_code}}
        except (ProviderError, GitError) as e:
            result, error = None, {"code": PIPELINE_ERROR, "message": str(e), "data": {"phase": 0, "exitCode": 1}}
        except Exception as e:  # noqa: BLE001 - report anything else to the client
            traceback.print_exc()
            result, error = None, {"code": INTERNAL_ERROR, "message": f"{type(e).__name__}: {e}"}
        finally:
            sys.stdout.flush()
        if request_id is not None:
            self._respond(request_id, result, error)

    def serve(self) -> None:
        real_stdout = sys.stdout
        sys.stdout = _LogWriter(self)  # Printed output becomes log notifications.
        try:
            for line in self._in:
                if line.strip():
                    self.handle(line)
                while self._deferred and self._running:
                    self.handle(self._deferred.pop(0))
                if not self._running:
                    break
        finally:
            sys.stdout.flush()
            sys.stdout = real_stdout


def serve_stdio() -> None:
    # The protocol needs UTF-8 regardless of the console's code page.
    stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")
    stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n")
    RpcServer(stdin, stdout).serve()
