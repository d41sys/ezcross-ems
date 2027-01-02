from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import SimulationStatus
from app.models.environment_run import EnvironmentRun
from app.repositories.run_handover import lock_run

MAX_PAGE_LIMIT = 1000
_MAX_ALGORITHM_LENGTH = 120
_MAX_ERROR_MESSAGE_LENGTH = 2000


def _clamp_pagination(skip: int, limit: int) -> tuple[int, int]:
    """Clamp offset and limit into safe, bounded SQL pagination values."""
    return max(0, skip), max(1, min(limit, MAX_PAGE_LIMIT))


async def create_environment_run(
    db: AsyncSession,
    *,
    environment_id: int,
    algorithm: str,
    selected_simulation_ids: Sequence[str],
    input_metadata_snapshot: dict[str, Any],
    status: SimulationStatus = SimulationStatus.PENDING,
) -> EnvironmentRun:
    """Create a new environment run record with validated metadata and timestamps."""
    cleaned_algorithm = algorithm.strip()
    if not cleaned_algorithm or len(cleaned_algorithm) > _MAX_ALGORITHM_LENGTH:
        raise ValueError(
            f"algorithm must be 1..{_MAX_ALGORITHM_LENGTH} non-whitespace characters"
        )

    now = datetime.now(UTC)
    environment_run = EnvironmentRun(
        environment_id=environment_id,
        algorithm=cleaned_algorithm,
        selected_simulation_ids=list(selected_simulation_ids),
        input_metadata_snapshot=dict(input_metadata_snapshot),
        status=status,
        started_at=now if status == SimulationStatus.RUNNING else None,
        completed_at=now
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
    *,
    environment_id: int | None = None,
) -> EnvironmentRun | None:
    """Fetch an environment run by ID, optionally scoped to an environment."""
    stmt = select(EnvironmentRun).where(EnvironmentRun.id == run_id)
    if environment_id is not None:
        stmt = stmt.where(EnvironmentRun.environment_id == environment_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_environment_runs(
    db: AsyncSession,
    environment_id: int,
    *,
    skip: int = 0,
    limit: int = 200,
) -> list[EnvironmentRun]:
    """Return runs for a given environment, newest first with bounded pagination."""
    safe_skip, safe_limit = _clamp_pagination(skip, limit)
    result = await db.execute(
        select(EnvironmentRun)
        .where(EnvironmentRun.environment_id == environment_id)
        .order_by(EnvironmentRun.created_at.desc(), EnvironmentRun.id.desc())
        .offset(safe_skip)
        .limit(safe_limit)
    )
    return list(result.scalars().all())


async def update_environment_run_status(
    db: AsyncSession,
    environment_run: EnvironmentRun,
    *,
    status: SimulationStatus,
    error_message: str | None = None,
) -> EnvironmentRun:
    """Transition an environment run status and safely bound error_message length."""
    await lock_run(db, environment_run)
    environment_run.status = status
    environment_run.error_message = (
        error_message[:_MAX_ERROR_MESSAGE_LENGTH] if error_message is not None else None
    )

    now = datetime.now(UTC)
    if status == SimulationStatus.RUNNING and environment_run.started_at is None:
        environment_run.started_at = now

    if status in (SimulationStatus.COMPLETED, SimulationStatus.FAILED):
        environment_run.completed_at = now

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
    """Persist run results, update status, and record completion timestamp."""
    await lock_run(db, environment_run)
    environment_run.result_summary = dict(result_summary)
    environment_run.status = status
    if status == SimulationStatus.COMPLETED:
        environment_run.error_message = None
    if status in (SimulationStatus.COMPLETED, SimulationStatus.FAILED):
        environment_run.completed_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(environment_run)
    return environment_run
