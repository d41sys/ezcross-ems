"""Building-level algorithm comparison endpoints (rule-based vs MILP vs MPC)."""

from __future__ import annotations

import importlib
import logging
import math
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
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

logger = logging.getLogger(__name__)
router = APIRouter(tags=["comparisons"])

_MAX_SKIP = 10_000
_MAX_LIMIT = 200
_MAX_DISPATCH_STEPS = 35_136  # 366 days * 96 15-minute intervals


def _load_enqueue_error_types() -> tuple[type[Exception], ...]:
    error_types: list[type[Exception]] = [OSError, RuntimeError]
    for module_name, attr_name in (
        ("celery.exceptions", "CeleryError"),
        ("kombu.exceptions", "KombuError"),
    ):
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        exc_type = getattr(module, attr_name, None)
        if isinstance(exc_type, type) and issubclass(exc_type, Exception):
            error_types.append(exc_type)
    return tuple(error_types)


_ENQUEUE_ERROR_TYPES = _load_enqueue_error_types()


def _validate_comparison_payload(payload: AlgorithmComparisonCreate) -> None:
    """Validate finite numeric bounds and physical invariants on comparison inputs."""
    numeric_fields = {
        "pv_factor": payload.pv_factor,
        "bat_capacity_kwh": payload.bat_capacity_kwh,
        "bat_power_kw": payload.bat_power_kw,
        "soc_min": payload.soc_min,
        "soc_max": payload.soc_max,
        "soc_initial": payload.soc_initial,
        "charge_efficiency": payload.charge_efficiency,
        "discharge_efficiency": payload.discharge_efficiency,
        "power_contract_kw": payload.power_contract_kw,
    }
    for field_name, value in numeric_fields.items():
        if not math.isfinite(value):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"{field_name} must be a finite number",
            )
    if payload.soc_min >= payload.soc_max:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="soc_min must be strictly less than soc_max",
        )
    if not (payload.soc_min <= payload.soc_initial <= payload.soc_max):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="soc_initial must lie between soc_min and soc_max",
        )
    if payload.mpc_step_hours > payload.mpc_horizon_hours:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="mpc_step_hours cannot exceed mpc_horizon_hours",
        )


def _validate_dispatch_dict(dispatch: Any, label: str) -> dict[str, list[float]]:
    if not isinstance(dispatch, dict):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Stored {label} dispatch payload is malformed",
        )
    validated: dict[str, list[float]] = {}
    for key, series in dispatch.items():
        if not isinstance(key, str) or not isinstance(series, list):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Stored {label} dispatch payload is malformed",
            )
        if len(series) > _MAX_DISPATCH_STEPS:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Stored {label} dispatch exceeds maximum supported length",
            )
        floats: list[float] = []
        for point in series:
            if isinstance(point, bool) or not isinstance(point, (int, float)):
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Stored {label} dispatch contains non-numeric values",
                )
            numeric = float(point)
            if not math.isfinite(numeric):
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Stored {label} dispatch contains non-finite values",
                )
            floats.append(numeric)
        validated[key] = floats
    return validated


def _build_dispatch_timestamps(
    year: int,
    rule_based_dispatch: dict[str, list[float]],
) -> list[str]:
    demand = rule_based_dispatch.get("demand")
    if not demand:
        return [f"{year}-01-01T00:00:00"]
    start = datetime(year, 1, 1)
    return [
        (start + timedelta(hours=index)).isoformat() for index in range(len(demand))
    ]


async def _get_comparison_or_404(
    db: AsyncSession,
    comparison_id: int,
    user_id: int,
) -> AlgorithmComparison:
    comparison = await get_algorithm_comparison(db, comparison_id)
    if comparison is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Comparison not found"
        )
    try:
        await _get_building_or_404(db, comparison.building_id, user_id)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Comparison not found",
            ) from exc
        raise
    return comparison


@router.post(
    "/buildings/{building_id}/comparisons",
    response_model=AlgorithmComparisonResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_comparison_endpoint(
    building_id: Annotated[int, Path(ge=1)],
    payload: AlgorithmComparisonCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AlgorithmComparisonResponse:
    """Create and enqueue a building algorithm comparison run."""
    _validate_comparison_payload(payload)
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
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Demand and PV profiles must be uploaded before running a comparison"
            ),
        )

    comparison = await create_algorithm_comparison(
        db,
        building_id=building_id,
        payload=payload,
    )
    try:
        task = run_comparison_task.delay(comparison.id)
    except _ENQUEUE_ERROR_TYPES as exc:
        logger.exception("Failed to enqueue comparison task %s", comparison.id)
        await update_algorithm_comparison_status(
            db,
            comparison,
            status=ComparisonStatus.FAILED,
            error_message="Failed to enqueue comparison task",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Comparison task queue is temporarily unavailable",
        ) from exc

    comparison = await update_algorithm_comparison_status(
        db,
        comparison,
        status=ComparisonStatus.PENDING,
        task_id=str(task.id) if getattr(task, "id", None) is not None else None,
    )
    return AlgorithmComparisonResponse.model_validate(comparison)


@router.get(
    "/buildings/{building_id}/comparisons",
    response_model=list[AlgorithmComparisonResponse],
)
async def list_comparisons_endpoint(
    building_id: int = Path(..., ge=1),
    skip: int = Query(default=0, ge=0, le=_MAX_SKIP),
    limit: int = Query(default=50, ge=1, le=_MAX_LIMIT),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[AlgorithmComparisonResponse]:
    """List algorithm comparisons for an owned building with bounded pagination."""
    await _get_building_or_404(db, building_id, current_user.id)
    comparisons = await list_algorithm_comparisons(
        db, building_id=building_id, skip=skip, limit=limit
    )
    return [AlgorithmComparisonResponse.model_validate(item) for item in comparisons]


@router.get(
    "/comparisons/{comparison_id}",
    response_model=AlgorithmComparisonResponse,
)
async def get_comparison_endpoint(
    comparison_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AlgorithmComparisonResponse:
    """Return a single owned algorithm comparison."""
    comparison = await _get_comparison_or_404(db, comparison_id, current_user.id)
    return AlgorithmComparisonResponse.model_validate(comparison)


@router.get(
    "/comparisons/{comparison_id}/dispatch",
    response_model=AlgorithmComparisonDispatchResponse,
)
async def get_comparison_dispatch_endpoint(
    comparison_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AlgorithmComparisonDispatchResponse:
    """Return validated dispatch time-series for a completed comparison."""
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
    rule_based = _validate_dispatch_dict(comparison.rule_based_dispatch, "rule-based")
    milp = _validate_dispatch_dict(comparison.milp_dispatch, "MILP")
    mpc = _validate_dispatch_dict(comparison.mpc_dispatch, "MPC")
    timestamps = _build_dispatch_timestamps(comparison.year, rule_based)
    return AlgorithmComparisonDispatchResponse(
        timestamps=timestamps,
        rule_based=rule_based,
        milp=milp,
        mpc=mpc,
    )


@router.delete(
    "/comparisons/{comparison_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_comparison_endpoint(
    comparison_id: int = Path(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    """Delete an owned algorithm comparison."""
    comparison = await _get_comparison_or_404(db, comparison_id, current_user.id)
    await delete_algorithm_comparison(db, comparison)
