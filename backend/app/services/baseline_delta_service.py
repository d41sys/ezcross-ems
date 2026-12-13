"""Service layer for baseline-delta KPI comparison and schedule imbalance settlement.

Encapsulates simulation ownership verification (IDOR protection), extraction of
stored simulation KPIs/dispatch profiles (in the exact shape persisted by
``simulation_runner``), and delegation to the pure ``baseline_delta`` module.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import SimulationStatus
from app.models.simulation import Simulation
from app.models.user import User
from app.repositories.environment import get_environment
from app.repositories.scenario import get_scenario
from app.repositories.simulation import get_simulation
from app.repositories.strategy import get_strategy
from app.schemas.baseline_delta import (
    BaselineDeltaResponse,
    MetricDelta,
    ScheduleImbalanceInterval,
    ScheduleImbalanceRequest,
    ScheduleImbalanceResponse,
)
from app.services.calculations.baseline_delta import (
    compute_baseline_delta_kpis,
    compute_schedule_imbalance,
)


class BaselineDeltaNotFoundError(LookupError):
    """Raised when a simulation does not exist or is not owned by the caller."""


class BaselineDeltaValidationError(ValueError):
    """Raised when simulation state or input series are invalid for comparison."""


async def _get_owned_simulation(
    db: AsyncSession,
    simulation_id: int,
    user_id: int,
) -> Simulation:
    """Load a simulation and verify ownership via strategy -> scenario -> environment."""
    simulation = await get_simulation(db, simulation_id)
    if simulation is None:
        raise BaselineDeltaNotFoundError("Simulation not found")

    strategy = await get_strategy(db, simulation.strategy_id)
    if strategy is None:
        raise BaselineDeltaNotFoundError("Simulation not found")

    scenario = await get_scenario(db, strategy.scenario_id)
    if scenario is None:
        raise BaselineDeltaNotFoundError("Simulation not found")

    environment = await get_environment(db, scenario.environment_id)
    if environment is None or environment.user_id != user_id:
        raise BaselineDeltaNotFoundError("Simulation not found")

    return simulation


def _extract_net_grid_kw(simulation: Simulation) -> list[float] | None:
    """Extract per-step net grid power (import - export, kW) from stored dispatch rows.

    ``simulation_runner`` persists ``simulation.dispatch`` as a list of
    ``HourlyDispatch`` dicts containing ``grid_import_kw`` and ``grid_export_kw``.
    """
    rows = simulation.dispatch
    if not isinstance(rows, list) or len(rows) == 0:
        return None

    series: list[float] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise BaselineDeltaValidationError(
                f"Simulation {simulation.id} dispatch[{idx}] is malformed"
            )
        raw_imp = row.get("grid_import_kw", 0.0)
        raw_exp = row.get("grid_export_kw", 0.0)
        if isinstance(raw_imp, bool) or not isinstance(raw_imp, (int, float)):
            raise BaselineDeltaValidationError(
                f"Simulation {simulation.id} dispatch[{idx}].grid_import_kw is invalid"
            )
        if isinstance(raw_exp, bool) or not isinstance(raw_exp, (int, float)):
            raise BaselineDeltaValidationError(
                f"Simulation {simulation.id} dispatch[{idx}].grid_export_kw is invalid"
            )
        imp = float(raw_imp)
        exp = float(raw_exp)
        if not math.isfinite(imp) or not math.isfinite(exp):
            raise BaselineDeltaValidationError(
                f"Simulation {simulation.id} dispatch[{idx}] contains non-finite values"
            )
        series.append(imp - exp)
    return series


def _extract_simulation_kpis(
    simulation: Simulation,
    *,
    dt_hours: float = 1.0,
) -> dict[str, Any]:
    """Read persisted KPIs from ``simulation.kpis``, backfilling from dispatch when needed."""
    stored: dict[str, Any] = (
        dict(simulation.kpis) if isinstance(simulation.kpis, Mapping) else {}
    )
    rows = simulation.dispatch
    if isinstance(rows, list) and rows:
        imports = [
            float(row.get("grid_import_kw", 0.0))
            for row in rows
            if isinstance(row, Mapping)
            and not isinstance(row.get("grid_import_kw", 0.0), bool)
            and isinstance(row.get("grid_import_kw", 0.0), (int, float))
        ]
        exports = [
            float(row.get("grid_export_kw", 0.0))
            for row in rows
            if isinstance(row, Mapping)
            and not isinstance(row.get("grid_export_kw", 0.0), bool)
            and isinstance(row.get("grid_export_kw", 0.0), (int, float))
        ]
        if (
            "total_import_kwh" not in stored
            and "grid_import_kwh" not in stored
            and imports
        ):
            stored["total_import_kwh"] = math.fsum(imports) * dt_hours
        if (
            "total_export_kwh" not in stored
            and "grid_export_kwh" not in stored
            and exports
        ):
            stored["total_export_kwh"] = math.fsum(exports) * dt_hours
        if (
            "peak_import_kw" not in stored
            and "peak_demand_kw" not in stored
            and imports
        ):
            stored["peak_import_kw"] = max(imports)
    return stored


def _to_imbalance_response(raw: Mapping[str, Any]) -> ScheduleImbalanceResponse:
    return ScheduleImbalanceResponse(
        horizon_steps=int(raw["horizon_steps"]),
        timestep_minutes=float(raw["timestep_minutes"]),
        dt_hours=float(raw["dt_hours"]),
        deviation_kw=[float(v) for v in raw["deviation_kw"]],
        positive_imbalance_kwh=float(raw["positive_imbalance_kwh"]),
        negative_imbalance_kwh=float(raw["negative_imbalance_kwh"]),
        total_imbalance_volume_kwh=float(raw["total_imbalance_volume_kwh"]),
        net_imbalance_kwh=float(raw["net_imbalance_kwh"]),
        imbalance_cost_eur=float(raw["imbalance_cost_eur"]),
        imbalance_revenue_eur=float(raw["imbalance_revenue_eur"]),
        net_imbalance_settlement_eur=float(raw["net_imbalance_settlement_eur"]),
        schedule_adherence_pct=float(raw["schedule_adherence_pct"]),
        intervals_within_tolerance_pct=float(raw["intervals_within_tolerance_pct"]),
        max_abs_deviation_kw=float(raw["max_abs_deviation_kw"]),
        intervals=[
            ScheduleImbalanceInterval(
                step=int(item["step"]),
                committed_kw=float(item["committed_kw"]),
                actual_kw=float(item["actual_kw"]),
                deviation_kw=float(item["deviation_kw"]),
                imbalance_kwh=float(item["imbalance_kwh"]),
                settlement_eur=float(item["settlement_eur"]),
            )
            for item in raw["intervals"]
        ],
    )


async def compute_run_baseline_delta(
    db: AsyncSession,
    *,
    user: User,
    candidate_simulation_id: int,
    baseline_simulation_id: int,
    committed_schedule_kw: Sequence[float] | None = None,
    imbalance_short_price_eur_mwh: float = 120.0,
    imbalance_long_price_eur_mwh: float = 40.0,
    timestep_minutes: float = 60.0,
) -> BaselineDeltaResponse:
    """Compare two owned completed simulations and compute baseline-delta & imbalance KPIs."""
    baseline_sim = await _get_owned_simulation(db, baseline_simulation_id, user.id)
    candidate_sim = await _get_owned_simulation(db, candidate_simulation_id, user.id)

    if baseline_sim.status != SimulationStatus.COMPLETED:
        raise BaselineDeltaValidationError(
            f"Baseline simulation {baseline_simulation_id} is not completed "
            f"(status: {baseline_sim.status})"
        )
    if candidate_sim.status != SimulationStatus.COMPLETED:
        raise BaselineDeltaValidationError(
            f"Candidate simulation {candidate_simulation_id} is not completed "
            f"(status: {candidate_sim.status})"
        )

    dt_hours = timestep_minutes / 60.0
    baseline_kpis = _extract_simulation_kpis(baseline_sim, dt_hours=dt_hours)
    candidate_kpis = _extract_simulation_kpis(candidate_sim, dt_hours=dt_hours)

    baseline_net_kw = _extract_net_grid_kw(baseline_sim)
    candidate_net_kw = _extract_net_grid_kw(candidate_sim)

    effective_committed: list[float] | None = None
    effective_actual: list[float] | None = None

    if committed_schedule_kw is not None:
        if candidate_net_kw is None:
            raise BaselineDeltaValidationError(
                f"Candidate simulation {candidate_simulation_id} has no stored dispatch "
                "series to evaluate against committed_schedule_kw"
            )
        if len(committed_schedule_kw) != len(candidate_net_kw):
            raise BaselineDeltaValidationError(
                f"committed_schedule_kw length ({len(committed_schedule_kw)}) must match "
                f"candidate dispatch length ({len(candidate_net_kw)})"
            )
        effective_committed = list(committed_schedule_kw)
        effective_actual = candidate_net_kw
    elif baseline_net_kw is not None and candidate_net_kw is not None:
        common_len = min(len(baseline_net_kw), len(candidate_net_kw))
        if common_len > 0:
            effective_committed = baseline_net_kw[:common_len]
            effective_actual = candidate_net_kw[:common_len]

    try:
        result = compute_baseline_delta_kpis(
            {
                "baseline_kpis": baseline_kpis,
                "candidate_kpis": candidate_kpis,
                "committed_schedule_kw": effective_committed,
                "actual_net_grid_kw": effective_actual,
                "imbalance_short_price_eur_mwh": imbalance_short_price_eur_mwh,
                "imbalance_long_price_eur_mwh": imbalance_long_price_eur_mwh,
                "timestep_minutes": timestep_minutes,
            }
        )
    except ValueError as exc:
        raise BaselineDeltaValidationError(str(exc)) from exc

    metrics = {
        name: MetricDelta(
            baseline=float(entry["baseline"]),
            candidate=float(entry["candidate"]),
            delta_abs=float(entry["delta_abs"]),
            delta_pct=(
                float(entry["delta_pct"]) if entry["delta_pct"] is not None else None
            ),
        )
        for name, entry in result["metrics"].items()
    }
    imbalance_raw = result.get("imbalance")

    return BaselineDeltaResponse(
        baseline_simulation_id=baseline_sim.id,
        candidate_simulation_id=candidate_sim.id,
        baseline_algorithm=baseline_sim.algorithm_used,
        candidate_algorithm=candidate_sim.algorithm_used,
        metrics=metrics,
        summary=dict(result["summary"]),
        imbalance=(
            _to_imbalance_response(imbalance_raw)
            if isinstance(imbalance_raw, Mapping)
            else None
        ),
    )


def evaluate_schedule_imbalance(
    payload: ScheduleImbalanceRequest,
) -> ScheduleImbalanceResponse:
    """Compute deviation, imbalance volume, and settlement for a committed schedule."""
    try:
        result = compute_schedule_imbalance(
            {
                "committed_schedule_kw": payload.committed_schedule_kw,
                "actual_net_grid_kw": payload.actual_net_grid_kw,
                "imbalance_short_price_eur_mwh": payload.imbalance_short_price_eur_mwh,
                "imbalance_long_price_eur_mwh": payload.imbalance_long_price_eur_mwh,
                "timestep_minutes": payload.timestep_minutes,
            }
        )
    except ValueError as exc:
        raise BaselineDeltaValidationError(str(exc)) from exc

    return _to_imbalance_response(result)
