"""Google Gemini provider (google-genai SDK)."""
from __future__ import annotations

import time
from collections.abc import Callable

from google.genai import errors, types
from pydantic import BaseModel, ValidationError

from velora.providers.base import ModelResult, ProviderError, Thinking, Usage

DEFAULT_MODEL = "gemini-4-hydrogen"
_THINKING_LEVELS = {"minimal": "MINIMAL", "low": "LOW", "medium": "MEDIUM", "high": "HIGH"}
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


def _usage(response) -> Usage:
    meta = getattr(response, "usage_metadata", None)
    return Usage(
        input_tokens=getattr(meta, "prompt_token_count", None) or 0,
        output_tokens=getattr(meta, "candidates_token_count", None) or 0,
        thinking_tokens=getattr(meta, "thoughts_token_count", None) or 0,
        calls=1,
    )


def _friendly(error: errors.APIError, model: str) -> str:
    code = getattr(error, "code", None)
    if code in (401, 403):
        return "Gemini rejected the API key. Run \"Velora: Set Google API Key\" and check the key in Google AI Studio."
    if code == 404:
        return f"The Gemini model \"{model}\" was not found. Choose another model in Velora's settings."
    if code == 429:
        return "Gemini's rate limit or quota was reached. Wait a minute and try again, or check your plan in Google AI Studio."
    return f"Gemini request failed ({code}): {getattr(error, 'message', None) or error}"


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str | None = None, model: str = DEFAULT_MODEL, *, client=None,
                 max_retries: int = 3, sleep: Callable[[float], None] = time.sleep):
        if client is None:
            if not api_key:
                raise ProviderError("No Google API key is set.")
            from google import genai
            client = genai.Client(api_key=api_key)
        self.client = client
        self.model = model or DEFAULT_MODEL
        self.max_retries = max_retries
        self._sleep = sleep
        self._use_thinking = True  # Switched off if the chosen model rejects thinking settings.

    def build_config(self, schema: type[BaseModel] | None, thinking: Thinking) -> types.GenerateContentConfig:
        """Request settings. No `temperature`: newer Gemini models no longer accept it."""
        kwargs = {}
        if self._use_thinking:
            kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_level=types.ThinkingLevel[_THINKING_LEVELS[thinking]])
        if schema is not None:
            kwargs["response_mime_type"] = "application/json"
            kwargs["response_schema"] = schema
        return types.GenerateContentConfig(**kwargs)

    def complete(self, prompt: str, *, schema: type[BaseModel] | None = None,
                 thinking: Thinking = "low") -> ModelResult:
        total = Usage()
        api_attempt = 0
        format_retries = 1  # One more try if the answer does not match the schema.
        while True:
            try:
                response = self.client.models.generate_content(
                    model=self.model, contents=prompt, config=self.build_config(schema, thinking))
            except errors.APIError as error:
                message = str(getattr(error, "message", "") or error).lower()
                if error.code == 400 and self._use_thinking and "thinking" in message:
                    self._use_thinking = False  # Older model without thinking levels.
                    continue
                if error.code in _RETRYABLE_STATUS and api_attempt < self.max_retries:
                    self._sleep(2 ** api_attempt)
                    api_attempt += 1
                    continue
                raise ProviderError(_friendly(error, self.model)) from error

            total.add(_usage(response))
            text = response.text or ""
            if schema is None:
                if text.strip():
                    return ModelResult(text=text, usage=total)
            else:
                parsed = response.parsed if isinstance(response.parsed, schema) else None
                if parsed is None and text:
                    try:
                        parsed = schema.model_validate_json(text)
                    except ValidationError:
                        parsed = None
                if parsed is not None:
                    return ModelResult(text=text, parsed=parsed, usage=total)

            if format_retries == 0:
                raise ProviderError("The AI's answer was empty or not in the expected format.")
            format_retries -= 1
