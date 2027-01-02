"""Service layer for Personal Access Tokens and signed Outbound Webhooks."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.outbound import AsyncCheckedTransport
from app.core.security import PAT_PREFIX, hash_pat_token
from app.models.integration import (
    PersonalAccessToken,
    WebhookDelivery,
    WebhookSubscription,
)
from app.models.workspace import WorkspaceMember
from app.schemas.integrations import ALLOWED_PAT_SCOPES, ALLOWED_WEBHOOK_EVENTS

MAX_WEBHOOK_URL_LENGTH: Final[int] = 500
MAX_ERROR_MESSAGE_LENGTH: Final[int] = 500
DEFAULT_DELIVERY_TIMEOUT_SECONDS: Final[float] = 10.0

_METADATA_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "169.254.169.254",
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
        "100.100.100.200",
        "fd00:ec2::254",
    }
)

_PRIVATE_HOST_SUFFIXES: Final[tuple[str, ...]] = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
)


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def generate_pat() -> tuple[str, str, str]:
    """Generate a raw PAT, display prefix, and SHA-256 hex digest.

    Returns ``(raw_token, token_prefix, token_hash)``.
    The raw token has format ``ezc_pat_<48 hex chars>`` (192 bits of entropy).
    """
    raw_token = f"{PAT_PREFIX}{secrets.token_hex(24)}"
    token_prefix = raw_token[:12]
    token_hash = hash_pat_token(raw_token)
    return raw_token, token_prefix, token_hash


def mask_signing_secret(secret: str) -> str:
    """Return a masked preview of a webhook signing secret."""
    if len(secret) < 8:
        return "••••"
    return f"••••{secret[-4:]}"


def sign_webhook_payload(secret: str, timestamp: str, body_bytes: bytes) -> str:
    """Compute hex-encoded HMAC-SHA256 over ``f"{timestamp}." + body_bytes``."""
    if not secret:
        raise ValueError("Webhook signing secret must not be empty")
    if not timestamp:
        raise ValueError("Webhook timestamp must not be empty")
    signing_input = f"{timestamp}.".encode() + body_bytes
    return hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).hexdigest()


def verify_webhook_signature(
    secret: str,
    timestamp: str,
    body_bytes: bytes,
    signature: str,
) -> bool:
    """Verify an HMAC-SHA256 webhook signature in constant time.

    Accepts either a bare hex digest or a ``sha256=<hex>`` header value.
    """
    if not secret or not timestamp or not signature:
        return False
    provided = signature.strip()
    if provided.startswith("sha256="):
        provided = provided[len("sha256=") :]
    if not provided:
        return False
    expected = sign_webhook_payload(secret, timestamp, body_bytes)
    return hmac.compare_digest(expected, provided)


def _parse_ip_literal(
    host: str,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    stripped = host.strip("[]")
    try:
        return ipaddress.ip_address(stripped)
    except ValueError:
        return None


def _is_obfuscated_ip(host: str) -> bool:
    """Detect decimal/hex/octal single-integer or non-canonical IPv4 literals."""
    if host.isdigit():
        return True
    if host.startswith(("0x", "0X")):
        try:
            int(host, 16)
            return True
        except ValueError:
            return False
    parts = host.split(".")
    if 2 <= len(parts) <= 4 and all(
        part.isdigit()
        or part.startswith(("0x", "0X"))
        or (part.startswith("0") and len(part) > 1 and part.isdigit())
        for part in parts
    ):
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            return True
    return False


def validate_webhook_url(url: str, *, allow_private: bool = False) -> str:
    """Validate an outbound webhook URL against SSRF and scheme abuse.

    Allows ``https://`` (and ``http://`` only for explicit non-metadata hosts).
    Always blocks cloud metadata endpoints (``169.254.169.254``,
    ``metadata.google.internal``, etc.) and non-HTTP(S) schemes.
    Unless ``allow_private=True``, blocks loopback, RFC1918 private, link-local,
    multicast, reserved, unspecified, and ``localhost``/``.local``/``.internal`` hosts.
    """
    if not isinstance(url, str):
        raise ValueError("Webhook URL must be a string")
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("Webhook URL must not be empty")
    if len(cleaned) > MAX_WEBHOOK_URL_LENGTH:
        raise ValueError(
            f"Webhook URL must not exceed {MAX_WEBHOOK_URL_LENGTH} characters"
        )
    if _has_control_chars(cleaned) or any(ch.isspace() for ch in cleaned):
        raise ValueError(
            "Webhook URL must not contain whitespace or control characters"
        )

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in {"https", "http"}:
        raise ValueError("Webhook URL must use https:// or http://")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Webhook URL must not embed user credentials")

    raw_host = parsed.hostname
    if not raw_host:
        raise ValueError("Webhook URL must include a valid host")
    host = raw_host.lower().rstrip(".")
    if not host:
        raise ValueError("Webhook URL must include a valid host")

    # Always block cloud instance metadata endpoints regardless of allow_private.
    if host in _METADATA_HOSTS:
        raise ValueError("Webhook URL targets a blocked cloud metadata host")

    ip = _parse_ip_literal(host)
    if ip is not None:
        if ip.is_link_local:
            raise ValueError("Webhook URL targets a blocked link-local address")
        if not allow_private and (
            ip.is_private
            or ip.is_loopback
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise ValueError("Webhook URL must not target private or loopback networks")
        return cleaned

    if _is_obfuscated_ip(host):
        raise ValueError("Webhook URL host uses a disallowed numeric IP encoding")

    if not allow_private:
        if host == "localhost" or host.endswith(_PRIVATE_HOST_SUFFIXES):
            raise ValueError(
                "Webhook URL must not target localhost or internal domains"
            )

    return cleaned


def _validate_scopes(scopes: list[str]) -> list[str]:
    allowed = set(ALLOWED_PAT_SCOPES)
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in scopes:
        item = raw.strip()
        if item not in allowed:
            raise ValueError(f"Unsupported PAT scope '{raw}'")
        if item not in seen:
            seen.add(item)
            cleaned.append(item)
    if not cleaned:
        raise ValueError("At least one PAT scope is required")
    return cleaned


def _validate_events(events: list[str]) -> list[str]:
    allowed = set(ALLOWED_WEBHOOK_EVENTS)
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in events:
        item = raw.strip()
        if item not in allowed:
            raise ValueError(f"Unsupported webhook event '{raw}'")
        if item not in seen:
            seen.add(item)
            cleaned.append(item)
    if not cleaned:
        raise ValueError("At least one webhook event is required")
    return cleaned


# ---------------------------------------------------------------------------
# Personal Access Token CRUD
# ---------------------------------------------------------------------------


async def create_pat(
    db: AsyncSession,
    *,
    user_id: int,
    name: str,
    scopes: list[str],
    expires_in_days: int | None = None,
) -> tuple[PersonalAccessToken, str]:
    """Mint a new Personal Access Token, storing only its SHA-256 hash and prefix."""
    cleaned_name = name.strip()
    if not cleaned_name or len(cleaned_name) > 120:
        raise ValueError("Token name must be between 1 and 120 characters")
    validated_scopes = _validate_scopes(scopes)

    expires_at: datetime | None = None
    if expires_in_days is not None:
        if isinstance(expires_in_days, bool) or expires_in_days < 1:
            raise ValueError("expires_in_days must be a positive integer")
        expires_at = datetime.now(UTC) + timedelta(days=expires_in_days)

    raw_token, token_prefix, token_hash = generate_pat()
    pat = PersonalAccessToken(
        user_id=user_id,
        name=cleaned_name,
        token_prefix=token_prefix,
        token_hash=token_hash,
        scopes=validated_scopes,
        expires_at=expires_at,
    )
    db.add(pat)
    try:
        await db.commit()
        await db.refresh(pat)
    except SQLAlchemyError:
        await db.rollback()
        raise
    return pat, raw_token


async def list_pats(
    db: AsyncSession,
    *,
    user_id: int,
) -> list[PersonalAccessToken]:
    """List all Personal Access Tokens owned by ``user_id``, newest first."""
    stmt = (
        select(PersonalAccessToken)
        .where(PersonalAccessToken.user_id == user_id)
        .order_by(PersonalAccessToken.created_at.desc(), PersonalAccessToken.id.desc())
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def revoke_pat(
    db: AsyncSession,
    *,
    user_id: int,
    token_id: int,
) -> PersonalAccessToken | None:
    """Revoke an owned Personal Access Token by setting ``revoked_at`` (IDOR-safe)."""
    stmt = select(PersonalAccessToken).where(
        PersonalAccessToken.id == token_id,
        PersonalAccessToken.user_id == user_id,
    )
    result = await db.execute(stmt)
    pat = result.scalar_one_or_none()
    if pat is None:
        return None
    if pat.revoked_at is None:
        pat.revoked_at = datetime.now(UTC)
        try:
            await db.commit()
            await db.refresh(pat)
        except SQLAlchemyError:
            await db.rollback()
            raise
    return pat


# ---------------------------------------------------------------------------
# Webhook Subscription CRUD & Delivery
# ---------------------------------------------------------------------------


async def _ensure_workspace_membership(
    db: AsyncSession,
    *,
    user_id: int,
    workspace_id: int,
) -> None:
    stmt = select(WorkspaceMember.id).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.user_id == user_id,
    )
    result = await db.execute(stmt)
    if result.scalar_one_or_none() is None:
        raise PermissionError("You are not a member of the specified workspace")


async def create_webhook(
    db: AsyncSession,
    *,
    user_id: int,
    name: str,
    target_url: str,
    events: list[str],
    workspace_id: int | None = None,
    is_enabled: bool = True,
    allow_private: bool = False,
) -> WebhookSubscription:
    """Create a new outbound webhook subscription with a random signing secret."""
    cleaned_name = name.strip()
    if not cleaned_name or len(cleaned_name) > 120:
        raise ValueError("Webhook name must be between 1 and 120 characters")
    validated_url = validate_webhook_url(target_url, allow_private=allow_private)
    validated_events = _validate_events(events)

    if workspace_id is not None:
        await _ensure_workspace_membership(
            db, user_id=user_id, workspace_id=workspace_id
        )

    subscription = WebhookSubscription(
        user_id=user_id,
        workspace_id=workspace_id,
        name=cleaned_name,
        target_url=validated_url,
        signing_secret=secrets.token_hex(32),
        events=validated_events,
        is_enabled=is_enabled,
    )
    db.add(subscription)
    try:
        await db.commit()
        await db.refresh(subscription)
    except SQLAlchemyError:
        await db.rollback()
        raise
    return subscription


async def list_webhooks(
    db: AsyncSession,
    *,
    user_id: int,
    workspace_id: int | None = None,
) -> list[WebhookSubscription]:
    """List outbound webhook subscriptions owned by ``user_id``."""
    stmt = select(WebhookSubscription).where(WebhookSubscription.user_id == user_id)
    if workspace_id is not None:
        stmt = stmt.where(WebhookSubscription.workspace_id == workspace_id)
    stmt = stmt.order_by(
        WebhookSubscription.created_at.desc(), WebhookSubscription.id.desc()
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_webhook(
    db: AsyncSession,
    *,
    user_id: int,
    webhook_id: int,
) -> WebhookSubscription | None:
    """Return a single webhook subscription owned by ``user_id``."""
    stmt = select(WebhookSubscription).where(
        WebhookSubscription.id == webhook_id,
        WebhookSubscription.user_id == user_id,
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def update_webhook(
    db: AsyncSession,
    *,
    user_id: int,
    webhook_id: int,
    name: str | None = None,
    target_url: str | None = None,
    events: list[str] | None = None,
    is_enabled: bool | None = None,
    allow_private: bool = False,
) -> WebhookSubscription | None:
    """Update fields on an owned webhook subscription."""
    subscription = await get_webhook(db, user_id=user_id, webhook_id=webhook_id)
    if subscription is None:
        return None

    if name is not None:
        cleaned_name = name.strip()
        if not cleaned_name or len(cleaned_name) > 120:
            raise ValueError("Webhook name must be between 1 and 120 characters")
        subscription.name = cleaned_name
    if target_url is not None:
        subscription.target_url = validate_webhook_url(
            target_url, allow_private=allow_private
        )
    if events is not None:
        subscription.events = _validate_events(events)
    if is_enabled is not None:
        subscription.is_enabled = is_enabled

    try:
        await db.commit()
        await db.refresh(subscription)
    except SQLAlchemyError:
        await db.rollback()
        raise
    return subscription


async def delete_webhook(
    db: AsyncSession,
    *,
    user_id: int,
    webhook_id: int,
) -> bool:
    """Delete an owned webhook subscription and cascade its deliveries."""
    subscription = await get_webhook(db, user_id=user_id, webhook_id=webhook_id)
    if subscription is None:
        return False
    try:
        await db.delete(subscription)
        await db.commit()
    except SQLAlchemyError:
        await db.rollback()
        raise
    return True


async def list_deliveries(
    db: AsyncSession,
    *,
    user_id: int,
    subscription_id: int,
    limit: int = 50,
) -> list[WebhookDelivery] | None:
    """List recent delivery attempts for an owned webhook subscription."""
    subscription = await get_webhook(db, user_id=user_id, webhook_id=subscription_id)
    if subscription is None:
        return None
    clamped_limit = max(1, min(limit, 100))
    stmt = (
        select(WebhookDelivery)
        .where(WebhookDelivery.subscription_id == subscription.id)
        .order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.id.desc())
        .limit(clamped_limit)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def _deliver_to_subscription(
    db: AsyncSession,
    *,
    subscription: WebhookSubscription,
    event_type: str,
    payload: dict[str, Any],
    transport: httpx.AsyncBaseTransport | None = None,
    allow_private: bool = False,
    timeout_seconds: float = DEFAULT_DELIVERY_TIMEOUT_SECONDS,
) -> WebhookDelivery:
    """Sign and POST a JSON event to a single webhook subscription and record audit row."""
    now = datetime.now(UTC)
    timestamp = str(int(now.timestamp()))
    envelope: dict[str, Any] = {
        "event": event_type,
        "timestamp": now.isoformat(),
        "data": payload,
    }
    body_bytes = json.dumps(
        envelope, separators=(",", ":"), sort_keys=True, default=str
    ).encode("utf-8")

    status_code: int | None = None
    delivered = False
    error_message: str | None = None

    try:
        validated_url = validate_webhook_url(
            subscription.target_url,
            allow_private=allow_private,
        )
        signature = sign_webhook_payload(
            subscription.signing_secret, timestamp, body_bytes
        )
        headers = {
            "Content-Type": "application/json",
            "X-DigiRES-Event": event_type,
            "X-DigiRES-Timestamp": timestamp,
            "X-DigiRES-Signature": f"sha256={signature}",
        }
        async with httpx.AsyncClient(
            transport=transport or AsyncCheckedTransport(allow_private=allow_private),
            timeout=timeout_seconds,
            follow_redirects=False,
        ) as client:
            response = await client.post(
                validated_url,
                content=body_bytes,
                headers=headers,
            )
        status_code = int(response.status_code)
        delivered = 200 <= status_code < 300
        if not delivered:
            reason = response.reason_phrase or "Non-2xx response"
            error_message = f"HTTP {status_code}: {reason}"[:MAX_ERROR_MESSAGE_LENGTH]
    except (httpx.HTTPError, ValueError) as exc:
        error_message = str(exc)[:MAX_ERROR_MESSAGE_LENGTH] or exc.__class__.__name__

    delivery = WebhookDelivery(
        subscription_id=subscription.id,
        event_type=event_type,
        payload_json=envelope,
        status_code=status_code,
        delivered=delivered,
        error_message=error_message,
        attempt_count=1,
    )
    db.add(delivery)
    try:
        await db.commit()
        await db.refresh(delivery)
    except SQLAlchemyError:
        await db.rollback()
        raise
    return delivery


async def dispatch_event(
    db: AsyncSession,
    *,
    user_id: int,
    event_type: str,
    payload: dict[str, Any],
    workspace_id: int | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    allow_private: bool = False,
) -> list[WebhookDelivery]:
    """Dispatch a signed event to all matching enabled webhook subscriptions."""
    stmt = select(WebhookSubscription).where(
        WebhookSubscription.user_id == user_id,
        WebhookSubscription.is_enabled.is_(True),
    )
    result = await db.execute(stmt)
    subscriptions = list(result.scalars().all())

    deliveries: list[WebhookDelivery] = []
    for sub in subscriptions:
        if workspace_id is not None and sub.workspace_id not in (None, workspace_id):
            continue
        if event_type not in (sub.events or []):
            continue
        delivery = await _deliver_to_subscription(
            db,
            subscription=sub,
            event_type=event_type,
            payload=payload,
            transport=transport,
            allow_private=allow_private,
        )
        deliveries.append(delivery)
    return deliveries


async def send_test_delivery(
    db: AsyncSession,
    *,
    user_id: int,
    subscription_id: int,
    transport: httpx.AsyncBaseTransport | None = None,
    allow_private: bool = False,
) -> WebhookDelivery | None:
    """Send a signed test ping to an owned webhook subscription."""
    subscription = await get_webhook(db, user_id=user_id, webhook_id=subscription_id)
    if subscription is None:
        return None
    return await _deliver_to_subscription(
        db,
        subscription=subscription,
        event_type="webhook.test",
        payload={
            "message": "Test webhook delivery from DigiRES",
            "subscription_id": subscription.id,
            "subscription_name": subscription.name,
        },
        transport=transport,
        allow_private=allow_private,
    )
