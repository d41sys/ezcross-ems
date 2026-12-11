"""Async SQLAlchemy engine, session factory, declarative base, and FastAPI DB dependency."""

import logging
import math
from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import Settings, settings
from app.core.constants import (
    MAX_DB_MAX_OVERFLOW,
    MAX_DB_POOL_RECYCLE_SECONDS,
    MAX_DB_POOL_SIZE,
    MAX_DB_POOL_TIMEOUT_SECONDS,
)

logger = logging.getLogger(__name__)


def _validate_pool_config(
    *,
    pool_size: int,
    max_overflow: int,
    pool_timeout: float,
    pool_recycle: int,
) -> None:
    if (
        isinstance(pool_size, bool)
        or not isinstance(pool_size, int)
        or not (1 <= pool_size <= MAX_DB_POOL_SIZE)
    ):
        raise ValueError(
            f"DB pool_size must be an integer between 1 and {MAX_DB_POOL_SIZE}."
        )
    if (
        isinstance(max_overflow, bool)
        or not isinstance(max_overflow, int)
        or not (0 <= max_overflow <= MAX_DB_MAX_OVERFLOW)
    ):
        raise ValueError(
            f"DB max_overflow must be an integer between 0 and {MAX_DB_MAX_OVERFLOW}."
        )
    if (
        isinstance(pool_timeout, bool)
        or not isinstance(pool_timeout, (int, float))
        or not math.isfinite(pool_timeout)
        or pool_timeout <= 0.0
        or pool_timeout > MAX_DB_POOL_TIMEOUT_SECONDS
    ):
        raise ValueError(
            f"DB pool_timeout must be a finite number in (0, {MAX_DB_POOL_TIMEOUT_SECONDS}]."
        )
    if (
        isinstance(pool_recycle, bool)
        or not isinstance(pool_recycle, int)
        or not (1 <= pool_recycle <= MAX_DB_POOL_RECYCLE_SECONDS)
    ):
        raise ValueError(
            f"DB pool_recycle must be an integer between 1 and {MAX_DB_POOL_RECYCLE_SECONDS}."
        )


def build_async_engine(app_settings: Settings = settings) -> AsyncEngine:
    """Create a hardened async SQLAlchemy engine from validated application settings."""
    _validate_pool_config(
        pool_size=app_settings.DB_POOL_SIZE,
        max_overflow=app_settings.DB_MAX_OVERFLOW,
        pool_timeout=app_settings.DB_POOL_TIMEOUT_SECONDS,
        pool_recycle=app_settings.DB_POOL_RECYCLE_SECONDS,
    )
    # pool_pre_ping: a connection the server closed while idle is replaced instead of failing the request (#268)
    return create_async_engine(
        app_settings.DATABASE_URL,
        echo=False,
        pool_pre_ping=True,
        pool_size=app_settings.DB_POOL_SIZE,
        max_overflow=app_settings.DB_MAX_OVERFLOW,
        pool_timeout=app_settings.DB_POOL_TIMEOUT_SECONDS,
        pool_recycle=app_settings.DB_POOL_RECYCLE_SECONDS,
    )


engine: AsyncEngine = build_async_engine(settings)
AsyncSessionLocal: async_sessionmaker[AsyncSession] = async_sessionmaker(
    engine, expire_on_commit=False
)


class Base(DeclarativeBase):
    pass


async def dispose_engine(target_engine: AsyncEngine | None = None) -> None:
    """Safely dispose of an async SQLAlchemy engine."""
    active_engine = engine if target_engine is None else target_engine
    await active_engine.dispose()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Yield a scoped async DB session with safe commit, rollback, and close cleanup."""
    session = AsyncSessionLocal()
    had_error = False
    try:
        yield session
        if session.in_transaction():
            await session.commit()
    except BaseException:
        had_error = True
        try:
            await session.rollback()
        except Exception:
            logger.exception("Database session rollback failed during error cleanup")
        raise
    finally:
        try:
            await session.close()
        except Exception:
            logger.exception("Database session close failed during cleanup")
            if not had_error:
                raise
