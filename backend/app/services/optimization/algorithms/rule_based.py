"""Rule-based greedy dispatch algorithm.

Phase C.3 — Priority-based self-consumption strategy:
  1. PV meets demand directly.
  2. Excess PV charges battery.
  3. Battery discharges when demand > PV.
  4. Remainder settled via grid import / export.
"""

import time
from typing import Any

from app.services.optimization.kpi import compute_kpis
from app.services.optimization.registry import OptimizationAlgorithm, registry
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    ProblemInputs,
    Solution,
)

_BATTERY_TYPES = {"BATTERY"}


def _find_battery(assets: list[AssetSpec]) -> AssetSpec | None:
    """Return first BATTERY asset, or None if the project has no battery."""
    for asset in assets:
        if asset.asset_type in _BATTERY_TYPES:
            return asset
    return None


def _rule_based_hour(
    hour: int,
    pv_kw: float,
    demand_kw: float,
    soc_kwh: float,
    battery: AssetSpec | None,
    grid_limit_kw: float,
) -> HourlyDispatch:
    """Compute greedy dispatch for a single hour.

    Returns a new HourlyDispatch — no mutation of caller state.
    """
    bat_charge_kw = 0.0
    bat_discharge_kw = 0.0
    new_soc = soc_kwh

    # Priority 1: PV covers demand directly
    pv_to_demand = min(pv_kw, demand_kw)
    remaining_demand = demand_kw - pv_to_demand
    excess_pv = pv_kw - pv_to_demand

    if battery is not None and battery.capacity_kwh is not None:
        cap_kwh = battery.capacity_kwh
        soc_min_kwh = battery.soc_min * cap_kwh
        soc_max_kwh = battery.soc_max * cap_kwh

        # Priority 2: Excess PV → charge battery
        if excess_pv > 0.0:
            headroom_kwh = soc_max_kwh - soc_kwh
            max_charge_kw = min(battery.capacity_kw, excess_pv, headroom_kwh)
            max_charge_kw = max(0.0, max_charge_kw)
            bat_charge_kw = max_charge_kw
            new_soc = soc_kwh + bat_charge_kw * battery.charge_efficiency
            excess_pv = excess_pv - bat_charge_kw

        # Priority 3: Remaining demand → discharge battery
        if remaining_demand > 0.0:
            available_kwh = new_soc - soc_min_kwh
            max_discharge_kw = min(
                battery.capacity_kw,
                remaining_demand,
                available_kwh * battery.discharge_efficiency,
            )
            max_discharge_kw = max(0.0, max_discharge_kw)
            bat_discharge_kw = max_discharge_kw
            # Energy drawn from battery accounting for efficiency
            energy_from_bat = bat_discharge_kw / battery.discharge_efficiency
            new_soc = new_soc - energy_from_bat
            remaining_demand = remaining_demand - bat_discharge_kw

    # Priority 4: Grid balances the rest
    grid_import_kw = min(max(0.0, remaining_demand), grid_limit_kw)
    grid_export_kw = min(max(0.0, excess_pv), grid_limit_kw)

    return HourlyDispatch(
        hour=hour,
        pv_kw=round(pv_to_demand + max(0.0, pv_kw - pv_to_demand - excess_pv), 6),
        battery_charge_kw=round(bat_charge_kw, 6),
        battery_discharge_kw=round(bat_discharge_kw, 6),
        grid_import_kw=round(grid_import_kw, 6),
        grid_export_kw=round(grid_export_kw, 6),
        battery_soc=round(new_soc, 6),
    )


def solve_rule_based(inputs: ProblemInputs) -> Solution:
    """Pure-function entry point — run rule-based dispatch.

    Exposed as a standalone function so the MPC algorithm can call it
    without going through the registry.
    """
    t0 = time.perf_counter()

    battery = _find_battery(inputs.assets)
    initial_soc = 0.0
    if battery is not None and battery.capacity_kwh is not None:
        initial_soc = battery.capacity_kwh * (battery.soc_min + battery.soc_max) / 2.0

    dispatch: list[HourlyDispatch] = []
    soc_kwh = initial_soc

    for h in range(inputs.horizon_hours):
        n_pv = len(inputs.pv_forecast_p50)
        n_dem = len(inputs.demand_forecast)
        pv_kw = inputs.pv_forecast_p50[h] if h < n_pv else 0.0
        demand_kw = inputs.demand_forecast[h] if h < n_dem else 0.0

        disp = _rule_based_hour(
            hour=h,
            pv_kw=pv_kw,
            demand_kw=demand_kw,
            soc_kwh=soc_kwh,
            battery=battery,
            grid_limit_kw=inputs.grid_limit_kw,
        )
        dispatch.append(disp)
        # Update SoC for next hour based on this dispatch
        if battery is not None and battery.capacity_kwh is not None:
            delta_charge = disp.battery_charge_kw * battery.charge_efficiency
            delta_discharge = (
                disp.battery_discharge_kw / battery.discharge_efficiency
                if battery.discharge_efficiency > 0.0
                else 0.0
            )
            soc_kwh = soc_kwh + delta_charge - delta_discharge
        else:
            soc_kwh = 0.0

    kpis = compute_kpis(dispatch, inputs.tariffs, inputs.pv_forecast_p50)
    solve_time = time.perf_counter() - t0

    return Solution(
        algorithm="rule_based",
        status="optimal",
        dispatch=dispatch,
        kpis=kpis,
        solve_time_s=round(solve_time, 6),
        metadata={"battery_found": battery is not None},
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
