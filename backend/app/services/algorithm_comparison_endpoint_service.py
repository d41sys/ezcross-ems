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
    AlgorithmComparisonRequest,
    AlgorithmComparisonRunResponse,
    SimulationComparisonRequest,
    SimulationComparisonResponse,
)
from app.services.algorithm_comparison_service import AlgorithmComparisonService
from app.services.counterfactual_service import CounterfactualService
from app.services.optimization.schemas import AssetSpec, ProblemInputs, TariffSchedule

__all__ = [
    "COMPARISON_CACHE_PREFIX",
    "COMPARISON_CACHE_TTL",
    "CachedComparisonNotFoundError",
    "ComparisonExecutionError",
    "DatabaseSession",
    "EnvironmentNotFoundError",
    "InvalidAlgorithmSelectionError",
    "SimulationNotCompletedError",
    "SimulationNotFoundError",
    "get_cached_simulation_comparison",
    "get_owned_simulation",
    "run_problem_comparison",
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


class EnvironmentNotFoundError(LookupError):
    """Raised when an environment does not exist or is not owned by the caller."""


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

    has_grid_overrides = any(
        val is not None
        for val in (
            request.grid_limit_kw,
            request.grid_import_limit_profile_kw,
            request.grid_export_limit_profile_kw,
            request.zero_export_hours,
        )
    )

    try:
        problem_inputs = cf_service._reconstruct_problem_inputs(simulation)
        if has_grid_overrides:
            problem_inputs = ProblemInputs(
                environment_id=problem_inputs.environment_id,
                horizon_hours=problem_inputs.horizon_hours,
                step_minutes=problem_inputs.step_minutes,
                pv_forecast_p50=list(problem_inputs.pv_forecast_p50),
                demand_forecast=list(problem_inputs.demand_forecast),
                assets=list(problem_inputs.assets),
                tariffs=problem_inputs.tariffs,
                grid_limit_kw=(
                    request.grid_limit_kw
                    if request.grid_limit_kw is not None
                    else problem_inputs.grid_limit_kw
                ),
                grid_import_limit_profile_kw=request.grid_import_limit_profile_kw,
                grid_export_limit_profile_kw=request.grid_export_limit_profile_kw,
                zero_export_hours=request.zero_export_hours,
            )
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
        if has_grid_overrides:
            raise InvalidAlgorithmSelectionError(str(exc)) from exc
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

    if not has_grid_overrides:
        await _cache_comparison_response(simulation_id, response)
    return response


async def run_problem_comparison(
    db: DatabaseSession,
    *,
    user_id: int,
    request: AlgorithmComparisonRequest,
) -> AlgorithmComparisonRunResponse:
    """Verify environment ownership and run direct multi-algorithm comparison."""
    environment = await get_environment(db, request.environment_id)
    if environment is None or environment.user_id != user_id:
        raise EnvironmentNotFoundError("Environment not found")

    horizon = request.horizon_hours
    import_prices = (
        list(request.import_prices)
        if request.import_prices is not None
        else [0.25] * horizon
    )
    export_prices = (
        list(request.export_prices)
        if request.export_prices is not None
        else [0.08] * horizon
    )

    assets: list[AssetSpec] = []
    if (
        request.battery_capacity_kw is not None
        and request.battery_capacity_kw > 0.0
        and request.battery_capacity_kwh is not None
        and request.battery_capacity_kwh > 0.0
    ):
        assets.append(
            AssetSpec(
                asset_id=1,
                asset_type="BATTERY",
                capacity_kw=request.battery_capacity_kw,
                capacity_kwh=request.battery_capacity_kwh,
                soc_min=0.1,
                soc_max=0.9,
                charge_efficiency=0.95,
                discharge_efficiency=0.95,
            )
        )

    comparison_service = AlgorithmComparisonService()
    try:
        problem_inputs = ProblemInputs(
            environment_id=request.environment_id,
            horizon_hours=horizon,
            step_minutes=60,
            pv_forecast_p50=list(request.pv_forecast_p50),
            demand_forecast=list(request.demand_forecast),
            assets=assets,
            tariffs=TariffSchedule(
                import_prices=import_prices,
                export_prices=export_prices,
                step_minutes=60,
            ),
            grid_limit_kw=request.grid_limit_kw,
            grid_import_limit_profile_kw=request.grid_import_limit_profile_kw,
            grid_export_limit_profile_kw=request.grid_export_limit_profile_kw,
            zero_export_hours=request.zero_export_hours,
        )
        comparison_result = await comparison_service.compare_algorithms(
            problem_inputs=problem_inputs,
            algorithm_names=request.algorithm_names,
            timeout_seconds=request.timeout_seconds,
        )
        return AlgorithmComparisonRunResponse(
            algorithms=comparison_result["algorithms"],
            problem_summary=comparison_result["problem_summary"],
        )
    except (ValidationError, ValueError) as exc:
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
            "Error in standalone algorithm comparison: env=%d error=%s",
            request.environment_id,
            exc,
            exc_info=True,
        )
        raise ComparisonExecutionError("Failed to run algorithm comparison") from exc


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
