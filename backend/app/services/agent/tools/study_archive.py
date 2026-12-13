"""Read-only study-archive, environment, and baseline-delta tools for the AI agent.

Every query in this module enforces tenant/owner isolation (``user_id`` and,
where applicable, ``workspace_id``), returns only finite JSON-serializable
values, and never fabricates missing KPIs or site metadata.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.dataset import Dataset
from app.models.enums import AlgorithmType, AssetType, Country, SimulationStatus
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.reference import Reference
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.services.calculations.rolling_horizon_dispatch import (
    compute_digires_baseline_delta_scorecard,
)

STUDY_ARCHIVE_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "list_environments",
        "get_environment_summary",
        "list_simulation_runs",
        "compare_runs_baseline_delta",
        "list_study_references",
    }
)

DEFAULT_LIMIT: Final[int] = 20
MIN_LIMIT: Final[int] = 1
MAX_LIMIT: Final[int] = 50
MAX_FILTER_LENGTH: Final[int] = 200
_ZERO_TOL: Final[float] = 1e-12

_CORE_KPI_ORDER: Final[tuple[str, ...]] = (
    "total_cost_eur",
    "grid_import_kwh",
    "grid_export_kwh",
    "self_consumption_pct",
    "self_sufficiency_pct",
    "peak_import_kw",
    "co2_kg",
)

_METRIC_DIRECTIONS: Final[dict[str, str]] = {
    "total_cost_eur": "lower_is_better",
    "grid_import_kwh": "lower_is_better",
    "total_grid_import_kwh": "lower_is_better",
    "peak_import_kw": "lower_is_better",
    "peak_demand_kw": "lower_is_better",
    "co2_kg": "lower_is_better",
    "curtailment_kwh": "lower_is_better",
    "total_pv_curtailed_kwh": "lower_is_better",
    "imbalance_cost_eur": "lower_is_better",
    "payback_time_years": "lower_is_better",
    "grid_export_kwh": "higher_is_better",
    "self_consumption_pct": "higher_is_better",
    "self_sufficiency_pct": "higher_is_better",
    "avoided_cost_eur": "higher_is_better",
    "market_revenue_eur": "higher_is_better",
}


def _require_positive_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _parse_optional_positive_int(value: object, field_name: str) -> int | None:
    if value is None:
        return None
    return _require_positive_int(value, field_name)


def _parse_limit(value: object) -> int:
    if value is None:
        return DEFAULT_LIMIT
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"limit must be an integer between {MIN_LIMIT} and {MAX_LIMIT}"
        )
    if value < MIN_LIMIT or value > MAX_LIMIT:
        raise ValueError(
            f"limit must be an integer between {MIN_LIMIT} and {MAX_LIMIT}"
        )
    return value


def _parse_optional_filter_str(value: object, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string or null")
    if any(ch in value for ch in ("\r", "\n", "\x00")):
        raise ValueError(f"{field_name} must not contain control characters")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_FILTER_LENGTH:
        raise ValueError(f"{field_name} must not exceed {MAX_FILTER_LENGTH} characters")
    return cleaned


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _enum_str(value: object) -> str | None:
    if value is None:
        return None
    raw = getattr(value, "value", value)
    return str(raw)


def _iso_or_none(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _safe_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        fval = float(value)
        if not math.isfinite(fval):
            return None
        return 0.0 if fval == 0.0 else fval
    return None


def _sanitize_json(value: Any) -> Any:
    """Recursively replace non-finite floats with None so payloads stay strict JSON."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return 0.0 if value == 0.0 else value
    if isinstance(value, Mapping):
        return {str(k): _sanitize_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json(item) for item in value]
    return str(value)


def _extract_numeric_kpis(raw_kpis: Mapping[str, Any]) -> dict[str, float]:
    extracted: dict[str, float] = {}
    for key, val in raw_kpis.items():
        if not isinstance(key, str) or not key.strip():
            continue
        fval = _safe_float(val)
        if fval is not None:
            extracted[key] = fval
    return extracted


async def _tool_list_environments(
    db: AsyncSession,
    *,
    user_id: int,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    country_raw = _parse_optional_filter_str(arguments.get("country"), "country")
    limit = _parse_limit(arguments.get("limit"))

    conditions: list[Any] = [Environment.user_id == user_id]
    if country_raw is not None:
        try:
            country_enum = Country(country_raw.upper())
        except ValueError:
            return {"environments": [], "total": 0}
        conditions.append(Environment.country == country_enum)

    total_result = await db.execute(
        select(func.count(Environment.id)).where(*conditions)
    )
    total = int(total_result.scalar_one() or 0)
    if total == 0:
        return {"environments": [], "total": 0}

    envs_result = await db.execute(
        select(Environment)
        .where(*conditions)
        .order_by(Environment.created_at.desc(), Environment.id.desc())
        .limit(limit)
    )
    envs = list(envs_result.scalars().all())
    env_ids = [env.id for env in envs]

    b_rows = await db.execute(
        select(Building.environment_id, func.count(Building.id))
        .where(Building.environment_id.in_(env_ids))
        .group_by(Building.environment_id)
    )
    building_counts = {int(eid): int(cnt) for eid, cnt in b_rows.all()}

    a_rows = await db.execute(
        select(Asset.environment_id, func.count(Asset.id))
        .where(Asset.environment_id.in_(env_ids))
        .group_by(Asset.environment_id)
    )
    asset_counts = {int(eid): int(cnt) for eid, cnt in a_rows.all()}

    s_count_rows = await db.execute(
        select(Scenario.environment_id, func.count(Simulation.id))
        .select_from(Simulation)
        .join(Strategy, Simulation.strategy_id == Strategy.id)
        .join(Scenario, Strategy.scenario_id == Scenario.id)
        .where(Scenario.environment_id.in_(env_ids))
        .group_by(Scenario.environment_id)
    )
    sim_counts = {int(eid): int(cnt) for eid, cnt in s_count_rows.all()}

    latest_rows = await db.execute(
        select(Scenario.environment_id, Simulation.status)
        .select_from(Simulation)
        .join(Strategy, Simulation.strategy_id == Strategy.id)
        .join(Scenario, Strategy.scenario_id == Scenario.id)
        .where(Scenario.environment_id.in_(env_ids))
        .order_by(
            Scenario.environment_id.asc(),
            Simulation.created_at.desc(),
            Simulation.id.desc(),
        )
    )
    latest_status_by_env: dict[int, str | None] = {}
    for eid, sim_status in latest_rows.all():
        eid_int = int(eid)
        if eid_int not in latest_status_by_env:
            latest_status_by_env[eid_int] = _enum_str(sim_status)

    items = [
        {
            "id": env.id,
            "name": env.name,
            "country": _enum_str(env.country) or "",
            "environment_type": _enum_str(env.environment_type) or "",
            "status": _enum_str(env.status) or "",
            "building_count": building_counts.get(env.id, 0),
            "asset_count": asset_counts.get(env.id, 0),
            "simulation_count": sim_counts.get(env.id, 0),
            "latest_simulation_status": latest_status_by_env.get(env.id),
        }
        for env in envs
    ]
    return {"environments": items, "total": total}


async def _tool_get_environment_summary(
    db: AsyncSession,
    *,
    user_id: int,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    environment_id = _require_positive_int(
        arguments.get("environment_id"), "environment_id"
    )
    env_result = await db.execute(
        select(Environment).where(
            Environment.id == environment_id,
            Environment.user_id == user_id,
        )
    )
    env = env_result.scalar_one_or_none()
    if env is None:
        return {
            "found": False,
            "environment": None,
            "buildings": [],
            "assets": [],
            "lecs": [],
            "totals": {
                "building_count": 0,
                "total_floor_area_m2": 0.0,
                "asset_count": 0,
                "total_pv_kw": 0.0,
                "total_bess_kwh": 0.0,
                "total_bess_kw": 0.0,
            },
        }

    buildings_result = await db.execute(
        select(Building)
        .where(Building.environment_id == env.id)
        .order_by(Building.id.asc())
    )
    buildings = list(buildings_result.scalars().all())

    assets_result = await db.execute(
        select(Asset).where(Asset.environment_id == env.id).order_by(Asset.id.asc())
    )
    assets = list(assets_result.scalars().all())

    lecs_result = await db.execute(
        select(LEC).where(LEC.environment_id == env.id).order_by(LEC.id.asc())
    )
    lecs = list(lecs_result.scalars().all())

    total_floor_area = sum(_safe_float(b.floor_area_m2) or 0.0 for b in buildings)
    total_pv_kw = sum(
        _safe_float(a.capacity_kw) or 0.0
        for a in assets
        if a.asset_type == AssetType.SOLAR_PV
    )
    total_bess_kwh = sum(
        _safe_float(a.storage_kwh) or 0.0
        for a in assets
        if a.asset_type == AssetType.BATTERY
    )
    total_bess_kw = sum(
        _safe_float(a.capacity_kw) or 0.0
        for a in assets
        if a.asset_type == AssetType.BATTERY
    )

    return {
        "found": True,
        "environment": {
            "id": env.id,
            "name": env.name,
            "description": env.description,
            "country": _enum_str(env.country) or "",
            "environment_type": _enum_str(env.environment_type) or "",
            "status": _enum_str(env.status) or "",
            "latitude": _safe_float(env.latitude),
            "longitude": _safe_float(env.longitude),
        },
        "buildings": [
            {
                "id": b.id,
                "name": b.name,
                "building_type": _enum_str(b.building_type) or "",
                "floor_area_m2": _safe_float(b.floor_area_m2),
                "is_energy_hub": bool(b.is_energy_hub),
                "lec_id": b.lec_id,
            }
            for b in buildings
        ],
        "assets": [
            {
                "id": a.id,
                "name": a.name,
                "asset_type": _enum_str(a.asset_type) or "",
                "capacity_kw": _safe_float(a.capacity_kw),
                "storage_kwh": _safe_float(a.storage_kwh),
                "efficiency": _safe_float(a.efficiency),
                "building_id": a.building_id,
            }
            for a in assets
        ],
        "lecs": [
            {
                "id": lec.id,
                "name": lec.name,
                "transformer_capacity_kw": _safe_float(lec.transformer_capacity_kw),
            }
            for lec in lecs
        ],
        "totals": {
            "building_count": len(buildings),
            "total_floor_area_m2": round(total_floor_area, 4),
            "asset_count": len(assets),
            "total_pv_kw": round(total_pv_kw, 4),
            "total_bess_kwh": round(total_bess_kwh, 4),
            "total_bess_kw": round(total_bess_kw, 4),
        },
    }


async def _tool_list_simulation_runs(
    db: AsyncSession,
    *,
    user_id: int,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    environment_id = _parse_optional_positive_int(
        arguments.get("environment_id"), "environment_id"
    )
    status_raw = _parse_optional_filter_str(arguments.get("status"), "status")
    algorithm_raw = _parse_optional_filter_str(arguments.get("algorithm"), "algorithm")
    limit = _parse_limit(arguments.get("limit"))

    conditions: list[Any] = [Environment.user_id == user_id]
    if environment_id is not None:
        conditions.append(Environment.id == environment_id)
    if status_raw is not None:
        try:
            status_enum = SimulationStatus(status_raw.upper())
        except ValueError:
            return {"simulations": [], "total": 0}
        conditions.append(Simulation.status == status_enum)
    if algorithm_raw is not None:
        alg_upper = algorithm_raw.upper()
        try:
            alg_enum = AlgorithmType(alg_upper)
        except ValueError:
            conditions.append(func.upper(Simulation.algorithm_used) == alg_upper)
        else:
            conditions.append(
                or_(
                    Strategy.algorithm == alg_enum,
                    func.upper(Simulation.algorithm_used) == alg_upper,
                )
            )

    total_result = await db.execute(
        select(func.count(Simulation.id))
        .select_from(Simulation)
        .join(Strategy, Simulation.strategy_id == Strategy.id)
        .join(Scenario, Strategy.scenario_id == Scenario.id)
        .join(Environment, Scenario.environment_id == Environment.id)
        .where(*conditions)
    )
    total = int(total_result.scalar_one() or 0)
    if total == 0:
        return {"simulations": [], "total": 0}

    rows_result = await db.execute(
        select(Simulation, Strategy, Scenario, Environment)
        .select_from(Simulation)
        .join(Strategy, Simulation.strategy_id == Strategy.id)
        .join(Scenario, Strategy.scenario_id == Scenario.id)
        .join(Environment, Scenario.environment_id == Environment.id)
        .where(*conditions)
        .order_by(Simulation.created_at.desc(), Simulation.id.desc())
        .limit(limit)
    )

    items: list[dict[str, Any]] = []
    for sim, strategy, scenario, env in rows_result.all():
        items.append(
            {
                "id": sim.id,
                "environment_id": env.id,
                "environment_name": env.name,
                "scenario_name": scenario.name,
                "strategy_name": strategy.name,
                "algorithm": sim.algorithm_used or _enum_str(strategy.algorithm) or "",
                "status": _enum_str(sim.status) or "",
                "horizon_hours": sim.horizon_hours,
                "solve_time_s": _safe_float(sim.solve_time_s),
                "created_at": _iso_or_none(sim.created_at),
                "completed_at": _iso_or_none(sim.completed_at),
                "kpis": (
                    _sanitize_json(sim.kpis) if isinstance(sim.kpis, Mapping) else None
                ),
            }
        )
    return {"simulations": items, "total": total}


async def _load_owned_simulation(
    db: AsyncSession,
    *,
    simulation_id: int,
    user_id: int,
) -> tuple[Simulation, Strategy, Environment] | None:
    result = await db.execute(
        select(Simulation, Strategy, Environment)
        .select_from(Simulation)
        .join(Strategy, Simulation.strategy_id == Strategy.id)
        .join(Scenario, Strategy.scenario_id == Scenario.id)
        .join(Environment, Scenario.environment_id == Environment.id)
        .where(
            Simulation.id == simulation_id,
            Environment.user_id == user_id,
        )
        .limit(1)
    )
    row = result.first()
    if row is None:
        return None
    sim, strategy, env = row
    return sim, strategy, env


def _evaluate_improvement(delta: float, direction: str) -> bool | None:
    if abs(delta) <= _ZERO_TOL:
        return None
    if direction == "lower_is_better":
        return delta < 0.0
    if direction == "higher_is_better":
        return delta > 0.0
    return None


async def _tool_compare_runs_baseline_delta(
    db: AsyncSession,
    *,
    user_id: int,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    candidate_id = _require_positive_int(
        arguments.get("candidate_simulation_id"), "candidate_simulation_id"
    )
    baseline_id = _require_positive_int(
        arguments.get("baseline_simulation_id"), "baseline_simulation_id"
    )

    cand_loaded = await _load_owned_simulation(
        db, simulation_id=candidate_id, user_id=user_id
    )
    base_loaded = await _load_owned_simulation(
        db, simulation_id=baseline_id, user_id=user_id
    )
    if cand_loaded is None or base_loaded is None:
        return {
            "found": False,
            "reason": "One or both simulation runs were not found or are not accessible.",
        }

    cand_sim, cand_strategy, cand_env = cand_loaded
    base_sim, base_strategy, base_env = base_loaded

    if not isinstance(cand_sim.kpis, Mapping) or not isinstance(base_sim.kpis, Mapping):
        return {
            "found": False,
            "reason": "One or both simulation runs do not have stored KPI results.",
        }

    cand_kpis = _extract_numeric_kpis(cand_sim.kpis)
    base_kpis = _extract_numeric_kpis(base_sim.kpis)
    if not cand_kpis or not base_kpis:
        return {
            "found": False,
            "reason": "One or both simulation runs have no finite numeric KPI values.",
        }

    shared_keys = set(cand_kpis.keys()) & set(base_kpis.keys())
    ordered_keys = [k for k in _CORE_KPI_ORDER if k in shared_keys] + sorted(
        k for k in shared_keys if k not in _CORE_KPI_ORDER
    )

    metrics: dict[str, dict[str, Any]] = {}
    for key in ordered_keys:
        cand_val = cand_kpis[key]
        base_val = base_kpis[key]
        delta = cand_val - base_val
        if delta == 0.0:
            delta = 0.0
        delta_pct: float | None = (
            None if abs(base_val) <= _ZERO_TOL else (delta / abs(base_val)) * 100.0
        )
        if delta_pct == 0.0:
            delta_pct = 0.0
        direction = _METRIC_DIRECTIONS.get(key, "neutral")
        metrics[key] = {
            "candidate": cand_val,
            "baseline": base_val,
            "delta": delta,
            "delta_pct": delta_pct,
            "direction": direction,
            "improved": _evaluate_improvement(delta, direction),
        }

    scorecard = compute_digires_baseline_delta_scorecard(
        {
            "candidate": cand_kpis,
            "baseline": base_kpis,
        }
    )

    return {
        "found": True,
        "candidate": {
            "id": cand_sim.id,
            "algorithm": cand_sim.algorithm_used
            or _enum_str(cand_strategy.algorithm)
            or "",
            "strategy_name": cand_strategy.name,
            "environment_id": cand_env.id,
        },
        "baseline": {
            "id": base_sim.id,
            "algorithm": base_sim.algorithm_used
            or _enum_str(base_strategy.algorithm)
            or "",
            "strategy_name": base_strategy.name,
            "environment_id": base_env.id,
        },
        "same_environment": cand_env.id == base_env.id,
        "metrics": metrics,
        "scorecard": _sanitize_json(scorecard),
    }


async def _tool_list_study_references(
    db: AsyncSession,
    *,
    user_id: int,
    workspace_id: int,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    query_raw = _parse_optional_filter_str(arguments.get("query"), "query")
    limit = _parse_limit(arguments.get("limit"))

    ds_conditions: list[Any] = [
        or_(
            Dataset.workspace_id == workspace_id,
            and_(Dataset.workspace_id.is_(None), Dataset.uploaded_by == user_id),
        )
    ]
    ref_conditions: list[Any] = [Reference.workspace_id == workspace_id]

    if query_raw is not None:
        pattern = f"%{_escape_like(query_raw)}%"
        ds_conditions.append(
            or_(
                Dataset.name.ilike(pattern, escape="\\"),
                Dataset.description.ilike(pattern, escape="\\"),
            )
        )
        ref_conditions.append(
            or_(
                Reference.title.ilike(pattern, escape="\\"),
                Reference.authors.ilike(pattern, escape="\\"),
                Reference.description.ilike(pattern, escape="\\"),
                Reference.doi.ilike(pattern, escape="\\"),
            )
        )

    total_ds_result = await db.execute(
        select(func.count(Dataset.id)).where(*ds_conditions)
    )
    total_datasets = int(total_ds_result.scalar_one() or 0)

    total_ref_result = await db.execute(
        select(func.count(Reference.id)).where(*ref_conditions)
    )
    total_references = int(total_ref_result.scalar_one() or 0)

    ds_rows = await db.execute(
        select(Dataset)
        .where(*ds_conditions)
        .order_by(Dataset.created_at.desc(), Dataset.id.desc())
        .limit(limit)
    )
    datasets = [
        {
            "id": ds.id,
            "name": ds.name,
            "category": _enum_str(ds.category) or "",
            "file_type": _enum_str(ds.file_type) or "",
            "row_count": ds.row_count,
            "created_at": _iso_or_none(ds.created_at),
        }
        for ds in ds_rows.scalars().all()
    ]

    ref_rows = await db.execute(
        select(Reference)
        .where(*ref_conditions)
        .order_by(Reference.created_at.desc(), Reference.id.desc())
        .limit(limit)
    )
    references = [
        {
            "id": ref.id,
            "title": ref.title,
            "ref_type": _enum_str(ref.ref_type) or "",
            "authors": ref.authors,
            "year": ref.year,
            "doi": ref.doi,
            "created_at": _iso_or_none(ref.created_at),
        }
        for ref in ref_rows.scalars().all()
    ]

    return {
        "datasets": datasets,
        "references": references,
        "total_datasets": total_datasets,
        "total_references": total_references,
    }


async def execute_study_archive_tool(
    db: AsyncSession,
    *,
    tool_name: str,
    user_id: int,
    workspace_id: int,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    """Dispatch one of the allowlisted read-only study-archive tools."""
    validated_user_id = _require_positive_int(user_id, "user_id")
    validated_workspace_id = _require_positive_int(workspace_id, "workspace_id")
    if not isinstance(arguments, Mapping):
        raise ValueError("arguments must be a mapping")

    if tool_name == "list_environments":
        return await _tool_list_environments(
            db, user_id=validated_user_id, arguments=arguments
        )
    if tool_name == "get_environment_summary":
        return await _tool_get_environment_summary(
            db, user_id=validated_user_id, arguments=arguments
        )
    if tool_name == "list_simulation_runs":
        return await _tool_list_simulation_runs(
            db, user_id=validated_user_id, arguments=arguments
        )
    if tool_name == "compare_runs_baseline_delta":
        return await _tool_compare_runs_baseline_delta(
            db, user_id=validated_user_id, arguments=arguments
        )
    if tool_name == "list_study_references":
        return await _tool_list_study_references(
            db,
            user_id=validated_user_id,
            workspace_id=validated_workspace_id,
            arguments=arguments,
        )
    raise KeyError(f"Unknown study-archive tool: {tool_name!r}")
