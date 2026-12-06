"""Helpers for running async services from synchronous Celery tasks."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

AsyncCleanup = Callable[[], Awaitable[None]]
MAX_ERROR_MESSAGE_LENGTH = 2000


def truncate_error_message(
    message: str,
    *,
    max_length: int = MAX_ERROR_MESSAGE_LENGTH,
) -> str:
    """Truncate an error message to safely fit fixed-width DB error columns."""
    if len(message) <= max_length:
        return message
    if max_length <= 3:
        return message[:max_length]
    return f"{message[: max_length - 3]}..."


async def _dispose_database_engine() -> None:
    from app.core.database import engine

    await engine.dispose()


async def _run_with_cleanup[T](
    coro_factory: Callable[[], Awaitable[T]], cleanup: AsyncCleanup | None
) -> T:
    primary_exc: BaseException | None = None
    try:
        return await coro_factory()
    except BaseException as exc:
        primary_exc = exc
        raise
    finally:
        if cleanup is not None:
            try:
                await cleanup()
            except Exception:
                if primary_exc is not None:
                    logger.exception(
                        "Async task cleanup failed after primary error; "
                        "preserving primary exception"
                    )
                else:
                    logger.exception("Async task cleanup failed")
                    raise


def _cancel_pending_tasks(loop: asyncio.AbstractEventLoop) -> None:
    """Cancel and drain any lingering tasks left on the private event loop."""
    pending = asyncio.all_tasks(loop)
    if not pending:
        return
    for task in pending:
        task.cancel()
    try:
        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
    except Exception:
        logger.exception("Error draining cancelled tasks on private event loop")
        return
    for task in pending:
        if task.cancelled():
            continue
        exc = task.exception()
        if exc is not None:
            logger.warning(
                "Unhandled exception in cancelled background task %r: %r",
                task.get_name(),
                exc,
            )


def _shutdown_loop_resources(loop: asyncio.AbstractEventLoop) -> None:
    """Cancel lingering tasks and shut down async generators and default executor."""
    _cancel_pending_tasks(loop)
    try:
        loop.run_until_complete(loop.shutdown_asyncgens())
    except Exception:
        logger.exception("Error shutting down async generators on private event loop")
    try:
        loop.run_until_complete(loop.shutdown_default_executor())
    except Exception:
        logger.exception("Error shutting down default executor on private event loop")


def run_async_task[T](
    coro_factory: Callable[[], Awaitable[T]],
    *,
    cleanup: AsyncCleanup | None = _dispose_database_engine,
) -> T:
    """Run an async task on a private loop and clean async resources before close.

    Exception & resource cleanup semantics:
    - If ``coro_factory()`` raises and ``cleanup()`` also raises, the cleanup
      error is logged and suppressed so the original root-cause exception is
      never masked.
    - If ``coro_factory()`` succeeds and ``cleanup()`` raises, the cleanup
      error is logged and propagated.
    - Before closing the private event loop, any lingering background tasks are
      cancelled and drained, async generators are shut down, the default
      executor is shut down, and the thread's current event loop is cleared.
    """
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(_run_with_cleanup(coro_factory, cleanup))
    finally:
        try:
            _shutdown_loop_resources(loop)
        finally:
            asyncio.set_event_loop(None)
            loop.close()
