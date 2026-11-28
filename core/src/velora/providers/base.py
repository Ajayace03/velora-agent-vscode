"""The interface every model provider implements."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import BaseModel

# How much the model may "think" before answering. Thinking tokens are billed as
# output, so Velora uses the lowest level that does the job.
Thinking = Literal["minimal", "low", "medium", "high"]


@dataclass
class Usage:
    """Token usage, as reported by the provider."""
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    calls: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.thinking_tokens

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.thinking_tokens += other.thinking_tokens
        self.calls += other.calls

    def as_dict(self) -> dict:
        return {"inputTokens": self.input_tokens, "outputTokens": self.output_tokens,
                "thinkingTokens": self.thinking_tokens, "totalTokens": self.total_tokens,
                "calls": self.calls}


@dataclass
class ModelResult:
    text: str
    parsed: BaseModel | None = None
    usage: Usage = field(default_factory=Usage)


class ProviderError(RuntimeError):
    """A model call failed; the message is safe to show to the user."""


class ModelProvider(Protocol):
    name: str
    model: str

    def complete(self, prompt: str, *, schema: type[BaseModel] | None = None,
                 thinking: Thinking = "low") -> ModelResult:
        """Sends one prompt. With a schema, the result's `parsed` is an instance of it."""
        ...
