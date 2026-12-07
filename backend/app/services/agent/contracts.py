"""Provider-neutral gateway and event protocols for the agent model layer."""

from __future__ import annotations

import copy
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

VALID_AGENT_PROFILES: frozenset[str] = frozenset(
    {"planner", "lead", "specialist", "evidence_summarizer"}
)
MAX_TEMPERATURE: float = 2.0


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _validate_non_empty_str(
    value: object, field_name: str, *, allow_control_chars: bool = True
) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a str, got {type(value).__name__}")
    if not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    if not allow_control_chars and _has_control_chars(value):
        raise ValueError(f"{field_name} must not contain control characters")
    return value


def _validate_int_bound(value: object, field_name: str, *, min_value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field_name} must be an int, got {type(value).__name__}")
    if value < min_value:
        raise ValueError(f"{field_name} must be >= {min_value}, got {value}")
    return value


def _validate_finite_float(
    value: object,
    field_name: str,
    *,
    min_value: float = 0.0,
    max_value: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field_name} must be a number, got {type(value).__name__}")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{field_name} must be finite, got {value!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    if number < min_value:
        raise ValueError(f"{field_name} must be >= {min_value}, got {number}")
    if max_value is not None and number > max_value:
        raise ValueError(f"{field_name} must be <= {max_value}, got {number}")
    return number


def _assert_finite_json_value(value: object, path: str) -> None:
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains non-finite float: {value!r}")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{path} keys must be str, got {type(key).__name__}")
            _assert_finite_json_value(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _assert_finite_json_value(item, f"{path}[{idx}]")


def _validate_and_copy_dict(value: object, field_name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{field_name} must be a dict, got {type(value).__name__}")
    _assert_finite_json_value(value, field_name)
    return copy.deepcopy(value)


# ── Gateway events ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class MessageDelta:
    text: str

    def __post_init__(self) -> None:
        if not isinstance(self.text, str):
            raise TypeError(f"text must be a str, got {type(self.text).__name__}")


@dataclass(frozen=True)
class StructuredOutput:
    value: dict[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", _validate_and_copy_dict(self.value, "value"))


@dataclass(frozen=True)
class ToolCallProposed:
    call_id: str
    name: str
    arguments: dict[str, Any]

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.call_id, "call_id", allow_control_chars=False)
        _validate_non_empty_str(self.name, "name", allow_control_chars=False)
        object.__setattr__(
            self,
            "arguments",
            _validate_and_copy_dict(self.arguments, "arguments"),
        )


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int

    def __post_init__(self) -> None:
        _validate_int_bound(self.input_tokens, "input_tokens", min_value=0)
        _validate_int_bound(self.output_tokens, "output_tokens", min_value=0)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class Completed:
    provider_request_id: str | None = None

    def __post_init__(self) -> None:
        if self.provider_request_id is not None:
            _validate_non_empty_str(
                self.provider_request_id,
                "provider_request_id",
                allow_control_chars=False,
            )


@dataclass(frozen=True)
class ReasoningSummary:
    summary: str
    duration_s: float | None = None

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.summary, "summary")
        if self.duration_s is not None:
            normalized = _validate_finite_float(
                self.duration_s, "duration_s", min_value=0.0
            )
            object.__setattr__(self, "duration_s", normalized)


@dataclass(frozen=True)
class GatewayError:
    message: str
    code: str = "gateway_error"
    retryable: bool = False

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.message, "message")
        _validate_non_empty_str(self.code, "code", allow_control_chars=False)
        if not isinstance(self.retryable, bool):
            raise TypeError(
                f"retryable must be a bool, got {type(self.retryable).__name__}"
            )


# Union of all event types
GatewayEvent = (
    MessageDelta
    | StructuredOutput
    | ToolCallProposed
    | ReasoningSummary
    | Usage
    | Completed
    | GatewayError
)


# ── Provider adapter interface ────────────────────────────────────────────────


@dataclass(frozen=True)
class GatewayRequest:
    """A provider-neutral request to the model gateway."""

    profile: str  # planner, lead, specialist, evidence_summarizer
    messages: list[dict[str, str]]
    context: dict[str, Any] = field(default_factory=dict)
    tools: list[dict[str, Any]] | None = None
    response_schema: dict[str, Any] | None = None
    max_tokens: int = 4096
    temperature: float = 0.0
    idempotency_key: str = ""

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.profile, "profile", allow_control_chars=False)
        if self.profile not in VALID_AGENT_PROFILES:
            raise ValueError(f"Unknown agent profile: {self.profile!r}")

        if not isinstance(self.messages, list) or not self.messages:
            raise ValueError("messages must be a non-empty list of message dicts")
        copied_messages: list[dict[str, str]] = []
        for idx, msg in enumerate(self.messages):
            if not isinstance(msg, dict):
                raise TypeError(
                    f"messages[{idx}] must be a dict, got {type(msg).__name__}"
                )
            if "role" not in msg or "content" not in msg:
                raise ValueError(f"messages[{idx}] must contain 'role' and 'content'")
            _validate_non_empty_str(
                msg["role"], f"messages[{idx}].role", allow_control_chars=False
            )
            if not isinstance(msg["content"], str):
                raise TypeError(
                    f"messages[{idx}].content must be a str, got "
                    f"{type(msg['content']).__name__}"
                )
            for key, val in msg.items():
                if not isinstance(key, str) or not isinstance(val, str):
                    raise TypeError(
                        f"messages[{idx}] entries must have str keys and str values"
                    )
            copied_messages.append(dict(msg))
        object.__setattr__(self, "messages", copied_messages)

        object.__setattr__(
            self, "context", _validate_and_copy_dict(self.context, "context")
        )

        if self.tools is not None:
            if not isinstance(self.tools, list):
                raise TypeError(
                    f"tools must be a list or None, got {type(self.tools).__name__}"
                )
            copied_tools = [
                _validate_and_copy_dict(tool, f"tools[{idx}]")
                for idx, tool in enumerate(self.tools)
            ]
            object.__setattr__(self, "tools", copied_tools)

        if self.response_schema is not None:
            object.__setattr__(
                self,
                "response_schema",
                _validate_and_copy_dict(self.response_schema, "response_schema"),
            )

        _validate_int_bound(self.max_tokens, "max_tokens", min_value=1)
        normalized_temp = _validate_finite_float(
            self.temperature, "temperature", min_value=0.0, max_value=MAX_TEMPERATURE
        )
        object.__setattr__(self, "temperature", normalized_temp)

        if not isinstance(self.idempotency_key, str):
            raise TypeError(
                f"idempotency_key must be a str, got {type(self.idempotency_key).__name__}"
            )
        if self.idempotency_key:
            if not self.idempotency_key.strip():
                raise ValueError(
                    "idempotency_key must not be whitespace-only when provided"
                )
            if _has_control_chars(self.idempotency_key):
                raise ValueError("idempotency_key must not contain control characters")


class AgentModelAdapter(ABC):
    """Interface that provider adapters must implement."""

    @abstractmethod
    async def stream(self, request: GatewayRequest) -> list[GatewayEvent]:
        """Send the request and return all events from the adapter.

        Providers are responsible for:
        - Authentication
        - Request formatting
        - Response streaming
        - Tool-call decoding
        - Usage normalization

        They cannot execute tools. Proposed tool calls return as events.
        """
        ...
