"""JSON-RPC 2.0 server over stdio, used by the editor extension.

One JSON message per line. stdout carries only protocol messages: anything the
pipeline prints is forwarded as `log` notifications.

Methods:      initialize {model?}            -> {name, version, python, protocolVersion, model}
              run {projectPath, persona, ..., offline?} -> {outputPath, issues, usage, health, warnings, ...}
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
from typing import Any, TextIO

from velora import __version__, llm
from velora.pipeline import PipelineError, RunOptions, run_pipeline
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
}


class RpcServer:
    def __init__(self, stdin: TextIO, stdout: TextIO):
        self._in = stdin
        self._out = stdout
        self._lock = threading.Lock()
        self._running = True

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

    # --- methods ---------------------------------------------------------------
    def _initialize(self, params: dict) -> dict:
        llm.configure(None)
        llm.configure_from_env(model=params.get("model") or None)
        return {"name": "velora", "version": __version__, "python": platform.python_version(),
                "protocolVersion": PROTOCOL_VERSION, "model": llm.describe()}

    def _run(self, params: dict) -> dict:
        unknown = set(params) - set(_RUN_PARAMS)
        if unknown:
            raise ValueError(f"unknown parameter(s): {', '.join(sorted(unknown))}")
        options = RunOptions(**{_RUN_PARAMS[k]: v for k, v in params.items()})

        def emit(entry: dict) -> None:
            if entry.get("type") == "progress":
                self.notify("progress", {k: entry[k] for k in ("phase", "status", "message")})

        return run_pipeline(options, emit)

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
        handler = {"initialize": self._initialize, "run": self._run, "shutdown": self._shutdown}.get(request["method"])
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
        except ProviderError as e:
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
