"""Application service for optimization strategy CRUD and scope validation."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import SimulationScope
from app.models.scenario import Scenario
from app.repositories import building as building_repo
from app.repositories import lec as lec_repo
from app.repositories import scenario as scenario_repo
from app.repositories import strategy as strategy_repo
from app.repositories import workspace_repository
from app.repositories.environment import get_environment
from app.schemas.strategy import StrategyCreate, StrategyResponse


class StrategyServiceError(Exception):
    """Base domain error raised by strategy service operations."""

    status_code: int = 500

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class StrategyNotFoundError(StrategyServiceError):
    """Raised when a scenario, target resource, or strategy is missing or inaccessible."""

    status_code = 404


class StrategyValidationError(StrategyServiceError):
    """Raised when a strategy scope and target identifier combination is invalid."""

    status_code = 422


def validate_scope_target(payload: StrategyCreate) -> None:
    """Enforce scope/target mutual-exclusion invariants before database persistence."""
    if payload.scope == SimulationScope.BUILDING:
        if payload.building_id is None or payload.building_id <= 0:
            raise StrategyValidationError(
                "building_id is required when scope is BUILDING"
            )
        if payload.lec_id is not None:
            raise StrategyValidationError(
                "lec_id must be omitted when scope is BUILDING"
            )
    elif payload.scope == SimulationScope.LEC:
        if payload.lec_id is None or payload.lec_id <= 0:
            raise StrategyValidationError("lec_id is required when scope is LEC")
        if payload.building_id is not None:
            raise StrategyValidationError(
                "building_id must be omitted when scope is LEC"
            )
    elif payload.scope == SimulationScope.NETWORK:
        if payload.building_id is not None or payload.lec_id is not None:
            raise StrategyValidationError(
                "NETWORK scope must not specify building_id or lec_id"
            )


async def _get_authorized_scenario(
    db: AsyncSession,
    scenario_id: int,
    user_id: int,
) -> Scenario:
    if scenario_id <= 0:
        raise StrategyNotFoundError("Scenario not found")
    scenario = await scenario_repo.get_scenario(db, scenario_id)
    if scenario is None:
        raise StrategyNotFoundError("Scenario not found")
    environment = await get_environment(db, scenario.environment_id)
    if environment is None or environment.user_id != user_id:
        raise StrategyNotFoundError("Scenario not found")
    if environment.workspace_id is not None:
        member = await workspace_repository.get_member(
            db, environment.workspace_id, user_id
        )
        if member is None:
            raise StrategyNotFoundError("Scenario not found")
    return scenario


async def create_strategy_for_scenario(
    db: AsyncSession,
    scenario_id: int,
    user_id: int,
    payload: StrategyCreate,
) -> StrategyResponse:
    scenario = await _get_authorized_scenario(db, scenario_id, user_id)
    validate_scope_target(payload)

    if payload.building_id is not None:
        building = await building_repo.get_building(db, payload.building_id)
        if building is None or building.environment_id != scenario.environment_id:
            raise StrategyNotFoundError("Building not found")
    if payload.lec_id is not None:
        lec = await lec_repo.get_lec(db, payload.lec_id)
        if lec is None or lec.environment_id != scenario.environment_id:
            raise StrategyNotFoundError("LEC not found")

    try:
        strategy = await strategy_repo.create_strategy(
            db, scenario_id=scenario_id, data=payload
        )
    except ValueError as exc:
        raise StrategyValidationError(str(exc)) from exc
    return StrategyResponse.model_validate(strategy)


async def list_strategies_for_scenario(
    db: AsyncSession,
    scenario_id: int,
    user_id: int,
) -> list[StrategyResponse]:
    await _get_authorized_scenario(db, scenario_id, user_id)
    strategies = await strategy_repo.get_strategies_by_scenario(db, scenario_id)
    return [StrategyResponse.model_validate(s) for s in strategies]


async def delete_strategy_by_id(
    db: AsyncSession,
    strategy_id: int,
    user_id: int,
) -> None:
    if strategy_id <= 0:
        raise StrategyNotFoundError("Strategy not found")
    strategy = await strategy_repo.get_strategy(db, strategy_id)
    if strategy is None:
        raise StrategyNotFoundError("Strategy not found")
    await _get_authorized_scenario(db, strategy.scenario_id, user_id)
    await strategy_repo.delete_strategy(db, strategy)
