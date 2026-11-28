"""OpenAI Responses API adapter.

Uses the provider's structured-output/tool-call response contract through
httpx. Provider JSON parsing stays inside this file. Adds provider-specific
auth, request formatting, streaming, tool-call decoding, and usage normalization.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx

from app.core.config import settings
from app.services.agent.contracts import (
    AgentModelAdapter,
    Completed,
    GatewayEvent,
    GatewayRequest,
    MessageDelta,
    ReasoningSummary,
    ToolCallProposed,
    Usage,
)

logger = logging.getLogger(__name__)


class OpenAIResponsesAdapter(AgentModelAdapter):
    """Production adapter using the OpenAI Responses API."""

    def __init__(self) -> None:
        self._validate_config()

    def _validate_config(self) -> None:
        if settings.AGENT_PROVIDER != "openai":
            return
        if not settings.OPENAI_API_KEY:
            raise ValueError("AGENT_PROVIDER=openai requires OPENAI_API_KEY to be set")
        if not settings.AGENT_MODEL:
            raise ValueError("AGENT_PROVIDER=openai requires AGENT_MODEL to be set")

    async def stream(self, request: GatewayRequest) -> list[GatewayEvent]:
        events: list[GatewayEvent] = []

        headers = {
            "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
            "Content-Type": "application/json",
        }

        body: dict[str, Any] = {
            "model": settings.AGENT_MODEL,
            "messages": request.messages,
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
        }

        # Chat Completions has no reasoning-summary parameter; sending `reasoning` there is
        # rejected. Summaries are only read when a gateway returns Responses-style `output[]`.

        if request.tools:
            body["tools"] = request.tools

        if request.response_schema:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": request.response_schema,
            }
        try:
            start_time = time.monotonic()
            async with httpx.AsyncClient(
                timeout=settings.AGENT_TIMEOUT_SECONDS,
            ) as client:
                resp = await client.post(
                    f"{settings.OPENAI_BASE_URL}/chat/completions",
                    headers=headers,
                    json=body,
                )
                resp.raise_for_status()
                data = resp.json()
            duration_s = round(time.monotonic() - start_time, 3)

            # Responses-style `output[]` reasoning summaries (sanitised by the provider), if any
            for item in data.get("output", []):
                if isinstance(item, dict) and item.get("type") == "reasoning":
                    summaries = item.get("summary", [])
                    if isinstance(summaries, list):
                        summary_text = " ".join(
                            s.get("text", "")
                            for s in summaries
                            if isinstance(s, dict) and s.get("text")
                        ).strip()
                        if summary_text:
                            events.append(
                                ReasoningSummary(
                                    summary=summary_text,
                                    duration_s=duration_s,
                                )
                            )

            # Parse choice and message
            choice = data.get("choices", [{}])[0]
            message = choice.get("message", {})

            # Raw `reasoning_content` is hidden chain-of-thought and is never surfaced.

            # Content text
            content = message.get("content")
            if content:
                events.append(MessageDelta(text=content))

            # Tool calls
            for tc in message.get("tool_calls", []):
                fn = tc.get("function", {})
                args_str = fn.get("arguments", "{}")
                try:
                    args = json.loads(args_str)
                except json.JSONDecodeError:
                    args = {}
                events.append(
                    ToolCallProposed(
                        call_id=tc.get("id", ""),
                        name=fn.get("name", ""),
                        arguments=args,
                    )
                )

            # Usage
            usage = data.get("usage", {})
            events.append(
                Usage(
                    input_tokens=usage.get("prompt_tokens", 0),
                    output_tokens=usage.get("completion_tokens", 0),
                )
            )

            # Completion
            events.append(Completed(provider_request_id=data.get("id")))

        except httpx.HTTPStatusError as exc:
            logger.error("OpenAI API error: %s", exc.response.status_code)
            raise RuntimeError(f"OpenAI API error: {exc.response.status_code}") from exc
        except httpx.RequestError as exc:
            logger.error("OpenAI transport error: %s", exc)
            raise RuntimeError(f"OpenAI transport error: {exc}") from exc

        return events
