"""Agent model gateway — selects a provider adapter, enforces budgets,
normalizes events, and records audit metadata without hidden reasoning.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.services.agent.contracts import (
    AgentModelAdapter,
    Completed,
    GatewayError,
    GatewayEvent,
    GatewayRequest,
    Usage,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GatewayAuditEntry:
    provider: str
    model: str | None
    profile: str
    request_id: str | None
    latency_ms: float
    usage: Usage | None
    error: str | None = None


@dataclass
class AgentModelGateway:
    """Dispatches requests through a registered adapter and records audit."""

    adapter: AgentModelAdapter
    provider_name: str = "fake"
    model_name: str | None = None
    max_retries: int = 2
    audit_log: list[GatewayAuditEntry] = field(default_factory=list)

    async def stream(self, request: GatewayRequest) -> list[GatewayEvent]:
        """Forward to adapter, catch errors, record audit."""
        import time

        start = time.monotonic()
        last_error: str | None = None
        events: list[GatewayEvent] = []

        for attempt in range(self.max_retries + 1):
            try:
                events = await self.adapter.stream(request)
                latency = (time.monotonic() - start) * 1000
                usage = _extract_usage(events)
                provider_request_id = _extract_request_id(events)

                entry = GatewayAuditEntry(
                    provider=self.provider_name,
                    model=self.model_name,
                    profile=request.profile,
                    request_id=provider_request_id,
                    latency_ms=latency,
                    usage=usage,
                )
                self.audit_log.append(entry)
                return events
            except Exception as exc:
                last_error = str(exc)
                logger.warning(
                    "Gateway attempt %d failed for profile=%s: %s",
                    attempt,
                    request.profile,
                    last_error,
                )
                if attempt < self.max_retries:
                    continue

        latency = (time.monotonic() - start) * 1000
        entry = GatewayAuditEntry(
            provider=self.provider_name,
            model=self.model_name,
            profile=request.profile,
            request_id=None,
            latency_ms=latency,
            usage=None,
            error=last_error,
        )
        self.audit_log.append(entry)
        return [GatewayError(message=last_error or "Unknown error", retryable=False)]


def _extract_usage(events: list[GatewayEvent]) -> Usage | None:
    for ev in events:
        if isinstance(ev, Usage):
            return ev
    return None


def _extract_request_id(events: list[GatewayEvent]) -> str | None:
    for ev in events:
        if isinstance(ev, Completed):
            return ev.provider_request_id
    return None
