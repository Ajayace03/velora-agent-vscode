"""Shared test helpers: import path setup and a fake model provider (no network, no key)."""
import sys
from collections.abc import Callable
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from velora.providers.base import ModelResult, Usage  # noqa: E402
from velora.verify import tools as _verify_tools  # noqa: E402

# pyright (when installed) adds ~1.5 s per checked tree. In-process tests leave it out,
# so they run the same everywhere; test_verify exercises the real command.
REAL_PYRIGHT_COMMAND = _verify_tools.pyright_command
_verify_tools.pyright_command = lambda: None


class FakeProvider:
    """Answers prompts with `responder(prompt, schema)` and records every call."""

    name = "fake"
    model = "fake-model"

    def __init__(self, responder: Callable | None = None):
        self.responder = responder or (lambda prompt, schema: "Fake AI text.")
        self.calls: list[dict] = []

    def complete(self, prompt, *, schema=None, thinking="low"):
        self.calls.append({"prompt": prompt, "schema": schema, "thinking": thinking})
        answer = self.responder(prompt, schema)
        usage = Usage(input_tokens=len(prompt) // 4, output_tokens=10, calls=1)
        if schema is not None:
            parsed = answer if isinstance(answer, schema) else schema.model_validate(answer)
            return ModelResult(text=parsed.model_dump_json(), parsed=parsed, usage=usage)
        return ModelResult(text=answer, usage=usage)


def smart_responder(prompt, schema):
    """Plausible answers for Velora's AI calls: a folder per group for the planner
    (named after the group's first module), short prose for the docs."""
    import re
    name = getattr(schema, "__name__", "")
    if name == "GroupPlan":
        folders = []
        for gid, modules in re.findall(r"^(g\d+) \| ([^|\n]+)", prompt, flags=re.M):
            first = modules.split(",")[0].strip()
            folders.append({"folder": f"feature_{first}", "groups": [gid], "reason": f"Code around {first}."})
        return {"folders": folders}
    if name == "DocsProse":
        return {"description": "AI-written description of the project.",
                "features": ["Does one thing well", "Does another thing"],
                "folder_purposes": [], "workflow_overview": "AI-written overview."}
    return "Fake AI text."


def write_files(root: Path, files: dict) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def remove_tree(path: Path) -> None:
    """shutil.rmtree that also removes read-only files (git objects on Windows), on Python 3.11+."""
    import os
    import shutil
    import stat

    def retry(func, target, _info):
        os.chmod(target, stat.S_IWRITE)
        func(target)
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)
