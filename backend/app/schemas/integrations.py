"""Pydantic v2 schemas for Personal Access Tokens and Outbound Webhooks."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field, field_validator

ALLOWED_PAT_SCOPES: Final[tuple[str, ...]] = ("read", "write")
ALLOWED_WEBHOOK_EVENTS: Final[tuple[str, ...]] = (
    "experiment.completed",
    "experiment.failed",
    "simulation.completed",
    "simulation.failed",
    "forecast.degraded",
    "schedule.triggered",
)


def _dedupe_allowlisted(
    values: list[str],
    allowlist: tuple[str, ...],
    field_name: str,
) -> list[str]:
    allowed_set = set(allowlist)
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        item = raw.strip()
        if item not in allowed_set:
            raise ValueError(
                f"Unsupported {field_name} '{raw}'. Allowed values: {', '.join(allowlist)}"
            )
        if item not in seen:
            seen.add(item)
            result.append(item)
    if not result:
        raise ValueError(f"At least one valid {field_name} is required")
    return result


class PatCreate(BaseModel):
    """Request payload to mint a new Personal Access Token."""

    name: str = Field(..., min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=lambda: ["read"], min_length=1)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Token name must not be blank")
        return cleaned

    @field_validator("scopes")
    @classmethod
    def _validate_scopes(cls, value: list[str]) -> list[str]:
        return _dedupe_allowlisted(value, ALLOWED_PAT_SCOPES, "scope")


class PatRead(BaseModel):
    """Public metadata for a Personal Access Token (never exposes token_hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    token_prefix: str
    scopes: list[str]
    expires_at: datetime | None = None
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


class PatCreatedResponse(PatRead):
    """One-time response returned when minting a PAT; includes the raw token."""

    token: str


class WebhookCreate(BaseModel):
    """Request payload to register an outbound webhook subscription."""

    name: str = Field(..., min_length=1, max_length=120)
    target_url: str = Field(..., min_length=1, max_length=500)
    events: list[str] = Field(..., min_length=1)
    workspace_id: int | None = Field(default=None, ge=1)
    is_enabled: bool = True

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Webhook name must not be blank")
        return cleaned

    @field_validator("target_url")
    @classmethod
    def _clean_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("target_url must not be blank")
        return cleaned

    @field_validator("events")
    @classmethod
    def _validate_events(cls, value: list[str]) -> list[str]:
        return _dedupe_allowlisted(value, ALLOWED_WEBHOOK_EVENTS, "event")


class WebhookUpdate(BaseModel):
    """Partial update payload for an outbound webhook subscription."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    target_url: str | None = Field(default=None, min_length=1, max_length=500)
    events: list[str] | None = Field(default=None, min_length=1)
    is_enabled: bool | None = None

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Webhook name must not be blank")
        return cleaned

    @field_validator("target_url")
    @classmethod
    def _clean_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("target_url must not be blank")
        return cleaned

    @field_validator("events")
    @classmethod
    def _validate_events(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _dedupe_allowlisted(value, ALLOWED_WEBHOOK_EVENTS, "event")


class WebhookRead(BaseModel):
    """Public representation of a webhook subscription with masked signing secret."""

    id: int
    workspace_id: int | None = None
    name: str
    target_url: str
    signing_secret_preview: str
    events: list[str]
    is_enabled: bool
    created_at: datetime
    updated_at: datetime


class WebhookCreatedResponse(WebhookRead):
    """One-time response on webhook creation containing the full signing secret."""

    signing_secret: str


class WebhookDeliveryRead(BaseModel):
    """Audit row for an outbound webhook delivery attempt."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    subscription_id: int
    event_type: str
    payload_json: dict[str, Any]
    status_code: int | None = None
    delivered: bool
    error_message: str | None = None
    attempt_count: int
    created_at: datetime


class WebhookTestResponse(BaseModel):
    """Result of sending a signed test ping to a webhook subscription."""

    delivery: WebhookDeliveryRead
