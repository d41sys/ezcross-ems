import asyncio

import pytest

from app.tasks.async_bridge import run_async_task


def test_run_async_task_awaits_cleanup_before_closing_loop() -> None:
    events: list[tuple[str, bool]] = []

    async def work() -> str:
        events.append(("work", asyncio.get_running_loop().is_closed()))
        return "done"

    async def cleanup() -> None:
        events.append(("cleanup", asyncio.get_running_loop().is_closed()))

    result = run_async_task(work, cleanup=cleanup)

    assert result == "done"
    assert events == [("work", False), ("cleanup", False)]
    with pytest.raises(RuntimeError):
        asyncio.get_event_loop()
