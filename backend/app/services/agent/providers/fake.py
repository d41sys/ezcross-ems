"""Deterministic fake adapter for tests.

Consumes scripted events — the gateway returns exactly what the test provides.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.services.agent.contracts import (
    AgentModelAdapter,
    Completed,
    GatewayError,
    GatewayEvent,
    GatewayRequest,
    MessageDelta,
    ReasoningSummary,
    StructuredOutput,
    ToolCallProposed,
    Usage,
)

_VALID_EVENT_TYPES: tuple[type[object], ...] = (
    MessageDelta,
    StructuredOutput,
    ToolCallProposed,
    ReasoningSummary,
    Usage,
    Completed,
    GatewayError,
)


@dataclass
class FakeAgentModelAdapter(AgentModelAdapter):
    """Returns pre-scripted events on each call, with optional call cap."""

    events: list[GatewayEvent] = field(default_factory=list)
    max_calls: int | None = None
    _call_count: int = field(default=0, init=False, repr=False)
    _requests: list[GatewayRequest] = field(
        default_factory=list, init=False, repr=False
    )

    def __post_init__(self) -> None:
        validated_events: list[GatewayEvent] = []
        for event in self.events:
            if not isinstance(event, _VALID_EVENT_TYPES):
                raise TypeError(
                    f"Unsupported fake gateway event type: {type(event).__name__}"
                )
            validated_events.append(event)
        self.events = validated_events

        if self.max_calls is not None and (
            isinstance(self.max_calls, bool)
            or not isinstance(self.max_calls, int)
            or self.max_calls < 1
        ):
            raise ValueError("max_calls must be a positive integer or None")

    async def stream(self, request: GatewayRequest) -> list[GatewayEvent]:
        if not isinstance(request, GatewayRequest):
            raise TypeError(f"Expected GatewayRequest, got {type(request).__name__}")
        if self.max_calls is not None and self._call_count >= self.max_calls:
            raise RuntimeError(
                f"FakeAgentModelAdapter exhausted after {self.max_calls} call(s)"
            )
        self._call_count += 1
        self._requests.append(request)
        return list(self.events)

    @property
    def call_count(self) -> int:
        return self._call_count

    @property
    def requests(self) -> tuple[GatewayRequest, ...]:
        return tuple(self._requests)
