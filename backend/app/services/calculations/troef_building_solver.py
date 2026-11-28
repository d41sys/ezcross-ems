"""TROEF-style building dispatch solver.

Implements a greedy daily dispatch that faithfully reproduces the TROEF
building model behaviour:
- 24-hour horizon, solved day-by-day across the full year
- Battery charges during PV surplus, discharges during demand deficit
- Import/export are capped at sim_power_contract
- Battery operation is bounded by capacity, rate limit, SoC bounds, and
  the daily cycle-use fraction (P_use)
- All inputs and outputs are plain numpy arrays (no DB, no I/O)

This is a pure function module — no side effects, no global state.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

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
    soc_last: float  # desired end-of-day SoC fraction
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


# ---------------------------------------------------------------------------
# Core daily solver
# ---------------------------------------------------------------------------


def solve_day(
    demand: np.ndarray,
    pv: np.ndarray,
    params: SolverParams,
) -> DailyDispatchResult:
    """Solve one 24-hour day using a greedy rule-based dispatch.

    Args:
        demand: Hourly demand profile [kW], length 24.
        pv: Hourly PV generation profile [kW], length 24, before pv_factor.
        params: SolverParams instance.

    Returns:
        DailyDispatchResult with hourly arrays of length 24.
    """
    T = len(demand)
    scaled_pv = pv * params.pv_factor
    p_net = demand - scaled_pv  # positive = deficit, negative = surplus

    cap_b = params.bat_cap * params.bat_factor  # effective installed capacity [kWh]
    has_battery = cap_b > 0.0 and params.bat_lim_rate > 0.0

    # Preallocate result arrays
    b_ch = np.zeros(T)
    b_dis = np.zeros(T)
    soc = np.zeros(T)
    p_imp = np.zeros(T)
    p_exp = np.zeros(T)

    soc_current = 0.5  # TROEF hardcodes initial SoC to 0.5

    # Daily cycle budget: sum of (charge + discharge) / cap_b <= bat_cycle * P_use
    cycle_budget = (
        params.bat_cycle * params.sim_power_use * cap_b if has_battery else 0.0
    )
    cycle_used = 0.0

    p_limit = params.sim_power_contract

    for t in range(T):
        net = p_net[t]

        if has_battery:
            if net < 0.0:
                # Surplus — attempt to charge battery
                charge_headroom = (
                    (params.soc_max - soc_current) * cap_b / params.bat_ch_eff
                )
                cycle_headroom = max(0.0, cycle_budget - cycle_used) * cap_b
                max_charge = min(
                    -net,  # don't charge more than surplus
                    params.bat_lim_rate,  # rate limit
                    charge_headroom,  # SoC ceiling
                    cycle_headroom,  # daily cycle budget
                )
                max_charge = max(0.0, max_charge)
                b_ch[t] = max_charge
                soc_current = soc_current + (params.bat_ch_eff * b_ch[t]) / cap_b
                cycle_used += b_ch[t] / cap_b
                residual = net + b_ch[t]  # remaining surplus after charging
            else:
                # Deficit — attempt to discharge battery
                discharge_available = (
                    (soc_current - params.soc_min) * cap_b * params.bat_disch_eff
                )
                cycle_headroom = max(0.0, cycle_budget - cycle_used) * cap_b
                max_discharge = min(
                    net,  # don't discharge more than needed
                    params.bat_lim_rate,  # rate limit
                    discharge_available,  # SoC floor
                    cycle_headroom,  # daily cycle budget
                )
                max_discharge = max(0.0, max_discharge)
                b_dis[t] = max_discharge
                soc_current = soc_current - b_dis[t] / (cap_b * params.bat_disch_eff)
                cycle_used += b_dis[t] / cap_b
                residual = net - b_dis[t]  # remaining deficit after discharging
        else:
            residual = net

        # Clip SoC to valid bounds (floating point guard)
        soc_current = float(np.clip(soc_current, params.soc_min, params.soc_max))
        soc[t] = soc_current

        # Residual positive → import; negative → export
        if residual > 0.0:
            p_imp[t] = min(residual, p_limit)
        else:
            p_exp[t] = min(-residual, p_limit)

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
        pv: Hourly PV generation for the year [kW], length 8760.
        params: SolverParams instance.

    Returns:
        List of 365 DailyDispatchResult objects.
    """
    results: list[DailyDispatchResult] = []
    for day in range(365):
        start = day * 24
        end = start + 24
        result = solve_day(demand[start:end], pv[start:end], params)
        results.append(result)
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
    pv: list[float]  # kWh per hour, before pv_factor (already scaled by caller)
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
    n: int = len(inp.demand)

    p_import: list[float] = [0.0] * n
    p_export: list[float] = [0.0] * n
    b_charge: list[float] = [0.0] * n
    b_discharge: list[float] = [0.0] * n
    soc_out: list[float] = [0.0] * n

    has_battery: bool = inp.bat_cap > 0.0 and inp.bat_lim_rate > 0.0

    # Absolute kWh bounds for SoC
    soc_min_kwh: float = inp.soc_min * inp.bat_cap
    soc_max_kwh: float = inp.soc_max * inp.bat_cap
    soc_current: float = inp.soc_last * inp.bat_cap  # start from given initial SoC

    # Yearly cycle budget [kWh of charge throughput]; 0 = unlimited
    cycle_limit: float = (
        float(inp.bat_cycle) * inp.bat_cap if inp.bat_cycle > 0 else float("inf")
    )
    cumulative_charge: float = 0.0

    p_limit: float = inp.sim_power_contract

    for h in range(n):
        net: float = inp.pv[h] - inp.demand[h]  # positive = surplus

        if has_battery:
            if net > 0.0:
                # ---- Surplus: try to charge battery --------------------------
                charge_headroom = (soc_max_kwh - soc_current) / inp.bat_ch_eff
                cycle_room = max(0.0, cycle_limit - cumulative_charge)
                max_ch = min(net, inp.bat_lim_rate, charge_headroom, cycle_room)
                max_ch = max(0.0, max_ch)

                b_charge[h] = max_ch
                soc_current += max_ch * inp.bat_ch_eff
                cumulative_charge += max_ch
                residual = net - max_ch  # remaining surplus → export
            else:
                # ---- Deficit: try to discharge battery -----------------------
                # Energy extractable from battery (respecting disch eff & floor)
                discharge_available = (soc_current - soc_min_kwh) * inp.bat_disch_eff
                max_dis = min(-net, inp.bat_lim_rate, discharge_available)
                max_dis = max(0.0, max_dis)

                b_discharge[h] = max_dis
                # SoC drops by energy drawn from battery (before disch losses)
                soc_current -= max_dis / inp.bat_disch_eff
                residual = net + max_dis  # remaining deficit (negative) → import
        else:
            residual = net

        # Floating-point guard on SoC bounds
        soc_current = max(soc_min_kwh, min(soc_max_kwh, soc_current))
        soc_out[h] = soc_current if has_battery else 0.0

        # Route residual to grid
        if residual > 0.0:
            p_export[h] = min(residual, p_limit)
        elif residual < 0.0:
            p_import[h] = min(-residual, p_limit)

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
    start = day_index * 24
    end = start + 24

    day_inp = TroefSolverInput(
        demand=inp.demand[start:end],
        pv=inp.pv[start:end],
        prices_import=inp.prices_import[start:end],
        prices_export=inp.prices_export[start:end],
        bat_cap=inp.bat_cap,
        bat_lim_rate=inp.bat_lim_rate,
        bat_ch_eff=inp.bat_ch_eff,
        bat_disch_eff=inp.bat_disch_eff,
        soc_max=inp.soc_max,
        soc_min=inp.soc_min,
        soc_last=inp.soc_last,
        bat_cycle=inp.bat_cycle,
        sim_power_contract=inp.sim_power_contract,
    )
    return _run_greedy_dispatch(day_inp)
