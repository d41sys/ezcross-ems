"""Pareto frontier computation for multi-objective algorithm comparison.

Phase 6: Identify non-dominated solutions across multiple objectives.

The Pareto frontier helps users find the best trade-offs between:
- Cost (€) vs Runtime (s)
- Cost (€) vs Emissions (kgCO2)
- Cost (€) vs Comfort violation
- Runtime (s) vs Solution quality

A solution is "non-dominated" if no other solution is better in ALL objectives.
These solutions form the Pareto frontier - the set of optimal trade-offs.
"""

from __future__ import annotations

import copy
import logging
import math
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


def _validate_finite_objective_value(value: Any, obj: str, algo: str) -> float:
    """Validate that an objective value is a finite non-boolean number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"Objective '{obj}' for algorithm '{algo}' must be a finite number"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(
            f"Objective '{obj}' for algorithm '{algo}' must be a finite number"
        )
    return result


def _validate_objectives(objectives: list[str] | None) -> list[str]:
    """Validate objective names list is non-empty with unique non-blank strings."""
    if objectives is None:
        return ["cost_eur", "solve_time_s"]
    if not isinstance(objectives, list) or len(objectives) == 0:
        raise ValueError(
            "objectives must be a non-empty list of unique non-blank strings"
        )
    seen: set[str] = set()
    validated: list[str] = []
    for obj in objectives:
        if not isinstance(obj, str) or not obj.strip():
            raise ValueError("Each objective name must be a non-blank string")
        if obj in seen:
            raise ValueError(f"Duplicate objective name: '{obj}'")
        seen.add(obj)
        validated.append(obj)
    return validated


def _validate_is_maximization(
    is_maximization: dict[str, bool] | None,
    objectives: list[str],
) -> dict[str, bool]:
    """Validate is_maximization mapping contains only actual bool values."""
    if is_maximization is None:
        return {obj: False for obj in objectives}
    if not isinstance(is_maximization, dict):
        raise ValueError(
            "is_maximization must be a dict mapping objective names to booleans"
        )
    for key, val in is_maximization.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("is_maximization keys must be non-blank strings")
        if not isinstance(val, bool):
            raise ValueError(
                f"is_maximization['{key}'] must be a boolean, got {type(val).__name__}"
            )
    return {obj: is_maximization.get(obj, False) for obj in objectives}


@dataclass
class ParetoPoint:
    """A single point on the Pareto frontier."""

    algorithm: str
    objectives: dict[str, float]  # e.g., {"cost": 100.0, "runtime": 5.0}
    metadata: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """Convert to JSON-serializable dict."""
        return {
            "algorithm": self.algorithm,
            "objectives": dict(self.objectives),
            "metadata": copy.deepcopy(self.metadata),
        }


@dataclass
class ParetoFrontier:
    """Pareto frontier with dominated and non-dominated solutions."""

    non_dominated: list[ParetoPoint]
    dominated: list[ParetoPoint]
    objectives: list[str]  # e.g., ["cost", "runtime"]
    is_maximization: dict[str, bool]  # e.g., {"cost": False, "runtime": False}

    def to_dict(self) -> dict[str, Any]:
        """Convert to JSON-serializable dict."""
        total = len(self.non_dominated) + len(self.dominated)
        return {
            "non_dominated": [p.to_dict() for p in self.non_dominated],
            "dominated": [p.to_dict() for p in self.dominated],
            "objectives": list(self.objectives),
            "is_maximization": dict(self.is_maximization),
            "num_non_dominated": len(self.non_dominated),
            "num_total": total,
            "pareto_ratio": (len(self.non_dominated) / total if total > 0 else 0.0),
        }


def _dominates(
    point_a: dict[str, float],
    point_b: dict[str, float],
    is_maximization: dict[str, bool],
    objectives: list[str],
) -> bool:
    """Check if point_a dominates point_b in all objectives.

    A dominates B if:
    - A is at least as good as B in all objectives
    - A is strictly better than B in at least one objective

    Parameters
    ----------
    point_a : dict[str, float]
        Objectives for point A
    point_b : dict[str, float]
        Objectives for point B
    is_maximization : dict[str, bool]
        Whether each objective should be maximized (True) or minimized (False)
    objectives : list[str]
        List of objective names

    Returns
    -------
    bool
        True if A dominates B
    """
    at_least_one_better = False

    for obj in objectives:
        val_a = _validate_finite_objective_value(point_a[obj], obj, "point_a")
        val_b = _validate_finite_objective_value(point_b[obj], obj, "point_b")
        is_max = is_maximization.get(obj, False)

        if is_max:
            # For maximization: higher is better
            if val_a < val_b:
                return False
            if val_a > val_b:
                at_least_one_better = True
        else:
            # For minimization: lower is better
            if val_a > val_b:
                return False
            if val_a < val_b:
                at_least_one_better = True

    return at_least_one_better


def _validate_inputs(
    algorithm_results: list[dict[str, Any]],
    objectives: list[str],
) -> None:
    """Validate algorithm results contain valid names, dicts, and finite objectives."""
    for idx, result in enumerate(algorithm_results):
        if not isinstance(result, dict):
            raise ValueError(f"Algorithm result at index {idx} must be a dict")
        algo = result.get("algorithm")
        if not isinstance(algo, str) or not algo.strip():
            raise ValueError(
                f"Algorithm result at index {idx} must have a non-blank string 'algorithm'"
            )
        obj_map = result.get("objectives")
        if not isinstance(obj_map, dict):
            raise ValueError(
                f"Result for algorithm '{algo}' must have a dict 'objectives'"
            )
        for obj in objectives:
            if obj not in obj_map:
                raise ValueError(
                    f"Objective '{obj}' not found in result for algorithm '{algo}'"
                )
            _validate_finite_objective_value(obj_map[obj], obj, algo)
        meta = result.get("metadata")
        if meta is not None and not isinstance(meta, dict):
            raise ValueError(
                f"Result for algorithm '{algo}' must have a dict 'metadata' when provided"
            )


def _compute_utopia(
    non_dominated: list[ParetoPoint],
    objectives: list[str],
    is_maximization: dict[str, bool],
) -> dict[str, float]:
    """Compute utopia point (best value in each objective)."""
    utopia: dict[str, float] = {}
    for obj in objectives:
        is_max = is_maximization.get(obj, False)
        values = [p.objectives[obj] for p in non_dominated]
        utopia[obj] = max(values) if is_max else min(values)
    return utopia


def _distance_to_utopia(
    point: ParetoPoint,
    utopia: dict[str, float],
    non_dominated: list[ParetoPoint],
    objectives: list[str],
    is_maximization: dict[str, bool],
) -> float:
    """Normalized Euclidean distance from a point to the utopia point."""
    sq_terms: list[float] = []
    for obj in objectives:
        is_max = is_maximization.get(obj, False)
        values = [p.objectives[obj] for p in non_dominated]
        min_val = min(values)
        max_val = max(values)
        obj_range = max_val - min_val
        if obj_range == 0.0:
            continue
        if math.isinf(obj_range):
            half_range = max_val / 2.0 - min_val / 2.0
            normalized = (point.objectives[obj] / 2.0 - utopia[obj] / 2.0) / half_range
        else:
            normalized = (point.objectives[obj] - utopia[obj]) / obj_range
        if is_max:
            normalized = -normalized
        sq_terms.append(normalized * normalized)
    return math.sqrt(math.fsum(sq_terms))


def compute_pareto_frontier(
    algorithm_results: list[dict[str, Any]],
    objectives: list[str] | None = None,
    is_maximization: dict[str, bool] | None = None,
) -> ParetoFrontier:
    """Compute Pareto frontier from algorithm comparison results.

    Parameters
    ----------
    algorithm_results : list[dict[str, Any]]
        List of algorithm results, each containing:
        - algorithm: str (algorithm name)
        - objectives: dict[str, float] (objective values)
        - metadata: dict[str, Any] (additional info)
    objectives : list[str] | None
        Objectives to consider (default: ["cost_eur", "solve_time_s"])
    is_maximization : dict[str, bool] | None
        Whether each objective should be maximized (default: all False = minimize)

    Returns
    -------
    ParetoFrontier
        Dominated and non-dominated solutions

    Raises
    ------
    ValueError
        If fewer than 2 algorithm results provided or inputs are invalid
    """
    if not isinstance(algorithm_results, list) or len(algorithm_results) < 2:
        raise ValueError("Need at least 2 algorithm results to compute Pareto frontier")

    validated_objectives = _validate_objectives(objectives)
    validated_is_max = _validate_is_maximization(is_maximization, validated_objectives)

    _validate_inputs(algorithm_results, validated_objectives)

    logger.info(
        f"Computing Pareto frontier for {len(algorithm_results)} algorithms, "
        f"objectives: {validated_objectives}"
    )

    non_dominated: list[ParetoPoint] = []
    dominated: list[ParetoPoint] = []

    for result in algorithm_results:
        raw_meta = result.get("metadata")
        point = ParetoPoint(
            algorithm=result["algorithm"],
            objectives={
                obj: float(result["objectives"][obj]) for obj in validated_objectives
            },
            metadata=copy.deepcopy(raw_meta) if raw_meta is not None else {},
        )
        is_dominated = any(
            _dominates(
                nd.objectives, point.objectives, validated_is_max, validated_objectives
            )
            for nd in non_dominated
        )

        if is_dominated:
            dominated.append(point)
        else:
            # Separate points that are dominated by the new point
            newly_dominated = [
                nd
                for nd in non_dominated
                if _dominates(
                    point.objectives,
                    nd.objectives,
                    validated_is_max,
                    validated_objectives,
                )
            ]
            # Keep only non-dominated points
            non_dominated = [
                nd
                for nd in non_dominated
                if not _dominates(
                    point.objectives,
                    nd.objectives,
                    validated_is_max,
                    validated_objectives,
                )
            ]
            # Move newly dominated points to the dominated list
            dominated.extend(newly_dominated)
            non_dominated.append(point)

    logger.info(
        f"Pareto frontier: {len(non_dominated)} non-dominated, "
        f"{len(dominated)} dominated"
    )

    return ParetoFrontier(
        non_dominated=non_dominated,
        dominated=dominated,
        objectives=validated_objectives,
        is_maximization=validated_is_max,
    )


def get_trade_off_recommendations(
    frontier: ParetoFrontier,
) -> dict[str, dict[str, Any]]:
    """Extract trade-off recommendations from Pareto frontier.

    Identifies the "best" solution for each objective and the most
    balanced solution (closest to the utopia point).

    Parameters
    ----------
    frontier : ParetoFrontier
        Computed Pareto frontier

    Returns
    -------
    dict[str, dict[str, Any]]
        Recommendations with keys like "best_{obj}" and "most_balanced"
    """
    recommendations: dict[str, dict[str, Any]] = {}

    if not frontier.non_dominated:
        return recommendations

    # Find best for each objective (ties broken deterministically by algorithm name)
    for obj in frontier.objectives:
        is_max = frontier.is_maximization.get(obj, False)
        points = [p for p in frontier.non_dominated if obj in p.objectives]
        if not points:
            continue
        best = (
            min(points, key=lambda p: (-p.objectives[obj], p.algorithm))
            if is_max
            else min(points, key=lambda p: (p.objectives[obj], p.algorithm))
        )
        recommendations[f"best_{obj}"] = {
            "algorithm": best.algorithm,
            "value": best.objectives[obj],
            "objective": obj,
            "all_objectives": dict(best.objectives),
        }

    # Find most balanced solution (closest to utopia point)
    complete_points = [
        p
        for p in frontier.non_dominated
        if all(obj in p.objectives for obj in frontier.objectives)
    ]
    if len(complete_points) > 1:
        utopia = _compute_utopia(
            complete_points,
            frontier.objectives,
            frontier.is_maximization,
        )
        most_balanced = min(
            complete_points,
            key=lambda p: (
                _distance_to_utopia(
                    p,
                    utopia,
                    complete_points,
                    frontier.objectives,
                    frontier.is_maximization,
                ),
                p.algorithm,
            ),
        )
        recommendations["most_balanced"] = {
            "algorithm": most_balanced.algorithm,
            "all_objectives": dict(most_balanced.objectives),
            "objective": "balanced",
        }

    return recommendations
