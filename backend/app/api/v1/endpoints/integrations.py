"""Authenticated endpoints for Personal Access Tokens and Outbound Webhooks."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user, get_session_user
from app.models.integration import PersonalAccessToken, WebhookSubscription
from app.models.user import User
from app.schemas.integrations import (
    PatCreate,
    PatCreatedResponse,
    PatRead,
    WebhookCreate,
    WebhookCreatedResponse,
    WebhookDeliveryRead,
    WebhookRead,
    WebhookTestResponse,
    WebhookUpdate,
)
from app.services import integration_service

router = APIRouter(prefix="/integrations", tags=["integrations"])


def _to_pat_read(pat: PersonalAccessToken) -> PatRead:
    return PatRead(
        id=pat.id,
        name=pat.name,
        token_prefix=pat.token_prefix,
        scopes=list(pat.scopes or []),
        expires_at=pat.expires_at,
        last_used_at=pat.last_used_at,
        revoked_at=pat.revoked_at,
        created_at=pat.created_at,
    )


def _to_webhook_read(sub: WebhookSubscription) -> WebhookRead:
    return WebhookRead(
        id=sub.id,
        workspace_id=sub.workspace_id,
        name=sub.name,
        target_url=sub.target_url,
        signing_secret_preview=integration_service.mask_signing_secret(
            sub.signing_secret
        ),
        events=list(sub.events or []),
        is_enabled=sub.is_enabled,
        created_at=sub.created_at,
        updated_at=sub.updated_at,
    )


# ---------------------------------------------------------------------------
# Personal Access Tokens
# ---------------------------------------------------------------------------


@router.get("/tokens", response_model=list[PatRead])
async def list_personal_access_tokens(
    current_user: User = Depends(get_session_user),
    db: AsyncSession = Depends(get_db),
) -> list[PatRead]:
    """List personal access tokens owned by the authenticated user."""
    tokens = await integration_service.list_pats(db, user_id=current_user.id)
    return [_to_pat_read(token) for token in tokens]


@router.post(
    "/tokens",
    response_model=PatCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_personal_access_token(
    payload: PatCreate,
    current_user: User = Depends(get_session_user),
    db: AsyncSession = Depends(get_db),
) -> PatCreatedResponse:
    """Create a new personal access token and return the raw token once."""
    try:
        pat, raw_token = await integration_service.create_pat(
            db,
            user_id=current_user.id,
            name=payload.name,
            scopes=payload.scopes,
            expires_in_days=payload.expires_in_days,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    base = _to_pat_read(pat)
    return PatCreatedResponse(**base.model_dump(), token=raw_token)


@router.delete("/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_personal_access_token(
    token_id: Annotated[int, Path(ge=1)],
    current_user: User = Depends(get_session_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Revoke an owned personal access token."""
    revoked = await integration_service.revoke_pat(
        db, user_id=current_user.id, token_id=token_id
    )
    if revoked is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Personal access token not found",
        )


# ---------------------------------------------------------------------------
# Outbound Webhooks
# ---------------------------------------------------------------------------


@router.get("/webhooks", response_model=list[WebhookRead])
async def list_webhooks(
    workspace_id: int | None = Query(default=None, ge=1),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[WebhookRead]:
    """List outbound webhook subscriptions owned by the authenticated user."""
    subs = await integration_service.list_webhooks(
        db, user_id=current_user.id, workspace_id=workspace_id
    )
    return [_to_webhook_read(sub) for sub in subs]


@router.post(
    "/webhooks",
    response_model=WebhookCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_webhook(
    payload: WebhookCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> WebhookCreatedResponse:
    """Register an outbound webhook subscription and return its signing secret once."""
    try:
        sub = await integration_service.create_webhook(
            db,
            user_id=current_user.id,
            name=payload.name,
            target_url=payload.target_url,
            events=payload.events,
            workspace_id=payload.workspace_id,
            is_enabled=payload.is_enabled,
        )
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    base = _to_webhook_read(sub)
    return WebhookCreatedResponse(
        **base.model_dump(),
        signing_secret=sub.signing_secret,
    )


@router.patch("/webhooks/{webhook_id}", response_model=WebhookRead)
async def update_webhook(
    webhook_id: Annotated[int, Path(ge=1)],
    payload: WebhookUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> WebhookRead:
    """Update an owned outbound webhook subscription."""
    try:
        sub = await integration_service.update_webhook(
            db,
            user_id=current_user.id,
            webhook_id=webhook_id,
            name=payload.name,
            target_url=payload.target_url,
            events=payload.events,
            is_enabled=payload.is_enabled,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    if sub is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Webhook subscription not found",
        )
    return _to_webhook_read(sub)


@router.delete("/webhooks/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_webhook(
    webhook_id: Annotated[int, Path(ge=1)],
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete an owned outbound webhook subscription."""
    deleted = await integration_service.delete_webhook(
        db, user_id=current_user.id, webhook_id=webhook_id
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Webhook subscription not found",
        )


@router.post("/webhooks/{webhook_id}/test", response_model=WebhookTestResponse)
async def test_webhook(
    webhook_id: Annotated[int, Path(ge=1)],
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> WebhookTestResponse:
    """Send a signed test ping to an owned outbound webhook subscription."""
    delivery = await integration_service.send_test_delivery(
        db,
        user_id=current_user.id,
        subscription_id=webhook_id,
    )
    if delivery is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Webhook subscription not found",
        )
    return WebhookTestResponse(delivery=WebhookDeliveryRead.model_validate(delivery))


@router.get(
    "/webhooks/{webhook_id}/deliveries",
    response_model=list[WebhookDeliveryRead],
)
async def list_webhook_deliveries(
    webhook_id: Annotated[int, Path(ge=1)],
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[WebhookDeliveryRead]:
    """List recent delivery attempts for an owned outbound webhook subscription."""
    deliveries = await integration_service.list_deliveries(
        db,
        user_id=current_user.id,
        subscription_id=webhook_id,
        limit=limit,
    )
    if deliveries is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Webhook subscription not found",
        )
    return [WebhookDeliveryRead.model_validate(row) for row in deliveries]
