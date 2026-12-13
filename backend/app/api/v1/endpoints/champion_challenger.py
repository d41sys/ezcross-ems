"""API endpoints for Forecast Champion/Challenger policy, evaluation, and leaderboard."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.champion_challenger import (
    ChampionPolicyRead,
    ChampionPolicyUpdate,
    EvaluateChallengersResponse,
    ManualPromoteRequest,
    TaskLeaderboardResponse,
)
from app.services import champion_challenger_service

router = APIRouter(prefix="/forecasting/tasks", tags=["champion-challenger"])


@router.get("/{task_id}/leaderboard", response_model=TaskLeaderboardResponse)
async def get_task_leaderboard(
    task_id: Annotated[int, Path(ge=1)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TaskLeaderboardResponse:
    """Return champion policy, ranked model leaderboard, and promotion audit history."""
    return await champion_challenger_service.get_task_leaderboard(
        db, user_id=user.id, task_id=task_id
    )


@router.put("/{task_id}/champion-policy", response_model=ChampionPolicyRead)
async def update_champion_policy(
    task_id: Annotated[int, Path(ge=1)],
    payload: ChampionPolicyUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ChampionPolicyRead:
    """Create or update champion/challenger evaluation policy for a forecast task."""
    return await champion_challenger_service.update_policy(
        db, user_id=user.id, task_id=task_id, payload=payload
    )


@router.post(
    "/{task_id}/evaluate-challengers",
    response_model=EvaluateChallengersResponse,
)
async def evaluate_challengers(
    task_id: Annotated[int, Path(ge=1)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EvaluateChallengersResponse:
    """Evaluate completed challenger runs and auto-promote if policy threshold is met."""
    return await champion_challenger_service.evaluate_challengers(
        db, user_id=user.id, task_id=task_id, trigger="auto_evaluate"
    )


@router.post("/{task_id}/promote", response_model=EvaluateChallengersResponse)
async def promote_candidate(
    task_id: Annotated[int, Path(ge=1)],
    payload: ManualPromoteRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EvaluateChallengersResponse:
    """Manually promote or roll back to a specific completed run/algorithm."""
    return await champion_challenger_service.manual_promote(
        db,
        user_id=user.id,
        task_id=task_id,
        experiment_id=payload.experiment_id,
        algorithm=payload.algorithm,
        reason=payload.reason,
        trigger=payload.trigger,
    )
