"""Gives a simulation or an environment run to a worker, and takes it back when there is none."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import SimulationStatus
from app.models.environment_run import EnvironmentRun
from app.models.simulation import Simulation

type Run = type[Simulation] | type[EnvironmentRun]


async def hand_over_run(
    db: AsyncSession, run: Run, run_id: int, *, again: bool
) -> bool:
    """Make a run wait for a worker. False when it is done, or is under way already.

    With ``again`` its job was cancelled or failed. Then a run that is still called running may
    have lost its worker.
    """
    ready = [SimulationStatus.PENDING, SimulationStatus.FAILED]
    if again:
        ready.append(SimulationStatus.RUNNING)
    taken = await db.scalar(
        update(run)
        .where(run.id == run_id, run.status.in_(ready))
        .values(
            status=SimulationStatus.PENDING,
            error_message=None,
            started_at=None,
            completed_at=None,
        )
        .returning(run.id)
    )
    await db.commit()
    return taken is not None


async def fail_waiting_run(
    db: AsyncSession, run: Run, run_id: int, error_message: str
) -> None:
    """Fail a run that no worker knows of: it would wait for ever."""
    await db.execute(
        update(run)
        .where(run.id == run_id, run.status == SimulationStatus.PENDING)
        .values(
            status=SimulationStatus.FAILED,
            completed_at=datetime.now(UTC),
            error_message=error_message,
        )
    )
    await db.commit()
