from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.enums import SimulationScope
from app.models.scenario import Scenario
from app.models.user import User
from app.repositories.building import get_building
from app.repositories.environment import get_environment
from app.repositories.lec import get_lec
from app.repositories.scenario import get_scenario
from app.repositories.strategy import (
    create_strategy,
    delete_strategy,
    get_strategies_by_scenario,
    get_strategy,
)
from app.schemas.strategy import StrategyCreate, StrategyResponse

router = APIRouter(tags=["strategies"])


async def _get_scenario_or_404(
    db: AsyncSession, scenario_id: int, user_id: int
) -> Scenario:
    scenario = await get_scenario(db, scenario_id)
    if scenario is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found"
        )
    # Verify ownership via environment
    environment = await get_environment(db, scenario.environment_id)
    if environment is None or environment.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found"
        )
    return scenario


def _validate_scope_target(payload: StrategyCreate) -> None:
    """Raise 422 when scope and target identifier are inconsistent."""
    if payload.scope == SimulationScope.BUILDING and payload.building_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="building_id is required when scope is BUILDING",
        )
    if payload.scope == SimulationScope.LEC and payload.lec_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="lec_id is required when scope is LEC",
        )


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
    scenario = await _get_scenario_or_404(db, scenario_id, current_user.id)
    _validate_scope_target(payload)
    if payload.building_id is not None:
        building = await get_building(db, payload.building_id)
        if building is None or building.environment_id != scenario.environment_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Building not found",
            )
    if payload.lec_id is not None:
        lec = await get_lec(db, payload.lec_id)
        if lec is None or lec.environment_id != scenario.environment_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="LEC not found",
            )
    strategy = await create_strategy(db, scenario_id=scenario_id, data=payload)
    return StrategyResponse.model_validate(strategy)


@router.get(
    "/scenarios/{scenario_id}/strategies",
    response_model=list[StrategyResponse],
)
async def list_strategies(
    scenario_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[StrategyResponse]:
    await _get_scenario_or_404(db, scenario_id, current_user.id)
    strategies = await get_strategies_by_scenario(db, scenario_id)
    return [StrategyResponse.model_validate(s) for s in strategies]


@router.delete("/strategies/{strategy_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_strategy_endpoint(
    strategy_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    strategy = await get_strategy(db, strategy_id)
    if strategy is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Strategy not found"
        )
    # Verify ownership via scenario → project
    await _get_scenario_or_404(db, strategy.scenario_id, current_user.id)
    await delete_strategy(db, strategy)
