from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.building_profiles import _get_building_or_404
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.algorithm_comparison import AlgorithmComparison
from app.models.enums import ComparisonStatus, ProfileKind
from app.models.user import User
from app.repositories.algorithm_comparison import (
    create_algorithm_comparison,
    delete_algorithm_comparison,
    get_algorithm_comparison,
    list_algorithm_comparisons,
    update_algorithm_comparison_status,
)
from app.repositories.building_timeseries import get_building_timeseries
from app.schemas.comparison import (
    AlgorithmComparisonCreate,
    AlgorithmComparisonDispatchResponse,
    AlgorithmComparisonResponse,
)
from app.tasks.comparison_task import run_comparison_task

router = APIRouter(tags=["comparisons"])


async def _get_comparison_or_404(
    db: AsyncSession,
    comparison_id: int,
    user_id: int,
) -> AlgorithmComparison:
    comparison = await get_algorithm_comparison(db, comparison_id)
    if comparison is None:
        raise HTTPException(status_code=404, detail="Comparison not found")
    await _get_building_or_404(db, comparison.building_id, user_id)
    return comparison


@router.post(
    "/buildings/{building_id}/comparisons",
    response_model=AlgorithmComparisonResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_comparison_endpoint(
    building_id: int,
    payload: AlgorithmComparisonCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AlgorithmComparisonResponse:
    await _get_building_or_404(db, building_id, current_user.id)

    demand = await get_building_timeseries(
        db,
        building_id=building_id,
        kind=ProfileKind.DEMAND,
        year=payload.year,
    )
    pv = await get_building_timeseries(
        db,
        building_id=building_id,
        kind=ProfileKind.PV,
        year=payload.year,
    )
    if demand is None or pv is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Demand and PV profiles must be uploaded before running a comparison"
            ),
        )

    comparison = await create_algorithm_comparison(
        db,
        building_id=building_id,
        payload=payload,
    )
    task = run_comparison_task.delay(comparison.id)
    comparison = await update_algorithm_comparison_status(
        db,
        comparison,
        status=ComparisonStatus.PENDING,
        task_id=task.id,
    )
    return AlgorithmComparisonResponse.model_validate(comparison)


@router.get(
    "/buildings/{building_id}/comparisons",
    response_model=list[AlgorithmComparisonResponse],
)
async def list_comparisons_endpoint(
    building_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[AlgorithmComparisonResponse]:
    await _get_building_or_404(db, building_id, current_user.id)
    comparisons = await list_algorithm_comparisons(db, building_id=building_id)
    return [AlgorithmComparisonResponse.model_validate(item) for item in comparisons]


@router.get(
    "/comparisons/{comparison_id}",
    response_model=AlgorithmComparisonResponse,
)
async def get_comparison_endpoint(
    comparison_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AlgorithmComparisonResponse:
    comparison = await _get_comparison_or_404(db, comparison_id, current_user.id)
    return AlgorithmComparisonResponse.model_validate(comparison)


@router.get(
    "/comparisons/{comparison_id}/dispatch",
    response_model=AlgorithmComparisonDispatchResponse,
)
async def get_comparison_dispatch_endpoint(
    comparison_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AlgorithmComparisonDispatchResponse:
    comparison = await _get_comparison_or_404(db, comparison_id, current_user.id)
    if (
        comparison.rule_based_dispatch is None
        or comparison.milp_dispatch is None
        or comparison.mpc_dispatch is None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Comparison dispatch is not available yet",
        )
    timestamps = [f"{comparison.year}-01-01T00:00:00"]
    if comparison.rule_based_dispatch.get("demand"):
        from datetime import datetime, timedelta

        start = datetime(comparison.year, 1, 1)
        timestamps = [
            (start + timedelta(hours=index)).isoformat()
            for index in range(len(comparison.rule_based_dispatch["demand"]))
        ]
    return AlgorithmComparisonDispatchResponse(
        timestamps=timestamps,
        rule_based=comparison.rule_based_dispatch,
        milp=comparison.milp_dispatch,
        mpc=comparison.mpc_dispatch,
    )


@router.delete(
    "/comparisons/{comparison_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_comparison_endpoint(
    comparison_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    comparison = await _get_comparison_or_404(db, comparison_id, current_user.id)
    await delete_algorithm_comparison(db, comparison)
