from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.strategy import Strategy
from app.schemas.strategy import StrategyCreate


async def create_strategy(
    db: AsyncSession, scenario_id: int, data: StrategyCreate
) -> Strategy:
    strategy = Strategy(scenario_id=scenario_id, **data.model_dump())
    db.add(strategy)
    await db.commit()
    await db.refresh(strategy)
    return strategy


async def get_strategy(db: AsyncSession, strategy_id: int) -> Strategy | None:
    result = await db.execute(select(Strategy).where(Strategy.id == strategy_id))
    return result.scalar_one_or_none()


async def get_strategies_by_scenario(
    db: AsyncSession, scenario_id: int
) -> list[Strategy]:
    result = await db.execute(
        select(Strategy).where(Strategy.scenario_id == scenario_id)
    )
    return list(result.scalars().all())


async def delete_strategy(db: AsyncSession, strategy: Strategy) -> None:
    await db.delete(strategy)
    await db.commit()
