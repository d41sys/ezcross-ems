import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import invalidate
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.environment import Environment
from app.models.user import User
from app.repositories import scenario as scenario_repo
from app.repositories.environment import get_environment
from app.schemas.scenario import (
    ScenarioCompareItem,
    ScenarioCompareResponse,
    ScenarioCreate,
    ScenarioKPIs,
    ScenarioResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["scenarios"])


async def _get_environment_or_403(
    db: AsyncSession, environment_id: int, user_id: int
) -> Environment:
    environment = await get_environment(db, environment_id)
    if environment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found"
        )
    if environment.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized"
        )
    return environment


def _scenario_to_response(scenario: object) -> ScenarioResponse:
    from app.models.scenario import Scenario as ScenarioModel

    s: ScenarioModel = scenario  # type: ignore[assignment]
    strategy_str = str(s.strategy).split(".")[-1]
    results_kpis: ScenarioKPIs | None = None
    if s.results:
        results_kpis = ScenarioKPIs(**s.results)
    return ScenarioResponse(
        id=s.id,
        name=s.name,
        strategy=strategy_str,
        parameters=s.parameters,
        results=results_kpis,
        environment_id=s.environment_id,
    )


@router.post(
    "/environments/{eid}/scenarios",
    response_model=ScenarioResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_scenario(
    eid: int,
    scenario_in: ScenarioCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScenarioResponse:
    await _get_environment_or_403(db, eid, current_user.id)
    params_dict: dict[str, Any] = {}
    if scenario_in.parameters:
        params_dict = scenario_in.parameters.model_dump()
    scenario = await scenario_repo.create_scenario(
        db,
        environment_id=eid,
        name=scenario_in.name,
        strategy=scenario_in.strategy,
        parameters=params_dict if params_dict else None,
        results=None,
    )
    await invalidate("environment_summary")
    return _scenario_to_response(scenario)


@router.get("/environments/{eid}/scenarios", response_model=list[ScenarioResponse])
async def list_scenarios(
    eid: int,
    response: Response,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ScenarioResponse]:
    await _get_environment_or_403(db, eid, current_user.id)
    scenarios = await scenario_repo.get_scenarios(db, eid, skip=skip, limit=limit)
    total = await scenario_repo.count_scenarios(db, eid)
    response.headers["X-Total-Count"] = str(total)
    return [_scenario_to_response(s) for s in scenarios]


@router.get("/scenarios/{scenario_id}", response_model=ScenarioResponse)
async def get_scenario(
    scenario_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScenarioResponse:
    scenario = await scenario_repo.get_scenario(db, scenario_id)
    if not scenario:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found"
        )
    await _get_environment_or_403(db, scenario.environment_id, current_user.id)
    return _scenario_to_response(scenario)


@router.delete(
    "/scenarios/{scenario_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_scenario(
    scenario_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    scenario = await scenario_repo.get_scenario(db, scenario_id)
    if not scenario:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found"
        )
    await _get_environment_or_403(db, scenario.environment_id, current_user.id)
    await scenario_repo.delete_scenario(db, scenario)
    await invalidate("environment_summary")


@router.get(
    "/environments/{eid}/scenarios/compare",
    response_model=ScenarioCompareResponse,
)
async def compare_scenarios(
    eid: int,
    ids: str = Query(..., description="Comma-separated scenario IDs"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ScenarioCompareResponse:
    await _get_environment_or_403(db, eid, current_user.id)

    try:
        scenario_ids = [int(i.strip()) for i in ids.split(",") if i.strip()]
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="ids must be a comma-separated list of integers",
        )

    if not scenario_ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="At least one scenario ID is required",
        )

    compare_items: list[ScenarioCompareItem] = []
    for sid in scenario_ids:
        scenario = await scenario_repo.get_scenario(db, sid)
        if not scenario:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Scenario {sid} not found",
            )
        if scenario.environment_id != eid:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Scenario {sid} does not belong to environment {eid}",
            )
        if not scenario.results:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Scenario {sid} has no computed results",
            )
        strategy_str = str(scenario.strategy).split(".")[-1]
        compare_items.append(
            ScenarioCompareItem(
                id=scenario.id,
                name=scenario.name,
                strategy=strategy_str,
                kpis=ScenarioKPIs(**scenario.results),
            )
        )

    return ScenarioCompareResponse(scenarios=compare_items)
