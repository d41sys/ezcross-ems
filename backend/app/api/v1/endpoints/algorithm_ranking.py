"""Algorithm ranking API endpoint for multi-criteria comparison.

Phase 6: Weighted ranking based on cost, speed, reliability, and explainability.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas._validators import STRICT_REQUEST_CONFIG
from app.services.optimization.algorithm_ranking import (
    RankingCriteria,
    get_ranking_presets,
    rank_algorithms,
)

router = APIRouter(tags=["algorithm-ranking"])
logger = logging.getLogger(__name__)


class AlgorithmMetrics(BaseModel):
    """Metrics for a single algorithm."""

    model_config = STRICT_REQUEST_CONFIG

    algorithm: str = Field(..., description="Algorithm name")
    cost_eur: float | None = Field(None, description="Total cost in EUR")
    solve_time_s: float | None = Field(None, description="Runtime in seconds")
    violations: int = Field(default=0, description="Constraint violations")
    self_consumption_pct: float | None = Field(None, description="Self-consumption %")
    self_sufficiency_pct: float | None = Field(None, description="Self-sufficiency %")


class RankingRequest(BaseModel):
    """Request schema for algorithm ranking."""

    model_config = STRICT_REQUEST_CONFIG

    algorithm_results: list[AlgorithmMetrics] = Field(
        ..., min_length=1, max_length=100, description="Algorithm results to rank"
    )
    cost_weight: float = Field(default=0.25, ge=0.0, le=1.0, description="Cost weight")
    speed_weight: float = Field(
        default=0.25, ge=0.0, le=1.0, description="Speed weight"
    )
    reliability_weight: float = Field(
        default=0.25, ge=0.0, le=1.0, description="Reliability weight"
    )
    explainability_weight: float = Field(
        default=0.25, ge=0.0, le=1.0, description="Explainability weight"
    )
    custom_explainability: dict[str, float] | None = Field(
        default=None,
        max_length=100,
        description="Custom explainability scores (0-1) per algorithm",
    )


class RankingResponse(BaseModel):
    """Response schema for algorithm ranking."""

    scores: list[dict[str, Any]]
    criteria: dict[str, float]
    algorithms_ranked: int
    best_algorithm: str
    scoring_explanation: dict[str, str]


@router.post(
    "/algorithm-ranking",
    response_model=RankingResponse,
    status_code=status.HTTP_200_OK,
)
async def rank_algorithms_endpoint(
    request: RankingRequest,
    _current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Rank algorithms based on weighted multi-criteria scoring.

    Ranks algorithms by:
    - Cost efficiency (EUR) - lower is better
    - Runtime speed (seconds) - faster is better
    - Reliability (violations) - fewer is better
    - Explainability (0-1 scale) - higher is better

    Weights are configurable and should sum to 1.0 for balanced ranking.

    Parameters
    ----------
    request : RankingRequest
        Algorithm results with configurable weights

    Returns
    -------
    RankingResponse
        Ranked algorithms with scores and explanations

    Raises
    ------
    HTTPException
        400 if weights don't sum to ~1.0 or invalid data provided
    """
    try:
        # Validate weights sum to 1.0 (with 1% tolerance)
        total_weight = (
            request.cost_weight
            + request.speed_weight
            + request.reliability_weight
            + request.explainability_weight
        )
        if not (0.99 <= total_weight <= 1.01):
            raise ValueError(
                f"Weights must sum to 1.0 (got {total_weight:.2f}). "
                f"Adjust weights or use a preset."
            )

        # Convert Pydantic models to dicts
        algorithm_results = [r.model_dump() for r in request.algorithm_results]

        # Build criteria
        criteria = RankingCriteria(
            cost_weight=request.cost_weight,
            speed_weight=request.speed_weight,
            reliability_weight=request.reliability_weight,
            explainability_weight=request.explainability_weight,
        )

        # Rank algorithms
        result = rank_algorithms(
            algorithm_results=algorithm_results,
            criteria=criteria,
            custom_explainability=request.custom_explainability,
        )

        return result.to_dict()

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception:
        logger.exception("Algorithm ranking failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Algorithm ranking failed",
        )


@router.get(
    "/algorithm-ranking/presets",
    response_model=dict[str, dict[str, float]],
    status_code=status.HTTP_200_OK,
)
async def get_ranking_presets_endpoint(
    _current_user: User = Depends(get_current_user),
) -> dict[str, dict[str, float]]:
    """Get predefined ranking presets for common use cases.

    Presets include:
    - balanced: Equal weights across all dimensions
    - cost_optimized: Prioritizes lowest cost (60% weight)
    - speed_optimized: Prioritizes fastest runtime (50% weight)
    - production_reliable: Prioritizes reliability (60% weight)
    - auditable: Prioritizes explainability (50% weight)

    Returns
    -------
    dict[str, dict[str, float]]
        Named presets with weight configurations
    """
    return get_ranking_presets()
