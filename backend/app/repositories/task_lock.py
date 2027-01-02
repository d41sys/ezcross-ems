"""Tells whether the process that was given a task still works on it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import func, select


class TaskAliveError(RuntimeError):
    """Another process still works on the same task."""


@asynccontextmanager
async def hold_task(task_id: str) -> AsyncIterator[None]:
    """Hold the lock of a task while this process works on it.

    Postgres lets go of it when the connection ends, so also when the process is killed. One
    that only slept still has it.
    """
    from app.core.database import engine

    async with engine.connect() as connection:
        # Without a transaction that stays open for as long as the run.
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        key = func.hashtextextended(task_id, 0)
        if not await connection.scalar(select(func.pg_try_advisory_lock(key))):
            raise TaskAliveError
        try:
            yield
        finally:
            # Ends the connection, and the lock with it. It may be lost already.
            await connection.invalidate()
