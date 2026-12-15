from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.strategy import StrategyCreate, StrategyResponse
from app.services import strategy_service
from app.services.strategy_service import (
    StrategyNotFoundError,
    StrategyValidationError,
)

router = APIRouter(tags=["strategies"])


@router.post(
    "/scenarios/{scenario_id}/strategies",
    response_model=StrategyResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_strategy_endpoint(
    scenario_id: int,
    payload: StrategyCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StrategyResponse:
    try:
        return await strategy_service.create_strategy_for_scenario(
            db, scenario_id, current_user.id, payload
        )
    except StrategyNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except StrategyValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.get(
    "/scenarios/{scenario_id}/strategies",
    response_model=list[StrategyResponse],
)
async def list_strategies(
    scenario_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[StrategyResponse]:
    try:
        return await strategy_service.list_strategies_for_scenario(
            db, scenario_id, current_user.id
        )
    except StrategyNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc


@router.delete("/strategies/{strategy_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_strategy_endpoint(
    strategy_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    try:
        await strategy_service.delete_strategy_by_id(db, strategy_id, current_user.id)
    except StrategyNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
