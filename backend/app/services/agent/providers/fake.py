"""Deterministic fake adapter for tests.

Consumes scripted events — the gateway returns exactly what the test provides.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.services.agent.contracts import (
    AgentModelAdapter,
    GatewayEvent,
    GatewayRequest,
)


@dataclass
class FakeAgentModelAdapter(AgentModelAdapter):
    """Returns pre-scripted events. Raises if exhausted."""

    events: list[GatewayEvent] = field(default_factory=list)
    _call_count: int = field(default=0, init=False, repr=False)

    async def stream(self, request: GatewayRequest) -> list[GatewayEvent]:
        self._call_count += 1
        return list(self.events)

    @property
    def call_count(self) -> int:
        return self._call_count
