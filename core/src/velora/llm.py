"""The single entry point the pipeline uses to call an AI model.

Holds the active provider and adds up token usage across a run.
"""
from __future__ import annotations

import os

from pydantic import BaseModel

from velora.providers.base import ModelProvider, ModelResult, ProviderError, Thinking, Usage

_provider: ModelProvider | None = None
usage = Usage()


def configure(provider: ModelProvider | None) -> None:
    """Sets the provider used by every later call (None clears it)."""
    global _provider
    _provider = provider


def configure_from_env(model: str | None = None) -> None:
    """Configures the Gemini provider from GOOGLE_API_KEY (and VELORA_MODEL), if a key is set."""
    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key:
        return
    from velora.providers.gemini import GeminiProvider
    configure(GeminiProvider(api_key=api_key, model=model or os.getenv("VELORA_MODEL") or ""))


def is_configured() -> bool:
    if _provider is None:
        configure_from_env()
    return _provider is not None


def describe() -> str:
    return f"{_provider.name} ({_provider.model})" if _provider else "not configured"


def reset_usage() -> None:
    global usage
    usage = Usage()


def complete(prompt: str, *, schema: type[BaseModel] | None = None, thinking: Thinking = "low") -> ModelResult:
    """Calls the configured model and records its token usage."""
    if not is_configured():
        raise ProviderError("No AI model is configured. Set a Google API key.")
    result = _provider.complete(prompt, schema=schema, thinking=thinking)
    usage.add(result.usage)
    return result
