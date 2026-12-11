"""Agent model gateway — selects a provider adapter, enforces budgets,
normalizes events, and records audit metadata without hidden reasoning.
"""

from __future__ import annotations

import copy
import logging
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

import httpx

from app.services.agent.contracts import (
    AgentModelAdapter,
    Completed,
    GatewayError,
    GatewayEvent,
    GatewayRequest,
    Usage,
)

logger = logging.getLogger(__name__)

MAX_GATEWAY_RETRIES: Final[int] = 10
DEFAULT_MAX_AUDIT_ENTRIES: Final[int] = 1000
MAX_ERROR_MESSAGE_LENGTH: Final[int] = 1000

_ADAPTER_ERRORS: Final[tuple[type[Exception], ...]] = (
    OSError,
    TimeoutError,
    RuntimeError,
    ValueError,
    httpx.HTTPError,
)


def _validate_request(request: GatewayRequest) -> GatewayRequest:
    if not isinstance(request, GatewayRequest):
        raise TypeError("request must be a GatewayRequest instance")
    if not isinstance(request.profile, str) or not request.profile.strip():
        raise ValueError("request.profile must be a non-empty string")
    if (
        isinstance(request.max_tokens, bool)
        or not isinstance(request.max_tokens, int)
        or request.max_tokens <= 0
    ):
        raise ValueError("request.max_tokens must be a positive integer")
    if (
        isinstance(request.temperature, bool)
        or not isinstance(request.temperature, (int, float))
        or not math.isfinite(request.temperature)
        or request.temperature < 0.0
    ):
        raise ValueError("request.temperature must be a finite non-negative number")

    return GatewayRequest(
        profile=request.profile,
        messages=copy.deepcopy(request.messages),
        context=copy.deepcopy(request.context),
        tools=copy.deepcopy(request.tools) if request.tools is not None else None,
        response_schema=(
            copy.deepcopy(request.response_schema)
            if request.response_schema is not None
            else None
        ),
        max_tokens=request.max_tokens,
        temperature=float(request.temperature),
        idempotency_key=request.idempotency_key,
    )


@dataclass(frozen=True)
class GatewayAuditEntry:
    provider: str
    model: str | None
    profile: str
    request_id: str | None
    latency_ms: float
    usage: Usage | None
    error: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.provider, str) or not self.provider.strip():
            raise ValueError("provider must be a non-empty string")
        if not isinstance(self.profile, str) or not self.profile.strip():
            raise ValueError("profile must be a non-empty string")
        if (
            isinstance(self.latency_ms, bool)
            or not isinstance(self.latency_ms, (int, float))
            or not math.isfinite(self.latency_ms)
            or self.latency_ms < 0.0
        ):
            raise ValueError("latency_ms must be a finite non-negative number")


@dataclass
class AgentModelGateway:
    """Dispatches requests through a registered adapter and records audit."""

    adapter: AgentModelAdapter
    provider_name: str = "fake"
    model_name: str | None = None
    max_retries: int = 2
    audit_log: list[GatewayAuditEntry] = field(default_factory=list)
    max_audit_entries: int = DEFAULT_MAX_AUDIT_ENTRIES

    def __post_init__(self) -> None:
        if not isinstance(self.provider_name, str) or not self.provider_name.strip():
            raise ValueError("provider_name must be a non-empty string")
        if (
            isinstance(self.max_retries, bool)
            or not isinstance(self.max_retries, int)
            or not 0 <= self.max_retries <= MAX_GATEWAY_RETRIES
        ):
            raise ValueError(
                f"max_retries must be an integer between 0 and {MAX_GATEWAY_RETRIES}"
            )
        if (
            isinstance(self.max_audit_entries, bool)
            or not isinstance(self.max_audit_entries, int)
            or self.max_audit_entries <= 0
        ):
            raise ValueError("max_audit_entries must be a positive integer")

    def _record_audit(self, entry: GatewayAuditEntry) -> None:
        self.audit_log.append(entry)
        overflow = len(self.audit_log) - self.max_audit_entries
        if overflow > 0:
            del self.audit_log[:overflow]

    async def stream(self, request: GatewayRequest) -> list[GatewayEvent]:
        """Forward to adapter, catch expected adapter errors, record audit."""
        safe_request = _validate_request(request)
        start = time.monotonic()
        last_error: str | None = None

        for attempt in range(self.max_retries + 1):
            try:
                events = await self.adapter.stream(safe_request)
                copied_events = list(events)
                latency = max(0.0, (time.monotonic() - start) * 1000.0)
                usage = _extract_usage(copied_events)
                provider_request_id = _extract_request_id(copied_events)

                entry = GatewayAuditEntry(
                    provider=self.provider_name,
                    model=self.model_name,
                    profile=safe_request.profile,
                    request_id=provider_request_id,
                    latency_ms=latency,
                    usage=usage,
                )
                self._record_audit(entry)
                return copied_events
            except _ADAPTER_ERRORS as exc:
                raw_msg = str(exc).strip() or type(exc).__name__
                last_error = raw_msg[:MAX_ERROR_MESSAGE_LENGTH]
                logger.warning(
                    "Gateway attempt %d failed for profile=%s (%s): %s",
                    attempt,
                    safe_request.profile,
                    type(exc).__name__,
                    last_error,
                )
                if attempt < self.max_retries:
                    continue

        latency = max(0.0, (time.monotonic() - start) * 1000.0)
        entry = GatewayAuditEntry(
            provider=self.provider_name,
            model=self.model_name,
            profile=safe_request.profile,
            request_id=None,
            latency_ms=latency,
            usage=None,
            error=last_error,
        )
        self._record_audit(entry)
        return [GatewayError(message=last_error or "Unknown error", retryable=False)]


def _extract_usage(events: Sequence[GatewayEvent]) -> Usage | None:
    for ev in events:
        if isinstance(ev, Usage):
            return ev
    return None


def _extract_request_id(events: Sequence[GatewayEvent]) -> str | None:
    for ev in events:
        if isinstance(ev, Completed):
            return ev.provider_request_id
    return None
