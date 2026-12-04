"""Smart algorithm recommendation engine for Phase 4.

Heuristic-based recommendation using scenario characteristics.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class ScenarioProfile:
    """Describes the optimization scenario for algorithm recommendation.

    Captures key characteristics of the problem (scope, assets, constraints)
    to determine which algorithms are compatible and effective.
    """

    scope: str = "BUILDING"
    num_buildings: int = 1
    num_lecs: int = 0
    has_battery: bool = False
    battery_capacity_kwh: float = 0.0
    has_pv: bool = False
    pv_capacity_kw: float = 0.0
    has_ev_charger: bool = False
    has_heat_pump: bool = False
    horizon_hours: int = 24
    total_demand_kw: float = 0.0
    speed_preference: float = 0.5


@dataclass
class AlgorithmRecommendation:
    """A single algorithm recommendation with confidence and rationale.

    Includes estimated performance metrics and a human-readable explanation
    of why this algorithm is suitable for the given scenario.
    """

    algorithm: str
    label: str
    confidence: float
    rationale: str
    is_recommended: bool = False
    estimated_optimality_pct: float | None = None
    estimated_runtime_s: float | None = None
    scope_compatibility: str = "BUILDING"
    metrics_source: str = "heuristic_prior"

    def to_dict(self) -> dict[str, Any]:
        """Serialize recommendation to a JSON-compatible dictionary."""
        return {
            "algorithm": self.algorithm,
            "label": self.label,
            "confidence": self.confidence,
            "rationale": self.rationale,
            "is_recommended": self.is_recommended,
            "estimated_optimality_pct": self.estimated_optimality_pct,
            "estimated_runtime_s": self.estimated_runtime_s,
            "scope_compatibility": self.scope_compatibility,
            "metrics_source": self.metrics_source,
        }


ALGORITHM_CATALOG = [
    {
        "algorithm": "RULE_BASED",
        "label": "Greedy Rule-based",
        "optimality_pct": 70.0,
        "runtime_s": 0.001,
        "scope": "ANY",
        "needs_ml": False,
        "needs_battery": False,
    },
    {
        "algorithm": "MILP",
        "label": "MILP (Optimal)",
        "optimality_pct": 100.0,
        "runtime_s": 5.0,
        "scope": "BUILDING",
        "needs_ml": False,
        "needs_battery": False,
    },
    {
        "algorithm": "SAC",
        "label": "SAC (Deep RL)",
        "optimality_pct": 96.5,
        "runtime_s": 0.005,
        "scope": "BUILDING",
        "needs_ml": True,
        "needs_battery": True,
    },
    {
        "algorithm": "PPO",
        "label": "PPO (Deep RL)",
        "optimality_pct": 95.0,
        "runtime_s": 0.005,
        "scope": "BUILDING",
        "needs_ml": True,
        "needs_battery": True,
    },
    {
        "algorithm": "qmix",
        "label": "QMIX (Multi-Agent)",
        "optimality_pct": 92.5,
        "runtime_s": 0.01,
        "scope": "DISTRICT",
        "needs_ml": True,
        "needs_battery": False,
    },
    {
        "algorithm": "DISTRICT_MILP",
        "label": "District MILP",
        "optimality_pct": 100.0,
        "runtime_s": 30.0,
        "scope": "DISTRICT",
        "needs_ml": False,
        "needs_battery": False,
    },
]


def recommend_algorithms(
    profile: ScenarioProfile, max_results: int = 5
) -> list[AlgorithmRecommendation]:
    """Rank algorithms by suitability for the given scenario profile.

    Evaluates all known algorithms against scenario characteristics (scope,
    assets, speed preference) and returns them sorted by confidence score.
    The highest-confidence algorithm is marked as ``is_recommended=True``.
    """
    candidates = []
    for algo in ALGORITHM_CATALOG:
        rec = _evaluate_algorithm(algo, profile)
        if rec is not None:
            candidates.append(rec)
    candidates.sort(key=lambda r: r.confidence, reverse=True)
    if candidates:
        candidates[0].is_recommended = True
    return candidates[:max_results]


def _evaluate_algorithm(
    algo: dict[str, Any], profile: ScenarioProfile
) -> AlgorithmRecommendation | None:
    """Evaluate a single algorithm against the scenario profile.

    Dispatches to algorithm-specific evaluators to keep complexity
    below the C901 threshold per evaluator.
    """
    algorithm = algo["algorithm"]

    # Scope gating: skip incompatible algorithms
    if profile.scope == "BUILDING" and algo["scope"] == "DISTRICT":
        return None
    if profile.scope in ("LEC", "NETWORK") and algo["scope"] == "BUILDING":
        return None

    evaluators: dict[str, Callable[..., AlgorithmRecommendation | None]] = {
        "RULE_BASED": _eval_rule_based,
        "MILP": _eval_milp,
        "SAC": _eval_deep_rl,
        "PPO": _eval_deep_rl,
        "qmix": _eval_qmix,
        "DISTRICT_MILP": _eval_district_milp,
    }

    evaluator = evaluators.get(algorithm)
    if evaluator is None:
        return None

    return evaluator(algo, profile)


def _eval_rule_based(
    algo: dict[str, Any], profile: ScenarioProfile
) -> AlgorithmRecommendation:
    confidence = 0.6
    reasons = ["Always available as baseline"]
    if profile.speed_preference > 0.7:
        confidence += 0.1
    return AlgorithmRecommendation(
        algorithm=algo["algorithm"],
        label=algo["label"],
        confidence=min(1.0, confidence),
        rationale="; ".join(reasons),
        estimated_optimality_pct=algo["optimality_pct"],
        estimated_runtime_s=algo["runtime_s"],
        scope_compatibility=algo["scope"],
    )


def _eval_milp(
    algo: dict[str, Any], profile: ScenarioProfile
) -> AlgorithmRecommendation:
    confidence = 0.8
    reasons = ["Optimal solution guaranteed"]
    if profile.num_buildings > 3:
        confidence -= 0.2
    if profile.horizon_hours > 48:
        confidence -= 0.1
    if profile.num_buildings <= 2 and profile.horizon_hours <= 24:
        confidence += 0.1
    if profile.speed_preference > 0.8:
        confidence -= 0.15
    estimated_time = (
        algo["runtime_s"] * profile.num_buildings * (profile.horizon_hours / 24)
    )
    return AlgorithmRecommendation(
        algorithm=algo["algorithm"],
        label=algo["label"],
        confidence=max(0.0, min(1.0, confidence)),
        rationale="; ".join(reasons),
        estimated_optimality_pct=algo["optimality_pct"],
        estimated_runtime_s=min(estimated_time, 300.0),
        scope_compatibility=algo["scope"],
    )


def _eval_deep_rl(
    algo: dict[str, Any], profile: ScenarioProfile
) -> AlgorithmRecommendation | None:
    if not profile.has_battery:
        return None
    algorithm = algo["algorithm"]
    confidence = 0.75
    reasons = ["Deep RL with near-optimal performance"]
    if profile.battery_capacity_kwh >= 10.0:
        confidence += 0.1
    if profile.speed_preference > 0.6:
        confidence += 0.1
    if algorithm == "SAC":
        confidence += 0.05
        reasons.append("SAC recommended default for building optimization")
    else:
        reasons.append("PPO slightly better for discrete actions")
    return AlgorithmRecommendation(
        algorithm=algorithm,
        label=algo["label"],
        confidence=max(0.0, min(1.0, confidence)),
        rationale="; ".join(reasons),
        estimated_optimality_pct=algo["optimality_pct"],
        estimated_runtime_s=algo["runtime_s"],
        scope_compatibility=algo["scope"],
    )


def _eval_qmix(
    algo: dict[str, Any], profile: ScenarioProfile
) -> AlgorithmRecommendation | None:
    if profile.num_lecs < 2:
        return None
    confidence = 0.7
    reasons = ["Multi-agent RL for district coordination"]
    if profile.num_lecs >= 3:
        confidence += 0.1
    return AlgorithmRecommendation(
        algorithm=algo["algorithm"],
        label=algo["label"],
        confidence=max(0.0, min(1.0, confidence)),
        rationale="; ".join(reasons),
        estimated_optimality_pct=algo["optimality_pct"],
        estimated_runtime_s=algo["runtime_s"],
        scope_compatibility=algo["scope"],
    )


def _eval_district_milp(
    algo: dict[str, Any], profile: ScenarioProfile
) -> AlgorithmRecommendation | None:
    if profile.num_lecs < 2:
        return None
    confidence = 0.85
    reasons = ["Optimal district-level coordination"]
    estimated_time = algo["runtime_s"] * profile.num_lecs
    if estimated_time > 120:
        confidence -= 0.15
    return AlgorithmRecommendation(
        algorithm=algo["algorithm"],
        label=algo["label"],
        confidence=max(0.0, min(1.0, confidence)),
        rationale="; ".join(reasons),
        estimated_optimality_pct=algo["optimality_pct"],
        estimated_runtime_s=min(estimated_time, 300.0),
        scope_compatibility=algo["scope"],
    )


def get_algorithm_catalog() -> list[dict[str, Any]]:
    """Return the full catalog of known optimization algorithms with metadata."""
    return ALGORITHM_CATALOG
