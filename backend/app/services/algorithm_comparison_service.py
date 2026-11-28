"""Algorithm comparison service for parallel execution and result aggregation.

Phase 3: Run multiple algorithms on the same problem and compare results.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.services.optimization.registry import registry
from app.services.optimization.schemas import ProblemInputs, Solution

logger = logging.getLogger(__name__)


class AlgorithmComparisonService:
    """Service for comparing multiple optimization algorithms."""

    def __init__(self) -> None:
        """Initialize the comparison service."""
        pass

    async def compare_algorithms(
        self,
        problem_inputs: ProblemInputs,
        algorithm_names: list[str],
        timeout_seconds: float = 300.0,
    ) -> dict[str, Any]:
        """Run multiple algorithms in parallel and compare results.

        Args:
            problem_inputs: Problem specification
            algorithm_names: List of algorithm names to run
            timeout_seconds: Max runtime per algorithm (default 5 minutes)

        Returns:
            Dictionary with comparison results
        """
        # Ensure registry is populated
        if not registry._algorithms:
            registry.auto_discover()

        # Validate algorithm names
        available_algorithms = set(registry._algorithms.keys())
        invalid_algorithms = set(algorithm_names) - available_algorithms
        if invalid_algorithms:
            raise ValueError(
                f"Unknown algorithms: {invalid_algorithms}. "
                f"Available: {sorted(available_algorithms)}"
            )

        # Run algorithms in parallel
        tasks = [
            self._run_single_algorithm(name, problem_inputs, timeout_seconds)
            for name in algorithm_names
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Aggregate results
        comparison: dict[str, Any] = {
            "algorithms": [],
            "problem_summary": {
                "horizon_hours": problem_inputs.horizon_hours,
                "num_assets": len(problem_inputs.assets),
                "grid_limit_kw": problem_inputs.grid_limit_kw,
            },
        }

        for algorithm_name, result in zip(algorithm_names, results):
            if isinstance(result, Exception):
                # Algorithm failed
                comparison["algorithms"].append(
                    {
                        "name": algorithm_name,
                        "status": "error",
                        "error": str(result),
                        "solve_time_s": None,
                        "cost_eur": None,
                        "violations": None,
                    }
                )
                logger.error(
                    "Algorithm %s failed: %s",
                    algorithm_name,
                    result,
                    exc_info=result,
                )
            else:
                # Algorithm succeeded - narrow type from gather
                assert isinstance(result, Solution)
                solution = result

                # Extract violations from metadata if available
                violations = solution.metadata.get("violations", 0)
                if violations == 0:
                    # Try to infer violations from solution status
                    if solution.status == "infeasible":
                        violations = 1  # At least one constraint violated

                comparison["algorithms"].append(
                    {
                        "name": algorithm_name,
                        "status": solution.status,
                        "solve_time_s": solution.solve_time_s,
                        "cost_eur": solution.kpis.total_cost_eur,
                        "grid_import_kwh": solution.kpis.grid_import_kwh,
                        "grid_export_kwh": solution.kpis.grid_export_kwh,
                        "self_consumption_pct": solution.kpis.self_consumption_pct,
                        "self_sufficiency_pct": solution.kpis.self_sufficiency_pct,
                        "peak_import_kw": solution.kpis.peak_import_kw,
                        "violations": violations,
                        "metadata": solution.metadata,
                    }
                )
                logger.info(
                    "Algorithm %s completed: status=%s cost=%.2f time=%.3fs",
                    algorithm_name,
                    solution.status,
                    solution.kpis.total_cost_eur,
                    solution.solve_time_s,
                )

        # Sort by cost (ascending)
        comparison["algorithms"].sort(key=lambda x: x.get("cost_eur") or float("inf"))

        # Add rankings
        for rank, algo_result in enumerate(comparison["algorithms"], start=1):
            if algo_result.get("cost_eur") is not None:
                algo_result["rank"] = rank
            else:
                algo_result["rank"] = None

        return comparison

    async def _run_single_algorithm(
        self,
        algorithm_name: str,
        problem_inputs: ProblemInputs,
        timeout_seconds: float,
    ) -> Solution:
        """Run a single algorithm with timeout protection.

        Args:
            algorithm_name: Algorithm to run
            problem_inputs: Problem specification
            timeout_seconds: Max runtime

        Returns:
            Solution object

        Raises:
            TimeoutError: If algorithm exceeds timeout
            Exception: If algorithm fails
        """
        algorithm = registry.get(algorithm_name)

        # Run in executor to avoid blocking the event loop
        # (most algorithms are CPU-bound synchronous code)
        loop = asyncio.get_event_loop()

        try:
            solution = await asyncio.wait_for(
                loop.run_in_executor(None, algorithm.solve, problem_inputs),
                timeout=timeout_seconds,
            )
            return solution
        except TimeoutError:
            raise TimeoutError(
                f"Algorithm {algorithm_name} exceeded timeout of {timeout_seconds}s"
            )
