"""Confidence interval API endpoints for stochastic algorithms.

Phase 5: Statistical analysis endpoints for SAC/PPO algorithms
with multi-seed execution.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas._validators import STRICT_REQUEST_CONFIG
from app.services.optimization.confidence_intervals import compute_confidence_intervals
from app.services.optimization.schemas import ProblemInputs

router = APIRouter(tags=["confidence-intervals"])
logger = logging.getLogger(__name__)


class ConfidenceIntervalRequest(BaseModel):
    """Request schema for confidence interval computation."""

    model_config = STRICT_REQUEST_CONFIG

    inputs: ProblemInputs
    algorithm_name: str = Field(
        ..., description="Algorithm to run (must be 'sac' or 'ppo')"
    )
    n_runs: int = Field(
        default=3, ge=1, le=10, description="Number of independent runs"
    )
    seeds: list[int] | None = Field(
        default=None,
        max_length=10,
        description="Random seeds for each run (optional)",
    )


class ConfidenceIntervalResponse(BaseModel):
    """Response schema for confidence interval results."""

    algorithm: str
    status: str
    mean_cost_eur: float
    cost_std_eur: float
    cost_ci_lower_eur: float
    cost_ci_upper_eur: float
    hourly_bands: list[dict[str, Any]]
    kpis_with_confidence: dict[str, Any]
    seeds: list[int]
    n_runs: int
    metadata: dict[str, Any]


@router.post(
    "/confidence-intervals",
    response_model=ConfidenceIntervalResponse,
    status_code=status.HTTP_200_OK,
)
async def compute_confidence_intervals_endpoint(
    request: ConfidenceIntervalRequest,
    _current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Compute confidence intervals for stochastic algorithm.

    Runs the algorithm multiple times with different random seeds and computes:
    - Mean, std, and 95% CI for all KPIs
    - Hourly confidence bands for dispatch schedules
    - Statistical metadata (variance, coefficient of variation)

    Parameters
    ----------
    request : ConfidenceIntervalRequest
        Problem inputs, algorithm name, number of runs, and seeds

    Returns
    -------
    ConfidenceIntervalResponse
        Solution with confidence intervals

    Raises
    ------
    HTTPException
        400 if algorithm is not stochastic (must be SAC or PPO)
        422 if problem inputs are invalid
    """
    try:
        solution_with_ci = await asyncio.to_thread(
            compute_confidence_intervals,
            inputs=request.inputs,
            algorithm_name=request.algorithm_name,
            n_runs=request.n_runs,
            seeds=request.seeds,
        )
        return solution_with_ci.to_dict()
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception:
        logger.exception("Confidence interval computation failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Confidence interval computation failed",
        )


@router.get(
    "/confidence-intervals/supported-algorithms",
    response_model=list[str],
)
async def get_supported_algorithms(
    _current_user: User = Depends(get_current_user),
) -> list[str]:
    """Get list of algorithms that support confidence intervals.

    Returns
    -------
    list[str]
        List of stochastic algorithm names
    """
    return ["sac", "ppo"]
