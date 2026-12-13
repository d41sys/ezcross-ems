"""Rule-based greedy dispatch algorithm.

Phase C.3 — Priority-based self-consumption strategy:
  1. PV meets demand directly.
  2. Excess PV charges battery.
  3. Battery discharges when demand > PV.
  4. Remainder settled via grid import / export.
"""

from __future__ import annotations

import math
import time
from typing import Any

from app.services.optimization.registry import OptimizationAlgorithm, registry
from app.services.optimization.schemas import (
    AggregateBattery,
    AssetSpec,
    HourlyDispatch,
    OptimizationStatusStr,
    ProblemInputs,
    Solution,
    aggregate_batteries,
    compute_dispatch_kpis,
    normalize_zero,
    validate_initial_soc,
)

_BATTERY_TYPES = {"BATTERY"}
_INFEASIBILITY_TOL = 1e-6


def _find_battery(assets: list[AssetSpec]) -> AssetSpec | None:
    """Return first active BATTERY asset, or None if the project has no active battery."""
    for asset in assets:
        if (
            asset.asset_type in _BATTERY_TYPES
            and asset.capacity_kwh is not None
            and asset.capacity_kwh > 0.0
        ):
            return asset
    return None


def _to_aggregate_battery(
    battery: AggregateBattery | AssetSpec | None,
) -> AggregateBattery | None:
    """Normalize a single AssetSpec or AggregateBattery to AggregateBattery."""
    if battery is None or isinstance(battery, AggregateBattery):
        return battery
    return aggregate_batteries([battery])


def _rule_based_step(
    hour: int,
    pv_kw: float,
    demand_kw: float,
    soc_kwh: float,
    battery: AggregateBattery | None,
    grid_limit_kw: float,
    dt_hours: float = 1.0,
    import_limit_kw: float | None = None,
    export_limit_kw: float | None = None,
) -> tuple[HourlyDispatch, float, float, float, float]:
    """Compute greedy dispatch for a single timestep.

    Returns ``(dispatch, next_soc_kwh, unserved_demand_kw, curtailed_pv_kw,
    unexported_surplus_kw)`` without mutating caller state.
    """
    pv = max(0.0, float(pv_kw))
    demand = float(demand_kw)
    imp_lim = max(
        0.0, float(grid_limit_kw if import_limit_kw is None else import_limit_kw)
    )
    exp_lim = max(
        0.0, float(grid_limit_kw if export_limit_kw is None else export_limit_kw)
    )

    bat_charge_kw = 0.0
    bat_discharge_kw = 0.0
    new_soc = soc_kwh if battery is not None else 0.0

    # Priority 1: PV covers demand directly (negative demand acts as extra surplus)
    if demand >= 0.0:
        pv_to_demand = min(pv, demand)
        remaining_demand = max(0.0, demand - pv_to_demand)
        excess_pv = max(0.0, pv - pv_to_demand)
    else:
        remaining_demand = 0.0
        excess_pv = pv - demand

    if battery is not None:
        soc_min_kwh = battery.soc_min_kwh
        soc_max_kwh = battery.soc_max_kwh
        eta_c = battery.charge_efficiency
        eta_d = battery.discharge_efficiency

        # Priority 2: Excess PV → charge battery (accounts for charge efficiency)
        if excess_pv > 0.0:
            headroom_kwh = max(0.0, soc_max_kwh - soc_kwh)
            max_charge_for_headroom = headroom_kwh / (eta_c * dt_hours)
            bat_charge_kw = max(
                0.0, min(battery.capacity_kw, excess_pv, max_charge_for_headroom)
            )
            new_soc = min(
                soc_max_kwh,
                max(soc_min_kwh, soc_kwh + bat_charge_kw * eta_c * dt_hours),
            )
            excess_pv = max(0.0, excess_pv - bat_charge_kw)

        # Priority 3: Remaining demand → discharge battery
        elif remaining_demand > 0.0:
            available_kwh = max(0.0, soc_kwh - soc_min_kwh)
            max_discharge_for_soc = available_kwh * eta_d / dt_hours
            bat_discharge_kw = max(
                0.0, min(battery.capacity_kw, remaining_demand, max_discharge_for_soc)
            )
            energy_from_bat = (bat_discharge_kw / eta_d) * dt_hours
            new_soc = min(
                soc_max_kwh,
                max(soc_min_kwh, soc_kwh - energy_from_bat),
            )
            remaining_demand = max(0.0, remaining_demand - bat_discharge_kw)

    # Priority 4: Grid balances the rest within per-step connection limits
    grid_import_kw = min(remaining_demand, imp_lim)
    grid_export_kw = min(excess_pv, exp_lim)

    unserved_demand_kw = max(0.0, remaining_demand - grid_import_kw)
    residual_surplus_kw = max(0.0, excess_pv - grid_export_kw)
    curtailed_pv_kw = min(pv, residual_surplus_kw)
    unexported_surplus_kw = max(0.0, residual_surplus_kw - curtailed_pv_kw)
    # Dispatched PV includes direct self-consumption, battery charging, and grid export
    # while excluding curtailed PV so Kirchhoff power balance holds.
    dispatched_pv_kw = max(0.0, pv - curtailed_pv_kw)

    dispatch = HourlyDispatch(
        hour=hour,
        pv_kw=normalize_zero(round(dispatched_pv_kw, 6)),
        battery_charge_kw=normalize_zero(round(bat_charge_kw, 6)),
        battery_discharge_kw=normalize_zero(round(bat_discharge_kw, 6)),
        grid_import_kw=normalize_zero(round(grid_import_kw, 6)),
        grid_export_kw=normalize_zero(round(grid_export_kw, 6)),
        battery_soc=normalize_zero(round(max(0.0, new_soc), 6)),
    )
    return (
        dispatch,
        normalize_zero(new_soc),
        unserved_demand_kw,
        curtailed_pv_kw,
        unexported_surplus_kw,
    )


def _rule_based_hour(
    hour: int,
    pv_kw: float,
    demand_kw: float,
    soc_kwh: float,
    battery: AggregateBattery | AssetSpec | None,
    grid_limit_kw: float,
) -> HourlyDispatch:
    """Compute greedy dispatch for a single hour.

    Returns a new HourlyDispatch — no mutation of caller state.
    """
    agg_bat = _to_aggregate_battery(battery)
    disp, _, _, _, _ = _rule_based_step(
        hour=hour,
        pv_kw=pv_kw,
        demand_kw=demand_kw,
        soc_kwh=soc_kwh,
        battery=agg_bat,
        grid_limit_kw=grid_limit_kw,
        dt_hours=1.0,
    )
    return disp


def solve_rule_based(
    inputs: ProblemInputs,
    initial_soc: float | None = None,
) -> Solution:
    """Pure-function entry point — run rule-based dispatch.

    Exposed as a standalone function so MILP/MPC/hybrid fallbacks can call it
    without going through the registry.
    """
    t0 = time.perf_counter()

    battery = aggregate_batteries(inputs.assets)
    soc_kwh = validate_initial_soc(initial_soc, battery)

    n_steps = inputs.horizon_steps
    dt_hours = float(inputs.step_minutes) / 60.0
    import_limits = inputs.effective_import_limits_kw()
    export_limits = inputs.effective_export_limits_kw()

    dispatch: list[HourlyDispatch] = []
    unserved_terms: list[float] = []
    curtailed_terms: list[float] = []
    unexported_terms: list[float] = []

    for h in range(n_steps):
        pv_kwh = inputs.pv_forecast_p50[h] if h < len(inputs.pv_forecast_p50) else 0.0
        dem_kwh = inputs.demand_forecast[h] if h < len(inputs.demand_forecast) else 0.0
        pv_kw = pv_kwh / dt_hours
        demand_kw = dem_kwh / dt_hours

        disp, next_soc, unserved_kw, curtailed_kw, unexported_kw = _rule_based_step(
            hour=h,
            pv_kw=pv_kw,
            demand_kw=demand_kw,
            soc_kwh=soc_kwh,
            battery=battery,
            grid_limit_kw=inputs.grid_limit_kw,
            dt_hours=dt_hours,
            import_limit_kw=import_limits[h],
            export_limit_kw=export_limits[h],
        )
        dispatch.append(disp)
        soc_kwh = next_soc
        if unserved_kw > 0.0:
            unserved_terms.append(unserved_kw * dt_hours)
        if curtailed_kw > 0.0:
            curtailed_terms.append(curtailed_kw * dt_hours)
        if unexported_kw > 0.0:
            unexported_terms.append(unexported_kw * dt_hours)

    unserved_kwh = math.fsum(unserved_terms)
    curtailed_kwh = math.fsum(curtailed_terms)
    unexported_surplus_kwh = math.fsum(unexported_terms)
    status: OptimizationStatusStr = (
        "infeasible"
        if (
            unserved_kwh > _INFEASIBILITY_TOL
            or unexported_surplus_kwh > _INFEASIBILITY_TOL
        )
        else "optimal"
    )

    kpis = compute_dispatch_kpis(
        dispatch,
        inputs.tariffs,
        inputs.pv_forecast_p50,
        step_minutes=inputs.step_minutes,
        import_limits_kw=import_limits,
        export_limits_kw=export_limits,
    )
    solve_time = max(0.0, time.perf_counter() - t0)

    return Solution(
        algorithm="rule_based",
        status=status,
        dispatch=dispatch,
        kpis=kpis,
        solve_time_s=normalize_zero(round(solve_time, 6)),
        metadata={
            "battery_found": battery is not None,
            "battery_count": battery.battery_count if battery is not None else 0,
            "unserved_demand_kwh": normalize_zero(round(unserved_kwh, 6)),
            "curtailed_pv_kwh": normalize_zero(round(curtailed_kwh, 6)),
            "unexported_surplus_kwh": normalize_zero(round(unexported_surplus_kwh, 6)),
        },
    )


class RuleBasedAlgorithm(OptimizationAlgorithm):
    """Greedy rule-based self-consumption dispatcher."""

    @property
    def name(self) -> str:
        """Unique identifier for the rule-based algorithm in the registry."""
        return "rule_based"

    def solve(self, inputs: ProblemInputs) -> Solution:
        """Run greedy rule-based dispatch with priority ordering."""
        return solve_rule_based(inputs)

    def metadata(self) -> dict[str, Any]:
        """Return algorithm capabilities and complexity characteristics."""
        return {
            "description": (
                "Priority-based greedy dispatch: PV self-consumption first, "
                "then battery charge/discharge, then grid."
            ),
            "supports_battery": True,
            "solve_complexity": "O(n) — linear in horizon",
            "typical_solve_time_ms": 5,
            "requires_scipy": False,
        }


# Module-level instance used by auto_discover() and the singleton registration.
_ALGORITHM: OptimizationAlgorithm = RuleBasedAlgorithm()

# Register on the module-level singleton (idempotent: only runs on first import).
registry.register(_ALGORITHM)
