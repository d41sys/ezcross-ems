"""Environment asset-sizing recommendation endpoint."""

from __future__ import annotations

import math

from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.environment import Environment
from app.models.user import User
from app.repositories import workspace_repository
from app.repositories.environment import get_environment
from app.schemas.sizing import SizingResponse
from app.services.sizing_service import NoBuildingsError, recommend_environment_sizing

router = APIRouter(prefix="/environments", tags=["sizing"])


async def _get_authorized_environment(
    db: AsyncSession,
    environment_id: int,
    user_id: int,
) -> Environment:
    """Load an environment owned by the user (and within a workspace they belong to)."""
    environment = await get_environment(db, environment_id)
    if environment is None or environment.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    if environment.workspace_id is not None:
        member = await workspace_repository.get_member(
            db, environment.workspace_id, user_id
        )
        if member is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
            )
    return environment


def _validate_sizing_response(response: SizingResponse) -> SizingResponse:
    for recommendation in response.recommendations:
        capacity = recommendation.recommended_capacity_kw
        if not math.isfinite(capacity) or capacity < 0:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Sizing calculation produced invalid numeric output.",
            )
    return response


@router.post("/{environment_id}/sizing/recommend", response_model=SizingResponse)
async def recommend_sizing(
    environment_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SizingResponse:
    """Compute recommended PV, battery, heat pump, and EV capacities for an environment."""
    environment = await _get_authorized_environment(db, environment_id, current_user.id)
    try:
        response = await recommend_environment_sizing(db, environment)
    except NoBuildingsError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc) or "Invalid environment data for sizing recommendation.",
        ) from exc
    return _validate_sizing_response(response)
