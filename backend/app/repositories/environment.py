from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.environment import Environment


async def count_environments(db: AsyncSession, user_id: int) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(Environment)
        .where(Environment.user_id == user_id)
    )
    return result.scalar_one()


async def get_environments(
    db: AsyncSession, user_id: int, skip: int = 0, limit: int = 50
) -> list[Environment]:
    result = await db.execute(
        select(Environment)
        .where(Environment.user_id == user_id)
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


async def get_environment(db: AsyncSession, environment_id: int) -> Environment | None:
    result = await db.execute(
        select(Environment).where(Environment.id == environment_id)
    )
    return result.scalar_one_or_none()


async def create_environment(
    db: AsyncSession, user_id: int, **kwargs: object
) -> Environment:
    environment = Environment(user_id=user_id, **kwargs)
    db.add(environment)
    await db.commit()
    await db.refresh(environment)
    return environment


async def update_environment(
    db: AsyncSession, environment: Environment, **kwargs: object
) -> Environment:
    for k, v in kwargs.items():
        if v is not None:
            setattr(environment, "metadata_" if k == "metadata" else k, v)
    await db.commit()
    await db.refresh(environment)
    return environment


async def delete_environment(db: AsyncSession, environment: Environment) -> None:
    await db.delete(environment)
    await db.commit()
