"""Repository for optimization strategies scoped to scenarios."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import SimulationScope
from app.models.environment import Environment
from app.models.scenario import Scenario
from app.models.strategy import Strategy
from app.schemas.strategy import StrategyCreate

DEFAULT_LIMIT = 100
MAX_LIMIT = 1000


def _clamp_pagination(skip: int, limit: int) -> tuple[int, int]:
    """Clamp pagination inputs to safe non-negative bounded values."""
    safe_skip = max(0, skip)
    safe_limit = min(max(limit, 0), MAX_LIMIT)
    return safe_skip, safe_limit


def _validate_scope_target(
    scope: SimulationScope,
    building_id: int | None,
    lec_id: int | None,
) -> None:
    """Enforce the ``ck_strategy_scope_target`` invariant before database persistence."""
    if scope == SimulationScope.BUILDING:
        if building_id is None or building_id <= 0 or lec_id is not None:
            raise ValueError(
                "BUILDING scope requires a positive building_id and lec_id=None"
            )
    elif scope == SimulationScope.LEC:
        if lec_id is None or lec_id <= 0 or building_id is not None:
            raise ValueError(
                "LEC scope requires a positive lec_id and building_id=None"
            )
    elif scope == SimulationScope.NETWORK:
        if building_id is not None or lec_id is not None:
            raise ValueError(
                "NETWORK scope requires both building_id=None and lec_id=None"
            )


async def create_strategy(
    db: AsyncSession, scenario_id: int, data: StrategyCreate
) -> Strategy:
    """Create a validated strategy bound to ``scenario_id``."""
    if scenario_id <= 0:
        raise ValueError("scenario_id must be positive")
    normalized_name = data.name.strip()
    if not normalized_name:
        raise ValueError("name must not be empty")
    _validate_scope_target(data.scope, data.building_id, data.lec_id)

    payload = data.model_dump()
    payload["name"] = normalized_name
    strategy = Strategy(scenario_id=scenario_id, **payload)
    db.add(strategy)
    await db.commit()
    await db.refresh(strategy)
    return strategy


async def get_strategy(
    db: AsyncSession,
    strategy_id: int,
    *,
    scenario_id: int | None = None,
    user_id: int | None = None,
) -> Strategy | None:
    """Fetch a strategy by ID with optional scenario and tenant owner scoping."""
    if strategy_id <= 0:
        return None
    if scenario_id is not None and scenario_id <= 0:
        return None
    if user_id is not None and user_id <= 0:
        return None

    stmt = select(Strategy).where(Strategy.id == strategy_id)
    if scenario_id is not None:
        stmt = stmt.where(Strategy.scenario_id == scenario_id)
    if user_id is not None:
        stmt = (
            stmt.join(Scenario, Strategy.scenario_id == Scenario.id)
            .join(Environment, Scenario.environment_id == Environment.id)
            .where(Environment.user_id == user_id)
        )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_strategies_by_ids(
    db: AsyncSession,
    strategy_ids: Sequence[int],
    *,
    scenario_id: int | None = None,
    user_id: int | None = None,
) -> list[Strategy]:
    """Fetch strategies by ID with empty-list short-circuit and optional scoping."""
    valid_ids = list(dict.fromkeys(sid for sid in strategy_ids if sid > 0))
    if not valid_ids:
        return []
    if scenario_id is not None and scenario_id <= 0:
        return []
    if user_id is not None and user_id <= 0:
        return []

    stmt = select(Strategy).where(Strategy.id.in_(valid_ids))
    if scenario_id is not None:
        stmt = stmt.where(Strategy.scenario_id == scenario_id)
    if user_id is not None:
        stmt = (
            stmt.join(Scenario, Strategy.scenario_id == Scenario.id)
            .join(Environment, Scenario.environment_id == Environment.id)
            .where(Environment.user_id == user_id)
        )
    stmt = stmt.order_by(Strategy.id.asc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_strategies_by_scenario(
    db: AsyncSession,
    scenario_id: int,
    skip: int = 0,
    limit: int = DEFAULT_LIMIT,
    *,
    user_id: int | None = None,
) -> list[Strategy]:
    """List strategies belonging to ``scenario_id`` with bounded pagination."""
    if scenario_id <= 0:
        return []
    if user_id is not None and user_id <= 0:
        return []
    safe_skip, safe_limit = _clamp_pagination(skip, limit)
    if safe_limit == 0:
        return []

    stmt = select(Strategy).where(Strategy.scenario_id == scenario_id)
    if user_id is not None:
        stmt = (
            stmt.join(Scenario, Strategy.scenario_id == Scenario.id)
            .join(Environment, Scenario.environment_id == Environment.id)
            .where(Environment.user_id == user_id)
        )
    stmt = stmt.order_by(Strategy.id.asc()).offset(safe_skip).limit(safe_limit)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def delete_strategy(db: AsyncSession, strategy: Strategy) -> None:
    """Delete a strategy row."""
    await db.delete(strategy)
    await db.commit()
