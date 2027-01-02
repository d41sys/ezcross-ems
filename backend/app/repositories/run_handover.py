"""Gives a run to a worker, lets only that worker write to it, and takes it back."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import inspect, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstanceState

from app.models.enums import SimulationStatus
from app.models.environment_run import EnvironmentRun
from app.models.experiment import Experiment
from app.models.simulation import Simulation

type Run = type[Simulation] | type[EnvironmentRun]


class RunTakenError(RuntimeError):
    """The run was given to another worker."""


def take_run(run: Experiment | Simulation | EnvironmentRun, task_id: str) -> None:
    """Let the worker of ``task_id`` write to the run for as long as it is its own."""
    if run.task_id not in (None, task_id):
        raise RunTakenError
    state: InstanceState[Any] = inspect(run)
    state.info["task_id"] = task_id


async def lock_run(
    db: AsyncSession, run: Experiment | Simulation | EnvironmentRun
) -> None:
    """Lock the run and read its status anew. A worker that it was taken from stops."""
    state: InstanceState[Any] = inspect(run)
    if not state.persistent:
        return
    await db.refresh(run, attribute_names=["status", "task_id"], with_for_update=True)
    own = state.info.get("task_id")
    if own is not None and run.task_id not in (None, own):
        await db.rollback()
        raise RunTakenError


async def hand_over_run(
    db: AsyncSession, run: Run, run_id: int, task_id: str, *, again: bool
) -> bool:
    """Make a run wait for the worker of ``task_id``.

    False when it is done, or is under way already.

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
            task_id=task_id,
            error_message=None,
            started_at=None,
            completed_at=None,
        )
        .returning(run.id)
    )
    await db.commit()
    return taken is not None


async def fail_waiting_run(
    db: AsyncSession,
    run: Run,
    run_id: int,
    error_message: str,
    *,
    task_id: str | None = None,
) -> None:
    """Fail a run that no worker knows of: it would wait for ever.

    With ``task_id`` only while it waits for the worker of that task.
    """
    of_task = () if task_id is None else (run.task_id == task_id,)
    await db.execute(
        update(run)
        .where(run.id == run_id, run.status == SimulationStatus.PENDING, *of_task)
        .values(
            status=SimulationStatus.FAILED,
            completed_at=datetime.now(UTC),
            error_message=error_message,
        )
    )
    await db.commit()
