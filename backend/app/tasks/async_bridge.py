"""Helpers for running async services from synchronous Celery tasks."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

AsyncCleanup = Callable[[], Awaitable[None]]


async def _dispose_database_engine() -> None:
    from app.core.database import engine

    await engine.dispose()


async def _run_with_cleanup[T](
    coro_factory: Callable[[], Awaitable[T]], cleanup: AsyncCleanup | None
) -> T:
    try:
        return await coro_factory()
    finally:
        if cleanup is not None:
            await cleanup()


def run_async_task[T](
    coro_factory: Callable[[], Awaitable[T]],
    *,
    cleanup: AsyncCleanup | None = _dispose_database_engine,
) -> T:
    """Run an async task on a private loop and clean async resources before close."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(_run_with_cleanup(coro_factory, cleanup))
    finally:
        asyncio.set_event_loop(None)
        loop.close()
