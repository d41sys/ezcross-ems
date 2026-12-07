"""Repository for environment-scoped scenarios."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ScenarioStrategy
from app.models.environment import Environment
from app.models.scenario import Scenario

DEFAULT_LIMIT = 50
MAX_LIMIT = 500


def _clamp_pagination(skip: int, limit: int) -> tuple[int, int]:
    """Clamp pagination inputs to safe non-negative bounded values."""
    safe_skip = max(0, skip)
    safe_limit = min(max(limit, 0), MAX_LIMIT)
    return safe_skip, safe_limit


async def get_scenarios(
    db: AsyncSession,
    environment_id: int,
    skip: int = 0,
    limit: int = DEFAULT_LIMIT,
    *,
    user_id: int | None = None,
) -> list[Scenario]:
    """List scenarios in ``environment_id`` with bounded pagination and optional owner scope."""
    if environment_id <= 0:
        return []
    if user_id is not None and user_id <= 0:
        return []
    safe_skip, safe_limit = _clamp_pagination(skip, limit)
    if safe_limit == 0:
        return []

    stmt = select(Scenario).where(Scenario.environment_id == environment_id)
    if user_id is not None:
        stmt = stmt.join(Environment, Scenario.environment_id == Environment.id).where(
            Environment.user_id == user_id
        )
    stmt = stmt.order_by(Scenario.id.asc()).offset(safe_skip).limit(safe_limit)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def count_scenarios(
    db: AsyncSession,
    environment_id: int,
    *,
    user_id: int | None = None,
) -> int:
    """Count scenarios in ``environment_id``, optionally scoped to ``user_id``."""
    if environment_id <= 0:
        return 0
    if user_id is not None and user_id <= 0:
        return 0

    stmt = (
        select(func.count())
        .select_from(Scenario)
        .where(Scenario.environment_id == environment_id)
    )
    if user_id is not None:
        stmt = stmt.join(Environment, Scenario.environment_id == Environment.id).where(
            Environment.user_id == user_id
        )
    result = await db.execute(stmt)
    return int(result.scalar_one())


async def get_scenario(
    db: AsyncSession,
    scenario_id: int,
    *,
    environment_id: int | None = None,
    user_id: int | None = None,
) -> Scenario | None:
    """Fetch a scenario by ID with optional environment and owner scoping."""
    if scenario_id <= 0:
        return None
    if environment_id is not None and environment_id <= 0:
        return None
    if user_id is not None and user_id <= 0:
        return None

    stmt = select(Scenario).where(Scenario.id == scenario_id)
    if environment_id is not None:
        stmt = stmt.where(Scenario.environment_id == environment_id)
    if user_id is not None:
        stmt = stmt.join(Environment, Scenario.environment_id == Environment.id).where(
            Environment.user_id == user_id
        )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_scenarios_by_ids(
    db: AsyncSession,
    scenario_ids: Sequence[int],
    *,
    environment_id: int | None = None,
    user_id: int | None = None,
) -> list[Scenario]:
    """Fetch scenarios by ID with empty-list short-circuit and optional tenant scoping."""
    valid_ids = list(dict.fromkeys(sid for sid in scenario_ids if sid > 0))
    if not valid_ids:
        return []
    if environment_id is not None and environment_id <= 0:
        return []
    if user_id is not None and user_id <= 0:
        return []

    stmt = select(Scenario).where(Scenario.id.in_(valid_ids))
    if environment_id is not None:
        stmt = stmt.where(Scenario.environment_id == environment_id)
    if user_id is not None:
        stmt = stmt.join(Environment, Scenario.environment_id == Environment.id).where(
            Environment.user_id == user_id
        )
    stmt = stmt.order_by(Scenario.id.asc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def create_scenario(
    db: AsyncSession,
    environment_id: int,
    name: str,
    strategy: ScenarioStrategy | str,
    parameters: dict[str, Any] | None,
    results: dict[str, Any] | None,
) -> Scenario:
    """Create a validated scenario under ``environment_id``."""
    if environment_id <= 0:
        raise ValueError("environment_id must be positive")
    normalized_name = name.strip()
    if not normalized_name:
        raise ValueError("name must not be empty")
    normalized_strategy = ScenarioStrategy(strategy)

    scenario = Scenario(
        environment_id=environment_id,
        name=normalized_name,
        strategy=normalized_strategy,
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
    """Persist scenario result KPIs."""
    scenario.results = results_dict
    await db.commit()
    await db.refresh(scenario)
    return scenario


async def delete_scenario(db: AsyncSession, scenario: Scenario) -> None:
    """Delete a scenario row."""
    await db.delete(scenario)
    await db.commit()
