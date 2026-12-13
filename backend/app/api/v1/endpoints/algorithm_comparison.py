"""Algorithm comparison endpoints for Phase 3.

New flexible comparison system that supports arbitrary algorithms (SAC, PPO, QMIX, etc.)
and works at the simulation level. Complements the legacy building-level comparison.

Routes
------
POST   /simulations/{simulation_id}/compare   201  run algorithm comparison
GET    /simulations/{simulation_id}/compare   200  get cached comparison results
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.algorithm_comparison import (
    AlgorithmComparisonRequest,
    AlgorithmComparisonRunResponse,
    SimulationComparisonRequest,
    SimulationComparisonResponse,
)
from app.services.algorithm_comparison_endpoint_service import (
    CachedComparisonNotFoundError,
    ComparisonExecutionError,
    DatabaseSession,
    EnvironmentNotFoundError,
    InvalidAlgorithmSelectionError,
    SimulationNotCompletedError,
    SimulationNotFoundError,
    get_cached_simulation_comparison,
    run_problem_comparison,
    run_simulation_comparison,
)

router = APIRouter(tags=["algorithm-comparison"])


@router.post(
    "/simulations/{simulation_id}/compare",
    status_code=status.HTTP_201_CREATED,
    response_model=SimulationComparisonResponse,
)
async def compare_algorithms_endpoint(
    simulation_id: int,
    request: SimulationComparisonRequest,
    db: DatabaseSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SimulationComparisonResponse:
    """Run multiple algorithms on the same problem and compare results.

    Phase 3: Flexible comparison supporting SAC, PPO, QMIX, and all
    registered algorithms. Uses the base simulation's ProblemInputs and
    re-runs with each requested algorithm.
    """
    try:
        return await run_simulation_comparison(
            db,
            simulation_id=simulation_id,
            user_id=current_user.id,
            request=request,
        )
    except SimulationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (SimulationNotCompletedError, InvalidAlgorithmSelectionError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except ComparisonExecutionError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.get(
    "/simulations/{simulation_id}/compare",
    response_model=SimulationComparisonResponse,
)
async def get_comparison_endpoint(
    simulation_id: int,
    db: DatabaseSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SimulationComparisonResponse:
    """Get cached comparison results for a simulation.

    Returns the most recently computed comparison from Redis cache.
    If no cached results exist, returns 404 — run POST first to generate results.
    Cache TTL is 1 hour.
    """
    try:
        return await get_cached_simulation_comparison(
            db,
            simulation_id=simulation_id,
            user_id=current_user.id,
        )
    except (SimulationNotFoundError, CachedComparisonNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.post(
    "/algorithm-comparison/run",
    status_code=status.HTTP_200_OK,
    response_model=AlgorithmComparisonRunResponse,
)
async def run_algorithm_comparison_endpoint(
    request: AlgorithmComparisonRequest,
    db: DatabaseSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AlgorithmComparisonRunResponse:
    """Run direct multi-algorithm comparison with optional time-varying grid limits."""
    try:
        return await run_problem_comparison(
            db,
            user_id=current_user.id,
            request=request,
        )
    except EnvironmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except InvalidAlgorithmSelectionError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except ComparisonExecutionError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
