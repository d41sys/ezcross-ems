"""OpenAI Responses API adapter.

Uses the provider's structured-output/tool-call response contract through
httpx. Provider JSON parsing stays inside this file. Adds provider-specific
auth, request formatting, streaming, tool-call decoding, and usage normalization.
"""

from __future__ import annotations

import json
import logging
import math
import time
from typing import Any
from urllib.parse import urlparse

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

_ALLOWED_URL_SCHEMES = frozenset({"http", "https"})
MAX_TIMEOUT_SECONDS = 300.0
MAX_CONNECT_TIMEOUT_SECONDS = 10.0
MAX_RESPONSE_BYTES = 10 * 1024 * 1024  # 10 MiB
MAX_COMPLETION_TOKENS = 128_000
MAX_TOOL_CALLS = 64


def _has_control_chars(value: str) -> bool:
    return any(ch in value for ch in ("\r", "\n", "\x00"))


def _validate_base_url(raw_url: str) -> str:
    if _has_control_chars(raw_url):
        raise ValueError("OPENAI_BASE_URL must be a valid HTTP(S) URL")
    url = raw_url.strip()
    if not url:
        raise ValueError("OPENAI_BASE_URL must be a valid HTTP(S) URL")
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_URL_SCHEMES or not parsed.netloc:
        raise ValueError(
            "OPENAI_BASE_URL must use http or https scheme with a valid host"
        )
    return url.rstrip("/")


def _validate_timeout(raw_timeout: float) -> httpx.Timeout:
    if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)):
        raise ValueError("AGENT_TIMEOUT_SECONDS must be a finite positive number")
    timeout_s = float(raw_timeout)
    if not math.isfinite(timeout_s) or timeout_s <= 0.0:
        raise ValueError("AGENT_TIMEOUT_SECONDS must be a finite positive number")
    if timeout_s > MAX_TIMEOUT_SECONDS:
        raise ValueError(
            f"AGENT_TIMEOUT_SECONDS must not exceed {MAX_TIMEOUT_SECONDS} seconds"
        )
    return httpx.Timeout(
        timeout_s,
        connect=min(timeout_s, MAX_CONNECT_TIMEOUT_SECONDS),
    )


def _validate_request(request: GatewayRequest) -> None:
    if (
        isinstance(request.max_tokens, bool)
        or not isinstance(request.max_tokens, int)
        or request.max_tokens < 1
        or request.max_tokens > MAX_COMPLETION_TOKENS
    ):
        raise ValueError(
            f"max_tokens must be an integer between 1 and {MAX_COMPLETION_TOKENS}"
        )
    if isinstance(request.temperature, bool) or not isinstance(
        request.temperature, (int, float)
    ):
        raise ValueError("temperature must be a finite number between 0.0 and 2.0")
    temperature = float(request.temperature)
    if not math.isfinite(temperature) or temperature < 0.0 or temperature > 2.0:
        raise ValueError("temperature must be a finite number between 0.0 and 2.0")
    if not isinstance(request.messages, list) or not request.messages:
        raise ValueError("messages must be a non-empty list")
    for message in request.messages:
        if not isinstance(message, dict):
            raise ValueError("each message must be a dictionary")


def _parse_non_negative_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _parse_tool_arguments(raw_args: object) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return dict(raw_args)
    if not isinstance(raw_args, str):
        return {}
    try:
        decoded: object = json.loads(raw_args)
    except json.JSONDecodeError:
        return {}
    return decoded if isinstance(decoded, dict) else {}


class OpenAIResponsesAdapter(AgentModelAdapter):
    """Production adapter using the OpenAI Responses API."""

    def __init__(self) -> None:
        self._validate_config()

    def _validate_config(self) -> None:
        if settings.AGENT_PROVIDER != "openai":
            return
        raw_api_key = settings.OPENAI_API_KEY or ""
        if _has_control_chars(raw_api_key):
            raise ValueError("OPENAI_API_KEY must not contain control characters")
        api_key = raw_api_key.strip()
        if not api_key:
            raise ValueError("AGENT_PROVIDER=openai requires OPENAI_API_KEY to be set")
        raw_model = settings.AGENT_MODEL or ""
        if _has_control_chars(raw_model):
            raise ValueError("AGENT_MODEL must not contain control characters")
        model = raw_model.strip()
        if not model:
            raise ValueError("AGENT_PROVIDER=openai requires AGENT_MODEL to be set")
        _validate_base_url(settings.OPENAI_BASE_URL)
        _validate_timeout(settings.AGENT_TIMEOUT_SECONDS)

    def _build_headers(self) -> dict[str, str]:
        raw_api_key = settings.OPENAI_API_KEY or ""
        api_key = raw_api_key.strip()
        if not api_key or _has_control_chars(raw_api_key):
            raise ValueError("OPENAI_API_KEY must be a valid non-empty key")
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    def _parse_response_events(
        self, data: dict[str, Any], duration_s: float
    ) -> list[GatewayEvent]:
        events: list[GatewayEvent] = []

        # Responses-style `output[]` reasoning summaries (sanitised by the provider), if any
        output_items = data.get("output")
        if isinstance(output_items, list):
            for item in output_items:
                if isinstance(item, dict) and item.get("type") == "reasoning":
                    summaries = item.get("summary")
                    if isinstance(summaries, list):
                        parts = [
                            text
                            for entry in summaries
                            if isinstance(entry, dict)
                            and isinstance((text := entry.get("text")), str)
                            and text
                        ]
                        summary_text = " ".join(parts).strip()
                        if summary_text:
                            events.append(
                                ReasoningSummary(
                                    summary=summary_text,
                                    duration_s=duration_s,
                                )
                            )

        # Parse choice and message safely
        choices = data.get("choices")
        first_choice: dict[str, Any] = (
            choices[0]
            if isinstance(choices, list) and choices and isinstance(choices[0], dict)
            else {}
        )
        raw_message = first_choice.get("message")
        message: dict[str, Any] = raw_message if isinstance(raw_message, dict) else {}

        # Raw `reasoning_content` is hidden chain-of-thought and is never surfaced.

        # Content text
        content = message.get("content")
        if isinstance(content, str) and content:
            events.append(MessageDelta(text=content))

        # Tool calls (bounded to avoid unbounded fan-out from malformed responses)
        raw_tool_calls = message.get("tool_calls")
        if isinstance(raw_tool_calls, list):
            for tc in raw_tool_calls[:MAX_TOOL_CALLS]:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function")
                if not isinstance(fn, dict):
                    continue
                name = fn.get("name")
                if not isinstance(name, str) or not name.strip():
                    continue
                raw_call_id = tc.get("id")
                call_id = raw_call_id if isinstance(raw_call_id, str) else ""
                args = _parse_tool_arguments(fn.get("arguments", "{}"))
                events.append(
                    ToolCallProposed(
                        call_id=call_id,
                        name=name,
                        arguments=args,
                    )
                )

        # Usage
        raw_usage = data.get("usage")
        usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
        events.append(
            Usage(
                input_tokens=_parse_non_negative_int(usage.get("prompt_tokens")),
                output_tokens=_parse_non_negative_int(usage.get("completion_tokens")),
            )
        )

        # Completion
        raw_request_id = data.get("id")
        provider_request_id = (
            raw_request_id if isinstance(raw_request_id, str) else None
        )
        events.append(Completed(provider_request_id=provider_request_id))
        return events

    async def stream(self, request: GatewayRequest) -> list[GatewayEvent]:
        _validate_request(request)
        headers = self._build_headers()
        base_url = _validate_base_url(settings.OPENAI_BASE_URL)
        timeout = _validate_timeout(settings.AGENT_TIMEOUT_SECONDS)

        raw_model = settings.AGENT_MODEL or ""
        model = raw_model.strip()
        if not model or _has_control_chars(raw_model):
            raise ValueError("AGENT_MODEL must be a valid non-empty model identifier")

        body: dict[str, Any] = {
            "model": model,
            "messages": request.messages,
            "max_tokens": request.max_tokens,
            "temperature": float(request.temperature),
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
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{base_url}/chat/completions",
                    headers=headers,
                    json=body,
                )
                resp.raise_for_status()
                if len(resp.content) > MAX_RESPONSE_BYTES:
                    raise RuntimeError(
                        "OpenAI response payload exceeds maximum allowed size"
                    )
                try:
                    raw_data: object = resp.json()
                except (ValueError, json.JSONDecodeError) as exc:
                    raise RuntimeError("OpenAI returned invalid JSON payload") from exc
            duration_s = round(time.monotonic() - start_time, 3)

            if not isinstance(raw_data, dict):
                raise RuntimeError("OpenAI returned unexpected response structure")

            return self._parse_response_events(raw_data, duration_s)

        except httpx.HTTPStatusError as exc:
            logger.error("OpenAI API error: %s", exc.response.status_code)
            raise RuntimeError(f"OpenAI API error: {exc.response.status_code}") from exc
        except httpx.TimeoutException as exc:
            logger.error("OpenAI request timed out: %s", type(exc).__name__)
            raise RuntimeError("OpenAI request timed out") from exc
        except httpx.RequestError as exc:
            logger.error("OpenAI transport error: %s", type(exc).__name__)
            raise RuntimeError(f"OpenAI transport error: {type(exc).__name__}") from exc
