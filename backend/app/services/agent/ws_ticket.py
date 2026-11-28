"""Single-use WebSocket tickets for ezc-server (Redis-backed, TTL 60s)."""

from __future__ import annotations

import json
import logging
import secrets
from dataclasses import dataclass

from app.core.cache import get_redis
from app.core.security import create_access_token

logger = logging.getLogger(__name__)

TICKET_TTL_SECONDS = 60
_KEY_PREFIX = "agent:ws-ticket:"


class WsTicketError(Exception):
    """Raised when a ticket cannot be issued or redeemed."""

    def __init__(self, message: str, *, code: str = "ticket_invalid") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class RedeemedTicket:
    user_id: int
    email: str
    access_token: str


def _key(ticket: str) -> str:
    return f"{_KEY_PREFIX}{ticket}"


async def issue_ws_ticket(*, user_id: int, email: str) -> str:
    """Store a single-use ticket in Redis and return its opaque value."""
    ticket = secrets.token_urlsafe(32)
    payload = json.dumps({"user_id": user_id, "email": email})
    redis = await get_redis()
    ok = await redis.set(_key(ticket), payload, ex=TICKET_TTL_SECONDS, nx=True)
    if not ok:
        # Extremely unlikely collision; try once more.
        ticket = secrets.token_urlsafe(32)
        ok = await redis.set(_key(ticket), payload, ex=TICKET_TTL_SECONDS, nx=True)
        if not ok:
            raise WsTicketError("Could not allocate ticket", code="ticket_issue_failed")
    return ticket


async def redeem_ws_ticket(ticket: str) -> RedeemedTicket:
    """Atomically consume a ticket and mint a fresh access token for the user."""
    if not ticket or len(ticket) > 256:
        raise WsTicketError("Invalid ticket", code="ticket_invalid")

    redis = await get_redis()
    key = _key(ticket)
    # GETDEL is atomic on Redis ≥ 6.2 (our redis:7 image).
    raw = await redis.getdel(key)
    if raw is None:
        raise WsTicketError("Ticket unknown or already used", code="ticket_invalid")

    try:
        data = json.loads(raw)
        user_id = int(data["user_id"])
        email = str(data["email"])
    except (TypeError, ValueError, KeyError, json.JSONDecodeError) as exc:
        logger.warning("Corrupt ws-ticket payload: %s", exc)
        raise WsTicketError("Corrupt ticket payload", code="ticket_corrupt") from exc

    access_token = create_access_token(user_id)
    return RedeemedTicket(user_id=user_id, email=email, access_token=access_token)
