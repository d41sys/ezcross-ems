"""Hybrid MILP optimizer combining XGBoost warm-start with MILP refinement.

Phase 5: Fast near-optimal solutions (<30s) by:
1. Predict initial schedule with XGBoost
2. Use prediction as MILP warm-start
3. Refine with limited MILP iterations (2-3 passes)
4. Fallback to full MILP if warm-start fails
"""

from __future__ import annotations

import importlib
import logging
import math
import time
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
from numpy.typing import NDArray

from app.services.optimization.hybrid.warmstart_predictor import (
    XGBoostWarmStart,
    _clean_float,
    _validate_finite_scalar,
    get_warmstart_predictor,
)

logger = logging.getLogger(__name__)

_VALID_ACTIONS = frozenset({"idle", "charge", "discharge"})


def _validate_positive_int(value: Any, field_name: str) -> int:
    """Validate a strict positive integer (rejecting booleans and floats)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"{field_name} must be a positive integer, got {type(value).__name__}"
        )
    if value <= 0:
        raise ValueError(f"{field_name} must be positive, got {value}")
    return value


def _validate_float_list(
    values: Any, field_name: str, *, allow_negative: bool = True
) -> list[float]:
    """Validate a non-empty 1-D sequence of finite non-bool floats (defensive copy)."""
    if isinstance(values, (str, bytes, bytearray, Mapping)) or values is None:
        raise ValueError(
            f"{field_name} must be a 1-D numeric sequence, got {type(values).__name__}"
        )
    if isinstance(values, np.ndarray):
        if values.dtype == np.bool_:
            raise ValueError(f"{field_name} must not contain boolean values")
        if values.ndim != 1:
            raise ValueError(f"{field_name} must be 1-D, got {values.ndim}-D array")
        items: Sequence[Any] = values.tolist()
    elif isinstance(values, Sequence):
        items = values
    else:
        raise ValueError(
            f"{field_name} must be a 1-D numeric sequence, got {type(values).__name__}"
        )

    if len(items) == 0:
        raise ValueError(f"{field_name} must not be empty")

    min_val = None if allow_negative else 0.0
    return [
        _validate_finite_scalar(item, f"{field_name}[{idx}]", min_value=min_val)
        for idx, item in enumerate(items)
    ]


def _validate_warmstart_schedule(
    schedule: Any,
    *,
    horizon: int,
    max_power_kw: float,
    soc_min: float,
    soc_max: float,
) -> list[dict[str, Any]]:
    """Validate and defensively copy a warm-start schedule before use."""
    if isinstance(schedule, (str, bytes, bytearray, Mapping)) or not isinstance(
        schedule, Sequence
    ):
        raise ValueError(
            "warmstart schedule must be a sequence of hourly dispatch dicts"
        )
    if len(schedule) != horizon:
        raise ValueError(
            f"warmstart schedule length ({len(schedule)}) must match horizon ({horizon})"
        )

    validated: list[dict[str, Any]] = []
    for t, entry in enumerate(schedule):
        if not isinstance(entry, Mapping):
            raise ValueError(
                f"warmstart_schedule[{t}] must be a mapping, got {type(entry).__name__}"
            )
        for key in ("action", "charge_kw", "discharge_kw", "soc"):
            if key not in entry:
                raise ValueError(
                    f"warmstart_schedule[{t}] missing required key '{key}'"
                )

        action = entry["action"]
        if not isinstance(action, str) or action not in _VALID_ACTIONS:
            raise ValueError(
                f"warmstart_schedule[{t}].action must be one of "
                f"{sorted(_VALID_ACTIONS)}, got {action!r}"
            )
        charge_kw = _validate_finite_scalar(
            entry["charge_kw"],
            f"warmstart_schedule[{t}].charge_kw",
            min_value=0.0,
            max_value=max_power_kw + 1e-6,
        )
        discharge_kw = _validate_finite_scalar(
            entry["discharge_kw"],
            f"warmstart_schedule[{t}].discharge_kw",
            min_value=0.0,
            max_value=max_power_kw + 1e-6,
        )
        if charge_kw > 1e-6 and discharge_kw > 1e-6:
            raise ValueError(
                f"warmstart_schedule[{t}] cannot charge and discharge simultaneously"
            )
        soc = _validate_finite_scalar(
            entry["soc"],
            f"warmstart_schedule[{t}].soc",
            min_value=0.0,
            max_value=1.0,
        )
        validated.append(
            {
                "action": action,
                "charge_kw": _clean_float(min(charge_kw, max_power_kw)),
                "discharge_kw": _clean_float(min(discharge_kw, max_power_kw)),
                "soc": _clean_float(min(max(soc, soc_min), soc_max)),
            }
        )
    return validated


class HybridMILPOptimizer:
    """Hybrid MILP optimizer with XGBoost warm-start.

    Combines machine learning warm-start with MILP refinement
    to achieve near-optimal solutions in fraction of full MILP time.
    """

    def __init__(
        self,
        warmstart_model_dir: str | None = None,
        max_milp_time_s: float = 20.0,
        max_iterations: int = 3,
    ) -> None:
        """Initialize hybrid optimizer.

        Args:
            warmstart_model_dir: Directory with trained XGBoost models
            max_milp_time_s: Maximum time for MILP refinement per iteration
            max_iterations: Maximum refinement iterations
        """
        valid_time = _validate_finite_scalar(
            max_milp_time_s, "max_milp_time_s", min_value=0.0, strict_min=True
        )
        valid_iters = _validate_positive_int(max_iterations, "max_iterations")
        self.warmstart_predictor: XGBoostWarmStart = get_warmstart_predictor(
            warmstart_model_dir
        )
        self.max_milp_time_s: float = valid_time
        self.max_iterations: int = valid_iters

    def optimize(
        self,
        prices: list[float],
        pv_forecast: list[float],
        demand_forecast: list[float],
        battery_capacity_kwh: float,
        battery_power_kw: float,
        soc_initial: float = 0.5,
        soc_min: float = 0.1,
        soc_max: float = 0.9,
        efficiency: float = 0.95,
    ) -> dict[str, Any]:
        """Run hybrid MILP optimization.

        Args:
            prices: Hourly electricity prices (EUR/kWh)
            pv_forecast: Hourly PV generation (kW)
            demand_forecast: Hourly demand (kW)
            battery_capacity_kwh: Battery capacity
            battery_power_kw: Max charge/discharge power
            soc_initial: Initial state of charge
            soc_min: Minimum SOC
            soc_max: Maximum SOC
            efficiency: Round-trip efficiency

        Returns:
            Dictionary with dispatch schedule, cost, metrics, and metadata

        Raises:
            ValueError: If inputs are non-finite, malformed, empty, mismatched,
                or violate physical bounds.
        """
        valid_capacity = _validate_finite_scalar(
            battery_capacity_kwh,
            "battery_capacity_kwh",
            min_value=0.0,
            strict_min=True,
        )
        valid_power = _validate_finite_scalar(
            battery_power_kw,
            "battery_power_kw",
            min_value=0.0,
            strict_min=True,
        )
        valid_soc_min = _validate_finite_scalar(
            soc_min, "soc_min", min_value=0.0, max_value=1.0
        )
        valid_soc_max = _validate_finite_scalar(
            soc_max, "soc_max", min_value=0.0, max_value=1.0
        )
        valid_soc_initial = _validate_finite_scalar(
            soc_initial, "soc_initial", min_value=0.0, max_value=1.0
        )
        if valid_soc_min > valid_soc_max:
            raise ValueError(
                f"soc_min ({valid_soc_min}) must be <= soc_max ({valid_soc_max})"
            )
        if not (valid_soc_min <= valid_soc_initial <= valid_soc_max):
            raise ValueError(
                f"soc_initial ({valid_soc_initial}) must be within "
                f"[{valid_soc_min}, {valid_soc_max}]"
            )
        valid_efficiency = _validate_finite_scalar(
            efficiency, "efficiency", min_value=0.0, max_value=1.0, strict_min=True
        )

        prices_list = _validate_float_list(prices, "prices", allow_negative=True)
        pv_list = _validate_float_list(pv_forecast, "pv_forecast", allow_negative=False)
        demand_list = _validate_float_list(
            demand_forecast, "demand_forecast", allow_negative=False
        )
        horizon = len(prices_list)
        if len(pv_list) != horizon or len(demand_list) != horizon:
            raise ValueError(
                "Input forecasts must have equal length: "
                f"prices={horizon}, pv_forecast={len(pv_list)}, "
                f"demand_forecast={len(demand_list)}"
            )

        start_time = time.perf_counter()

        # Phase 1: XGBoost warm-start prediction
        logger.info("Phase 1: Generating warm-start prediction...")
        warmstart_time = time.perf_counter()

        # Build SOC trajectory estimate for warm-start
        soc_traj = self._estimate_soc_trajectory(
            valid_soc_initial,
            valid_capacity,
            pv_list,
            demand_list,
            soc_min=valid_soc_min,
            soc_max=valid_soc_max,
        )

        raw_warmstart = self.warmstart_predictor.predict_actions(
            prices=np.array(prices_list, dtype=np.float64),
            soc=soc_traj,
            pv=np.array(pv_list, dtype=np.float64),
            demand=np.array(demand_list, dtype=np.float64),
            soc_min=valid_soc_min,
            soc_max=valid_soc_max,
            capacity_kwh=valid_capacity,
            max_power_kw=valid_power,
        )
        warmstart_schedule = _validate_warmstart_schedule(
            raw_warmstart,
            horizon=horizon,
            max_power_kw=valid_power,
            soc_min=valid_soc_min,
            soc_max=valid_soc_max,
        )

        warmstart_elapsed = max(time.perf_counter() - warmstart_time, 0.0)
        logger.info("Warm-start completed in %.3fs", warmstart_elapsed)

        # Evaluate warm-start solution
        warmstart_cost, warmstart_feasible = self._evaluate_schedule(
            warmstart_schedule,
            prices_list,
            pv_list,
            demand_list,
            valid_capacity,
            valid_soc_initial,
            valid_soc_min,
            valid_soc_max,
            valid_efficiency,
        )

        logger.info(
            "Warm-start cost: €%.2f (feasible=%s)", warmstart_cost, warmstart_feasible
        )

        # Phase 2: MILP refinement
        logger.info(
            "Phase 2: MILP refinement (max %d iterations)...", self.max_iterations
        )

        try:
            refined_schedule, refined_cost, milp_metadata = self._milp_refine(
                warmstart_schedule,
                prices_list,
                pv_list,
                demand_list,
                valid_capacity,
                valid_power,
                valid_soc_initial,
                valid_soc_min,
                valid_soc_max,
                valid_efficiency,
            )

            total_time = max(time.perf_counter() - start_time, 1e-9)

            improvement_pct = (
                ((warmstart_cost - refined_cost) / warmstart_cost * 100.0)
                if warmstart_cost > 0.0
                else 0.0
            )
            if not math.isfinite(improvement_pct):
                improvement_pct = 0.0

            logger.info(
                "Hybrid MILP completed: €%.2f → €%.2f (%.1f%% improvement) in %.2fs",
                warmstart_cost,
                refined_cost,
                improvement_pct,
                total_time,
            )

            return {
                "schedule": refined_schedule,
                "cost_eur": refined_cost,
                "solve_time_s": total_time,
                "status": "optimal" if milp_metadata["converged"] else "feasible",
                "metadata": {
                    "warmstart_cost_eur": warmstart_cost,
                    "warmstart_time_s": warmstart_elapsed,
                    "refinement_iterations": milp_metadata["iterations"],
                    "improvement_pct": improvement_pct,
                    "converged": milp_metadata["converged"],
                    "method": "hybrid_milp_warmstart",
                },
            }

        except Exception as e:
            logger.error(
                "MILP refinement failed: %s. Returning warm-start solution.", e
            )
            total_time = max(time.perf_counter() - start_time, 1e-9)

            return {
                "schedule": warmstart_schedule,
                "cost_eur": warmstart_cost,
                "solve_time_s": total_time,
                "status": "fallback",
                "metadata": {
                    "warmstart_cost_eur": warmstart_cost,
                    "warmstart_time_s": warmstart_elapsed,
                    "refinement_failed": True,
                    "error": str(e),
                    "method": "warmstart_only",
                },
            }

    def _estimate_soc_trajectory(
        self,
        soc_initial: float,
        capacity_kwh: float,
        pv: list[float],
        demand: list[float],
        *,
        soc_min: float = 0.1,
        soc_max: float = 0.9,
    ) -> NDArray[np.float64]:
        """Estimate SOC trajectory without battery control (passive estimate)."""
        T = len(pv)
        soc: NDArray[np.float64] = np.zeros(T, dtype=np.float64)
        soc[0] = float(np.clip(soc_initial, soc_min, soc_max))

        for t in range(1, T):
            # Assume no active battery control, just natural PV/demand balance
            net_flow = pv[t] - demand[t]
            soc_change = net_flow / capacity_kwh
            soc[t] = float(np.clip(soc[t - 1] + soc_change * 0.1, soc_min, soc_max))

        return soc

    def _evaluate_schedule(
        self,
        schedule: list[dict[str, Any]],
        prices: list[float],
        pv: list[float],
        demand: list[float],
        capacity_kwh: float,
        soc_initial: float,
        soc_min: float,
        soc_max: float,
        efficiency: float,
    ) -> tuple[float, bool]:
        """Evaluate total cost and feasibility of a dispatch schedule."""
        valid_capacity = _validate_finite_scalar(
            capacity_kwh, "capacity_kwh", min_value=0.0, strict_min=True
        )
        valid_efficiency = _validate_finite_scalar(
            efficiency, "efficiency", min_value=0.0, max_value=1.0, strict_min=True
        )
        T = len(schedule)
        if not (len(prices) == len(pv) == len(demand) == T):
            raise ValueError(
                "Schedule and forecast lengths must match: "
                f"schedule={T}, prices={len(prices)}, pv={len(pv)}, "
                f"demand={len(demand)}"
            )

        total_cost = 0.0
        soc = soc_initial
        feasible = True

        for t in range(T):
            charge_kw = _validate_finite_scalar(
                schedule[t]["charge_kw"],
                f"schedule[{t}].charge_kw",
                min_value=0.0,
            )
            discharge_kw = _validate_finite_scalar(
                schedule[t]["discharge_kw"],
                f"schedule[{t}].discharge_kw",
                min_value=0.0,
            )

            # Net grid import (positive = import, negative = export)
            net_grid = demand[t] - pv[t] + charge_kw - discharge_kw

            # Cost (import positive, export negative = revenue)
            total_cost += net_grid * prices[t]

            # Update SOC
            soc_change = (
                charge_kw * valid_efficiency - discharge_kw / valid_efficiency
            ) / valid_capacity
            soc += soc_change

            # Check feasibility
            if soc < soc_min - 1e-4 or soc > soc_max + 1e-4:
                feasible = False

        if not math.isfinite(total_cost):
            raise ValueError("Evaluated schedule total cost is not finite")

        return float(total_cost), feasible

    def _milp_refine(
        self,
        warmstart_schedule: list[dict[str, Any]],
        prices: list[float],
        pv: list[float],
        demand: list[float],
        capacity_kwh: float,
        power_kw: float,
        soc_initial: float,
        soc_min: float,
        soc_max: float,
        efficiency: float,
    ) -> tuple[list[dict[str, Any]], float, dict[str, Any]]:
        """Refine warm-start with MILP solver.

        Uses warm-start as initial solution and runs limited MILP iterations.
        """
        try:
            pulp: Any = importlib.import_module("pulp")
        except ImportError as exc:
            raise RuntimeError(
                "PuLP not installed, cannot run MILP refinement"
            ) from exc

        T = len(prices)

        # Create MILP problem
        prob = pulp.LpProblem("HybridMILPRefinement", pulp.LpMinimize)

        # Decision variables
        charge = [prob.add_variable(f"charge_{t}", 0, power_kw) for t in range(T)]
        discharge = [prob.add_variable(f"discharge_{t}", 0, power_kw) for t in range(T)]
        soc_vars = [prob.add_variable(f"soc_{t}", soc_min, soc_max) for t in range(T)]

        # Binary variables for charge/discharge (can't do both simultaneously)
        is_charging = [
            prob.add_variable(f"is_charging_{t}", cat=pulp.LpBinary) for t in range(T)
        ]

        # Objective: minimize total cost
        total_cost = pulp.lpSum(
            [
                (demand[t] - pv[t] + charge[t] - discharge[t]) * prices[t]
                for t in range(T)
            ]
        )
        prob += total_cost

        # Constraints: SOC dynamics from t=0 onward and non-simultaneity
        for t in range(T):
            prev_soc = soc_initial if t == 0 else soc_vars[t - 1]
            prob += (
                soc_vars[t]
                == prev_soc
                + (charge[t] * efficiency - discharge[t] / efficiency) / capacity_kwh
            )

            # Can't charge and discharge simultaneously
            prob += charge[t] <= power_kw * is_charging[t]
            prob += discharge[t] <= power_kw * (1 - is_charging[t])

        # Warm-start initial values
        for t in range(T):
            charge[t].setInitialValue(warmstart_schedule[t]["charge_kw"])
            discharge[t].setInitialValue(warmstart_schedule[t]["discharge_kw"])
            soc_vars[t].setInitialValue(warmstart_schedule[t]["soc"])

        # Solve with time limit
        solver = pulp.COIN_CMD(
            timeLimit=self.max_milp_time_s,
            msg=False,
            warmStart=True,
        )

        status = prob.solve(solver).status
        status_name = str(getattr(status, "name", status))

        # CBC stops within its default relative gap; pulp 4 reports that as
        # GapLimit where pulp 3 reported Optimal.
        optimal_statuses = (
            pulp.LpSolveStatus.Optimal,
            pulp.LpSolveStatus.GapLimit,
        )
        converged = status in optimal_statuses

        # Reject explicitly infeasible / unbounded / unsolved terminations
        if not converged and status_name.lower() in {
            "infeasible",
            "unbounded",
            "undefined",
            "notsolved",
            "not_solved",
        }:
            raise RuntimeError(f"MILP solver terminated with status {status_name}")

        # Extract and validate refined schedule
        refined_schedule: list[dict[str, Any]] = []
        for t in range(T):
            raw_charge = pulp.value(charge[t])
            raw_discharge = pulp.value(discharge[t])
            raw_soc = pulp.value(soc_vars[t])
            if raw_charge is None or raw_discharge is None or raw_soc is None:
                raise RuntimeError(f"MILP solver returned missing value at hour {t}")

            charge_val = float(raw_charge)
            discharge_val = float(raw_discharge)
            soc_val = float(raw_soc)
            if not (
                math.isfinite(charge_val)
                and math.isfinite(discharge_val)
                and math.isfinite(soc_val)
            ):
                raise RuntimeError(f"MILP solver returned non-finite value at hour {t}")

            charge_val = min(max(charge_val, 0.0), power_kw)
            discharge_val = min(max(discharge_val, 0.0), power_kw)
            soc_val = min(max(soc_val, soc_min), soc_max)

            action = (
                "charge"
                if charge_val > 0.01
                else ("discharge" if discharge_val > 0.01 else "idle")
            )
            refined_schedule.append(
                {
                    "action": action,
                    "charge_kw": _clean_float(charge_val),
                    "discharge_kw": _clean_float(discharge_val),
                    "soc": _clean_float(soc_val),
                }
            )

        raw_obj = pulp.value(prob.objective)
        if raw_obj is None or not math.isfinite(float(raw_obj)):
            raise RuntimeError("MILP solver returned non-finite objective value")
        refined_cost = float(raw_obj)

        metadata = {
            "iterations": 1,  # CBC doesn't expose iteration count
            "converged": converged,
            "status": status_name,
        }

        return refined_schedule, refined_cost, metadata
