"""Provider-neutral gateway and event protocols for the agent model layer."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

# ── Gateway events ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class MessageDelta:
    text: str


@dataclass(frozen=True)
class StructuredOutput:
    value: dict[str, Any]


@dataclass(frozen=True)
class ToolCallProposed:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class Completed:
    provider_request_id: str | None = None


@dataclass(frozen=True)
class ReasoningSummary:
    summary: str
    duration_s: float | None = None


@dataclass(frozen=True)
class GatewayError:
    message: str
    code: str = "gateway_error"
    retryable: bool = False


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
