"""Tells whether another process works on a run."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import func, select


class RunHeldError(RuntimeError):
    """Another process still works on the same run."""


@asynccontextmanager
async def hold_run(name: str) -> AsyncIterator[None]:
    """Hold the lock of a run, like ``simulation:42``, while this process works on it.

    Postgres lets go of it when the connection ends, so also when the process is killed. One
    that only slept still has it.
    """
    from app.core.database import engine

    async with engine.connect() as connection:
        # Without a transaction that stays open for as long as the run.
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        key = func.hashtextextended(name, 0)
        if not await connection.scalar(select(func.pg_try_advisory_lock(key))):
            raise RunHeldError
        try:
            yield
        finally:
            # Ends the connection, and the lock with it. It may be lost already.
            await connection.invalidate()
