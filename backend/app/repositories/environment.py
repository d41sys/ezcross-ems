from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.environment import Environment

MAX_PAGE_LIMIT = 1000
_SERIALIZATION_FAILURE = "40001"

_MUTABLE_ENVIRONMENT_FIELDS: frozenset[str] = frozenset(
    {
        "name",
        "description",
        "environment_type",
        "status",
        "country",
        "latitude",
        "longitude",
        "weather_data",
        "metadata_",
        "workspace_id",
    }
)


def _clamp_pagination(skip: int, limit: int) -> tuple[int, int]:
    """Clamp offset and limit into safe, bounded SQL pagination values."""
    return max(0, skip), max(1, min(limit, MAX_PAGE_LIMIT))


def _normalize_environment_fields(kwargs: dict[str, object]) -> dict[str, object]:
    """Validate and normalize environment kwargs against the mutable allowlist."""
    if "metadata" in kwargs and "metadata_" in kwargs:
        raise ValueError("Cannot specify both 'metadata' and 'metadata_'")

    normalized: dict[str, object] = {}
    for key, value in kwargs.items():
        mapped_key = "metadata_" if key == "metadata" else key
        if mapped_key not in _MUTABLE_ENVIRONMENT_FIELDS:
            raise ValueError(f"Unsupported or immutable environment field: {key!r}")
        normalized[mapped_key] = value
    return normalized


async def count_environments(
    db: AsyncSession,
    user_id: int,
    *,
    workspace_id: int | None = None,
) -> int:
    """Count environments owned by a user, optionally filtered by workspace."""
    stmt = (
        select(func.count())
        .select_from(Environment)
        .where(Environment.user_id == user_id)
    )
    if workspace_id is not None:
        stmt = stmt.where(Environment.workspace_id == workspace_id)
    result = await db.execute(stmt)
    return int(result.scalar_one())


async def get_environments(
    db: AsyncSession,
    user_id: int,
    skip: int = 0,
    limit: int = 50,
    *,
    workspace_id: int | None = None,
) -> list[Environment]:
    """List environments owned by a user with clamped pagination and stable order."""
    safe_skip, safe_limit = _clamp_pagination(skip, limit)
    stmt = select(Environment).where(Environment.user_id == user_id)
    if workspace_id is not None:
        stmt = stmt.where(Environment.workspace_id == workspace_id)
    stmt = stmt.order_by(Environment.id).offset(safe_skip).limit(safe_limit)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_environment(
    db: AsyncSession,
    environment_id: int,
    *,
    user_id: int | None = None,
    workspace_id: int | None = None,
    for_update: bool = False,
) -> Environment | None:
    """Fetch an environment by ID, optionally scoped by owner or workspace.

    With ``for_update`` the row stays locked until the transaction ends, and an instance
    that the session already holds is refreshed to what the lock protects.
    """
    stmt = select(Environment).where(Environment.id == environment_id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    if user_id is not None:
        stmt = stmt.where(Environment.user_id == user_id)
    if workspace_id is not None:
        stmt = stmt.where(Environment.workspace_id == workspace_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def lock_at_one_moment(
    db: AsyncSession, environment_id: int, *, user_id: int | None = None
) -> Environment | None:
    """Lock an environment in a transaction that sees every table at the same moment.

    Otherwise an edit meanwhile would be only in the tables that are read after it.
    What ``db`` did before is committed: a transaction keeps the isolation it began with.
    Rows that ``db`` holds may have to be read again.
    """
    await db.commit()
    while True:
        await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        try:
            return await get_environment(
                db, environment_id, user_id=user_id, for_update=True
            )
        except DBAPIError as error:
            # It changed while this waited for the lock: look at it as it is now.
            if getattr(error.orig, "sqlstate", None) != _SERIALIZATION_FAILURE:
                raise
            await db.rollback()


async def create_environment(
    db: AsyncSession, user_id: int, **kwargs: object
) -> Environment:
    """Create an environment owned by user_id with validated column kwargs."""
    fields = _normalize_environment_fields(kwargs)
    environment = Environment(user_id=user_id, **fields)
    db.add(environment)
    await db.commit()
    await db.refresh(environment)
    return environment


async def update_environment(
    db: AsyncSession, environment: Environment, **kwargs: object
) -> Environment:
    """Update non-None mutable fields on an existing environment."""
    fields = _normalize_environment_fields(kwargs)
    for key, value in fields.items():
        if value is not None:
            setattr(environment, key, value)
    await db.commit()
    await db.refresh(environment)
    return environment


async def delete_environment(db: AsyncSession, environment: Environment) -> None:
    """Delete an environment and commit the transaction."""
    await db.delete(environment)
    await db.commit()
