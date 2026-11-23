"""OpenAI-compatible chat completions provider (OpenAI, Ollama, LM Studio, vLLM, OpenRouter, ...).

Uses only the standard library (one HTTPS POST per call). Structured output is asked
for with `response_format: json_schema`; servers that ignore it still get the schema in
the prompt, and the answer is validated with Pydantic either way.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable

from pydantic import BaseModel, ValidationError

from velora.providers.base import ModelResult, ProviderError, Thinking, Usage

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_JSON_BLOCK = re.compile(r"\{.*\}", re.S)


def extract_json(text: str, schema: type[BaseModel]) -> BaseModel | None:
    """Parses a model's answer into `schema`, tolerating code fences or prose around the JSON."""
    for candidate in (text, *(m.group(0) for m in [_JSON_BLOCK.search(text or "")] if m)):
        try:
            return schema.model_validate_json(candidate.strip().removeprefix("```json").strip("`").strip())
        except (ValidationError, ValueError):
            continue
    return None


def schema_instructions(schema: type[BaseModel]) -> str:
    return ("\n\nAnswer with only a JSON object (no prose, no code fences) matching this JSON schema:\n"
            + json.dumps(schema.model_json_schema(), separators=(",", ":")))


class OpenAICompatibleProvider:
    name = "openai-compatible"

    def __init__(self, base_url: str, model: str, api_key: str | None = None, *, timeout: float = 120,
                 max_retries: int = 3, sleep: Callable[[float], None] = time.sleep,
                 opener: Callable | None = None):
        if not base_url:
            raise ProviderError("No base URL is set for the OpenAI-compatible provider.")
        if not model:
            raise ProviderError("No model is set for the OpenAI-compatible provider.")
        if not base_url.startswith(("http://", "https://")):
            raise ProviderError(f"The base URL must start with http:// or https:// (got {base_url!r}).")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key or ""
        self.timeout = timeout
        self.max_retries = max_retries
        self._sleep = sleep
        self._open = opener or urllib.request.urlopen
        self._use_schema = True   # switched off if the server rejects response_format

    def _post(self, body: dict) -> dict:
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions", data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json",
                     **({"Authorization": f"Bearer {self.api_key}"} if self.api_key else {})})
        with self._open(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def _body(self, prompt: str, schema: type[BaseModel] | None) -> dict:
        body = {"model": self.model, "messages": [{"role": "user", "content": prompt}]}
        if schema is not None:
            body["messages"][0]["content"] = prompt + schema_instructions(schema)
            if self._use_schema:
                body["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": schema.__name__, "schema": schema.model_json_schema()}}
        return body

    def complete(self, prompt: str, *, schema: type[BaseModel] | None = None,
                 thinking: Thinking = "low") -> ModelResult:
        total = Usage()
        attempt, format_retries = 0, 1
        while True:
            try:
                data = self._post(self._body(prompt, schema))
            except urllib.error.HTTPError as error:
                detail = error.read().decode("utf-8", "replace")[:300] if error.fp else ""
                if error.code == 400 and self._use_schema and schema is not None and "response_format" in detail:
                    self._use_schema = False   # server without structured output: schema stays in the prompt
                    continue
                if error.code in _RETRYABLE_STATUS and attempt < self.max_retries:
                    self._sleep(2 ** attempt)
                    attempt += 1
                    continue
                raise ProviderError(_friendly(error.code, detail, self)) from error
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                raise ProviderError(f"Could not reach {self.base_url}: {getattr(error, 'reason', error)}. "
                                    "Is the server running?") from error
            except json.JSONDecodeError as error:
                raise ProviderError(f"{self.base_url} did not answer with JSON.") from error

            meta = data.get("usage") or {}
            details = meta.get("completion_tokens_details") or {}
            thinking_tokens = details.get("reasoning_tokens") or 0
            total.add(Usage(input_tokens=meta.get("prompt_tokens") or 0,
                            output_tokens=max(0, (meta.get("completion_tokens") or 0) - thinking_tokens),
                            thinking_tokens=thinking_tokens, calls=1))
            choices = data.get("choices") or [{}]
            text = ((choices[0].get("message") or {}).get("content") or "").strip()
            if schema is None and text:
                return ModelResult(text=text, usage=total)
            if schema is not None:
                parsed = extract_json(text, schema)
                if parsed is not None:
                    return ModelResult(text=text, parsed=parsed, usage=total)
            if format_retries == 0:
                raise ProviderError("The AI's answer was empty or not in the expected format.")
            format_retries -= 1


def _friendly(code: int, detail: str, provider: OpenAICompatibleProvider) -> str:
    if code in (401, 403):
        return f"{provider.base_url} rejected the API key. Run \"Velora: Set OpenAI-Compatible API Key\"."
    if code == 404:
        return f"The model \"{provider.model}\" or the endpoint {provider.base_url}/chat/completions was not found."
    if code == 429:
        return "The rate limit or quota was reached. Wait a minute and try again."
    return f"The request to {provider.base_url} failed ({code}): {detail or 'no details'}"
