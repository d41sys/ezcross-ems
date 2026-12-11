"""Service layer for simulation-level algorithm comparison endpoints.

Encapsulates ownership verification, ProblemInputs reconstruction, parallel
algorithm execution, and Redis result caching so API handlers remain thin.
"""

from __future__ import annotations

import logging

from pydantic import ValidationError
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession as DatabaseSession

from app.core.cache import get_redis
from app.models.enums import SimulationStatus
from app.models.simulation import Simulation
from app.repositories.environment import get_environment
from app.repositories.scenario import get_scenario
from app.repositories.simulation import get_simulation
from app.repositories.strategy import get_strategy
from app.schemas.algorithm_comparison import (
    SimulationComparisonRequest,
    SimulationComparisonResponse,
)
from app.services.algorithm_comparison_service import AlgorithmComparisonService
from app.services.counterfactual_service import CounterfactualService

__all__ = [
    "COMPARISON_CACHE_PREFIX",
    "COMPARISON_CACHE_TTL",
    "CachedComparisonNotFoundError",
    "ComparisonExecutionError",
    "DatabaseSession",
    "InvalidAlgorithmSelectionError",
    "SimulationNotCompletedError",
    "SimulationNotFoundError",
    "get_cached_simulation_comparison",
    "get_owned_simulation",
    "run_simulation_comparison",
]

logger = logging.getLogger(__name__)

# Redis TTL for cached comparison results (1 hour)
COMPARISON_CACHE_TTL = 3600
COMPARISON_CACHE_PREFIX = "algo-comparison"


class SimulationNotFoundError(LookupError):
    """Raised when a simulation does not exist or is not owned by the caller."""


class SimulationNotCompletedError(ValueError):
    """Raised when a simulation is not in COMPLETED state."""


class InvalidAlgorithmSelectionError(ValueError):
    """Raised when one or more requested algorithms are unknown or invalid."""


class ComparisonExecutionError(RuntimeError):
    """Raised when algorithm comparison execution fails unexpectedly."""


class CachedComparisonNotFoundError(LookupError):
    """Raised when no cached comparison exists for a simulation."""


def _cache_key(simulation_id: int) -> str:
    return f"{COMPARISON_CACHE_PREFIX}:{simulation_id}"


def _is_simulation_completed(simulation: Simulation) -> bool:
    return simulation.status == SimulationStatus.COMPLETED


async def get_owned_simulation(
    db: DatabaseSession,
    simulation_id: int,
    user_id: int,
) -> Simulation:
    """Load simulation and verify ownership via strategy -> scenario -> environment."""
    simulation = await get_simulation(db, simulation_id)
    if simulation is None:
        raise SimulationNotFoundError(f"Simulation {simulation_id} not found")

    strategy = await get_strategy(db, simulation.strategy_id)
    if strategy is None:
        raise SimulationNotFoundError("Simulation not found")

    scenario = await get_scenario(db, strategy.scenario_id)
    if scenario is None:
        raise SimulationNotFoundError("Simulation not found")

    environment = await get_environment(db, scenario.environment_id)
    if environment is None or environment.user_id != user_id:
        raise SimulationNotFoundError("Simulation not found")

    return simulation


async def _cache_comparison_response(
    simulation_id: int,
    response: SimulationComparisonResponse,
) -> None:
    """Persist comparison response in Redis; degrade gracefully on Redis errors."""
    try:
        redis_client = await get_redis()
        await redis_client.set(
            _cache_key(simulation_id),
            response.model_dump_json(),
            ex=COMPARISON_CACHE_TTL,
        )
    except (RedisError, OSError):
        logger.debug(
            "Could not cache comparison for simulation %d",
            simulation_id,
        )


async def run_simulation_comparison(
    db: DatabaseSession,
    *,
    simulation_id: int,
    user_id: int,
    request: SimulationComparisonRequest,
) -> SimulationComparisonResponse:
    """Verify ownership, run multi-algorithm comparison, and cache the result."""
    simulation = await get_owned_simulation(db, simulation_id, user_id)

    if not _is_simulation_completed(simulation):
        raise SimulationNotCompletedError(
            f"Simulation {simulation_id} is not completed (status: {simulation.status})"
        )

    cf_service = CounterfactualService(db)
    comparison_service = AlgorithmComparisonService()

    try:
        problem_inputs = cf_service._reconstruct_problem_inputs(simulation)
        comparison_result = await comparison_service.compare_algorithms(
            problem_inputs=problem_inputs,
            algorithm_names=request.algorithms,
            timeout_seconds=request.timeout_seconds,
        )
        response = SimulationComparisonResponse(
            simulation_id=simulation_id,
            algorithms=comparison_result["algorithms"],
            problem_summary=comparison_result["problem_summary"],
        )
    except ValidationError as exc:
        logger.error(
            "Validation error in algorithm comparison: simulation=%d error=%s",
            simulation_id,
            exc,
            exc_info=True,
        )
        raise ComparisonExecutionError("Failed to run algorithm comparison") from exc
    except ValueError as exc:
        raise InvalidAlgorithmSelectionError(str(exc)) from exc
    except (
        RuntimeError,
        TimeoutError,
        KeyError,
        TypeError,
        ImportError,
        OSError,
    ) as exc:
        logger.error(
            "Error in algorithm comparison: simulation=%d error=%s",
            simulation_id,
            exc,
            exc_info=True,
        )
        raise ComparisonExecutionError("Failed to run algorithm comparison") from exc

    logger.info(
        "Algorithm comparison completed: simulation=%d algorithms=%s user=%d",
        simulation_id,
        request.algorithms,
        user_id,
    )

    await _cache_comparison_response(simulation_id, response)
    return response


async def get_cached_simulation_comparison(
    db: DatabaseSession,
    *,
    simulation_id: int,
    user_id: int,
) -> SimulationComparisonResponse:
    """Verify ownership and retrieve cached comparison results from Redis."""
    await get_owned_simulation(db, simulation_id, user_id)

    cached: str | bytes | None = None
    try:
        redis_client = await get_redis()
        cached = await redis_client.get(_cache_key(simulation_id))
    except (RedisError, OSError):
        logger.debug(
            "Redis unavailable for comparison cache lookup %d",
            simulation_id,
        )

    if cached is not None:
        try:
            return SimulationComparisonResponse.model_validate_json(cached)
        except (ValidationError, ValueError):
            logger.debug(
                "Invalid cached comparison payload for simulation %d",
                simulation_id,
            )

    raise CachedComparisonNotFoundError(
        "No cached comparison results for this simulation. "
        "Use POST to run a comparison first."
    )
