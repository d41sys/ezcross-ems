from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import SimulationStatus
from app.models.simulation import Simulation
from app.schemas.simulation import SimulationCreate


async def create_simulation(
    db: AsyncSession, strategy_id: int, data: SimulationCreate
) -> Simulation:
    sim = Simulation(strategy_id=strategy_id, **data.model_dump())
    db.add(sim)
    await db.commit()
    await db.refresh(sim)
    return sim


async def get_simulation(db: AsyncSession, simulation_id: int) -> Simulation | None:
    result = await db.execute(select(Simulation).where(Simulation.id == simulation_id))
    return result.scalar_one_or_none()


async def get_simulations_by_strategy(
    db: AsyncSession, strategy_id: int
) -> list[Simulation]:
    result = await db.execute(
        select(Simulation).where(Simulation.strategy_id == strategy_id)
    )
    return list(result.scalars().all())


async def update_simulation_status(
    db: AsyncSession,
    sim: Simulation,
    status: SimulationStatus,
    error_message: str | None = None,
) -> Simulation:
    sim.status = status
    if status == SimulationStatus.RUNNING:
        sim.started_at = datetime.now(UTC)
    elif status in (
        SimulationStatus.COMPLETED,
        SimulationStatus.FAILED,
    ):
        sim.completed_at = datetime.now(UTC)
    if error_message is not None:
        sim.error_message = error_message
    await db.commit()
    await db.refresh(sim)
    return sim


async def update_simulation_progress(
    db: AsyncSession,
    sim: Simulation,
    progress_pct: int,
) -> Simulation:
    """Update the progress percentage for a running simulation.

    This is a lightweight update that only touches the progress field,
    designed for frequent calls during simulation execution.
    """
    sim.progress_pct = progress_pct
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
    sim.dispatch = dispatch  # type: ignore[assignment]
    sim.kpis = kpis
    sim.forecast_data = forecast_data
    sim.solve_time_s = solve_time_s
    sim.algorithm_used = algorithm_used
    await db.commit()
    await db.refresh(sim)
    return sim


async def delete_simulation(db: AsyncSession, sim: Simulation) -> None:
    await db.delete(sim)
    await db.commit()
