"""User-scoped Alert Rule and alert summary endpoints (P1)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.alerts import (
    AlertEvaluateRequest,
    AlertEvaluateResult,
    AlertRuleCreate,
    AlertRuleRead,
    AlertRuleType,
    AlertRuleUpdate,
    AlertSummaryRead,
)
from app.services.alert_rule_service import AlertRuleService

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("/rules", response_model=list[AlertRuleRead])
async def list_alert_rules(
    workspace_id: int | None = Query(default=None, ge=1),
    environment_id: int | None = Query(default=None, ge=1),
    rule_type: AlertRuleType | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[AlertRuleRead]:
    """List alert rules owned by the authenticated user."""
    rules = await AlertRuleService.list_rules(
        db,
        user_id=current_user.id,
        workspace_id=workspace_id,
        environment_id=environment_id,
        rule_type=rule_type,
    )
    return [AlertRuleRead.model_validate(rule) for rule in rules]


@router.post(
    "/rules",
    response_model=AlertRuleRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_alert_rule(
    payload: AlertRuleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AlertRuleRead:
    """Create a new alert rule for the authenticated user."""
    rule = await AlertRuleService.create_rule(db, user_id=current_user.id, data=payload)
    return AlertRuleRead.model_validate(rule)


@router.patch("/rules/{rule_id}", response_model=AlertRuleRead)
async def update_alert_rule(
    rule_id: Annotated[int, Path(ge=1)],
    payload: AlertRuleUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AlertRuleRead:
    """Update an owned alert rule."""
    rule = await AlertRuleService.update_rule(
        db,
        rule_id=rule_id,
        user_id=current_user.id,
        data=payload,
    )
    return AlertRuleRead.model_validate(rule)


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_alert_rule(
    rule_id: Annotated[int, Path(ge=1)],
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    """Delete an owned alert rule."""
    await AlertRuleService.delete_rule(db, rule_id=rule_id, user_id=current_user.id)


@router.post("/evaluate", response_model=AlertEvaluateResult)
async def evaluate_alerts(
    payload: AlertEvaluateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AlertEvaluateResult:
    """Evaluate matching alert rules against a metric value and emit notifications."""
    return await AlertRuleService.evaluate_request(
        db,
        user_id=current_user.id,
        rule_type=payload.rule_type,
        metric=payload.metric,
        value=payload.value,
        title=payload.title,
        body=payload.body,
        workspace_id=payload.workspace_id,
        environment_id=payload.environment_id,
        metadata=payload.metadata,
        auto_notify_if_no_rule=payload.auto_notify_if_no_rule,
    )


@router.get("/summary", response_model=AlertSummaryRead)
async def get_alert_summary(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AlertSummaryRead:
    """Return rule counts, unread alert count, and recently triggered alerts."""
    return await AlertRuleService.get_alert_summary(db, user_id=current_user.id)
