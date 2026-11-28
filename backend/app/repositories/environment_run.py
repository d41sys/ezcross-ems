from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import SimulationStatus
from app.models.environment_run import EnvironmentRun


async def create_environment_run(
    db: AsyncSession,
    *,
    environment_id: int,
    algorithm: str,
    selected_simulation_ids: list[str],
    input_metadata_snapshot: dict[str, Any],
    status: SimulationStatus = SimulationStatus.PENDING,
) -> EnvironmentRun:
    environment_run = EnvironmentRun(
        environment_id=environment_id,
        algorithm=algorithm,
        selected_simulation_ids=selected_simulation_ids,
        input_metadata_snapshot=input_metadata_snapshot,
        status=status,
        started_at=datetime.now(UTC) if status == SimulationStatus.RUNNING else None,
        completed_at=datetime.now(UTC)
        if status in (SimulationStatus.COMPLETED, SimulationStatus.FAILED)
        else None,
    )
    db.add(environment_run)
    await db.commit()
    await db.refresh(environment_run)
    return environment_run


async def get_environment_run(
    db: AsyncSession,
    run_id: int,
) -> EnvironmentRun | None:
    result = await db.execute(select(EnvironmentRun).where(EnvironmentRun.id == run_id))
    return result.scalar_one_or_none()


async def list_environment_runs(
    db: AsyncSession,
    environment_id: int,
) -> list[EnvironmentRun]:
    """Return all runs for a given environment, newest first."""
    result = await db.execute(
        select(EnvironmentRun)
        .where(EnvironmentRun.environment_id == environment_id)
        .order_by(EnvironmentRun.created_at.desc())
    )
    return list(result.scalars().all())


async def update_environment_run_status(
    db: AsyncSession,
    environment_run: EnvironmentRun,
    *,
    status: SimulationStatus,
    error_message: str | None = None,
) -> EnvironmentRun:
    environment_run.status = status
    environment_run.error_message = error_message

    if status == SimulationStatus.RUNNING and environment_run.started_at is None:
        environment_run.started_at = datetime.now(UTC)

    if status in (SimulationStatus.COMPLETED, SimulationStatus.FAILED):
        environment_run.completed_at = datetime.now(UTC)

    await db.commit()
    await db.refresh(environment_run)
    return environment_run


async def update_environment_run_results(
    db: AsyncSession,
    environment_run: EnvironmentRun,
    *,
    result_summary: dict[str, Any],
    status: SimulationStatus = SimulationStatus.COMPLETED,
) -> EnvironmentRun:
    environment_run.result_summary = result_summary
    environment_run.status = status
    environment_run.completed_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(environment_run)
    return environment_run
