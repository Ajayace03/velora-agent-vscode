"""The editor's own models (VS Code's language model API, e.g. GitHub Copilot).

The core cannot call the editor directly: it sends a JSON-RPC request back to the
extension (`llm/complete`), which runs the prompt on a model the user allowed and
returns the text. Answers are validated against the schema here, like any provider.
"""
from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel

from velora.providers.base import ModelResult, ProviderError, Thinking, Usage
from velora.providers.openai_compat import extract_json, schema_instructions

Request = Callable[[str, dict], dict]   # (method, params) -> result; raises ProviderError


class EditorProvider:
    name = "editor"

    def __init__(self, request: Request, model: str = ""):
        self._request = request
        self.model = model or "editor's choice"

    def complete(self, prompt: str, *, schema: type[BaseModel] | None = None,
                 thinking: Thinking = "low") -> ModelResult:
        text_prompt = prompt + (schema_instructions(schema) if schema is not None else "")
        total = Usage()
        for _ in range(2):   # one more try if the answer is not in the expected format
            result = self._request("llm/complete", {"prompt": text_prompt, "model": self.model})
            if result.get("model"):
                self.model = str(result["model"])
            text = str(result.get("text") or "").strip()
            total.add(Usage(input_tokens=int(result.get("inputTokens") or 0),
                            output_tokens=int(result.get("outputTokens") or 0), calls=1))
            if schema is None and text:
                return ModelResult(text=text, usage=total)
            if schema is not None and (parsed := extract_json(text, schema)) is not None:
                return ModelResult(text=text, parsed=parsed, usage=total)
        raise ProviderError("The editor's model answered in an unexpected format.")
