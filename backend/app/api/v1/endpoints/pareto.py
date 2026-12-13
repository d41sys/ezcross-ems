"""Pareto frontier API endpoints for multi-objective algorithm comparison.

Phase 6: Identify non-dominated solutions and extract trade-off recommendations.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas._validators import STRICT_REQUEST_CONFIG, FiniteJsonDict
from app.services.optimization.pareto_frontier import (
    compute_pareto_frontier,
    get_trade_off_recommendations,
)

router = APIRouter(tags=["pareto"])
logger = logging.getLogger(__name__)


class AlgorithmResult(BaseModel):
    """Single algorithm result for Pareto analysis."""

    model_config = STRICT_REQUEST_CONFIG

    algorithm: str = Field(..., description="Algorithm name")
    objectives: dict[str, float] = Field(
        ...,
        max_length=20,
        description="Objective values (e.g., cost_eur, solve_time_s)",
    )
    metadata: FiniteJsonDict = Field(
        default_factory=dict, description="Additional info"
    )


class ParetoRequest(BaseModel):
    """Request schema for Pareto frontier computation."""

    model_config = STRICT_REQUEST_CONFIG

    algorithm_results: list[AlgorithmResult] = Field(
        ...,
        min_length=2,
        max_length=100,
        description="Algorithm results to compare",
    )
    objectives: list[str] | None = Field(
        default=None,
        max_length=20,
        description="Objectives to consider (default: ['cost_eur', 'solve_time_s'])",
    )
    is_maximization: dict[str, bool] | None = Field(
        default=None,
        max_length=20,
        description="Whether each objective should be maximized (default: all False)",
    )


class ParetoResponse(BaseModel):
    """Response schema for Pareto frontier results."""

    non_dominated: list[dict[str, Any]]
    dominated: list[dict[str, Any]]
    objectives: list[str]
    is_maximization: dict[str, bool]
    num_non_dominated: int
    num_total: int
    pareto_ratio: float
    recommendations: dict[str, dict[str, Any]]


@router.post(
    "/pareto-frontier",
    response_model=ParetoResponse,
    status_code=status.HTTP_200_OK,
)
async def compute_pareto_frontier_endpoint(
    request: ParetoRequest,
    _current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Compute Pareto frontier from algorithm comparison results.

    Identifies non-dominated solutions (Pareto optimal) and provides
    trade-off recommendations for multi-objective decision making.

    Parameters
    ----------
    request : ParetoRequest
        Algorithm results with objectives to compare

    Returns
    -------
    ParetoResponse
        Dominated and non-dominated solutions with recommendations

    Raises
    ------
    HTTPException
        400 if fewer than 2 algorithms provided or objectives missing
    """
    try:
        # Convert Pydantic models to dicts
        algorithm_results = [r.model_dump() for r in request.algorithm_results]

        # Compute Pareto frontier
        frontier = compute_pareto_frontier(
            algorithm_results=algorithm_results,
            objectives=request.objectives,
            is_maximization=request.is_maximization,
        )

        # Extract trade-off recommendations
        recommendations = get_trade_off_recommendations(frontier)

        response = frontier.to_dict()
        response["recommendations"] = recommendations

        return response

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception:
        logger.exception("Pareto frontier computation failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Pareto frontier computation failed",
        )
