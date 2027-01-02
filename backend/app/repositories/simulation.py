"""Repository for simulation persistence and status tracking."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.models.building import Building
from app.models.enums import (
    AlgorithmType,
    ScenarioStrategy,
    SimulationScope,
    SimulationStatus,
)
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.repositories.run_handover import lock_run
from app.schemas.simulation import EnvironmentSimulationCreate, SimulationCreate

MAX_LIMIT = 1000
MAX_ERROR_MESSAGE_LENGTH = 2000
MAX_ALGORITHM_USED_LENGTH = 50


async def create_simulation(
    db: AsyncSession, strategy_id: int, data: SimulationCreate
) -> Simulation:
    """Create a new simulation attached to ``strategy_id``."""
    if strategy_id <= 0:
        raise ValueError("strategy_id must be positive")
    sim = Simulation(strategy_id=strategy_id, **data.model_dump())
    db.add(sim)
    await db.commit()
    await db.refresh(sim)
    return sim


async def create_environment_simulation(
    db: AsyncSession, environment_id: int, data: EnvironmentSimulationCreate
) -> tuple[Scenario, Simulation]:
    """Create a rule-based simulation with its scenario and strategy in one transaction."""
    name = data.name.strip()
    scenario = Scenario(
        environment_id=environment_id,
        name=name,
        strategy=ScenarioStrategy.SELF_CONSUMPTION,
    )
    db.add(scenario)
    await db.flush()
    strategy = Strategy(
        scenario_id=scenario.id,
        name=name,
        scope=(
            SimulationScope.BUILDING if data.lec_id is None else SimulationScope.LEC
        ),
        building_id=data.building_id,
        lec_id=data.lec_id,
        algorithm=AlgorithmType.RULE_BASED,
    )
    db.add(strategy)
    await db.flush()
    sim = Simulation(
        strategy_id=strategy.id,
        **data.model_dump(exclude={"name", "building_id", "lec_id"}),
    )
    db.add(sim)
    await db.commit()
    await db.refresh(scenario)
    await db.refresh(sim)
    return scenario, sim


async def list_environment_simulations(
    db: AsyncSession, environment_id: int
) -> list[tuple[Simulation, Strategy, str, str | None, str | None]]:
    """The newest ``MAX_LIMIT`` simulations with strategy and the names of scenario, building and community, without hourly series."""
    result = await db.execute(
        select(Simulation, Strategy, Scenario.name, Building.name, LEC.name)
        .join(Strategy, Simulation.strategy_id == Strategy.id)
        .join(Scenario, Strategy.scenario_id == Scenario.id)
        .outerjoin(Building, Strategy.building_id == Building.id)
        .outerjoin(LEC, Strategy.lec_id == LEC.id)
        .where(Scenario.environment_id == environment_id)
        .options(defer(Simulation.dispatch), defer(Simulation.forecast_data))
        .order_by(Simulation.created_at.desc(), Simulation.id.desc())
        .limit(MAX_LIMIT)
    )
    return [row._tuple() for row in result.all()]


async def count_simulations_by_environment(
    db: AsyncSession, environment_ids: Sequence[int]
) -> dict[int, int]:
    """How many simulations each environment has. One without any is left out."""
    result = await db.execute(
        select(Scenario.environment_id, func.count(Simulation.id))
        .join(Strategy, Strategy.scenario_id == Scenario.id)
        .join(Simulation, Simulation.strategy_id == Strategy.id)
        .where(Scenario.environment_id.in_(environment_ids))
        .group_by(Scenario.environment_id)
    )
    return {environment_id: count for environment_id, count in result.all()}


async def get_simulation(
    db: AsyncSession,
    simulation_id: int,
    *,
    strategy_id: int | None = None,
    user_id: int | None = None,
) -> Simulation | None:
    """Fetch a simulation by ID, optionally scoped to a strategy and/or owning user."""
    if simulation_id <= 0:
        return None
    if strategy_id is not None and strategy_id <= 0:
        return None
    if user_id is not None and user_id <= 0:
        return None

    stmt = select(Simulation).where(Simulation.id == simulation_id)
    if strategy_id is not None:
        stmt = stmt.where(Simulation.strategy_id == strategy_id)
    if user_id is not None:
        stmt = (
            stmt.join(Strategy, Simulation.strategy_id == Strategy.id)
            .join(Scenario, Strategy.scenario_id == Scenario.id)
            .join(Environment, Scenario.environment_id == Environment.id)
            .where(Environment.user_id == user_id)
        )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_simulations_by_ids(
    db: AsyncSession,
    simulation_ids: Sequence[int],
    *,
    strategy_id: int | None = None,
    user_id: int | None = None,
) -> list[Simulation]:
    """Fetch multiple simulations by ID with empty-list short-circuit and optional scoping."""
    valid_ids = list(dict.fromkeys(sid for sid in simulation_ids if sid > 0))
    if not valid_ids:
        return []
    if strategy_id is not None and strategy_id <= 0:
        return []
    if user_id is not None and user_id <= 0:
        return []

    stmt = select(Simulation).where(Simulation.id.in_(valid_ids))
    if strategy_id is not None:
        stmt = stmt.where(Simulation.strategy_id == strategy_id)
    if user_id is not None:
        stmt = (
            stmt.join(Strategy, Simulation.strategy_id == Strategy.id)
            .join(Scenario, Strategy.scenario_id == Scenario.id)
            .join(Environment, Scenario.environment_id == Environment.id)
            .where(Environment.user_id == user_id)
        )
    stmt = stmt.order_by(Simulation.id.asc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_simulations_by_strategy(
    db: AsyncSession,
    strategy_id: int,
    skip: int = 0,
    limit: int | None = None,
    *,
    user_id: int | None = None,
) -> list[Simulation]:
    """List the simulations of a strategy, newest first, without hourly series.

    All of them, unless ``limit`` asks for a page.
    """
    if strategy_id <= 0:
        return []
    if user_id is not None and user_id <= 0:
        return []

    stmt = (
        select(Simulation)
        .where(Simulation.strategy_id == strategy_id)
        .options(defer(Simulation.dispatch), defer(Simulation.forecast_data))
    )
    if user_id is not None:
        stmt = (
            stmt.join(Strategy, Simulation.strategy_id == Strategy.id)
            .join(Scenario, Strategy.scenario_id == Scenario.id)
            .join(Environment, Scenario.environment_id == Environment.id)
            .where(Environment.user_id == user_id)
        )
    stmt = stmt.order_by(Simulation.created_at.desc(), Simulation.id.desc()).offset(
        max(0, skip)
    )
    if limit is not None:
        stmt = stmt.limit(min(max(limit, 0), MAX_LIMIT))
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def update_simulation_status(
    db: AsyncSession,
    sim: Simulation,
    status: SimulationStatus,
    error_message: str | None = None,
) -> Simulation:
    """Transition simulation status, recording lifecycle timestamps and bounded error text."""
    await lock_run(db, sim)
    sim.status = status
    if status == SimulationStatus.RUNNING:
        sim.started_at = datetime.now(UTC)
    elif status in (
        SimulationStatus.COMPLETED,
        SimulationStatus.FAILED,
    ):
        sim.completed_at = datetime.now(UTC)
    if error_message is not None:
        sim.error_message = error_message[:MAX_ERROR_MESSAGE_LENGTH]
    await db.commit()
    await db.refresh(sim)
    return sim


async def update_simulation_progress(
    db: AsyncSession,
    sim: Simulation,
    progress_pct: int,
) -> Simulation:
    """Update the progress percentage for a running simulation (clamped to [0, 100]).

    This is a lightweight update that only touches the progress field,
    designed for frequent calls during simulation execution.
    """
    await lock_run(db, sim)
    sim.progress_pct = max(0, min(100, progress_pct))
    await db.commit()
    await db.refresh(sim)
    return sim


async def update_simulation_results(
    db: AsyncSession,
    sim: Simulation,
    dispatch: list[dict[str, Any]],
    kpis: dict[str, Any],
    forecast_data: dict[str, Any],
    solve_time_s: float,
    algorithm_used: str,
) -> Simulation:
    """Persist validated solver outputs onto a simulation row."""
    if (
        isinstance(solve_time_s, bool)
        or not math.isfinite(solve_time_s)
        or solve_time_s < 0.0
    ):
        raise ValueError("solve_time_s must be a non-negative finite number")
    normalized_algorithm = algorithm_used.strip()
    if not normalized_algorithm:
        raise ValueError("algorithm_used must not be empty")

    await lock_run(db, sim)
    # Simulation.dispatch is a PostgreSQL JSON column storing a list of dispatch rows.
    setattr(sim, "dispatch", dispatch)
    sim.kpis = kpis
    sim.forecast_data = forecast_data
    sim.solve_time_s = float(solve_time_s)
    sim.algorithm_used = normalized_algorithm[:MAX_ALGORITHM_USED_LENGTH]
    await db.commit()
    await db.refresh(sim)
    return sim


async def requeue_simulation(
    db: AsyncSession, sim: Simulation, task_id: str
) -> Simulation | None:
    """Make a simulation that is over wait for the worker of ``task_id``. None when it is not.

    Its results stay until a worker starts on it.
    """
    requeued = await db.scalar(
        update(Simulation)
        .where(
            Simulation.id == sim.id,
            Simulation.status.in_(
                [SimulationStatus.COMPLETED, SimulationStatus.FAILED]
            ),
        )
        .values(
            status=SimulationStatus.PENDING,
            task_id=task_id,
            progress_pct=0,
            error_message=None,
            started_at=None,
            completed_at=None,
        )
        .returning(Simulation.id)
    )
    await db.commit()
    if requeued is None:
        return None
    await db.refresh(sim)
    return sim


async def delete_simulation(db: AsyncSession, sim: Simulation) -> bool:
    """Delete a simulation. False for one that is running: it stays.

    One that waits can go. Its message may be lost, and a worker that still gets it finds
    nothing to run.
    """
    await lock_run(db, sim)
    if sim.status == SimulationStatus.RUNNING:
        await db.rollback()
        return False
    await db.delete(sim)
    await db.commit()
    return True
