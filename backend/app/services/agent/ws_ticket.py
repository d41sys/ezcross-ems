"""Single-use WebSocket tickets for ezc-server (Redis-backed, TTL 60s)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import re
import secrets
import time
from dataclasses import dataclass

from app.core.cache import get_redis
from app.core.security import create_access_token

logger = logging.getLogger(__name__)

TICKET_TTL_SECONDS = 60
MAX_TICKET_TTL_SECONDS = 300
MAX_TICKETS_PER_USER_WINDOW = 30
_KEY_PREFIX = "agent:ws-ticket:"
_USER_QUOTA_PREFIX = "agent:ws-ticket-quota:"
_TICKET_RE = re.compile(r"^[A-Za-z0-9_-]{32,256}$")
_MAX_EMAIL_LENGTH = 320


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

    def __post_init__(self) -> None:
        _validate_user_id(self.user_id, code="ticket_corrupt")
        _validate_email(self.email, code="ticket_corrupt")
        if not isinstance(self.access_token, str) or not self.access_token.strip():
            raise WsTicketError("Invalid access token", code="ticket_corrupt")


def _key(ticket: str) -> str:
    return f"{_KEY_PREFIX}{ticket}"


def _quota_key(user_id: int) -> str:
    return f"{_USER_QUOTA_PREFIX}{user_id}"


def _hash_ticket(ticket: str) -> str:
    return hashlib.sha256(ticket.encode("ascii")).hexdigest()


def _validate_user_id(user_id: object, *, code: str) -> int:
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise WsTicketError("Invalid user_id", code=code)
    return user_id


def _validate_email(email: object, *, code: str) -> str:
    if not isinstance(email, str):
        raise WsTicketError("Invalid email", code=code)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in email):
        raise WsTicketError("Invalid email", code=code)
    normalized = email.strip()
    if not normalized or len(normalized) > _MAX_EMAIL_LENGTH:
        raise WsTicketError("Invalid email", code=code)
    return normalized


def _validate_ttl(ttl_seconds: object) -> int:
    if (
        isinstance(ttl_seconds, bool)
        or not isinstance(ttl_seconds, int)
        or ttl_seconds <= 0
        or ttl_seconds > MAX_TICKET_TTL_SECONDS
    ):
        raise WsTicketError("Invalid ticket TTL", code="ticket_invalid_ttl")
    return ttl_seconds


async def issue_ws_ticket(
    *, user_id: int, email: str, ttl_seconds: int = TICKET_TTL_SECONDS
) -> str:
    """Store a single-use ticket in Redis and return its opaque value."""
    valid_user_id = _validate_user_id(user_id, code="ticket_invalid_subject")
    normalized_email = _validate_email(email, code="ticket_invalid_subject")
    valid_ttl = _validate_ttl(ttl_seconds)

    redis = await get_redis()

    # Bound per-user pending ticket volume to prevent Redis memory exhaustion.
    qkey = _quota_key(valid_user_id)
    issued_count = int(await redis.incr(qkey))
    if issued_count == 1 or int(await redis.ttl(qkey)) == -1:
        await redis.expire(qkey, valid_ttl)
    if issued_count > MAX_TICKETS_PER_USER_WINDOW:
        raise WsTicketError("Too many pending tickets", code="ticket_rate_limited")

    expires_at = time.time() + valid_ttl
    for _ in range(2):
        ticket = secrets.token_urlsafe(32)
        payload = json.dumps(
            {
                "user_id": valid_user_id,
                "email": normalized_email,
                "ticket_hash": _hash_ticket(ticket),
                "exp": expires_at,
            }
        )
        ok = await redis.set(_key(ticket), payload, ex=valid_ttl, nx=True)
        if ok:
            return ticket
    raise WsTicketError("Could not allocate ticket", code="ticket_issue_failed")


async def redeem_ws_ticket(
    ticket: str, *, expected_user_id: int | None = None
) -> RedeemedTicket:
    """Atomically consume a ticket and mint a fresh access token for the user."""
    if expected_user_id is not None:
        _validate_user_id(expected_user_id, code="ticket_invalid_subject")
    if not isinstance(ticket, str) or not _TICKET_RE.fullmatch(ticket):
        raise WsTicketError("Invalid ticket", code="ticket_invalid")

    redis = await get_redis()
    key = _key(ticket)
    # GETDEL is atomic on Redis ≥ 6.2 (our redis:7 image).
    raw = await redis.getdel(key)
    if raw is None:
        raise WsTicketError("Ticket unknown or already used", code="ticket_invalid")

    try:
        data = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("Corrupt ws-ticket payload: %s", type(exc).__name__)
        raise WsTicketError("Corrupt ticket payload", code="ticket_corrupt") from exc

    if not isinstance(data, dict):
        logger.warning("Corrupt ws-ticket payload: non-object JSON")
        raise WsTicketError("Corrupt ticket payload", code="ticket_corrupt")

    try:
        user_id = _validate_user_id(data.get("user_id"), code="ticket_corrupt")
        email = _validate_email(data.get("email"), code="ticket_corrupt")
    except WsTicketError:
        logger.warning("Corrupt ws-ticket payload: invalid subject fields")
        raise

    stored_hash = data.get("ticket_hash")
    if (
        not isinstance(stored_hash, str)
        or not stored_hash.isascii()
        or not hmac.compare_digest(stored_hash, _hash_ticket(ticket))
    ):
        logger.warning("Corrupt ws-ticket payload: ticket hash mismatch")
        raise WsTicketError("Corrupt ticket payload", code="ticket_corrupt")

    raw_exp = data.get("exp")
    if isinstance(raw_exp, bool) or not isinstance(raw_exp, (int, float)):
        logger.warning("Corrupt ws-ticket payload: invalid expiry")
        raise WsTicketError("Corrupt ticket payload", code="ticket_corrupt")
    try:
        exp = float(raw_exp)
    except OverflowError as exc:
        logger.warning("Corrupt ws-ticket payload: expiry overflow")
        raise WsTicketError("Corrupt ticket payload", code="ticket_corrupt") from exc
    if not math.isfinite(exp):
        logger.warning("Corrupt ws-ticket payload: invalid expiry")
        raise WsTicketError("Corrupt ticket payload", code="ticket_corrupt")
    if time.time() > exp:
        raise WsTicketError("Ticket expired", code="ticket_expired")

    if expected_user_id is not None and user_id != expected_user_id:
        raise WsTicketError("Ticket user mismatch", code="ticket_subject_mismatch")

    access_token = create_access_token(user_id)
    return RedeemedTicket(user_id=user_id, email=email, access_token=access_token)
