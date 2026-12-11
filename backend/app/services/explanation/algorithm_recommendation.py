"""Smart algorithm recommendation engine for Phase 4.

Heuristic-based recommendation using scenario characteristics.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

VALID_SCOPES: frozenset[str] = frozenset({"BUILDING", "DISTRICT", "LEC", "NETWORK"})


def _normalize_zero(value: float) -> float:
    """Normalize IEEE-754 negative zero to positive 0.0."""
    return 0.0 if value == 0.0 else float(value)


def _clamp_confidence(value: float) -> float:
    """Clamp confidence to [0.0, 1.0] as a clean, JSON-safe float."""
    clamped = max(0.0, min(1.0, float(value)))
    return _normalize_zero(round(clamped, 6))


def _validate_int_bound(value: Any, name: str, *, min_value: int) -> int:
    """Validate that value is a non-bool integer >= min_value."""
    if isinstance(value, bool) or not isinstance(value, int) or value < min_value:
        raise ValueError(f"{name} must be an integer >= {min_value}, got {value!r}")
    return value


def _validate_float_bound(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    """Validate that value is a finite non-bool real number within optional bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    if min_value is not None and parsed < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value!r}")
    if max_value is not None and parsed > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value!r}")
    return _normalize_zero(parsed)


def _validate_bool(value: Any, name: str) -> bool:
    """Validate that value is a boolean."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {value!r}")
    return value


def _validate_profile(profile: Any) -> ScenarioProfile:
    """Validate all ScenarioProfile fields (on construction and after mutation)."""
    if not isinstance(profile, ScenarioProfile):
        raise ValueError(
            f"profile must be a ScenarioProfile instance, got {type(profile).__name__}"
        )
    if not isinstance(profile.scope, str) or profile.scope not in VALID_SCOPES:
        allowed = ", ".join(sorted(VALID_SCOPES))
        raise ValueError(f"scope must be one of ({allowed}), got {profile.scope!r}")
    _validate_int_bound(profile.num_buildings, "num_buildings", min_value=0)
    _validate_int_bound(profile.num_lecs, "num_lecs", min_value=0)
    _validate_bool(profile.has_battery, "has_battery")
    profile.battery_capacity_kwh = _validate_float_bound(
        profile.battery_capacity_kwh, "battery_capacity_kwh", min_value=0.0
    )
    _validate_bool(profile.has_pv, "has_pv")
    profile.pv_capacity_kw = _validate_float_bound(
        profile.pv_capacity_kw, "pv_capacity_kw", min_value=0.0
    )
    _validate_bool(profile.has_ev_charger, "has_ev_charger")
    _validate_bool(profile.has_heat_pump, "has_heat_pump")
    _validate_int_bound(profile.horizon_hours, "horizon_hours", min_value=1)
    profile.total_demand_kw = _validate_float_bound(
        profile.total_demand_kw, "total_demand_kw", min_value=0.0
    )
    profile.speed_preference = _validate_float_bound(
        profile.speed_preference, "speed_preference", min_value=0.0, max_value=1.0
    )
    return profile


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

    def __post_init__(self) -> None:
        _validate_profile(self)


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

    def __post_init__(self) -> None:
        self.confidence = _validate_float_bound(
            self.confidence, "confidence", min_value=0.0, max_value=1.0
        )
        if self.estimated_optimality_pct is not None:
            self.estimated_optimality_pct = _validate_float_bound(
                self.estimated_optimality_pct,
                "estimated_optimality_pct",
                min_value=0.0,
            )
        if self.estimated_runtime_s is not None:
            self.estimated_runtime_s = _validate_float_bound(
                self.estimated_runtime_s,
                "estimated_runtime_s",
                min_value=0.0,
            )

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
    _validate_profile(profile)
    max_results = _validate_int_bound(max_results, "max_results", min_value=0)
    if max_results == 0:
        return []

    candidates: list[AlgorithmRecommendation] = []
    for algo in ALGORITHM_CATALOG:
        rec = _evaluate_algorithm(algo, profile)
        if rec is not None:
            candidates.append(rec)
    candidates.sort(key=lambda r: (-r.confidence, r.algorithm))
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
        confidence=_clamp_confidence(confidence),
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
    try:
        estimated_time = (
            float(algo["runtime_s"])
            * profile.num_buildings
            * (profile.horizon_hours / 24.0)
        )
    except OverflowError:
        estimated_time = 300.0
    if not math.isfinite(estimated_time):
        estimated_time = 300.0
    return AlgorithmRecommendation(
        algorithm=algo["algorithm"],
        label=algo["label"],
        confidence=_clamp_confidence(confidence),
        rationale="; ".join(reasons),
        estimated_optimality_pct=algo["optimality_pct"],
        estimated_runtime_s=_normalize_zero(min(estimated_time, 300.0)),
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
        confidence=_clamp_confidence(confidence),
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
        confidence=_clamp_confidence(confidence),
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
    try:
        estimated_time = float(algo["runtime_s"]) * profile.num_lecs
    except OverflowError:
        estimated_time = float("inf")
    if estimated_time > 120:
        confidence -= 0.15
    runtime_s = (
        300.0
        if not math.isfinite(estimated_time)
        else _normalize_zero(min(estimated_time, 300.0))
    )
    return AlgorithmRecommendation(
        algorithm=algo["algorithm"],
        label=algo["label"],
        confidence=_clamp_confidence(confidence),
        rationale="; ".join(reasons),
        estimated_optimality_pct=algo["optimality_pct"],
        estimated_runtime_s=runtime_s,
        scope_compatibility=algo["scope"],
    )


def get_algorithm_catalog() -> list[dict[str, Any]]:
    """Return a shallow copy of the catalog of known optimization algorithms."""
    return [dict(entry) for entry in ALGORITHM_CATALOG]
