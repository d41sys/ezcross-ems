from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.algorithm_comparison import AlgorithmComparison
from app.models.enums import ComparisonStatus
from app.schemas.comparison import AlgorithmComparisonCreate


async def create_algorithm_comparison(
    db: AsyncSession,
    *,
    building_id: int,
    payload: AlgorithmComparisonCreate,
) -> AlgorithmComparison:
    comparison = AlgorithmComparison(
        building_id=building_id,
        **payload.model_dump(),
    )
    db.add(comparison)
    await db.commit()
    await db.refresh(comparison)
    return comparison


async def get_algorithm_comparison(
    db: AsyncSession,
    comparison_id: int,
) -> AlgorithmComparison | None:
    result = await db.execute(
        select(AlgorithmComparison).where(AlgorithmComparison.id == comparison_id)
    )
    return result.scalar_one_or_none()


async def list_algorithm_comparisons(
    db: AsyncSession,
    *,
    building_id: int,
) -> list[AlgorithmComparison]:
    result = await db.execute(
        select(AlgorithmComparison)
        .where(AlgorithmComparison.building_id == building_id)
        .order_by(AlgorithmComparison.created_at.desc())
    )
    return list(result.scalars().all())


async def update_algorithm_comparison_status(
    db: AsyncSession,
    comparison: AlgorithmComparison,
    *,
    status: ComparisonStatus,
    task_id: str | None = None,
    error_message: str | None = None,
) -> AlgorithmComparison:
    comparison.status = status
    if task_id is not None:
        comparison.task_id = task_id
    if error_message is not None:
        comparison.error_message = error_message
    if status in (ComparisonStatus.COMPLETED, ComparisonStatus.FAILED):
        comparison.completed_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(comparison)
    return comparison


async def update_algorithm_comparison_results(
    db: AsyncSession,
    comparison: AlgorithmComparison,
    *,
    rule_based_dispatch: dict[str, Any],
    milp_dispatch: dict[str, Any],
    mpc_dispatch: dict[str, Any],
    rule_based_kpis: dict[str, Any],
    milp_kpis: dict[str, Any],
    mpc_kpis: dict[str, Any],
    solve_time_s: float,
) -> AlgorithmComparison:
    comparison.rule_based_dispatch = rule_based_dispatch
    comparison.milp_dispatch = milp_dispatch
    comparison.mpc_dispatch = mpc_dispatch
    comparison.rule_based_kpis = rule_based_kpis
    comparison.milp_kpis = milp_kpis
    comparison.mpc_kpis = mpc_kpis
    comparison.solve_time_s = solve_time_s
    comparison.status = ComparisonStatus.COMPLETED
    comparison.completed_at = datetime.now(UTC)
    comparison.error_message = None
    await db.commit()
    await db.refresh(comparison)
    return comparison


async def delete_algorithm_comparison(
    db: AsyncSession,
    comparison: AlgorithmComparison,
) -> None:
    await db.delete(comparison)
    await db.commit()
