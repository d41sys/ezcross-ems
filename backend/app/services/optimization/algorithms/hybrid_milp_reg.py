"""Hybrid MILP optimization algorithm for the registry.

Phase 5: Fast near-optimal solution combining XGBoost warm-start with MILP refinement,
hardened with exact physics projection and HiGHS MILP repair/fallback.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any

from app.services.optimization.algorithms.milp import solve_milp
from app.services.optimization.hybrid.hybrid_milp import HybridMILPOptimizer
from app.services.optimization.registry import OptimizationAlgorithm
from app.services.optimization.schemas import (
    AggregateBattery,
    HourlyDispatch,
    OptimizationStatusStr,
    ProblemInputs,
    Solution,
    aggregate_batteries,
    compute_dispatch_kpis,
    normalize_zero,
    validate_initial_soc,
)

logger = logging.getLogger(__name__)

_VALID_STATUSES: frozenset[str] = frozenset(
    {"optimal", "feasible", "infeasible", "error", "fallback"}
)
_BOUND_TOL = 1e-9
_INFEASIBILITY_TOL = 1e-6


def _is_valid_number(value: Any) -> bool:
    """Return True if value is a finite, non-boolean int/float."""
    if isinstance(value, bool) or type(value).__name__ in ("bool", "bool_"):
        return False
    if not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def _sanitize_metadata(raw: Any) -> dict[str, Any]:
    """Return a JSON-safe shallow copy of metadata with finite numbers only."""
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for key, val in raw.items():
        skey = str(key)
        if isinstance(val, bool) or val is None or isinstance(val, str):
            cleaned[skey] = val
        elif isinstance(val, (int, float)):
            fval = float(val)
            if math.isfinite(fval):
                cleaned[skey] = normalize_zero(fval) if isinstance(val, float) else val
        elif isinstance(val, dict):
            cleaned[skey] = _sanitize_metadata(val)
        else:
            cleaned[skey] = str(val)
    return cleaned


def _solve_no_battery_direct(
    inputs: ProblemInputs,
    t0: float,
) -> Solution:
    """Deterministic dispatch when no active battery is configured."""
    n_steps = inputs.horizon_steps
    dt_hours = float(inputs.step_minutes) / 60.0
    glim = inputs.grid_limit_kw

    dispatch: list[HourlyDispatch] = []
    unserved_terms: list[float] = []
    curtailed_terms: list[float] = []

    for h in range(n_steps):
        pv_kw = (
            max(0.0, inputs.pv_forecast_p50[h] / dt_hours)
            if h < len(inputs.pv_forecast_p50)
            else 0.0
        )
        dem_kw = (
            inputs.demand_forecast[h] / dt_hours
            if h < len(inputs.demand_forecast)
            else 0.0
        )
        net = dem_kw - pv_kw

        if net >= 0.0:
            grid_import_kw = min(net, glim)
            grid_export_kw = 0.0
            unserved_kw = max(0.0, net - grid_import_kw)
            curtailed_kw = 0.0
            dispatched_pv_kw = pv_kw
        else:
            grid_import_kw = 0.0
            grid_export_kw = min(-net, glim)
            unserved_kw = 0.0
            curtailed_kw = max(0.0, -net - grid_export_kw)
            dispatched_pv_kw = max(0.0, pv_kw - curtailed_kw)

        if unserved_kw > 0.0:
            unserved_terms.append(unserved_kw * dt_hours)
        if curtailed_kw > 0.0:
            curtailed_terms.append(curtailed_kw * dt_hours)

        dispatch.append(
            HourlyDispatch(
                hour=h,
                pv_kw=normalize_zero(round(dispatched_pv_kw, 6)),
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=normalize_zero(round(grid_import_kw, 6)),
                grid_export_kw=normalize_zero(round(grid_export_kw, 6)),
                battery_soc=0.0,
            )
        )

    unserved_kwh = math.fsum(unserved_terms)
    curtailed_kwh = math.fsum(curtailed_terms)
    status: OptimizationStatusStr = (
        "infeasible"
        if (unserved_kwh > _INFEASIBILITY_TOL or curtailed_kwh > _INFEASIBILITY_TOL)
        else "optimal"
    )
    kpis = compute_dispatch_kpis(
        dispatch,
        inputs.tariffs,
        inputs.pv_forecast_p50,
        step_minutes=inputs.step_minutes,
    )
    solve_time = max(0.0, time.perf_counter() - t0)
    return Solution(
        algorithm="hybrid_milp",
        status=status,
        dispatch=dispatch,
        kpis=kpis,
        solve_time_s=normalize_zero(round(solve_time, 6)),
        metadata={
            "method": "no_battery_direct",
            "battery_found": False,
            "battery_count": 0,
            "unserved_demand_kwh": normalize_zero(round(unserved_kwh, 6)),
            "curtailed_pv_kwh": normalize_zero(round(curtailed_kwh, 6)),
        },
    )


def _project_schedule_to_feasible(
    schedule: Any,
    pv_kw_list: list[float],
    dem_kw_list: list[float],
    battery: AggregateBattery,
    soc_0: float,
    grid_limit_kw: float,
    dt_hours: float,
) -> tuple[list[HourlyDispatch] | None, str | None]:
    """Project a hybrid candidate schedule onto exact physical constraints.

    Enforces non-simultaneous charge/discharge, battery power limits, exact
    asymmetric SoC recurrence in kWh within ``[soc_min_kwh, soc_max_kwh]``,
    grid connection limits, and Kirchhoff energy balance.

    Returns ``(dispatch, None)`` if feasible, or ``(None, reason)`` if malformed
    or grid-infeasible.
    """
    n_steps = len(pv_kw_list)
    if not isinstance(schedule, list) or len(schedule) != n_steps:
        return None, "malformed schedule length"

    eta_c = battery.charge_efficiency
    eta_d = battery.discharge_efficiency
    bat_kw = battery.capacity_kw
    soc_min_kwh = battery.soc_min_kwh
    soc_max_kwh = battery.soc_max_kwh
    glim = grid_limit_kw

    dispatch: list[HourlyDispatch] = []
    soc = soc_0

    for t in range(n_steps):
        entry = schedule[t]
        if not isinstance(entry, dict):
            return None, f"schedule[{t}] is not a mapping"
        raw_charge = entry.get("charge_kw", 0.0)
        raw_discharge = entry.get("discharge_kw", 0.0)
        if not _is_valid_number(raw_charge) or not _is_valid_number(raw_discharge):
            return None, f"non-finite battery power at step {t}"

        desired_net = float(raw_charge) - float(raw_discharge)

        max_charge = min(
            bat_kw,
            max(0.0, (soc_max_kwh - soc) / (eta_c * dt_hours)),
        )
        max_discharge = min(
            bat_kw,
            max(0.0, (soc - soc_min_kwh) * eta_d / dt_hours),
        )

        # Grid balance requires: -glim <= (dem - pv) + net_bat <= glim
        net_load = dem_kw_list[t] - pv_kw_list[t]
        grid_lb = -glim - net_load
        grid_ub = glim - net_load

        lo = max(-max_discharge, grid_lb)
        hi = min(max_charge, grid_ub)
        if lo > hi + _BOUND_TOL:
            return None, f"grid_limit_kw exceeded at step {t}"

        net_bat = min(hi, max(lo, desired_net))
        if net_bat >= 0.0:
            bc = net_bat
            bd = 0.0
        else:
            bc = 0.0
            bd = -net_bat

        next_soc = soc + (bc * eta_c - bd / eta_d) * dt_hours
        next_soc = min(soc_max_kwh, max(soc_min_kwh, next_soc))

        grid_net = net_load + bc - bd
        if grid_net >= 0.0:
            gi = min(glim, grid_net)
            ge = 0.0
        else:
            gi = 0.0
            ge = min(glim, -grid_net)

        dispatch.append(
            HourlyDispatch(
                hour=t,
                pv_kw=normalize_zero(round(pv_kw_list[t], 6)),
                battery_charge_kw=normalize_zero(round(bc, 6)),
                battery_discharge_kw=normalize_zero(round(bd, 6)),
                grid_import_kw=normalize_zero(round(gi, 6)),
                grid_export_kw=normalize_zero(round(ge, 6)),
                battery_soc=normalize_zero(round(max(0.0, next_soc), 6)),
            )
        )
        soc = next_soc

    return dispatch, None


def _milp_fallback_solution(
    inputs: ProblemInputs,
    soc_0: float,
    t0: float,
    reason: str,
    base_metadata: dict[str, Any] | None = None,
    *,
    is_repair: bool = False,
) -> Solution:
    """Repair or fall back via HiGHS MILP while preserving hybrid metadata."""
    milp_sol = solve_milp(inputs, initial_soc=soc_0)
    solve_time = max(0.0, time.perf_counter() - t0)
    meta = dict(base_metadata or {})

    if milp_sol.status == "optimal":
        status: OptimizationStatusStr = "feasible" if is_repair else "fallback"
        meta.update(
            {
                "fallback": "milp",
                "repaired_by": "milp" if is_repair else None,
                "fallback_reason": reason,
            }
        )
        if not is_repair:
            meta.pop("repaired_by", None)
    else:
        status = milp_sol.status
        meta.update(
            {
                "fallback": "milp",
                "fallback_reason": reason,
                "milp_status": milp_sol.status,
            }
        )

    return Solution(
        algorithm="hybrid_milp",
        status=status,
        dispatch=milp_sol.dispatch,
        kpis=milp_sol.kpis,
        solve_time_s=normalize_zero(round(solve_time, 6)),
        metadata=_sanitize_metadata(meta),
    )


def solve_hybrid_milp_reg(
    inputs: ProblemInputs,
    initial_soc: float | None = None,
) -> Solution:
    """Pure-function entry point for the Hybrid MILP dispatch solver."""
    battery = aggregate_batteries(inputs.assets)
    soc_0 = validate_initial_soc(initial_soc, battery)

    t0 = time.perf_counter()

    if battery is None:
        return _solve_no_battery_direct(inputs, t0)

    n_steps = inputs.horizon_steps
    dt_hours = float(inputs.step_minutes) / 60.0
    pv_kw_list = [
        max(0.0, inputs.pv_forecast_p50[h] / dt_hours)
        if h < len(inputs.pv_forecast_p50)
        else 0.0
        for h in range(n_steps)
    ]
    dem_kw_list = [
        inputs.demand_forecast[h] / dt_hours if h < len(inputs.demand_forecast) else 0.0
        for h in range(n_steps)
    ]
    prices = [
        inputs.tariffs.import_prices[h]
        if h < len(inputs.tariffs.import_prices)
        else 0.0
        for h in range(n_steps)
    ]

    cap_kwh = battery.capacity_kwh
    soc_min_frac = min(1.0, max(0.0, battery.soc_min_kwh / cap_kwh))
    soc_max_frac = min(1.0, max(soc_min_frac, battery.soc_max_kwh / cap_kwh))
    soc_init_frac = min(soc_max_frac, max(soc_min_frac, soc_0 / cap_kwh))
    avg_efficiency = (battery.charge_efficiency + battery.discharge_efficiency) / 2.0

    try:
        optimizer = HybridMILPOptimizer(
            max_milp_time_s=20.0,
            max_iterations=3,
        )
        result = optimizer.optimize(
            prices=prices,
            pv_forecast=pv_kw_list,
            demand_forecast=dem_kw_list,
            battery_capacity_kwh=cap_kwh,
            battery_power_kw=battery.capacity_kw,
            soc_initial=soc_init_frac,
            soc_min=soc_min_frac,
            soc_max=soc_max_frac,
            efficiency=avg_efficiency,
        )
    except Exception as exc:
        logger.warning("HybridMILPOptimizer failed (%s); falling back to MILP.", exc)
        return _milp_fallback_solution(
            inputs,
            soc_0=soc_0,
            t0=t0,
            reason=str(exc),
            is_repair=False,
        )

    raw_meta = _sanitize_metadata(result.get("metadata", {}))
    raw_meta["battery_count"] = battery.battery_count

    dispatch, proj_error = _project_schedule_to_feasible(
        schedule=result.get("schedule"),
        pv_kw_list=pv_kw_list,
        dem_kw_list=dem_kw_list,
        battery=battery,
        soc_0=soc_0,
        grid_limit_kw=inputs.grid_limit_kw,
        dt_hours=dt_hours,
    )
    if dispatch is None:
        is_repair = bool(proj_error and proj_error.startswith("grid_limit_kw"))
        return _milp_fallback_solution(
            inputs,
            soc_0=soc_0,
            t0=t0,
            reason=proj_error or "invalid hybrid schedule",
            base_metadata=raw_meta,
            is_repair=is_repair,
        )

    kpis = compute_dispatch_kpis(
        dispatch,
        inputs.tariffs,
        inputs.pv_forecast_p50,
        step_minutes=inputs.step_minutes,
    )
    solve_time = max(0.0, time.perf_counter() - t0)

    raw_status = str(result.get("status", "optimal"))
    status: OptimizationStatusStr = (
        raw_status  # type: ignore[assignment]
        if raw_status in _VALID_STATUSES
        else "feasible"
    )

    return Solution(
        algorithm="hybrid_milp",
        status=status,
        dispatch=dispatch,
        kpis=kpis,
        solve_time_s=normalize_zero(round(solve_time, 6)),
        metadata=raw_meta,
    )


class HybridMILPAlgorithm(OptimizationAlgorithm):
    """Hybrid MILP optimizer with XGBoost warm-start.

    Combines machine learning warm-start with MILP refinement
    to achieve near-optimal solutions in <30s (vs minutes for full MILP).
    """

    @property
    def name(self) -> str:
        """Unique identifier for the hybrid MILP algorithm in the registry."""
        return "hybrid_milp"

    def solve(self, inputs: ProblemInputs) -> Solution:
        """Run hybrid MILP optimization.

        Args:
            inputs: Problem specification with prices, forecasts, and constraints

        Returns:
            Solution with dispatch schedule, KPIs, and metadata
        """
        return solve_hybrid_milp_reg(inputs)

    def metadata(self) -> dict[str, Any]:
        """Algorithm capabilities."""
        return {
            "name": "Hybrid MILP (XGBoost Warm-start)",
            "description": (
                "Fast near-optimal solution combining ML warm-start "
                "with MILP refinement"
            ),
            "type": "Hybrid",
            "supports_battery": True,
            "supports_multi_asset": True,
            "typical_solve_time_ms": 5000,
            "max_solve_time_ms": 30000,
            "optimality_gap_pct": 3.0,
            "requires_training": False,
            "fallback_available": True,
            "optimality": "Near-optimal (within 3% of MILP)",
            "xai_methods": ["warm_start_visualization", "rule_extraction"],
            "recommended_for": ["Building optimization", "Quick near-optimal results"],
        }

    def _calculate_self_consumption(
        self,
        pv: list[float],
        grid_export: list[float],
        grid_import: list[float],
    ) -> float:
        """Calculate self-consumption percentage, safely clamped to [0, 100]."""
        del grid_import  # kept in signature for backwards compatibility
        total_pv = math.fsum(pv)
        if total_pv <= 0.0:
            return 0.0
        total_export = math.fsum(grid_export)
        pct = (total_pv - total_export) / total_pv * 100.0
        return normalize_zero(min(100.0, max(0.0, pct)))

    def _calculate_self_sufficiency(
        self,
        demand: list[float],
        grid_import: list[float],
    ) -> float:
        """Calculate self-sufficiency percentage, safely clamped to [0, 100]."""
        total_demand = math.fsum(demand)
        if total_demand <= 0.0:
            return 0.0
        total_import = math.fsum(grid_import)
        pct = (total_demand - total_import) / total_demand * 100.0
        return normalize_zero(min(100.0, max(0.0, pct)))
