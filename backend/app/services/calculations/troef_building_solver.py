"""TROEF-style building dispatch solver.

Implements a greedy daily dispatch that faithfully reproduces the TROEF
building model behaviour:
- 24-hour horizon, solved day-by-day across the full year; the battery starts each
  day with the charge the day before left in it
- Battery charges during PV surplus, discharges during demand deficit
- Import/export are capped at sim_power_contract
- Battery operation is bounded by capacity, rate limit, SoC bounds, and
  the daily cycle-use fraction (P_use)
- All inputs and outputs are plain numpy arrays or lists (no DB, no I/O)

This is a pure function module — no side effects, no global state.
"""

from __future__ import annotations

import math
import numbers
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

# ---------------------------------------------------------------------------
# Internal validation & numerical helpers
# ---------------------------------------------------------------------------


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _coerce_finite_float(
    value: object,
    name: str,
    *,
    allow_negative: bool = True,
    strictly_positive: bool = False,
) -> float:
    if isinstance(value, (bool, np.bool_)) or not isinstance(
        value, (int, float, np.integer, np.floating, numbers.Real)
    ):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    try:
        numeric = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite real number") from exc
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive and numeric <= 0.0:
        raise ValueError(f"{name} must be strictly positive, got {numeric!r}")
    if not allow_negative and numeric < 0.0:
        raise ValueError(f"{name} must be non-negative, got {numeric!r}")
    return _clean_zero(numeric)


def _coerce_non_negative_int(value: object, name: str) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(
        value, (int, np.integer, numbers.Integral)
    ):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    int_val = int(value)
    if int_val < 0:
        raise ValueError(f"{name} must be non-negative, got {int_val!r}")
    try:
        float(int_val)
    except OverflowError as exc:
        raise ValueError(f"{name} is out of float range") from exc
    return int_val


def _neumaier_add(total: float, comp: float, value: float) -> tuple[float, float]:
    updated = total + value
    if abs(total) >= abs(value):
        comp += (total - updated) + value
    else:
        comp += (value - updated) + total
    return updated, comp


def _validate_1d_non_negative_array(values: object, name: str) -> np.ndarray:
    if isinstance(values, (str, bytes, bytearray)):
        raise ValueError(f"{name} must be a 1-D numeric sequence or array")
    if isinstance(values, np.ndarray):
        if values.ndim != 1:
            raise ValueError(f"{name} must be 1-D, got {values.ndim}-D")
        if values.size == 0:
            raise ValueError(f"{name} must be non-empty")
        if values.dtype == np.bool_:
            raise ValueError(f"{name} must not have boolean dtype")
        if np.issubdtype(values.dtype, np.integer) or np.issubdtype(
            values.dtype, np.floating
        ):
            arr = values.astype(np.float64, copy=True)
            if not np.all(np.isfinite(arr)):
                raise ValueError(f"{name} must contain only finite numbers")
            if np.any(arr < 0.0):
                raise ValueError(f"{name} must contain only non-negative numbers")
            arr[arr == 0.0] = 0.0
            return arr
        # Object or unusual dtype: validate element-by-element
        coerced = [
            _coerce_finite_float(item, f"{name}[{idx}]", allow_negative=False)
            for idx, item in enumerate(values.tolist())
        ]
        return np.asarray(coerced, dtype=np.float64)

    if not isinstance(values, Sequence):
        raise ValueError(f"{name} must be a 1-D numeric sequence or array")
    if len(values) == 0:
        raise ValueError(f"{name} must be non-empty")
    coerced = [
        _coerce_finite_float(item, f"{name}[{idx}]", allow_negative=False)
        for idx, item in enumerate(values)
    ]
    return np.asarray(coerced, dtype=np.float64)


def _validate_float_series(
    values: object,
    name: str,
    *,
    allow_negative: bool = False,
) -> list[float]:
    if isinstance(values, (str, bytes, bytearray)):
        raise ValueError(f"{name} must be a 1-D numeric sequence")
    if isinstance(values, np.ndarray):
        if values.ndim != 1:
            raise ValueError(f"{name} must be 1-D, got {values.ndim}-D")
        if values.size == 0:
            raise ValueError(f"{name} must be non-empty")
        if values.dtype == np.bool_:
            raise ValueError(f"{name} must not have boolean dtype")
        items: Sequence[object] = values.tolist()
    elif isinstance(values, Sequence):
        if len(values) == 0:
            raise ValueError(f"{name} must be non-empty")
        items = values
    else:
        raise ValueError(f"{name} must be a 1-D numeric sequence")

    return [
        _coerce_finite_float(item, f"{name}[{idx}]", allow_negative=allow_negative)
        for idx, item in enumerate(items)
    ]


# ---------------------------------------------------------------------------
# Data contracts
# ---------------------------------------------------------------------------


@dataclass
class SolverParams:
    """Runtime parameters for the TROEF building dispatch solver."""

    pv_factor: float
    bat_factor: float  # battery scale factor (0 = no battery)
    bat_cycle: int  # max daily cycle count
    soc_max: float  # fraction 0..1
    soc_min: float  # fraction 0..1
    soc_last: float  # SoC fraction the battery starts with
    sim_power_use: float  # fraction of battery capacity usable (0..1)
    sim_power_contract: float  # kW — grid connection limit
    bat_cap: float  # base battery capacity [kWh] before factor
    bat_lim_rate: float  # max charge/discharge power [kW]
    bat_ch_eff: float  # charging efficiency fraction 0..1
    bat_disch_eff: float  # discharging efficiency fraction 0..1


@dataclass
class DailyDispatchResult:
    """Hourly dispatch results for a single day (length 24)."""

    B_ch_est: np.ndarray  # battery charging power [kW]
    B_dis_est: np.ndarray  # battery discharging power [kW]
    SOC: np.ndarray  # state of charge [fraction]
    P_imp: np.ndarray  # grid import [kW]
    P_exp: np.ndarray  # grid export [kW]


def _validate_solver_params(params: object) -> SolverParams:
    if not isinstance(params, SolverParams):
        raise ValueError("params must be a SolverParams instance")
    pv_factor = _coerce_finite_float(
        params.pv_factor, "pv_factor", allow_negative=False
    )
    bat_factor = _coerce_finite_float(
        params.bat_factor, "bat_factor", allow_negative=False
    )
    bat_cycle = _coerce_non_negative_int(params.bat_cycle, "bat_cycle")
    soc_min = _coerce_finite_float(params.soc_min, "soc_min", allow_negative=False)
    soc_max = _coerce_finite_float(params.soc_max, "soc_max", allow_negative=False)
    soc_last = _coerce_finite_float(params.soc_last, "soc_last", allow_negative=False)
    if soc_min > 1.0 or soc_max > 1.0 or soc_last > 1.0:
        raise ValueError("soc_min, soc_max, and soc_last must be in [0, 1]")
    if soc_min > soc_max:
        raise ValueError(f"soc_min ({soc_min}) cannot exceed soc_max ({soc_max})")
    sim_power_use = _coerce_finite_float(
        params.sim_power_use, "sim_power_use", allow_negative=False
    )
    if sim_power_use > 1.0:
        raise ValueError(f"sim_power_use must be in [0, 1], got {sim_power_use!r}")
    sim_power_contract = _coerce_finite_float(
        params.sim_power_contract, "sim_power_contract", allow_negative=False
    )
    bat_cap = _coerce_finite_float(params.bat_cap, "bat_cap", allow_negative=False)
    bat_lim_rate = _coerce_finite_float(
        params.bat_lim_rate, "bat_lim_rate", allow_negative=False
    )
    bat_ch_eff = _coerce_finite_float(
        params.bat_ch_eff, "bat_ch_eff", strictly_positive=True
    )
    bat_disch_eff = _coerce_finite_float(
        params.bat_disch_eff, "bat_disch_eff", strictly_positive=True
    )
    if bat_ch_eff > 1.0 or bat_disch_eff > 1.0:
        raise ValueError("bat_ch_eff and bat_disch_eff must be in (0, 1]")

    cap_b = bat_cap * bat_factor
    if not math.isfinite(cap_b):
        raise ValueError("Effective battery capacity (bat_cap * bat_factor) overflowed")
    cycle_budget = float(bat_cycle) * sim_power_use * cap_b
    if not math.isfinite(cycle_budget):
        raise ValueError("Daily cycle budget overflowed")

    return SolverParams(
        pv_factor=pv_factor,
        bat_factor=bat_factor,
        bat_cycle=bat_cycle,
        soc_max=soc_max,
        soc_min=soc_min,
        soc_last=soc_last,
        sim_power_use=sim_power_use,
        sim_power_contract=sim_power_contract,
        bat_cap=bat_cap,
        bat_lim_rate=bat_lim_rate,
        bat_ch_eff=bat_ch_eff,
        bat_disch_eff=bat_disch_eff,
    )


# ---------------------------------------------------------------------------
# Core daily solver
# ---------------------------------------------------------------------------


def solve_day(
    demand: np.ndarray,
    pv: np.ndarray,
    params: SolverParams,
    soc_start: float | None = None,
) -> DailyDispatchResult:
    """Solve one 24-hour day using a greedy rule-based dispatch.

    Args:
        demand: Hourly demand profile [kW], length 24.
        pv: Hourly PV generation profile [kW], length 24, before pv_factor.
        params: SolverParams instance.
        soc_start: SoC fraction before the first hour; ``params.soc_last`` when omitted.

    Returns:
        DailyDispatchResult with hourly arrays of length 24.
    """
    validated_params = _validate_solver_params(params)
    demand_arr = _validate_1d_non_negative_array(demand, "demand")
    pv_arr = _validate_1d_non_negative_array(pv, "pv")
    if len(demand_arr) != len(pv_arr):
        raise ValueError(
            f"demand length ({len(demand_arr)}) must match pv length ({len(pv_arr)})"
        )

    horizon = len(demand_arr)
    with np.errstate(over="ignore"):
        scaled_pv = pv_arr * validated_params.pv_factor
    if not np.all(np.isfinite(scaled_pv)):
        raise ValueError("Scaled PV values overflowed to non-finite")
    p_net = demand_arr - scaled_pv  # positive = deficit, negative = surplus

    cap_b = validated_params.bat_cap * validated_params.bat_factor
    has_battery = cap_b > 0.0 and validated_params.bat_lim_rate > 0.0

    # Preallocate result arrays
    b_ch = np.zeros(horizon, dtype=np.float64)
    b_dis = np.zeros(horizon, dtype=np.float64)
    soc = np.zeros(horizon, dtype=np.float64)
    p_imp = np.zeros(horizon, dtype=np.float64)
    p_exp = np.zeros(horizon, dtype=np.float64)

    if soc_start is None:
        soc_start = validated_params.soc_last
    soc_current = _coerce_finite_float(soc_start, "soc_start", allow_negative=False)
    soc_current = max(
        validated_params.soc_min, min(validated_params.soc_max, soc_current)
    )

    # Daily cycle budget [kWh]: sum(b_ch + b_dis) / cap_b <= bat_cycle * sim_power_use
    cycle_budget_kwh = (
        float(validated_params.bat_cycle) * validated_params.sim_power_use * cap_b
        if has_battery
        else 0.0
    )
    cycle_used_kwh = 0.0
    cycle_used_comp = 0.0

    p_limit = validated_params.sim_power_contract

    for t in range(horizon):
        net = float(p_net[t])

        if has_battery:
            used_kwh = cycle_used_kwh + cycle_used_comp
            cycle_headroom = max(0.0, cycle_budget_kwh - used_kwh)
            if net < 0.0:
                # Surplus — attempt to charge battery
                charge_headroom = (
                    (validated_params.soc_max - soc_current)
                    * cap_b
                    / validated_params.bat_ch_eff
                )
                max_charge = min(
                    -net,  # don't charge more than surplus
                    validated_params.bat_lim_rate,  # rate limit
                    charge_headroom,  # SoC ceiling
                    cycle_headroom,  # daily cycle budget [kWh]
                )
                max_charge = _clean_zero(max(0.0, max_charge))
                b_ch[t] = max_charge
                soc_current = (
                    soc_current + (validated_params.bat_ch_eff * max_charge) / cap_b
                )
                cycle_used_kwh, cycle_used_comp = _neumaier_add(
                    cycle_used_kwh, cycle_used_comp, max_charge
                )
                residual = net + max_charge  # remaining surplus after charging
            else:
                # Deficit — attempt to discharge battery
                discharge_available = (
                    (soc_current - validated_params.soc_min)
                    * cap_b
                    * validated_params.bat_disch_eff
                )
                max_discharge = min(
                    net,  # don't discharge more than needed
                    validated_params.bat_lim_rate,  # rate limit
                    discharge_available,  # SoC floor
                    cycle_headroom,  # daily cycle budget [kWh]
                )
                max_discharge = _clean_zero(max(0.0, max_discharge))
                b_dis[t] = max_discharge
                soc_current = soc_current - max_discharge / (
                    cap_b * validated_params.bat_disch_eff
                )
                cycle_used_kwh, cycle_used_comp = _neumaier_add(
                    cycle_used_kwh, cycle_used_comp, max_discharge
                )
                residual = net - max_discharge  # remaining deficit after discharging
        else:
            residual = net

        # Clip SoC to valid bounds (floating point guard)
        soc_current = _clean_zero(
            max(validated_params.soc_min, min(validated_params.soc_max, soc_current))
        )
        soc[t] = soc_current

        # Residual positive → import; negative → export
        if residual > 0.0:
            p_imp[t] = _clean_zero(min(residual, p_limit))
        elif residual < 0.0:
            p_exp[t] = _clean_zero(min(-residual, p_limit))

    return DailyDispatchResult(
        B_ch_est=b_ch,
        B_dis_est=b_dis,
        SOC=soc,
        P_imp=p_imp,
        P_exp=p_exp,
    )


# ---------------------------------------------------------------------------
# Full-year solver
# ---------------------------------------------------------------------------


def solve_year(
    demand: np.ndarray,
    pv: np.ndarray,
    params: SolverParams,
) -> list[DailyDispatchResult]:
    """Solve all 365 days of the year.

    Args:
        demand: Hourly demand for the year [kW], length 8760.
        pv: Hourly PV generation for the year [kW], length 8760, before pv_factor.
        params: SolverParams instance.

    Returns:
        List of 365 DailyDispatchResult objects.
    """
    validated_params = _validate_solver_params(params)
    demand_arr = _validate_1d_non_negative_array(demand, "demand")
    pv_arr = _validate_1d_non_negative_array(pv, "pv")
    if len(demand_arr) != 8760 or len(pv_arr) != 8760:
        raise ValueError(
            f"solve_year requires 8760 hourly values for demand and pv, "
            f"got {len(demand_arr)} and {len(pv_arr)}"
        )

    results: list[DailyDispatchResult] = []
    soc_start: float | None = None
    for day in range(365):
        start = day * 24
        end = start + 24
        result = solve_day(
            demand_arr[start:end], pv_arr[start:end], validated_params, soc_start
        )
        results.append(result)
        soc_start = float(result.SOC[-1])
    return results


# ---------------------------------------------------------------------------
# High-level API — TroefSolverInput / TroefSolverResult
# ---------------------------------------------------------------------------


@dataclass
class TroefSolverInput:
    """Flat input contract for the TROEF building solver.

    All time-series inputs are plain Python lists of length 8760 (or 24 for a
    single day).  No DB imports — pure data container.
    """

    demand: list[float]  # kWh per hour
    pv: list[float]  # kWh per hour, already scaled by the caller
    prices_import: list[float]  # €/kWh
    prices_export: list[float]  # €/kWh
    bat_cap: float  # kWh installed capacity
    bat_lim_rate: float  # kW max charge/discharge rate
    bat_ch_eff: float  # charging efficiency fraction 0–1
    bat_disch_eff: float  # discharging efficiency fraction 0–1
    soc_max: float  # upper SoC bound fraction 0–1
    soc_min: float  # lower SoC bound fraction 0–1
    soc_last: float  # initial SoC fraction 0–1
    bat_cycle: int  # max full cycles per year (0 = unlimited)
    sim_power_contract: float  # kW grid connection limit


@dataclass
class TroefSolverResult:
    """Hourly dispatch results as flat Python lists.

    All lists share the same length as the input demand/pv series.
    ``soc`` is in absolute kWh (not fraction).
    """

    p_import: list[float]  # grid import kWh/h
    p_export: list[float]  # grid export kWh/h
    b_charge: list[float]  # battery charging power kWh/h
    b_discharge: list[float]  # battery discharging power kWh/h
    soc: list[float]  # state of charge kWh (absolute)


def _validate_troef_solver_input(inp: object) -> TroefSolverInput:
    if not isinstance(inp, TroefSolverInput):
        raise ValueError("inp must be a TroefSolverInput instance")

    demand = _validate_float_series(inp.demand, "demand", allow_negative=False)
    horizon = len(demand)
    pv = _validate_float_series(inp.pv, "pv", allow_negative=False)
    prices_import = _validate_float_series(
        inp.prices_import, "prices_import", allow_negative=True
    )
    prices_export = _validate_float_series(
        inp.prices_export, "prices_export", allow_negative=True
    )
    if not (len(pv) == len(prices_import) == len(prices_export) == horizon):
        raise ValueError(
            "demand, pv, prices_import, and prices_export must have identical lengths"
        )

    bat_cap = _coerce_finite_float(inp.bat_cap, "bat_cap", allow_negative=False)
    bat_lim_rate = _coerce_finite_float(
        inp.bat_lim_rate, "bat_lim_rate", allow_negative=False
    )
    bat_ch_eff = _coerce_finite_float(
        inp.bat_ch_eff, "bat_ch_eff", strictly_positive=True
    )
    bat_disch_eff = _coerce_finite_float(
        inp.bat_disch_eff, "bat_disch_eff", strictly_positive=True
    )
    if bat_ch_eff > 1.0 or bat_disch_eff > 1.0:
        raise ValueError("bat_ch_eff and bat_disch_eff must be in (0, 1]")

    soc_min = _coerce_finite_float(inp.soc_min, "soc_min", allow_negative=False)
    soc_max = _coerce_finite_float(inp.soc_max, "soc_max", allow_negative=False)
    soc_last = _coerce_finite_float(inp.soc_last, "soc_last", allow_negative=False)
    if soc_min > 1.0 or soc_max > 1.0 or soc_last > 1.0:
        raise ValueError("soc_min, soc_max, and soc_last must be in [0, 1]")
    if soc_min > soc_max:
        raise ValueError(f"soc_min ({soc_min}) cannot exceed soc_max ({soc_max})")
    if not (soc_min <= soc_last <= soc_max):
        raise ValueError(
            f"soc_last ({soc_last}) must be within [soc_min ({soc_min}), "
            f"soc_max ({soc_max})]"
        )

    bat_cycle = _coerce_non_negative_int(inp.bat_cycle, "bat_cycle")
    if bat_cycle > 0 and not math.isfinite(float(bat_cycle) * bat_cap):
        raise ValueError("Annual cycle limit (bat_cycle * bat_cap) overflowed")

    sim_power_contract = _coerce_finite_float(
        inp.sim_power_contract, "sim_power_contract", allow_negative=False
    )

    return TroefSolverInput(
        demand=demand,
        pv=pv,
        prices_import=prices_import,
        prices_export=prices_export,
        bat_cap=bat_cap,
        bat_lim_rate=bat_lim_rate,
        bat_ch_eff=bat_ch_eff,
        bat_disch_eff=bat_disch_eff,
        soc_max=soc_max,
        soc_min=soc_min,
        soc_last=soc_last,
        bat_cycle=bat_cycle,
        sim_power_contract=sim_power_contract,
    )


def _run_greedy_dispatch(inp: TroefSolverInput) -> TroefSolverResult:
    """Core greedy hourly dispatch — shared by year and day solvers.

    Algorithm (per hour h):
      net = pv[h] - demand[h]   (positive = PV surplus, negative = deficit)

      Surplus  → charge battery up to min(net, rate, soc_headroom/eff, cycle_room)
               → export remainder
      Deficit  → discharge battery up to min(-net, rate, available*eff, cycle_room)
               → import remainder

    Import/export are capped at ``sim_power_contract``.
    When ``bat_cap == 0``, battery steps are skipped and all ``soc`` entries
    are 0.0 (no physical storage installed).
    """
    validated = _validate_troef_solver_input(inp)
    n: int = len(validated.demand)

    p_import: list[float] = [0.0] * n
    p_export: list[float] = [0.0] * n
    b_charge: list[float] = [0.0] * n
    b_discharge: list[float] = [0.0] * n
    soc_out: list[float] = [0.0] * n

    has_battery: bool = validated.bat_cap > 0.0 and validated.bat_lim_rate > 0.0

    # Absolute kWh bounds for SoC
    soc_min_kwh: float = _clean_zero(validated.soc_min * validated.bat_cap)
    soc_max_kwh: float = _clean_zero(validated.soc_max * validated.bat_cap)
    soc_current: float = _clean_zero(validated.soc_last * validated.bat_cap)

    # Yearly cycle budget [kWh of charge throughput]; 0 = unlimited
    cycle_limit: float = (
        float(validated.bat_cycle) * validated.bat_cap
        if validated.bat_cycle > 0
        else float("inf")
    )
    cumulative_charge: float = 0.0
    charge_comp: float = 0.0

    p_limit: float = validated.sim_power_contract

    for h in range(n):
        net: float = validated.pv[h] - validated.demand[h]  # positive = surplus

        if has_battery:
            if net > 0.0:
                # ---- Surplus: try to charge battery --------------------------
                charge_headroom = (soc_max_kwh - soc_current) / validated.bat_ch_eff
                cycle_room = (
                    max(0.0, cycle_limit - (cumulative_charge + charge_comp))
                    if math.isfinite(cycle_limit)
                    else float("inf")
                )
                max_ch = min(net, validated.bat_lim_rate, charge_headroom, cycle_room)
                max_ch = _clean_zero(max(0.0, max_ch))

                b_charge[h] = max_ch
                soc_current += max_ch * validated.bat_ch_eff
                cumulative_charge, charge_comp = _neumaier_add(
                    cumulative_charge, charge_comp, max_ch
                )
                residual = net - max_ch  # remaining surplus → export
            else:
                # ---- Deficit: try to discharge battery -----------------------
                discharge_available = (
                    soc_current - soc_min_kwh
                ) * validated.bat_disch_eff
                max_dis = min(-net, validated.bat_lim_rate, discharge_available)
                max_dis = _clean_zero(max(0.0, max_dis))

                b_discharge[h] = max_dis
                soc_current -= max_dis / validated.bat_disch_eff
                residual = net + max_dis  # remaining deficit (negative) → import
        else:
            residual = net

        # Floating-point guard on SoC bounds
        soc_current = _clean_zero(max(soc_min_kwh, min(soc_max_kwh, soc_current)))
        soc_out[h] = soc_current if has_battery else 0.0

        # Route residual to grid
        if residual > 0.0:
            p_export[h] = _clean_zero(min(residual, p_limit))
        elif residual < 0.0:
            p_import[h] = _clean_zero(min(-residual, p_limit))

    return TroefSolverResult(
        p_import=p_import,
        p_export=p_export,
        b_charge=b_charge,
        b_discharge=b_discharge,
        soc=soc_out,
    )


def solve_building_year(inp: TroefSolverInput) -> TroefSolverResult:
    """Solve the full 8760-hour year for a single building.

    Args:
        inp: ``TroefSolverInput`` with 8760-element time series.

    Returns:
        ``TroefSolverResult`` with 8760-element output series.
        ``soc`` values are in absolute kWh.
    """
    return _run_greedy_dispatch(inp)


def solve_building_day(inp: TroefSolverInput, day_index: int) -> TroefSolverResult:
    """Solve a single 24-hour slice of the year.

    Args:
        inp: Full-year (or single-day) ``TroefSolverInput``.
        day_index: 0-based day index into the year (0–364).

    Returns:
        ``TroefSolverResult`` with 24-element output series.
    """
    validated = _validate_troef_solver_input(inp)
    resolved_day = _coerce_non_negative_int(day_index, "day_index")
    start = resolved_day * 24
    end = start + 24
    if end > len(validated.demand):
        raise ValueError(
            f"day_index {resolved_day} (hours {start}..{end - 1}) exceeds "
            f"input horizon {len(validated.demand)}"
        )

    day_inp = TroefSolverInput(
        demand=validated.demand[start:end],
        pv=validated.pv[start:end],
        prices_import=validated.prices_import[start:end],
        prices_export=validated.prices_export[start:end],
        bat_cap=validated.bat_cap,
        bat_lim_rate=validated.bat_lim_rate,
        bat_ch_eff=validated.bat_ch_eff,
        bat_disch_eff=validated.bat_disch_eff,
        soc_max=validated.soc_max,
        soc_min=validated.soc_min,
        soc_last=validated.soc_last,
        bat_cycle=validated.bat_cycle,
        sim_power_contract=validated.sim_power_contract,
    )
    return _run_greedy_dispatch(day_inp)
