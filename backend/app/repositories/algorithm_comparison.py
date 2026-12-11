import math
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.algorithm_comparison import AlgorithmComparison
from app.models.enums import ComparisonStatus
from app.schemas.comparison import AlgorithmComparisonCreate

MAX_PAGE_LIMIT = 1000
_MAX_TASK_ID_LENGTH = 255
_MAX_ERROR_MESSAGE_LENGTH = 2000


def _clamp_pagination(skip: int, limit: int) -> tuple[int, int]:
    """Clamp offset and limit into safe, bounded SQL pagination values."""
    return max(0, skip), max(1, min(limit, MAX_PAGE_LIMIT))


async def create_algorithm_comparison(
    db: AsyncSession,
    *,
    building_id: int,
    payload: AlgorithmComparisonCreate,
) -> AlgorithmComparison:
    """Create a new algorithm comparison record scoped to a building."""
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
    *,
    building_id: int | None = None,
) -> AlgorithmComparison | None:
    """Fetch an algorithm comparison by ID, optionally scoped to a building."""
    stmt = select(AlgorithmComparison).where(AlgorithmComparison.id == comparison_id)
    if building_id is not None:
        stmt = stmt.where(AlgorithmComparison.building_id == building_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_algorithm_comparisons(
    db: AsyncSession,
    *,
    building_id: int,
    skip: int = 0,
    limit: int = 200,
) -> list[AlgorithmComparison]:
    """List algorithm comparisons for a building, newest first with clamped pagination."""
    safe_skip, safe_limit = _clamp_pagination(skip, limit)
    result = await db.execute(
        select(AlgorithmComparison)
        .where(AlgorithmComparison.building_id == building_id)
        .order_by(
            AlgorithmComparison.created_at.desc(),
            AlgorithmComparison.id.desc(),
        )
        .offset(safe_skip)
        .limit(safe_limit)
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
    """Update algorithm comparison lifecycle status and optional task/error metadata."""
    comparison.status = status
    if task_id is not None:
        cleaned_task_id = task_id.strip()
        if not cleaned_task_id or len(cleaned_task_id) > _MAX_TASK_ID_LENGTH:
            raise ValueError(
                f"task_id must be 1..{_MAX_TASK_ID_LENGTH} non-whitespace characters"
            )
        comparison.task_id = cleaned_task_id
    if error_message is not None:
        comparison.error_message = error_message[:_MAX_ERROR_MESSAGE_LENGTH]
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
    """Persist algorithm comparison dispatch series and KPIs."""
    if not math.isfinite(solve_time_s) or solve_time_s < 0.0:
        raise ValueError("solve_time_s must be a finite non-negative number")

    comparison.rule_based_dispatch = dict(rule_based_dispatch)
    comparison.milp_dispatch = dict(milp_dispatch)
    comparison.mpc_dispatch = dict(mpc_dispatch)
    comparison.rule_based_kpis = dict(rule_based_kpis)
    comparison.milp_kpis = dict(milp_kpis)
    comparison.mpc_kpis = dict(mpc_kpis)
    comparison.solve_time_s = float(solve_time_s)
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
    """Delete an algorithm comparison and commit the transaction."""
    await db.delete(comparison)
    await db.commit()
