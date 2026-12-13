"""Application service for scenario CRUD and comparison endpoints."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import invalidate
from app.models.environment import Environment
from app.models.scenario import Scenario
from app.repositories import scenario as scenario_repo
from app.repositories.environment import get_environment
from app.schemas.scenario import (
    ScenarioCompareItem,
    ScenarioCompareResponse,
    ScenarioCreate,
    ScenarioKPIs,
    ScenarioResponse,
)


class ScenarioServiceError(Exception):
    """Base domain error raised by scenario endpoint operations."""

    status_code: int = 500

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class ScenarioNotFoundError(ScenarioServiceError):
    """Raised when an environment or scenario does not exist."""

    status_code = 404


class ScenarioForbiddenError(ScenarioServiceError):
    """Raised when a user does not own the environment or scenario."""

    status_code = 403


class ScenarioValidationError(ScenarioServiceError):
    """Raised when scenario comparison parameters or results are invalid."""

    status_code = 422


async def get_owned_environment(
    db: AsyncSession,
    *,
    environment_id: int,
    user_id: int,
) -> Environment:
    environment = await get_environment(db, environment_id)
    if environment is None:
        raise ScenarioNotFoundError("Environment not found")
    if environment.user_id != user_id:
        raise ScenarioForbiddenError("Not authorized")
    return environment


def scenario_to_response(scenario: Scenario) -> ScenarioResponse:
    strategy_str = str(scenario.strategy).split(".")[-1]
    results_kpis: ScenarioKPIs | None = None
    if scenario.results:
        results_kpis = ScenarioKPIs(**scenario.results)
    return ScenarioResponse(
        id=scenario.id,
        name=scenario.name,
        strategy=strategy_str,
        parameters=scenario.parameters,
        results=results_kpis,
        environment_id=scenario.environment_id,
    )


def parse_scenario_ids(ids: str) -> list[int]:
    try:
        scenario_ids = [int(i.strip()) for i in ids.split(",") if i.strip()]
    except ValueError as exc:
        raise ScenarioValidationError(
            "ids must be a comma-separated list of integers"
        ) from exc

    if not scenario_ids:
        raise ScenarioValidationError("At least one scenario ID is required")
    return scenario_ids


async def create_scenario(
    db: AsyncSession,
    *,
    environment_id: int,
    user_id: int,
    scenario_in: ScenarioCreate,
) -> ScenarioResponse:
    await get_owned_environment(db, environment_id=environment_id, user_id=user_id)
    params_dict: dict[str, Any] = (
        scenario_in.parameters.model_dump() if scenario_in.parameters else {}
    )
    scenario = await scenario_repo.create_scenario(
        db,
        environment_id=environment_id,
        name=scenario_in.name,
        strategy=scenario_in.strategy,
        parameters=params_dict if params_dict else None,
        results=None,
    )
    await invalidate("environment_summary")
    return scenario_to_response(scenario)


async def list_scenarios(
    db: AsyncSession,
    *,
    environment_id: int,
    user_id: int,
    skip: int = 0,
    limit: int = 50,
) -> tuple[list[ScenarioResponse], int]:
    await get_owned_environment(db, environment_id=environment_id, user_id=user_id)
    scenarios = await scenario_repo.get_scenarios(
        db, environment_id, skip=skip, limit=limit
    )
    total = await scenario_repo.count_scenarios(db, environment_id)
    return [scenario_to_response(s) for s in scenarios], total


async def get_scenario(
    db: AsyncSession,
    *,
    scenario_id: int,
    user_id: int,
) -> ScenarioResponse:
    scenario = await scenario_repo.get_scenario(db, scenario_id)
    if scenario is None:
        raise ScenarioNotFoundError("Scenario not found")
    await get_owned_environment(
        db, environment_id=scenario.environment_id, user_id=user_id
    )
    return scenario_to_response(scenario)


async def delete_scenario(
    db: AsyncSession,
    *,
    scenario_id: int,
    user_id: int,
) -> None:
    scenario = await scenario_repo.get_scenario(db, scenario_id)
    if scenario is None:
        raise ScenarioNotFoundError("Scenario not found")
    await get_owned_environment(
        db, environment_id=scenario.environment_id, user_id=user_id
    )
    await scenario_repo.delete_scenario(db, scenario)
    await invalidate("environment_summary")


async def compare_scenarios(
    db: AsyncSession,
    *,
    environment_id: int,
    user_id: int,
    ids: str,
) -> ScenarioCompareResponse:
    await get_owned_environment(db, environment_id=environment_id, user_id=user_id)
    scenario_ids = parse_scenario_ids(ids)

    fetched = await scenario_repo.get_scenarios_by_ids(db, scenario_ids)
    scenarios_by_id = {scenario.id: scenario for scenario in fetched}

    compare_items: list[ScenarioCompareItem] = []
    for sid in scenario_ids:
        scenario = scenarios_by_id.get(sid)
        if scenario is None:
            raise ScenarioNotFoundError(f"Scenario {sid} not found")
        if scenario.environment_id != environment_id:
            raise ScenarioForbiddenError(
                f"Scenario {sid} does not belong to environment {environment_id}"
            )
        if not scenario.results:
            raise ScenarioValidationError(f"Scenario {sid} has no computed results")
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
