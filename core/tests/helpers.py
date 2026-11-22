"""Shared test helpers: import path setup and a fake model provider (no network, no key)."""
import sys
from collections.abc import Callable
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from velora.providers.base import ModelResult, Usage  # noqa: E402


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


def write_files(root: Path, files: dict) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
