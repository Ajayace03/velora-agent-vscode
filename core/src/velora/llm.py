"""The single entry point the pipeline uses to call an AI model.

Holds the active provider, adds up token usage across a run, and enforces the
run's token budget: a call that would go over it is not sent (BudgetExceeded),
and the caller falls back to its no-AI path.
"""
from __future__ import annotations

import math
import os

from pydantic import BaseModel

from velora.providers.base import ModelProvider, ModelResult, ProviderError, Thinking, Usage

_provider: ModelProvider | None = None
usage = Usage()
budget_limit: int | None = None     # total tokens allowed for this run (None = no limit)
skipped: list[str] = []             # AI steps skipped to stay within the budget


class BudgetExceeded(ProviderError):
    """Sending this prompt would exceed the run's token budget."""


def estimate_tokens(text: str) -> int:
    """Rough token count (about 4 characters per token for English text and code)."""
    return math.ceil(len(text) / 4)


def configure(provider: ModelProvider | None) -> None:
    """Sets the provider used by every later call (None clears it)."""
    global _provider
    _provider = provider


OPENAI_NAMES = ("openai", "openaiCompatible", "openai-compatible")


def configure_from_env(model: str | None = None, provider: str | None = None, base_url: str | None = None) -> None:
    """Configures a provider from the environment, if it has what it needs.

    VELORA_PROVIDER picks it: "gemini" (default; GOOGLE_API_KEY, VELORA_MODEL) or
    "openaiCompatible" (VELORA_OPENAI_BASE_URL, VELORA_MODEL, and VELORA_OPENAI_API_KEY or
    OPENAI_API_KEY when the server needs a key). "offline" configures nothing."""
    provider = provider or os.getenv("VELORA_PROVIDER") or "gemini"
    model = model or os.getenv("VELORA_MODEL") or ""
    if provider == "offline":
        return
    if provider in OPENAI_NAMES:
        base_url = base_url or os.getenv("VELORA_OPENAI_BASE_URL") or ""
        if base_url and model:
            from velora.providers.openai_compat import OpenAICompatibleProvider
            api_key = os.getenv("VELORA_OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY")
            configure(OpenAICompatibleProvider(base_url, model, api_key))
        return
    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key:
        return
    from velora.providers.gemini import GeminiProvider
    configure(GeminiProvider(api_key=api_key, model=model))


def is_configured() -> bool:
    if _provider is None:
        configure_from_env()
    return _provider is not None


def describe() -> str:
    return f"{_provider.name} ({_provider.model})" if _provider else "not configured"


def reset_usage(limit: int | None = None) -> None:
    """Starts a new run: clears usage and skipped steps, and sets the token budget."""
    global usage, budget_limit, skipped
    usage = Usage()
    budget_limit = limit
    skipped = []


def remaining() -> int | None:
    return None if budget_limit is None else max(0, budget_limit - usage.total_tokens)


def complete(prompt: str, *, schema: type[BaseModel] | None = None, thinking: Thinking = "low",
             expected_output: int = 500, step: str = "AI call") -> ModelResult:
    """Calls the configured model and records its token usage.

    `expected_output` is the caller's estimate of output + thinking tokens; with the
    prompt's estimate it decides whether the call fits the remaining budget.
    """
    if not is_configured():
        raise ProviderError("No AI model is configured. Set a Google API key.")
    needed = estimate_tokens(prompt) + expected_output
    left = remaining()
    if left is not None and needed > left:
        skipped.append(f"{step}: needs about {needed} tokens, {left} left in the budget")
        raise BudgetExceeded(f"{step} skipped: it needs about {needed} tokens and only {left} are left "
                             f"of the {budget_limit}-token budget.")
    result = _provider.complete(prompt, schema=schema, thinking=thinking)
    usage.add(result.usage)
    return result
