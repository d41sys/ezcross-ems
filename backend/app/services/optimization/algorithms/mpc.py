"""Model Predictive Control (MPC) optimization algorithm.

Phase C.5 — Rolling-horizon MPC:
- Solve 24h MILP window every 4 hours.
- Keep only the first 4 hours of each solution (receding horizon).
- Re-solve with updated SoC as initial condition.
- Concatenate accepted dispatch slices into the final schedule.
"""

import time
from typing import Any

from app.services.optimization.algorithms.milp import solve_milp
from app.services.optimization.kpi import compute_kpis
from app.services.optimization.registry import OptimizationAlgorithm, registry
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    ProblemInputs,
    Solution,
    TariffSchedule,
)

_BATTERY_TYPES = {"BATTERY"}
_MPC_PREDICTION_WINDOW = 24  # hours looked ahead per solve
_MPC_CONTROL_STEP = 4  # hours accepted from each solve


def _find_battery(assets: list[AssetSpec]) -> AssetSpec | None:
    for asset in assets:
        if asset.asset_type in _BATTERY_TYPES:
            return asset
    return None


def _extract_soc_at(dispatch_slice: list[HourlyDispatch]) -> float:
    """Return final SoC from the last dispatched hour."""
    if not dispatch_slice:
        return 0.0
    return dispatch_slice[-1].battery_soc


def _slice_inputs(inputs: ProblemInputs, start: int, length: int) -> ProblemInputs:
    """Build a sub-problem covering hours [start, start+length).

    Returns a new ProblemInputs — no mutation of the original.
    """
    end = min(start + length, inputs.horizon_hours)
    actual_len = end - start

    new_pv = inputs.pv_forecast_p50[start:end]
    new_dem = inputs.demand_forecast[start:end]

    # Slice tariff schedules to the window
    new_import = inputs.tariffs.import_prices[start : start + actual_len]
    new_export = inputs.tariffs.export_prices[start : start + actual_len]

    # Pad to full prediction window with last known price if too short
    if len(new_import) < length:
        last_imp = new_import[-1] if new_import else 0.0
        last_exp = new_export[-1] if new_export else 0.0
        new_import = new_import + [last_imp] * (length - len(new_import))
        new_export = new_export + [last_exp] * (length - len(new_export))

    if len(new_pv) < length:
        new_pv = new_pv + [0.0] * (length - len(new_pv))
    if len(new_dem) < length:
        last_dem = new_dem[-1] if new_dem else 0.0
        new_dem = new_dem + [last_dem] * (length - len(new_dem))

    new_tariffs = TariffSchedule(
        import_prices=new_import,
        export_prices=new_export,
    )

    return ProblemInputs(
        environment_id=inputs.environment_id,
        horizon_hours=length,
        pv_forecast_p50=new_pv,
        demand_forecast=new_dem,
        assets=inputs.assets,
        tariffs=new_tariffs,
        grid_limit_kw=inputs.grid_limit_kw,
    )


def _rebase_hours(
    dispatch_slice: list[HourlyDispatch], offset: int
) -> list[HourlyDispatch]:
    """Shift the hour index of each dispatch entry by offset.

    Returns new HourlyDispatch objects — no mutation.
    """
    return [
        HourlyDispatch(
            hour=d.hour + offset,
            pv_kw=d.pv_kw,
            battery_charge_kw=d.battery_charge_kw,
            battery_discharge_kw=d.battery_discharge_kw,
            grid_import_kw=d.grid_import_kw,
            grid_export_kw=d.grid_export_kw,
            battery_soc=d.battery_soc,
        )
        for d in dispatch_slice
    ]


def solve_mpc(inputs: ProblemInputs) -> Solution:
    """Pure-function MPC dispatch solver."""
    t0 = time.perf_counter()

    battery = _find_battery(inputs.assets)
    initial_soc: float | None = None
    if battery is not None and battery.capacity_kwh is not None:
        initial_soc = battery.capacity_kwh * (battery.soc_min + battery.soc_max) / 2.0

    full_dispatch: list[HourlyDispatch] = []
    current_soc = initial_soc
    windows_solved = 0
    any_infeasible = False

    h = 0
    while h < inputs.horizon_hours:
        # Build prediction window sub-problem
        window_inputs = _slice_inputs(inputs, start=h, length=_MPC_PREDICTION_WINDOW)

        window_sol = solve_milp(window_inputs, initial_soc=current_soc)
        windows_solved += 1

        if window_sol.status not in ("optimal", "feasible"):
            any_infeasible = True

        # Accept first _MPC_CONTROL_STEP hours
        accepted = window_sol.dispatch[:_MPC_CONTROL_STEP]
        remaining_in_horizon = inputs.horizon_hours - h
        if len(accepted) > remaining_in_horizon:
            accepted = accepted[:remaining_in_horizon]

        # Rebase hour indices to full-horizon absolute positions
        rebased = _rebase_hours(accepted, offset=h)
        full_dispatch.extend(rebased)

        # Update SoC for next window's initial condition
        if accepted:
            current_soc = _extract_soc_at(accepted)

        h += len(accepted)
        if len(accepted) == 0:
            # Safety guard: avoid infinite loop if no progress
            break

    kpis = compute_kpis(full_dispatch, inputs.tariffs, inputs.pv_forecast_p50)
    solve_time = time.perf_counter() - t0

    status: str = "infeasible" if any_infeasible else "optimal"

    return Solution(
        algorithm="mpc",
        status=status,  # type: ignore[arg-type]
        dispatch=full_dispatch,
        kpis=kpis,
        solve_time_s=round(solve_time, 6),
        metadata={
            "windows_solved": windows_solved,
            "prediction_window_h": _MPC_PREDICTION_WINDOW,
            "control_step_h": _MPC_CONTROL_STEP,
        },
    )


class MPCAlgorithm(OptimizationAlgorithm):
    """Rolling-horizon MPC using MILP as inner optimizer."""

    @property
    def name(self) -> str:
        """Unique identifier for the MPC algorithm in the registry."""
        return "mpc"

    def solve(self, inputs: ProblemInputs) -> Solution:
        """Run rolling-horizon MPC with MILP as the inner optimizer."""
        return solve_mpc(inputs)

    def metadata(self) -> dict[str, Any]:
        """Return algorithm capabilities, prediction window, and config."""
        return {
            "description": (
                f"MPC: solves {_MPC_PREDICTION_WINDOW}h MILP every "
                f"{_MPC_CONTROL_STEP}h, executes first "
                f"{_MPC_CONTROL_STEP}h, re-optimises with current SoC."
            ),
            "supports_battery": True,
            "prediction_window_h": _MPC_PREDICTION_WINDOW,
            "control_step_h": _MPC_CONTROL_STEP,
            "typical_solve_time_ms": 200,
            "requires_scipy": True,
        }


# Module-level instance used by auto_discover() and the singleton registration.
_ALGORITHM: OptimizationAlgorithm = MPCAlgorithm()

# Register on the module-level singleton (idempotent: only runs on first import).
registry.register(_ALGORITHM)
