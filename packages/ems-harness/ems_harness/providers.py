"""Model clients. The loop speaks OpenAI-style chat messages with native tool calls.

``OpenAICompatClient`` works with any Chat Completions endpoint that supports
function calling (OpenAI, OpenRouter, vLLM, Ollama, LM Studio). ``ScriptedClient``
replays fixed turns for tests and reproducible demos.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text exactly as the model produced it


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0


@dataclass(frozen=True)
class ModelTurn:
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage = Usage()


class ModelError(RuntimeError):
    pass


class ModelClient(Protocol):
    name: str

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelTurn: ...


@dataclass
class ScriptedClient:
    turns: Sequence[ModelTurn]
    name: str = "scripted"
    calls: int = field(default=0, init=False)

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelTurn:
        if self.calls >= len(self.turns):
            raise ModelError("script exhausted")
        turn = self.turns[self.calls]
        self.calls += 1
        return turn


@dataclass
class OpenAICompatClient:
    model: str
    base_url: str = "https://api.openai.com/v1"
    api_key: str | None = None
    temperature: float = 0.0
    max_output_tokens: int = 2048
    timeout_s: float = 120.0
    name: str = "openai-compat"

    @classmethod
    def from_env(cls, model: str | None = None) -> OpenAICompatClient:
        chosen = model or os.environ.get("EMS_HARNESS_MODEL") or os.environ.get("AGENT_MODEL")
        if not chosen:
            raise ModelError("set --model, EMS_HARNESS_MODEL or AGENT_MODEL")
        return cls(
            model=chosen,
            base_url=os.environ.get("EMS_HARNESS_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            api_key=os.environ.get("EMS_HARNESS_API_KEY") or os.environ.get("OPENAI_API_KEY"),
        )

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelTurn:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "temperature": self.temperature,
            "max_completion_tokens": self.max_output_tokens,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as http:
                response = await http.post(f"{self.base_url}/chat/completions", json=body, headers=headers)
                response.raise_for_status()
                data = response.json()
        except httpx.HTTPStatusError as exc:
            raise ModelError(f"HTTP {exc.response.status_code}: {exc.response.text[:300]}") from exc
        except httpx.HTTPError as exc:
            raise ModelError(f"transport error: {exc}") from exc
        except ValueError as exc:
            raise ModelError(f"invalid JSON response: {exc}") from exc

        try:
            message = data["choices"][0]["message"]
            text = message.get("content") or ""
            if not isinstance(text, str):
                raise TypeError("message content must be a string")
            calls = tuple(
                ToolCall(c["id"], c["function"]["name"], c["function"].get("arguments") or "{}")
                for c in message.get("tool_calls") or []
            )
            usage = data.get("usage") or {}
            cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
            prompt_tokens = int(usage.get("prompt_tokens") or 0)
            completion_tokens = int(usage.get("completion_tokens") or 0)
        except (AttributeError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise ModelError(f"malformed completion payload: {exc}") from exc
        return ModelTurn(
            text=text,
            tool_calls=calls,
            usage=Usage(prompt_tokens, completion_tokens, cached),
        )
