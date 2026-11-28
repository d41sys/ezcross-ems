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

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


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
            "objectives": self.objectives,
            "metadata": self.metadata,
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
        return {
            "non_dominated": [p.to_dict() for p in self.non_dominated],
            "dominated": [p.to_dict() for p in self.dominated],
            "objectives": self.objectives,
            "is_maximization": self.is_maximization,
            "num_non_dominated": len(self.non_dominated),
            "num_total": len(self.non_dominated) + len(self.dominated),
            "pareto_ratio": (
                len(self.non_dominated)
                / (len(self.non_dominated) + len(self.dominated))
                if (len(self.non_dominated) + len(self.dominated)) > 0
                else 0.0
            ),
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
        val_a = point_a[obj]
        val_b = point_b[obj]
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
    """Validate algorithm results contain all required objectives."""
    for result in algorithm_results:
        for obj in objectives:
            if obj not in result.get("objectives", {}):
                raise ValueError(
                    f"Objective '{obj}' not found in result for "
                    f"algorithm '{result.get('algorithm')}'"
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
    total_dist = 0.0
    for obj in objectives:
        is_max = is_maximization.get(obj, False)
        values = [p.objectives[obj] for p in non_dominated]
        obj_range = max(values) - min(values)
        if obj_range == 0:
            continue
        normalized = (point.objectives[obj] - utopia[obj]) / obj_range
        if is_max:
            normalized = -normalized
        total_dist += normalized**2
    return float(total_dist**0.5)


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
        If fewer than 2 algorithm results provided
    """
    if len(algorithm_results) < 2:
        raise ValueError("Need at least 2 algorithm results to compute Pareto frontier")

    if objectives is None:
        objectives = ["cost_eur", "solve_time_s"]

    if is_maximization is None:
        is_maximization = {obj: False for obj in objectives}

    _validate_inputs(algorithm_results, objectives)

    logger.info(
        f"Computing Pareto frontier for {len(algorithm_results)} algorithms, "
        f"objectives: {objectives}"
    )

    non_dominated: list[ParetoPoint] = []
    dominated: list[ParetoPoint] = []

    for _i, result in enumerate(algorithm_results):
        point = ParetoPoint(
            algorithm=result["algorithm"],
            objectives=result["objectives"],
            metadata=result.get("metadata", {}),
        )
        is_dominated = any(
            _dominates(nd.objectives, point.objectives, is_maximization, objectives)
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
                    is_maximization,
                    objectives,
                )
            ]
            # Keep only non-dominated points
            non_dominated = [
                nd
                for nd in non_dominated
                if not _dominates(
                    point.objectives,
                    nd.objectives,
                    is_maximization,
                    objectives,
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
        objectives=objectives,
        is_maximization=is_maximization,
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

    # Find best for each objective
    for obj in frontier.objectives:
        is_max = frontier.is_maximization.get(obj, False)
        points = [p for p in frontier.non_dominated if obj in p.objectives]
        if not points:
            continue
        best = (
            max(points, key=lambda p: p.objectives[obj])
            if is_max
            else min(points, key=lambda p: p.objectives[obj])
        )
        recommendations[f"best_{obj}"] = {
            "algorithm": best.algorithm,
            "value": best.objectives[obj],
            "objective": obj,
            "all_objectives": best.objectives,
        }

    # Find most balanced solution (closest to utopia point)
    if len(frontier.non_dominated) > 1:
        utopia = _compute_utopia(
            frontier.non_dominated,
            frontier.objectives,
            frontier.is_maximization,
        )
        most_balanced = min(
            frontier.non_dominated,
            key=lambda p: _distance_to_utopia(
                p,
                utopia,
                frontier.non_dominated,
                frontier.objectives,
                frontier.is_maximization,
            ),
        )
        recommendations["most_balanced"] = {
            "algorithm": most_balanced.algorithm,
            "all_objectives": most_balanced.objectives,
            "objective": "balanced",
        }

    return recommendations
