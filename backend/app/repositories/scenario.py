from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.scenario import Scenario


async def get_scenarios(
    db: AsyncSession, environment_id: int, skip: int = 0, limit: int = 50
) -> list[Scenario]:
    result = await db.execute(
        select(Scenario)
        .where(Scenario.environment_id == environment_id)
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


async def count_scenarios(db: AsyncSession, environment_id: int) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(Scenario)
        .where(Scenario.environment_id == environment_id)
    )
    return result.scalar_one()


async def get_scenario(db: AsyncSession, scenario_id: int) -> Scenario | None:
    result = await db.execute(select(Scenario).where(Scenario.id == scenario_id))
    return result.scalar_one_or_none()


async def create_scenario(
    db: AsyncSession,
    environment_id: int,
    name: str,
    strategy: str,
    parameters: dict[str, Any] | None,
    results: dict[str, Any] | None,
) -> Scenario:
    scenario = Scenario(
        environment_id=environment_id,
        name=name,
        strategy=strategy,
        parameters=parameters,
        results=results,
    )
    db.add(scenario)
    await db.commit()
    await db.refresh(scenario)
    return scenario


async def update_scenario_results(
    db: AsyncSession, scenario: Scenario, results_dict: dict[str, Any]
) -> Scenario:
    scenario.results = results_dict
    await db.commit()
    await db.refresh(scenario)
    return scenario


async def delete_scenario(db: AsyncSession, scenario: Scenario) -> None:
    await db.delete(scenario)
    await db.commit()
