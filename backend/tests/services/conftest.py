"""Conftest for pure-function tests in tests/services/.

These tests do not touch the database at all.  We override the autouse
``clean_db`` fixture with a no-op so that pytest-asyncio never tries to open
a database connection when running these tests in isolation.
"""

import pytest


@pytest.fixture(autouse=True)
async def clean_db() -> None:  # type: ignore[override]
    """No-op override: pure-function tests need no DB cleanup."""
