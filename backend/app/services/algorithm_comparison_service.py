"""Algorithm comparison service for parallel execution and result aggregation.

Phase 3: Run multiple algorithms on the same problem and compare results.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.services.optimization.registry import registry
from app.services.optimization.schemas import ProblemInputs, Solution

logger = logging.getLogger(__name__)

_SOLVER_ERRORS: tuple[type[Exception], ...] = (
    TimeoutError,
    ValueError,
    RuntimeError,
    ArithmeticError,
    LookupError,
    TypeError,
    OSError,
)


@dataclass(frozen=True)
class _AlgorithmOutcome:
    """Structured per-algorithm execution result."""

    name: str
    solution: Solution | None = None
    error: str | None = None


def _require_finite_float(value: float, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a finite number")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{field_name} must be a finite number")
    return numeric


def _validate_series(values: Sequence[float], field_name: str) -> None:
    if len(values) == 0:
        raise ValueError(f"{field_name} must not be empty")
    for idx, item in enumerate(values):
        _require_finite_float(item, f"{field_name}[{idx}]")


def _validate_problem_inputs(problem_inputs: ProblemInputs) -> None:
    grid_limit = _require_finite_float(problem_inputs.grid_limit_kw, "grid_limit_kw")
    if grid_limit <= 0.0:
        raise ValueError("grid_limit_kw must be positive")
    _validate_series(problem_inputs.pv_forecast_p50, "pv_forecast_p50")
    _validate_series(problem_inputs.demand_forecast, "demand_forecast")
    _validate_series(problem_inputs.tariffs.import_prices, "tariffs.import_prices")
    _validate_series(problem_inputs.tariffs.export_prices, "tariffs.export_prices")
    for idx, asset in enumerate(problem_inputs.assets):
        _require_finite_float(asset.capacity_kw, f"assets[{idx}].capacity_kw")
        if asset.capacity_kwh is not None:
            _require_finite_float(asset.capacity_kwh, f"assets[{idx}].capacity_kwh")
        _require_finite_float(asset.soc_min, f"assets[{idx}].soc_min")
        _require_finite_float(asset.soc_max, f"assets[{idx}].soc_max")
        _require_finite_float(
            asset.charge_efficiency, f"assets[{idx}].charge_efficiency"
        )
        _require_finite_float(
            asset.discharge_efficiency, f"assets[{idx}].discharge_efficiency"
        )


def _validate_timeout(timeout_seconds: float) -> float:
    timeout = _require_finite_float(timeout_seconds, "timeout_seconds")
    if timeout <= 0.0:
        raise ValueError("timeout_seconds must be positive")
    return timeout


def _validate_algorithm_names(algorithm_names: Sequence[str]) -> list[str]:
    if not algorithm_names:
        raise ValueError("At least one algorithm name is required")
    seen: set[str] = set()
    duplicates: set[str] = set()
    normalized: list[str] = []
    for name in algorithm_names:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Algorithm names must be non-empty strings")
        if name in seen:
            duplicates.add(name)
        seen.add(name)
        normalized.append(name)
    if duplicates:
        raise ValueError(f"Duplicate algorithm names: {sorted(duplicates)}")
    return normalized


def _extract_violations(solution: Solution) -> int:
    raw_violations = solution.metadata.get("violations", 0)
    if isinstance(raw_violations, bool) or not isinstance(raw_violations, int):
        violations = 0
    else:
        violations = max(0, raw_violations)
    if violations == 0 and solution.status == "infeasible":
        violations = 1
    return violations


def _cost_sort_key(entry: dict[str, Any]) -> tuple[int, float]:
    cost = entry.get("cost_eur")
    if (
        not isinstance(cost, bool)
        and isinstance(cost, (int, float))
        and math.isfinite(cost)
    ):
        return (0, float(cost))
    return (1, float("inf"))


def _available_algorithm_names(
    requested: Sequence[str] | None = None,
) -> set[str]:
    registered = registry.list_all()
    names = {str(entry["name"]) for entry in registered}
    if not names or (requested is not None and not set(requested).issubset(names)):
        registry.auto_discover()
        names = {str(entry["name"]) for entry in registry.list_all()}
    return names


class AlgorithmComparisonService:
    """Service for comparing multiple optimization algorithms."""

    def __init__(self) -> None:
        """Initialize the comparison service."""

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
        validated_names = _validate_algorithm_names(algorithm_names)
        validated_timeout = _validate_timeout(timeout_seconds)
        _validate_problem_inputs(problem_inputs)

        available_algorithms = _available_algorithm_names(validated_names)
        invalid_algorithms = set(validated_names) - available_algorithms
        if invalid_algorithms:
            raise ValueError(
                f"Unknown algorithms: {invalid_algorithms}. "
                f"Available: {sorted(available_algorithms)}"
            )

        # Run algorithms in parallel with isolated copies of problem_inputs
        tasks = [
            self._execute_algorithm(
                name,
                problem_inputs.model_copy(deep=True),
                validated_timeout,
            )
            for name in validated_names
        ]
        outcomes = await asyncio.gather(*tasks)

        comparison_entries: list[dict[str, Any]] = []
        for outcome in outcomes:
            if outcome.error is not None or outcome.solution is None:
                comparison_entries.append(
                    {
                        "name": outcome.name,
                        "status": "error",
                        "error": outcome.error or "Unknown solver failure",
                        "solve_time_s": None,
                        "cost_eur": None,
                        "violations": None,
                    }
                )
                continue

            solution = outcome.solution
            try:
                solve_time_s = _require_finite_float(
                    solution.solve_time_s, "solve_time_s"
                )
                cost_eur = _require_finite_float(
                    solution.kpis.total_cost_eur, "total_cost_eur"
                )
                grid_import_kwh = _require_finite_float(
                    solution.kpis.grid_import_kwh, "grid_import_kwh"
                )
                grid_export_kwh = _require_finite_float(
                    solution.kpis.grid_export_kwh, "grid_export_kwh"
                )
                self_consumption_pct = _require_finite_float(
                    solution.kpis.self_consumption_pct, "self_consumption_pct"
                )
                self_sufficiency_pct = _require_finite_float(
                    solution.kpis.self_sufficiency_pct, "self_sufficiency_pct"
                )
                peak_import_kw = _require_finite_float(
                    solution.kpis.peak_import_kw, "peak_import_kw"
                )
                max_import_utilization_pct = _require_finite_float(
                    solution.kpis.max_import_utilization_pct,
                    "max_import_utilization_pct",
                )
                curtailed_during_zero_export_kwh = _require_finite_float(
                    solution.kpis.curtailed_during_zero_export_kwh,
                    "curtailed_during_zero_export_kwh",
                )
                grid_limit_breach_steps = int(solution.kpis.grid_limit_breach_steps)
                zero_export_window_steps = int(solution.kpis.zero_export_window_steps)
            except ValueError as exc:
                logger.error(
                    "Algorithm %s produced non-finite metrics: %s",
                    outcome.name,
                    exc,
                )
                comparison_entries.append(
                    {
                        "name": outcome.name,
                        "status": "error",
                        "error": str(exc),
                        "solve_time_s": None,
                        "cost_eur": None,
                        "violations": None,
                    }
                )
                continue

            violations = _extract_violations(solution)
            comparison_entries.append(
                {
                    "name": outcome.name,
                    "status": solution.status,
                    "solve_time_s": solve_time_s,
                    "cost_eur": cost_eur,
                    "grid_import_kwh": grid_import_kwh,
                    "grid_export_kwh": grid_export_kwh,
                    "self_consumption_pct": self_consumption_pct,
                    "self_sufficiency_pct": self_sufficiency_pct,
                    "peak_import_kw": peak_import_kw,
                    "grid_limit_breach_steps": grid_limit_breach_steps,
                    "max_import_utilization_pct": max_import_utilization_pct,
                    "zero_export_window_steps": zero_export_window_steps,
                    "curtailed_during_zero_export_kwh": curtailed_during_zero_export_kwh,
                    "violations": violations,
                    "metadata": copy.deepcopy(solution.metadata),
                }
            )
            logger.info(
                "Algorithm %s completed: status=%s cost=%.2f time=%.3fs",
                outcome.name,
                solution.status,
                cost_eur,
                solve_time_s,
            )

        # Sort by finite cost ascending (preserving 0.0 and negative costs properly)
        comparison_entries.sort(key=_cost_sort_key)

        rank_counter = 1
        for algo_result in comparison_entries:
            cost = algo_result.get("cost_eur")
            if (
                not isinstance(cost, bool)
                and isinstance(cost, (int, float))
                and math.isfinite(cost)
            ):
                algo_result["rank"] = rank_counter
                rank_counter += 1
            else:
                algo_result["rank"] = None

        return {
            "algorithms": comparison_entries,
            "problem_summary": {
                "horizon_hours": problem_inputs.horizon_hours,
                "num_assets": len(problem_inputs.assets),
                "grid_limit_kw": float(problem_inputs.grid_limit_kw),
            },
        }

    async def _execute_algorithm(
        self,
        algorithm_name: str,
        problem_inputs: ProblemInputs,
        timeout_seconds: float,
    ) -> _AlgorithmOutcome:
        """Run one algorithm and capture structured solver failures."""
        try:
            solution = await self._run_single_algorithm(
                algorithm_name, problem_inputs, timeout_seconds
            )
        except _SOLVER_ERRORS as exc:
            logger.error(
                "Algorithm %s failed: %s",
                algorithm_name,
                exc,
                exc_info=exc,
            )
            return _AlgorithmOutcome(name=algorithm_name, error=str(exc))
        return _AlgorithmOutcome(name=algorithm_name, solution=solution)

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
            ValueError: If timeout_seconds is invalid
        """
        validated_timeout = _validate_timeout(timeout_seconds)
        algorithm = registry.get(algorithm_name)
        loop = asyncio.get_running_loop()

        try:
            return await asyncio.wait_for(
                loop.run_in_executor(None, algorithm.solve, problem_inputs),
                timeout=validated_timeout,
            )
        except TimeoutError as exc:
            raise TimeoutError(
                f"Algorithm {algorithm_name} exceeded timeout of {validated_timeout}s"
            ) from exc
