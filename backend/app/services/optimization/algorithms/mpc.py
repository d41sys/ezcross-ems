"""Model Predictive Control (MPC) optimization algorithm.

Phase C.5 — Rolling-horizon MPC:
- Solve prediction_horizon MILP window every control_step hours.
- Keep only the first control_step hours of each solution (receding horizon).
- Re-solve with updated SoC as initial condition.
- Concatenate accepted dispatch slices into the final schedule.
"""

from __future__ import annotations

import time
from typing import Any

from app.services.optimization.algorithms.milp import solve_milp
from app.services.optimization.registry import OptimizationAlgorithm, registry
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    OptimizationStatusStr,
    ProblemInputs,
    Solution,
    TariffSchedule,
    aggregate_batteries,
    compute_dispatch_kpis,
    normalize_zero,
    validate_initial_soc,
)

_BATTERY_TYPES = {"BATTERY"}
_MPC_PREDICTION_WINDOW = 24  # hours looked ahead per solve
_MPC_CONTROL_STEP = 4  # hours accepted from each solve
_MAX_HORIZON_HOURS = 8760


def _is_bool_like(value: Any) -> bool:
    return isinstance(value, bool) or type(value).__name__ in ("bool", "bool_")


def _validate_mpc_params(
    prediction_horizon: int,
    control_step: int,
) -> tuple[int, int]:
    """Validate MPC prediction_horizon and control_step (hours)."""
    if _is_bool_like(prediction_horizon) or not isinstance(prediction_horizon, int):
        raise ValueError(
            f"prediction_horizon must be a positive integer, got {prediction_horizon!r}"
        )
    if _is_bool_like(control_step) or not isinstance(control_step, int):
        raise ValueError(
            f"control_step must be a positive integer, got {control_step!r}"
        )
    if prediction_horizon < 1 or prediction_horizon > _MAX_HORIZON_HOURS:
        raise ValueError(
            f"prediction_horizon must be in [1, {_MAX_HORIZON_HOURS}], "
            f"got {prediction_horizon}"
        )
    if control_step < 1:
        raise ValueError(f"control_step must be >= 1, got {control_step}")
    if control_step > prediction_horizon:
        raise ValueError(
            f"control_step ({control_step}) must be <= "
            f"prediction_horizon ({prediction_horizon})"
        )
    return prediction_horizon, control_step


def _find_battery(assets: list[AssetSpec]) -> AssetSpec | None:
    """Return first active BATTERY asset, or None if none exists."""
    for asset in assets:
        if (
            asset.asset_type in _BATTERY_TYPES
            and asset.capacity_kwh is not None
            and asset.capacity_kwh > 0.0
        ):
            return asset
    return None


def _extract_soc_at(dispatch_slice: list[HourlyDispatch]) -> float:
    """Return final SoC from the last dispatched step."""
    if not dispatch_slice:
        return 0.0
    return dispatch_slice[-1].battery_soc


def _slice_inputs(
    inputs: ProblemInputs,
    start_hour: int,
    length_hours: int,
) -> ProblemInputs:
    """Build a sub-problem covering hours [start_hour, start_hour + actual_hours).

    Uses a shrinking horizon at the tail instead of fabricating synthetic
    demand/tariffs beyond the problem horizon. Returns a new ProblemInputs
    without mutating the original.
    """
    end_hour = min(start_hour + length_hours, inputs.horizon_hours)
    actual_hours = end_hour - start_hour
    if actual_hours < 1:
        raise ValueError(
            f"Empty MPC window for start_hour={start_hour}, "
            f"horizon_hours={inputs.horizon_hours}"
        )

    steps_per_hour = 60 // inputs.step_minutes
    start_step = start_hour * steps_per_hour
    end_step = end_hour * steps_per_hour

    new_pv = list(inputs.pv_forecast_p50[start_step:end_step])
    new_dem = list(inputs.demand_forecast[start_step:end_step])
    new_import = list(inputs.tariffs.import_prices[start_step:end_step])
    new_export = list(inputs.tariffs.export_prices[start_step:end_step])

    new_tariffs = TariffSchedule(
        import_prices=new_import,
        export_prices=new_export,
        step_minutes=inputs.step_minutes,
    )

    new_import_limits = (
        inputs.effective_import_limits_kw()[start_step:end_step]
        if inputs.grid_import_limit_profile_kw is not None
        else None
    )
    new_export_limits = (
        inputs.effective_export_limits_kw()[start_step:end_step]
        if (
            inputs.grid_export_limit_profile_kw is not None
            or inputs.zero_export_hours is not None
        )
        else None
    )

    return ProblemInputs(
        environment_id=inputs.environment_id,
        horizon_hours=actual_hours,
        step_minutes=inputs.step_minutes,
        pv_forecast_p50=new_pv,
        demand_forecast=new_dem,
        assets=list(inputs.assets),
        tariffs=new_tariffs,
        grid_limit_kw=inputs.grid_limit_kw,
        grid_import_limit_profile_kw=new_import_limits,
        grid_export_limit_profile_kw=new_export_limits,
        zero_export_hours=None,
    )


def _rebase_hours(
    dispatch_slice: list[HourlyDispatch],
    offset: int,
) -> list[HourlyDispatch]:
    """Shift the step index of each dispatch entry by offset.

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


def _aggregate_status(statuses: list[OptimizationStatusStr]) -> OptimizationStatusStr:
    """Combine per-window statuses by severity."""
    if not statuses:
        return "error"
    if "error" in statuses:
        return "error"
    if "infeasible" in statuses:
        return "infeasible"
    if "fallback" in statuses:
        return "fallback"
    if "feasible" in statuses:
        return "feasible"
    return "optimal"


def solve_mpc(
    inputs: ProblemInputs,
    prediction_horizon: int = _MPC_PREDICTION_WINDOW,
    control_step: int = _MPC_CONTROL_STEP,
    initial_soc: float | None = None,
) -> Solution:
    """Pure-function rolling-horizon MPC dispatch solver."""
    pred_h, ctrl_h = _validate_mpc_params(prediction_horizon, control_step)
    battery = aggregate_batteries(inputs.assets)
    soc_0 = validate_initial_soc(initial_soc, battery)

    t0 = time.perf_counter()

    steps_per_hour = 60 // inputs.step_minutes
    control_steps = ctrl_h * steps_per_hour

    full_dispatch: list[HourlyDispatch] = []
    window_statuses: list[OptimizationStatusStr] = []
    current_soc: float | None = soc_0 if battery is not None else None
    windows_solved = 0

    h = 0
    while h < inputs.horizon_hours:
        window_inputs = _slice_inputs(inputs, start_hour=h, length_hours=pred_h)
        window_sol = solve_milp(window_inputs, initial_soc=current_soc)
        windows_solved += 1
        window_statuses.append(window_sol.status)

        remaining_hours = inputs.horizon_hours - h
        max_accept_steps = min(control_steps, remaining_hours * steps_per_hour)
        accepted = window_sol.dispatch[:max_accept_steps]
        if not accepted:
            break

        step_offset = h * steps_per_hour
        full_dispatch.extend(_rebase_hours(accepted, offset=step_offset))

        if battery is not None:
            raw_soc = _extract_soc_at(accepted)
            current_soc = normalize_zero(
                min(battery.soc_max_kwh, max(battery.soc_min_kwh, raw_soc))
            )

        accepted_hours = max(1, len(accepted) // steps_per_hour)
        h += accepted_hours

    kpis = compute_dispatch_kpis(
        full_dispatch,
        inputs.tariffs,
        inputs.pv_forecast_p50,
        step_minutes=inputs.step_minutes,
        import_limits_kw=inputs.effective_import_limits_kw(),
        export_limits_kw=inputs.effective_export_limits_kw(),
    )
    solve_time = max(0.0, time.perf_counter() - t0)
    status = _aggregate_status(window_statuses)

    return Solution(
        algorithm="mpc",
        status=status,
        dispatch=full_dispatch,
        kpis=kpis,
        solve_time_s=normalize_zero(round(solve_time, 6)),
        metadata={
            "windows_solved": windows_solved,
            "prediction_window_h": pred_h,
            "control_step_h": ctrl_h,
            "battery_count": battery.battery_count if battery is not None else 0,
        },
    )


class MPCAlgorithm(OptimizationAlgorithm):
    """Rolling-horizon MPC using MILP as inner optimizer."""

    def __init__(
        self,
        prediction_horizon: int = _MPC_PREDICTION_WINDOW,
        control_step: int = _MPC_CONTROL_STEP,
    ) -> None:
        self._prediction_horizon, self._control_step = _validate_mpc_params(
            prediction_horizon, control_step
        )

    @property
    def name(self) -> str:
        """Unique identifier for the MPC algorithm in the registry."""
        return "mpc"

    def solve(self, inputs: ProblemInputs) -> Solution:
        """Run rolling-horizon MPC with MILP as the inner optimizer."""
        return solve_mpc(
            inputs,
            prediction_horizon=self._prediction_horizon,
            control_step=self._control_step,
        )

    def metadata(self) -> dict[str, Any]:
        """Return algorithm capabilities, prediction window, and config."""
        return {
            "description": (
                f"MPC: solves {self._prediction_horizon}h MILP every "
                f"{self._control_step}h, executes first "
                f"{self._control_step}h, re-optimises with current SoC."
            ),
            "supports_battery": True,
            "prediction_window_h": self._prediction_horizon,
            "control_step_h": self._control_step,
            "typical_solve_time_ms": 200,
            "requires_scipy": True,
        }


# Module-level instance used by auto_discover() and the singleton registration.
_ALGORITHM: OptimizationAlgorithm = MPCAlgorithm()

# Register on the module-level singleton (idempotent: only runs on first import).
registry.register(_ALGORITHM)
