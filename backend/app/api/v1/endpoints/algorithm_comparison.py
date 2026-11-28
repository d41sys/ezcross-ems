"""Algorithm comparison endpoints for Phase 3.

New flexible comparison system that supports arbitrary algorithms (SAC, PPO, QMIX, etc.)
and works at the simulation level. Complements the legacy building-level comparison.

Routes
------
POST   /simulations/{simulation_id}/compare   201  run algorithm comparison
GET    /simulations/{simulation_id}/compare   200  get cached comparison results
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import get_redis
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.simulation import Simulation
from app.models.user import User
from app.repositories.simulation import get_simulation
from app.schemas.algorithm_comparison import (
    SimulationComparisonRequest,
    SimulationComparisonResponse,
)
from app.services.algorithm_comparison_service import AlgorithmComparisonService
from app.services.counterfactual_service import CounterfactualService

logger = logging.getLogger(__name__)

router = APIRouter(tags=["algorithm-comparison"])

# Redis TTL for cached comparison results (1 hour)
_COMPARISON_CACHE_TTL = 3600
_COMPARISON_CACHE_PREFIX = "algo-comparison"


# -------------------------------------------------------------------------
# Ownership helper (follows simulations.py pattern)
# -------------------------------------------------------------------------


async def _get_simulation_or_404(
    db: AsyncSession,
    simulation_id: int,
    user_id: int,
) -> Simulation:
    """Load simulation and verify ownership via strategy → scenario → environment."""
    from sqlalchemy import select

    from app.models.environment import Environment
    from app.models.scenario import Scenario
    from app.repositories.strategy import get_strategy

    sim = await get_simulation(db, simulation_id)
    if sim is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Simulation {simulation_id} not found",
        )

    strategy = await get_strategy(db, sim.strategy_id)
    if strategy is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Simulation not found",
        )

    scenario_result = await db.execute(
        select(Scenario).where(Scenario.id == strategy.scenario_id)
    )
    scenario = scenario_result.scalar_one_or_none()
    if scenario is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Simulation not found",
        )

    env_result = await db.execute(
        select(Environment).where(Environment.id == scenario.environment_id)
    )
    environment = env_result.scalar_one_or_none()
    if environment is None or environment.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Simulation not found",
        )

    return sim


# -------------------------------------------------------------------------
# Routes
# -------------------------------------------------------------------------


@router.post(
    "/simulations/{simulation_id}/compare",
    status_code=status.HTTP_201_CREATED,
    response_model=SimulationComparisonResponse,
)
async def compare_algorithms_endpoint(
    simulation_id: int,
    request: SimulationComparisonRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SimulationComparisonResponse:
    """Run multiple algorithms on the same problem and compare results.

    Phase 3: Flexible comparison supporting SAC, PPO, QMIX, and all
    registered algorithms. Uses the base simulation's ProblemInputs and
    re-runs with each requested algorithm.
    """
    # Load base simulation with ownership verification
    simulation = await _get_simulation_or_404(db, simulation_id, current_user.id)

    if simulation.status.value != "COMPLETED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Simulation {simulation_id} is not completed "
                f"(status: {simulation.status})"
            ),
        )

    # Reconstruct ProblemInputs from simulation
    cf_service = CounterfactualService(db)
    problem_inputs = cf_service._reconstruct_problem_inputs(simulation)

    # Run comparison
    comparison_service = AlgorithmComparisonService()

    try:
        comparison_result = await comparison_service.compare_algorithms(
            problem_inputs=problem_inputs,
            algorithm_names=request.algorithms,
            timeout_seconds=request.timeout_seconds,
        )

        logger.info(
            "Algorithm comparison completed: simulation=%d algorithms=%s user=%d",
            simulation_id,
            request.algorithms,
            current_user.id,
        )

        response = SimulationComparisonResponse(
            simulation_id=simulation_id,
            algorithms=comparison_result["algorithms"],
            problem_summary=comparison_result["problem_summary"],
        )

        # Cache the result in Redis so subsequent GET requests can retrieve it.
        try:
            r = await get_redis()
            cache_key = f"{_COMPARISON_CACHE_PREFIX}:{simulation_id}"
            await r.set(
                cache_key,
                response.model_dump_json(),
                ex=_COMPARISON_CACHE_TTL,
            )
        except Exception:
            # Redis failure should not break the POST response
            logger.debug(
                "Could not cache comparison for simulation %d",
                simulation_id,
            )

        return response

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception as e:
        logger.error(
            "Error in algorithm comparison: simulation=%d error=%s",
            simulation_id,
            str(e),
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to run algorithm comparison",
        )


@router.get(
    "/simulations/{simulation_id}/compare",
    response_model=SimulationComparisonResponse,
)
async def get_comparison_endpoint(
    simulation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SimulationComparisonResponse:
    """Get cached comparison results for a simulation.

    Returns the most recently computed comparison from Redis cache.
    If no cached results exist, returns 404 — run POST first to generate results.
    Cache TTL is 1 hour.
    """
    # Verify simulation exists and user has access
    await _get_simulation_or_404(db, simulation_id, current_user.id)

    # Try to read from Redis cache
    try:
        r = await get_redis()
        cache_key = f"{_COMPARISON_CACHE_PREFIX}:{simulation_id}"
        cached = await r.get(cache_key)
        if cached is not None:
            return SimulationComparisonResponse.model_validate_json(cached)
    except Exception:
        logger.debug("Redis unavailable for comparison cache lookup %d", simulation_id)

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=(
            "No cached comparison results for this simulation. "
            "Use POST to run a comparison first."
        ),
    )
