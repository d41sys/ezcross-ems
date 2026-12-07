"""Algorithm metadata seeder — populates algorithm registry for smart recommendations.

Phase 0: Core algorithms only (Rule-based, MILP, SAC, PPO, QMIX, Hybrid-MILP).
Experimental algorithms (MAPPO, GNN-OPF, Genetic, PSO) deferred to Phase 8+.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.explanation import AlgorithmMetadata

_VALID_PRIORITIES: frozenset[str] = frozenset({"low", "medium", "high", "critical"})
_REQUIRED_METADATA_KEYS: frozenset[str] = frozenset(
    {
        "name",
        "display_name",
        "category",
        "scope",
        "typical_speed_ms",
        "optimality_pct",
        "explainable",
        "xai_methods",
        "is_experimental",
        "recommended_for",
        "description",
    }
)

# ---------------------------------------------------------------------------
# Core algorithm metadata (Phase 0-6)
# ---------------------------------------------------------------------------

CORE_ALGORITHMS: list[dict[str, Any]] = [
    {
        "name": "rule_based",
        "display_name": "Greedy Rule-based",
        "category": "heuristic",
        "scope": "building",
        "typical_speed_ms": 5,
        "optimality_pct": 75,
        "explainable": True,
        "xai_methods": ["rules", "templates"],
        "is_experimental": False,
        "recommended_for": {
            "building_count": "1",
            "speed_priority": "critical",
            "use_case": "real-time control",
        },
        "description": (
            "Fast greedy heuristic using simple price-based dispatch rules. "
            "Best for real-time applications where speed is critical. "
            "Typically achieves 70-80% of optimal cost."
        ),
    },
    {
        "name": "milp",
        "display_name": "MILP (Optimal)",
        "category": "optimization",
        "scope": "building",
        "typical_speed_ms": 5000,
        "optimality_pct": 100,
        "explainable": True,
        "xai_methods": ["rules", "counterfactuals"],
        "is_experimental": False,
        "recommended_for": {
            "building_count": "1",
            "asset_count": "<10",
            "horizon_hours": "<48",
            "optimality_priority": "high",
        },
        "description": (
            "Mixed-Integer Linear Programming solver providing "
            "provably optimal solutions. Best for single buildings "
            "with moderate complexity. Runtime scales with problem size "
            "(typically 1-10s for 24-hour horizon)."
        ),
    },
    {
        "name": "sac",
        "display_name": "SAC (Deep RL)",
        "category": "rl",
        "scope": "building",
        "typical_speed_ms": 8,
        "optimality_pct": 96,
        "explainable": True,
        "xai_methods": ["shap", "rules", "templates"],
        "is_experimental": False,
        "recommended_for": {
            "building_count": "1",
            "battery_kwh": ">10",
            "speed_priority": "high",
            "optimality_priority": "high",
        },
        "description": (
            "Soft Actor-Critic deep reinforcement learning algorithm. "
            "Recommended default for single-building optimization "
            "with battery storage. Achieves near-optimal results "
            "(<5% gap vs MILP) with fast inference (<10ms)."
        ),
    },
    {
        "name": "ppo",
        "display_name": "PPO (Deep RL)",
        "category": "rl",
        "scope": "building",
        "typical_speed_ms": 8,
        "optimality_pct": 95,
        "explainable": True,
        "xai_methods": ["shap", "rules", "templates"],
        "is_experimental": False,
        "recommended_for": {
            "building_count": "1",
            "discrete_actions": True,
            "speed_priority": "high",
        },
        "description": (
            "Proximal Policy Optimization reinforcement learning algorithm. "
            "Better than SAC for discrete on/off controls (e.g., HVAC, EV charging). "
            "Achieves 93-97% of optimal cost with fast inference."
        ),
    },
    {
        "name": "qmix",
        "display_name": "QMIX (Multi-Agent)",
        "category": "rl",
        "scope": "district",
        "typical_speed_ms": 40,
        "optimality_pct": 92,
        "explainable": True,
        "xai_methods": ["shap", "attention"],
        "is_experimental": False,
        "recommended_for": {
            "building_count": ">1",
            "p2p_trading": True,
            "coordination_benefit": ">5%",
        },
        "description": (
            "Multi-agent reinforcement learning for district-level coordination. "
            "Uses value factorization to learn cooperative strategies. "
            "Achieves >5% coordination benefit vs independent optimization. "
            "Recommended for 2-10 buildings with P2P trading."
        ),
    },
    {
        "name": "hybrid_milp",
        "display_name": "AI-Warm-Start MILP",
        "category": "hybrid",
        "scope": "building",
        "typical_speed_ms": 1500,
        "optimality_pct": 99,
        "explainable": True,
        "xai_methods": ["rules", "counterfactuals", "warm_start_viz"],
        "is_experimental": False,
        "recommended_for": {
            "building_count": "1",
            "horizon_hours": ">48",
            "optimality_priority": "critical",
            "speed_priority": "medium",
        },
        "description": (
            "Hybrid approach using XGBoost to warm-start MILP solver. "
            "Achieves near-optimal results (98-100%) much faster than pure MILP. "
            "Target runtime: <30s for 8760-hour scenarios. "
            "Best for long-horizon optimization where pure MILP is too slow."
        ),
    },
    {
        "name": "district_milp",
        "display_name": "District MILP",
        "category": "optimization",
        "scope": "district",
        "typical_speed_ms": 15000,
        "optimality_pct": 100,
        "explainable": True,
        "xai_methods": ["rules", "counterfactuals"],
        "is_experimental": False,
        "recommended_for": {
            "building_count": "2-5",
            "p2p_trading": True,
            "optimality_priority": "critical",
        },
        "description": (
            "Mixed-Integer Linear Programming for multi-building districts. "
            "Optimal coordination including P2P trading and network constraints. "
            "Runtime scales with district size (typically 5-30s for 2-5 buildings)."
        ),
    },
]

# ---------------------------------------------------------------------------
# Experimental algorithms (Phase 8+ only — hidden behind "Show experimental" toggle)
# ---------------------------------------------------------------------------

EXPERIMENTAL_ALGORITHMS: list[dict[str, Any]] = [
    {
        "name": "mappo",
        "display_name": "MAPPO (Advanced Multi-Agent)",
        "category": "rl",
        "scope": "district",
        "typical_speed_ms": 50,
        "optimality_pct": 91,
        "explainable": True,
        "xai_methods": ["shap", "attention"],
        "is_experimental": True,
        "recommended_for": {
            "building_count": ">5",
            "heterogeneous_agents": True,
        },
        "description": (
            "Multi-Agent Proximal Policy Optimization for large "
            "heterogeneous districts. Requires more research and "
            "training data. Deferred to Phase 8+."
        ),
    },
    {
        "name": "gnn_opf",
        "display_name": "GNN-OPF (Network-Aware)",
        "category": "rl",
        "scope": "network",
        "typical_speed_ms": 80,
        "optimality_pct": 88,
        "explainable": True,
        "xai_methods": ["attention", "shap"],
        "is_experimental": True,
        "recommended_for": {
            "network_topology": True,
            "line_capacity_constraints": True,
        },
        "description": (
            "Graph Neural Network for network-constrained optimal power flow. "
            "Requires 100K-1M training scenarios. Deferred to Phase 8+."
        ),
    },
    {
        "name": "genetic",
        "display_name": "Genetic Algorithm",
        "category": "metaheuristic",
        "scope": "building",
        "typical_speed_ms": 3000,
        "optimality_pct": 90,
        "explainable": True,
        "xai_methods": ["convergence_chart"],
        "is_experimental": True,
        "recommended_for": {
            "non_convex_objectives": True,
        },
        "description": (
            "Evolutionary algorithm for non-convex optimization problems. "
            "Deferred to Phase 8+."
        ),
    },
    {
        "name": "pso",
        "display_name": "Particle Swarm Optimization",
        "category": "metaheuristic",
        "scope": "building",
        "typical_speed_ms": 3000,
        "optimality_pct": 90,
        "explainable": True,
        "xai_methods": ["swarm_evolution"],
        "is_experimental": True,
        "recommended_for": {
            "non_convex_objectives": True,
        },
        "description": (
            "Swarm intelligence optimization for non-convex problems. "
            "Deferred to Phase 8+."
        ),
    },
]


# ---------------------------------------------------------------------------
# Validation & internal helpers
# ---------------------------------------------------------------------------


def _validate_algorithm_definitions(
    definitions: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    seen_names: set[str] = set()
    validated: list[dict[str, Any]] = []
    for index, record in enumerate(definitions):
        missing = _REQUIRED_METADATA_KEYS - set(record.keys())
        if missing:
            raise ValueError(
                f"Algorithm definition at index {index} missing keys: {sorted(missing)}"
            )
        name = record["name"]
        if not isinstance(name, str) or not name.strip():
            raise ValueError(
                f"Algorithm definition at index {index} must have a non-empty name"
            )
        if name in seen_names:
            raise ValueError(f"Duplicate algorithm metadata definition: {name}")
        seen_names.add(name)

        speed_ms = record["typical_speed_ms"]
        if isinstance(speed_ms, bool) or not isinstance(speed_ms, int) or speed_ms <= 0:
            raise ValueError(
                f"Algorithm '{name}' typical_speed_ms must be a positive integer"
            )
        optimality_pct = record["optimality_pct"]
        if (
            isinstance(optimality_pct, bool)
            or not isinstance(optimality_pct, int)
            or not (0 <= optimality_pct <= 100)
        ):
            raise ValueError(
                f"Algorithm '{name}' optimality_pct must be an integer in [0, 100]"
            )
        validated.append(copy.deepcopy(record))
    return validated


def get_algorithm_metadata_definitions(
    *, include_experimental: bool = False
) -> list[dict[str, Any]]:
    """Return validated defensive copies of algorithm metadata definitions."""
    if not isinstance(include_experimental, bool):
        raise ValueError("include_experimental must be a boolean")
    records = list(CORE_ALGORITHMS)
    if include_experimental:
        records.extend(EXPERIMENTAL_ALGORITHMS)
    return _validate_algorithm_definitions(records)


async def _upsert_algorithm_definitions(
    db: AsyncSession,
    definitions: Sequence[dict[str, Any]],
) -> None:
    names = [str(item["name"]) for item in definitions]
    result = await db.execute(
        select(AlgorithmMetadata).where(AlgorithmMetadata.name.in_(names))
    )
    existing_by_name: dict[str, AlgorithmMetadata] = {
        row.name: row for row in result.scalars().all()
    }

    for algo_data in definitions:
        name = str(algo_data["name"])
        existing = existing_by_name.get(name)
        if existing is None:
            db.add(AlgorithmMetadata(**copy.deepcopy(algo_data)))
            continue

        for key, value in algo_data.items():
            if key == "name":
                continue
            if getattr(existing, key) != value:
                setattr(existing, key, copy.deepcopy(value))


def _normalize_priority(value: str, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    normalized = value.strip().lower()
    if normalized not in _VALID_PRIORITIES:
        raise ValueError(
            f"Invalid {field_name}: '{value}'. "
            f"Expected one of {sorted(_VALID_PRIORITIES)}"
        )
    return normalized


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def seed_algorithm_metadata(
    db: AsyncSession, include_experimental: bool = False
) -> None:
    """Upsert algorithm metadata into the registry.

    Args:
        db: Database session
        include_experimental: If True, also seed experimental algorithms (Phase 8+)

    Safe to call multiple times — existing rows are updated in place only when
    values differ, and concurrent insert races are retried idempotently.
    """
    definitions = get_algorithm_metadata_definitions(
        include_experimental=include_experimental
    )
    try:
        await _upsert_algorithm_definitions(db, definitions)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        await _upsert_algorithm_definitions(db, definitions)
        await db.commit()


async def get_recommended_algorithm(
    db: AsyncSession,
    building_count: int = 1,
    has_battery: bool = False,
    battery_kwh: float = 0.0,
    has_p2p_trading: bool = False,
    speed_priority: str = "medium",  # "low", "medium", "high", "critical"
    optimality_priority: str = "medium",  # "low", "medium", "high", "critical"
) -> str:
    """Smart algorithm recommendation based on scenario characteristics.

    Returns the algorithm name (e.g., "sac", "milp", "qmix").
    """
    del db
    if (
        isinstance(building_count, bool)
        or not isinstance(building_count, int)
        or building_count < 1
    ):
        raise ValueError("building_count must be a positive integer")
    if not isinstance(has_battery, bool):
        raise ValueError("has_battery must be a boolean")
    if not isinstance(has_p2p_trading, bool):
        raise ValueError("has_p2p_trading must be a boolean")
    if isinstance(battery_kwh, bool) or not isinstance(battery_kwh, (int, float)):
        raise ValueError("battery_kwh must be a finite non-negative number")
    battery_capacity = float(battery_kwh)
    if not math.isfinite(battery_capacity) or battery_capacity < 0.0:
        raise ValueError("battery_kwh must be a finite non-negative number")

    normalized_speed = _normalize_priority(speed_priority, "speed_priority")
    normalized_optimality = _normalize_priority(
        optimality_priority, "optimality_priority"
    )

    # District optimization (multiple buildings)
    if building_count > 1:
        return "district_milp" if normalized_optimality == "critical" else "qmix"

    # Single building optimization
    if normalized_speed == "critical":
        return "rule_based"

    if normalized_optimality == "critical":
        return "milp"

    # Default recommendation: SAC for buildings with >= 10 kWh battery storage
    if has_battery and battery_capacity >= 10.0:
        return "sac"

    # PPO for discrete actions or smaller batteries
    if has_battery and battery_capacity < 10.0:
        return "ppo"

    # MILP for small problems without battery when speed is not critical
    if normalized_speed == "low":
        return "milp"

    # Default: SAC
    return "sac"
