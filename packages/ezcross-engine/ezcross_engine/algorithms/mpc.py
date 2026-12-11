"""Receding-horizon Model Predictive Control (MPC) dispatch algorithm.

Solves a finite-horizon economic dispatch problem (HiGHS LP on standard
positive-spread tariffs, escalating to sparse HiGHS MILP whenever prices or
efficiencies could permit simultaneous charge/discharge or import/export) over
a sliding ``prediction_horizon`` window, applies the first ``control_step``
decisions, advances the battery state of charge, and re-optimises.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import xarray as xr

from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.results import (
    AlgorithmMetadata,
    KPIs,
    OptimisationStatus,
    Solution,
)
from ezcross_engine.scenario import Scenario

if TYPE_CHECKING:
    from scipy.optimize import (  # type: ignore[import-untyped]
        Bounds,
        LinearConstraint,
        OptimizeResult,
    )

    from ezcross_engine.data import ForecastBundle
    from ezcross_engine.district import District

try:
    from scipy.optimize import (  # type: ignore[import-untyped]
        Bounds,
        LinearConstraint,
        linprog,
        milp,
    )
    from scipy.sparse import csc_matrix, lil_matrix  # type: ignore[import-untyped]

    _SCIPY_AVAILABLE = True
except ImportError:  # pragma: no cover - scipy is installed in engine[mpc]
    _SCIPY_AVAILABLE = False

_DEFAULT_PREDICTION_HORIZON = 12  # steps (12 h at 60-min cadence)
_DEFAULT_CONTROL_STEP = 1  # steps applied per rolling re-optimisation
_ZERO_SNAP_TOL = 1e-12
_SIMULTANEITY_TOL = 1e-7
_UNSERVED_TOL_KW = 1e-6


@dataclass(frozen=True, slots=True)
class _BatteryParams:
    capacity_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    soc_min_kwh: float
    soc_max_kwh: float
    initial_soc_kwh: float
    charge_efficiency: float
    discharge_efficiency: float

    @property
    def has_storage(self) -> bool:
        return self.capacity_kwh > 0.0 and (
            self.max_charge_kw > 0.0 or self.max_discharge_kw > 0.0
        )


@dataclass(frozen=True, slots=True)
class _WindowSolution:
    grid_import: tuple[float, ...]
    grid_export: tuple[float, ...]
    battery_charge: tuple[float, ...]
    battery_discharge: tuple[float, ...]
    soc_kwh: tuple[float, ...]
    curtailment: tuple[float, ...]
    unserved: tuple[float, ...]
    used_milp: bool
    used_relaxation: bool


def _require_finite(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {value!r}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _validate_series(
    name: str,
    values: tuple[float, ...],
    *,
    non_negative: bool = False,
) -> tuple[float, ...]:
    validated: list[float] = []
    for idx, raw in enumerate(values):
        val = _require_finite(f"{name}[{idx}]", raw)
        if non_negative and val < 0.0:
            raise ValueError(f"{name}[{idx}] must be >= 0, got {val}")
        validated.append(val)
    return tuple(validated)


def _coerce_scenario(
    district_or_scenario: District | Scenario,
    forecast: ForecastBundle | None,
) -> Scenario:
    if isinstance(district_or_scenario, Scenario):
        return district_or_scenario
    if forecast is None:
        raise TypeError("forecast is required when solve() is called with a District")
    return Scenario(
        name=district_or_scenario.name,
        district=district_or_scenario,
        forecasts=forecast,
        horizon_hours=forecast.horizon_hours,
        runtime_cadence_minutes=forecast.demand.cadence_minutes,
    )


def _override_float(scenario: Scenario, *keys: str, default: float) -> float:
    for key in keys:
        if key in scenario.overrides:
            return _require_finite(f"overrides[{key!r}]", scenario.overrides[key])
        if key in scenario.metadata:
            value = scenario.metadata[key]
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return _require_finite(f"metadata[{key!r}]", float(value))
    return default


def _extract_battery(scenario: Scenario) -> _BatteryParams:
    battery = scenario.district.buildings[0].battery
    if battery is None:
        return _BatteryParams(
            capacity_kwh=0.0,
            max_charge_kw=0.0,
            max_discharge_kw=0.0,
            soc_min_kwh=0.0,
            soc_max_kwh=0.0,
            initial_soc_kwh=0.0,
            charge_efficiency=1.0,
            discharge_efficiency=1.0,
        )

    capacity_kwh = _require_finite("battery.capacity_kwh", battery.capacity_kwh)
    max_charge_kw = _require_finite("battery.max_charge_kw", battery.max_charge_kw)
    max_discharge_kw = _require_finite(
        "battery.max_discharge_kw", battery.max_discharge_kw
    )
    soc_min = _require_finite("battery.soc_min", battery.soc_min)
    soc_max = _require_finite("battery.soc_max", battery.soc_max)
    eta_c = _require_finite("battery.charge_efficiency", battery.charge_efficiency)
    eta_d = _require_finite(
        "battery.discharge_efficiency", battery.discharge_efficiency
    )

    if capacity_kwh <= 0.0:
        raise ValueError(f"battery.capacity_kwh must be > 0, got {capacity_kwh}")
    if max_charge_kw < 0.0 or max_discharge_kw < 0.0:
        raise ValueError("battery power limits must be >= 0")
    if not (0.0 <= soc_min <= soc_max <= 1.0):
        raise ValueError(
            f"battery SoC bounds must satisfy 0 <= soc_min <= soc_max <= 1, "
            f"got [{soc_min}, {soc_max}]"
        )
    if not (0.0 < eta_c <= 1.0) or not (0.0 < eta_d <= 1.0):
        raise ValueError(
            f"battery efficiencies must be in (0, 1], got ({eta_c}, {eta_d})"
        )

    raw_init = _override_float(
        scenario,
        "soc_initial",
        "bat_soc_init",
        default=battery.soc_initial,
    )
    soc_initial = raw_init / 100.0 if raw_init > 1.0 else raw_init
    if not (soc_min - 1e-9 <= soc_initial <= soc_max + 1e-9):
        raise ValueError(
            f"initial SoC fraction {soc_initial} outside [{soc_min}, {soc_max}]"
        )
    soc_initial = min(soc_max, max(soc_min, soc_initial))

    return _BatteryParams(
        capacity_kwh=capacity_kwh,
        max_charge_kw=max_charge_kw,
        max_discharge_kw=max_discharge_kw,
        soc_min_kwh=capacity_kwh * soc_min,
        soc_max_kwh=capacity_kwh * soc_max,
        initial_soc_kwh=capacity_kwh * soc_initial,
        charge_efficiency=eta_c,
        discharge_efficiency=eta_d,
    )


def _snap_zero(value: float) -> float:
    return 0.0 if abs(value) < _ZERO_SNAP_TOL or value < 0.0 else value


def _lp_guarantees_non_simultaneity(
    import_prices: tuple[float, ...],
    export_prices: tuple[float, ...],
    battery: _BatteryParams,
) -> bool:
    """Return True when the LP objective strictly penalises simultaneous flows."""
    if (
        battery.has_storage
        and battery.charge_efficiency * battery.discharge_efficiency >= 1.0 - 1e-9
    ):
        return False
    return all(
        imp > exp and exp > 0.0
        for imp, exp in zip(import_prices, export_prices, strict=True)
    )


def _solve_window_lp(
    demand: tuple[float, ...],
    pv: tuple[float, ...],
    import_prices: tuple[float, ...],
    export_prices: tuple[float, ...],
    battery: _BatteryParams,
    current_soc_kwh: float,
    grid_limit_kw: float,
    dt_hours: float,
    time_limit_s: float,
) -> _WindowSolution | None:
    """Solve a single MPC window as a sparse HiGHS LP.

    Variables per step k (5 total): GI, GE, BC, BD, SOC.
    Returns ``None`` if infeasible or if any step shows simultaneous flows.
    """
    window = len(demand)
    n_vars = 5 * window

    c = np.zeros(n_vars, dtype=float)
    bounds: list[tuple[float, float]] = []
    a_eq = lil_matrix((2 * window, n_vars), dtype=float)
    b_eq = np.zeros(2 * window, dtype=float)

    bc_hi = battery.max_charge_kw if battery.has_storage else 0.0
    bd_hi = battery.max_discharge_kw if battery.has_storage else 0.0
    soc_lo = battery.soc_min_kwh if battery.has_storage else 0.0
    soc_hi = battery.soc_max_kwh if battery.has_storage else 0.0
    eta_c_dt = battery.charge_efficiency * dt_hours
    inv_eta_d_dt = dt_hours / battery.discharge_efficiency

    for k in range(window):
        base = 5 * k
        gi, ge, bc, bd, soc = base, base + 1, base + 2, base + 3, base + 4
        c[gi] = import_prices[k] * dt_hours
        c[ge] = -export_prices[k] * dt_hours

        bounds.append((0.0, grid_limit_kw))
        bounds.append((0.0, grid_limit_kw))
        bounds.append((0.0, bc_hi))
        bounds.append((0.0, bd_hi))
        bounds.append((soc_lo, soc_hi))

        # Energy balance: GI - GE - BC + BD = demand - pv
        a_eq[k, gi] = 1.0
        a_eq[k, ge] = -1.0
        a_eq[k, bc] = -1.0
        a_eq[k, bd] = 1.0
        b_eq[k] = demand[k] - pv[k]

        # SoC recurrence: SOC[k] - SOC[k-1] - eta_c*dt*BC + (dt/eta_d)*BD = 0
        row_soc = window + k
        a_eq[row_soc, soc] = 1.0
        a_eq[row_soc, bc] = -eta_c_dt
        a_eq[row_soc, bd] = inv_eta_d_dt
        if k == 0:
            b_eq[row_soc] = current_soc_kwh if battery.has_storage else 0.0
        else:
            a_eq[row_soc, 5 * (k - 1) + 4] = -1.0

    result: OptimizeResult = linprog(
        c=c,
        A_eq=csc_matrix(a_eq),
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
        options={"time_limit": time_limit_s},
    )
    if result.status != 0 or result.x is None:
        return None

    x = np.asarray(result.x, dtype=float)
    gi_vals: list[float] = []
    ge_vals: list[float] = []
    bc_vals: list[float] = []
    bd_vals: list[float] = []
    soc_vals: list[float] = []

    for k in range(window):
        base = 5 * k
        gi_v = _snap_zero(float(x[base]))
        ge_v = _snap_zero(float(x[base + 1]))
        bc_v = _snap_zero(float(x[base + 2]))
        bd_v = _snap_zero(float(x[base + 3]))
        soc_v = _snap_zero(float(x[base + 4]))
        if min(gi_v, ge_v) > _SIMULTANEITY_TOL or min(bc_v, bd_v) > _SIMULTANEITY_TOL:
            return None
        gi_vals.append(gi_v)
        ge_vals.append(ge_v)
        bc_vals.append(bc_v)
        bd_vals.append(bd_v)
        soc_vals.append(soc_v)

    zeros = (0.0,) * window
    return _WindowSolution(
        grid_import=tuple(gi_vals),
        grid_export=tuple(ge_vals),
        battery_charge=tuple(bc_vals),
        battery_discharge=tuple(bd_vals),
        soc_kwh=tuple(soc_vals),
        curtailment=zeros,
        unserved=zeros,
        used_milp=False,
        used_relaxation=False,
    )


def _solve_window_milp(
    demand: tuple[float, ...],
    pv: tuple[float, ...],
    import_prices: tuple[float, ...],
    export_prices: tuple[float, ...],
    battery: _BatteryParams,
    current_soc_kwh: float,
    grid_limit_kw: float,
    dt_hours: float,
    time_limit_s: float,
    *,
    allow_slacks: bool = False,
) -> _WindowSolution | None:
    """Solve a single MPC window as a sparse HiGHS MILP with binary exclusivity.

    Variables per step k:
      GI, GE, BC, BD, SOC, BS (binary), PS (binary)[, UNSERVED, CURTAIL].
    """
    window = len(demand)
    stride = 9 if allow_slacks else 7
    n_vars = stride * window

    c = np.zeros(n_vars, dtype=float)
    lower = np.zeros(n_vars, dtype=float)
    upper = np.zeros(n_vars, dtype=float)
    integrality = np.zeros(n_vars, dtype=int)

    bc_hi = battery.max_charge_kw if battery.has_storage else 0.0
    bd_hi = battery.max_discharge_kw if battery.has_storage else 0.0
    soc_lo = battery.soc_min_kwh if battery.has_storage else 0.0
    soc_hi = battery.soc_max_kwh if battery.has_storage else 0.0
    eta_c_dt = battery.charge_efficiency * dt_hours
    inv_eta_d_dt = dt_hours / battery.discharge_efficiency

    max_abs_price = max(
        (
            max(abs(p), abs(e))
            for p, e in zip(import_prices, export_prices, strict=True)
        ),
        default=1.0,
    )
    unserved_penalty = max(1.0, max_abs_price) * 1e6 * dt_hours
    curtail_penalty = max(1.0, max_abs_price) * 1e5 * dt_hours

    for k in range(window):
        base = stride * k
        c[base + 0] = import_prices[k] * dt_hours
        c[base + 1] = -export_prices[k] * dt_hours

        upper[base + 0] = grid_limit_kw
        upper[base + 1] = grid_limit_kw
        upper[base + 2] = bc_hi
        upper[base + 3] = bd_hi
        lower[base + 4] = soc_lo
        upper[base + 4] = soc_hi

        upper[base + 5] = 1.0 if battery.has_storage else 0.0
        integrality[base + 5] = 1 if battery.has_storage else 0

        upper[base + 6] = 1.0
        integrality[base + 6] = 1

        if allow_slacks:
            upper[base + 7] = max(0.0, demand[k]) + grid_limit_kw + bd_hi
            upper[base + 8] = max(0.0, pv[k]) + grid_limit_kw + bc_hi
            c[base + 7] = unserved_penalty
            c[base + 8] = curtail_penalty

    constraints: list[LinearConstraint] = []

    # 1. Energy balance: GI - GE - BC + BD [+ UNSERVED - CURTAIL] = demand - pv
    bal = lil_matrix((window, n_vars), dtype=float)
    bal_rhs = np.empty(window, dtype=float)
    for k in range(window):
        base = stride * k
        bal[k, base + 0] = 1.0
        bal[k, base + 1] = -1.0
        bal[k, base + 2] = -1.0
        bal[k, base + 3] = 1.0
        if allow_slacks:
            bal[k, base + 7] = 1.0
            bal[k, base + 8] = -1.0
        bal_rhs[k] = demand[k] - pv[k]
    constraints.append(LinearConstraint(bal.tocsr(), bal_rhs, bal_rhs))

    # 2. SoC recurrence: SOC[k] - SOC[k-1] - eta_c*dt*BC + (dt/eta_d)*BD = 0
    soc_m = lil_matrix((window, n_vars), dtype=float)
    soc_rhs = np.zeros(window, dtype=float)
    for k in range(window):
        base = stride * k
        soc_m[k, base + 4] = 1.0
        soc_m[k, base + 2] = -eta_c_dt
        soc_m[k, base + 3] = inv_eta_d_dt
        if k == 0:
            soc_rhs[k] = current_soc_kwh if battery.has_storage else 0.0
        else:
            soc_m[k, stride * (k - 1) + 4] = -1.0
    constraints.append(LinearConstraint(soc_m.tocsr(), soc_rhs, soc_rhs))

    # 3. Grid non-simultaneity: GI <= PS * grid_limit, GE <= (1 - PS) * grid_limit
    gi_m = lil_matrix((window, n_vars), dtype=float)
    ge_m = lil_matrix((window, n_vars), dtype=float)
    for k in range(window):
        base = stride * k
        gi_m[k, base + 0] = 1.0
        gi_m[k, base + 6] = -grid_limit_kw
        ge_m[k, base + 1] = 1.0
        ge_m[k, base + 6] = grid_limit_kw
    constraints.append(
        LinearConstraint(gi_m.tocsr(), -np.full(window, np.inf), np.zeros(window))
    )
    constraints.append(
        LinearConstraint(
            ge_m.tocsr(),
            -np.full(window, np.inf),
            np.full(window, grid_limit_kw),
        )
    )

    # 4. Battery non-simultaneity: BC <= (1 - BS) * bc_hi, BD <= BS * bd_hi
    if battery.has_storage:
        bc_m = lil_matrix((window, n_vars), dtype=float)
        bd_m = lil_matrix((window, n_vars), dtype=float)
        for k in range(window):
            base = stride * k
            bc_m[k, base + 2] = 1.0
            bc_m[k, base + 5] = bc_hi
            bd_m[k, base + 3] = 1.0
            bd_m[k, base + 5] = -bd_hi
        constraints.append(
            LinearConstraint(
                bc_m.tocsr(),
                -np.full(window, np.inf),
                np.full(window, bc_hi),
            )
        )
        constraints.append(
            LinearConstraint(bd_m.tocsr(), -np.full(window, np.inf), np.zeros(window))
        )

    result: OptimizeResult = milp(
        c=c,
        integrality=integrality,
        bounds=Bounds(lower, upper),
        constraints=constraints,
        options={"time_limit": time_limit_s, "mip_rel_gap": 1e-6},
    )
    if result.x is None:
        return None

    x = np.asarray(result.x, dtype=float)
    gi_vals: list[float] = []
    ge_vals: list[float] = []
    bc_vals: list[float] = []
    bd_vals: list[float] = []
    soc_vals: list[float] = []
    unserved_vals: list[float] = []
    curtail_vals: list[float] = []

    for k in range(window):
        base = stride * k
        gi_vals.append(_snap_zero(float(x[base + 0])))
        ge_vals.append(_snap_zero(float(x[base + 1])))
        bc_vals.append(_snap_zero(float(x[base + 2])))
        bd_vals.append(_snap_zero(float(x[base + 3])))
        soc_vals.append(_snap_zero(float(x[base + 4])))
        if allow_slacks:
            unserved_vals.append(_snap_zero(float(x[base + 7])))
            curtail_vals.append(_snap_zero(float(x[base + 8])))
        else:
            unserved_vals.append(0.0)
            curtail_vals.append(0.0)

    return _WindowSolution(
        grid_import=tuple(gi_vals),
        grid_export=tuple(ge_vals),
        battery_charge=tuple(bc_vals),
        battery_discharge=tuple(bd_vals),
        soc_kwh=tuple(soc_vals),
        curtailment=tuple(curtail_vals),
        unserved=tuple(unserved_vals),
        used_milp=True,
        used_relaxation=allow_slacks,
    )


def _solve_window(
    demand: tuple[float, ...],
    pv: tuple[float, ...],
    import_prices: tuple[float, ...],
    export_prices: tuple[float, ...],
    battery: _BatteryParams,
    current_soc_kwh: float,
    grid_limit_kw: float,
    dt_hours: float,
    time_limit_s: float,
) -> _WindowSolution:
    if _lp_guarantees_non_simultaneity(import_prices, export_prices, battery):
        lp_sol = _solve_window_lp(
            demand,
            pv,
            import_prices,
            export_prices,
            battery,
            current_soc_kwh,
            grid_limit_kw,
            dt_hours,
            time_limit_s,
        )
        if lp_sol is not None:
            return lp_sol

    milp_sol = _solve_window_milp(
        demand,
        pv,
        import_prices,
        export_prices,
        battery,
        current_soc_kwh,
        grid_limit_kw,
        dt_hours,
        time_limit_s,
        allow_slacks=False,
    )
    if milp_sol is not None:
        return milp_sol

    relaxed = _solve_window_milp(
        demand,
        pv,
        import_prices,
        export_prices,
        battery,
        current_soc_kwh,
        grid_limit_kw,
        dt_hours,
        time_limit_s,
        allow_slacks=True,
    )
    if relaxed is None:
        raise RuntimeError("MPC window optimisation failed even with slack relaxation")
    return relaxed


def _build_kpis(
    demand: tuple[float, ...],
    pv: tuple[float, ...],
    grid_import: list[float],
    grid_export: list[float],
    battery_charge: list[float],
    battery_discharge: list[float],
    curtailed: list[float],
    import_prices: tuple[float, ...],
    export_prices: tuple[float, ...],
    carbon_values: tuple[float, ...],
    battery: _BatteryParams,
    dt_hours: float,
) -> dict[str, float]:
    total_import = math.fsum(grid_import) * dt_hours
    total_export = math.fsum(grid_export) * dt_hours
    total_pv = math.fsum(pv) * dt_hours
    total_demand = math.fsum(demand) * dt_hours
    total_curtailed = math.fsum(curtailed) * dt_hours
    total_cost = math.fsum(
        (imp * imp_p - exp * exp_p) * dt_hours
        for imp, exp, imp_p, exp_p in zip(
            grid_import, grid_export, import_prices, export_prices, strict=True
        )
    )
    co2 = math.fsum(
        imp * c_val * dt_hours
        for imp, c_val in zip(grid_import, carbon_values, strict=True)
    )
    throughput = (
        math.fsum(
            bc + bd for bc, bd in zip(battery_charge, battery_discharge, strict=True)
        )
        * dt_hours
    )
    onsite_pv_used = max(0.0, total_pv - total_export - total_curtailed)
    peak_import = max(grid_import, default=0.0)
    no_storage_peak = max(
        (max(0.0, d - p) for d, p in zip(demand, pv, strict=True)),
        default=0.0,
    )
    peak_reduction = (
        (no_storage_peak - peak_import) / no_storage_peak * 100.0
        if no_storage_peak > 0.0
        else 0.0
    )
    bess_cycles = (
        throughput / (2.0 * battery.capacity_kwh) if battery.capacity_kwh > 0.0 else 0.0
    )
    bess_utilisation = (
        min(100.0, throughput / battery.capacity_kwh * 100.0)
        if battery.capacity_kwh > 0.0
        else 0.0
    )

    return KPIs(
        total_cost_eur=total_cost,
        peak_import_kw=peak_import,
        grid_import_kwh=total_import,
        grid_export_kwh=total_export,
        pv_generation_kwh=total_pv,
        pv_curtailed_kwh=total_curtailed,
        self_consumption_pct=(
            min(100.0, max(0.0, onsite_pv_used / total_pv * 100.0))
            if total_pv > 0.0
            else 0.0
        ),
        self_sufficiency_pct=(
            min(100.0, max(0.0, onsite_pv_used / total_demand * 100.0))
            if total_demand > 0.0
            else 0.0
        ),
        bess_cycles=bess_cycles,
        bess_utilisation_pct=bess_utilisation,
        co2_kg=co2,
        co2_reduction_kg=0.0,
        peak_reduction_pct=peak_reduction,
    ).model_dump()


class MPCDispatch(OptimizationAlgorithm):
    """Receding-horizon Model Predictive Control dispatch.

    Solves a finite-horizon tariff-cost dispatch problem over a
    ``prediction_horizon``-step lookahead at each ``control_step`` interval,
    applies the first ``control_step`` actions, updates the battery SoC, and
    re-optimises across the full scenario horizon.

    Parameters
    ----------
    prediction_horizon:
        Lookahead window length in dispatch steps (default 12).
    control_step:
        Number of steps applied before re-solving (default 1).
    solver:
        Solver label stored in solution metadata.
    prediction_window:
        Backward-compatible keyword alias for ``prediction_horizon``.
    time_limit_s:
        Per-window solver wall-clock budget in seconds.
    """

    def __init__(
        self,
        prediction_horizon: int | None = None,
        control_step: int = _DEFAULT_CONTROL_STEP,
        solver: str = "scipy-highs",
        *,
        prediction_window: int | None = None,
        time_limit_s: float = 30.0,
    ) -> None:
        if not _SCIPY_AVAILABLE:
            raise ImportError(
                "MPCDispatch requires scipy. Install it with: "
                "pip install ezcross-engine[mpc]"
            )
        if (
            prediction_horizon is not None
            and prediction_window is not None
            and prediction_horizon != prediction_window
        ):
            raise ValueError(
                "Conflicting prediction_horizon and prediction_window values: "
                f"{prediction_horizon} != {prediction_window}"
            )
        resolved_horizon = (
            prediction_horizon
            if prediction_horizon is not None
            else (
                prediction_window
                if prediction_window is not None
                else _DEFAULT_PREDICTION_HORIZON
            )
        )
        if isinstance(resolved_horizon, bool) or not isinstance(resolved_horizon, int):
            raise ValueError(
                f"prediction_horizon must be an int >= 1, got {resolved_horizon!r}"
            )
        if resolved_horizon < 1:
            raise ValueError(f"prediction_horizon must be >= 1, got {resolved_horizon}")
        if isinstance(control_step, bool) or not isinstance(control_step, int):
            raise ValueError(f"control_step must be an int >= 1, got {control_step!r}")
        if control_step < 1:
            raise ValueError(f"control_step must be >= 1, got {control_step}")
        if control_step > resolved_horizon:
            raise ValueError(
                f"control_step ({control_step}) must be <= "
                f"prediction_horizon ({resolved_horizon})"
            )
        validated_limit = _require_finite("time_limit_s", time_limit_s)
        if validated_limit <= 0.0:
            raise ValueError(f"time_limit_s must be > 0, got {validated_limit}")

        self._prediction_horizon = resolved_horizon
        self._prediction_window = resolved_horizon
        self._control_step = control_step
        self._solver = solver
        self._time_limit_s = validated_limit

    @property
    def name(self) -> str:
        return "mpc"

    @property
    def prediction_horizon(self) -> int:
        return self._prediction_horizon

    @property
    def control_step(self) -> int:
        return self._control_step

    def solve(
        self,
        district: District | Scenario,
        forecast: ForecastBundle | None = None,
    ) -> Solution:
        """Run receding-horizon MPC over the scenario horizon."""
        t0 = time.perf_counter()
        scenario = _coerce_scenario(district, forecast)
        sliced = scenario.slice_forecasts()

        grid_limit_kw = _require_finite(
            "district.grid_limit_kw", scenario.district.grid_limit_kw
        )
        if grid_limit_kw <= 0.0:
            raise ValueError(f"district.grid_limit_kw must be > 0, got {grid_limit_kw}")

        dt_hours = _require_finite(
            "cadence_minutes", sliced.demand.cadence_minutes / 60.0
        )
        if dt_hours <= 0.0:
            raise ValueError(f"dt_hours must be > 0, got {dt_hours}")

        demand = _validate_series("demand", sliced.demand.values, non_negative=True)
        pv = _validate_series("pv", sliced.pv.values, non_negative=True)
        total_steps = len(demand)
        if len(pv) != total_steps:
            raise ValueError(
                f"PV length ({len(pv)}) does not match demand length ({total_steps})"
            )

        import_prices = _validate_series(
            "price",
            sliced.price.values
            if sliced.price is not None
            else tuple(0.1 for _ in range(total_steps)),
        )
        export_prices = _validate_series(
            "pricing_export",
            sliced.pricing_export.values
            if sliced.pricing_export is not None
            else tuple(0.05 for _ in range(total_steps)),
        )
        carbon_values = _validate_series(
            "carbon",
            sliced.carbon.values
            if sliced.carbon is not None
            else tuple(0.0 for _ in range(total_steps)),
            non_negative=True,
        )
        battery = _extract_battery(scenario)

        grid_import: list[float] = []
        grid_export: list[float] = []
        battery_charge: list[float] = []
        battery_discharge: list[float] = []
        soc_values: list[float] = []
        curtailed: list[float] = []
        unserved: list[float] = []

        current_soc = battery.initial_soc_kwh
        windows_solved = 0
        milp_windows = 0
        relaxed_windows = 0

        step = 0
        while step < total_steps:
            end = min(step + self._prediction_horizon, total_steps)
            window_sol = _solve_window(
                demand=demand[step:end],
                pv=pv[step:end],
                import_prices=import_prices[step:end],
                export_prices=export_prices[step:end],
                battery=battery,
                current_soc_kwh=current_soc,
                grid_limit_kw=grid_limit_kw,
                dt_hours=dt_hours,
                time_limit_s=self._time_limit_s,
            )
            windows_solved += 1
            if window_sol.used_milp:
                milp_windows += 1
            if window_sol.used_relaxation:
                relaxed_windows += 1

            accept = min(self._control_step, end - step)
            for k in range(accept):
                bc_k = window_sol.battery_charge[k]
                bd_k = window_sol.battery_discharge[k]
                gi_k = window_sol.grid_import[k]
                ge_k = window_sol.grid_export[k]
                curt_k = window_sol.curtailment[k]
                uns_k = window_sol.unserved[k]

                if battery.has_storage:
                    next_soc = (
                        current_soc
                        + bc_k * dt_hours * battery.charge_efficiency
                        - bd_k * dt_hours / battery.discharge_efficiency
                    )
                    if next_soc < battery.soc_min_kwh:
                        next_soc = battery.soc_min_kwh
                    elif next_soc > battery.soc_max_kwh:
                        next_soc = battery.soc_max_kwh
                    current_soc = next_soc
                else:
                    current_soc = 0.0

                grid_import.append(gi_k)
                grid_export.append(ge_k)
                battery_charge.append(bc_k)
                battery_discharge.append(bd_k)
                soc_values.append(current_soc)
                curtailed.append(curt_k)
                unserved.append(uns_k)

            step += accept

        solve_time = round(time.perf_counter() - t0, 6)
        unserved_kwh = math.fsum(unserved) * dt_hours
        unserved_steps = sum(1 for value in unserved if value > _UNSERVED_TOL_KW)
        curtailed_kwh = math.fsum(curtailed) * dt_hours

        if unserved_steps > 0:
            status = OptimisationStatus.INFEASIBLE
        elif relaxed_windows > 0:
            status = OptimisationStatus.FEASIBLE
        else:
            status = OptimisationStatus.OPTIMAL

        soc_fraction = (
            [val / battery.capacity_kwh for val in soc_values]
            if battery.capacity_kwh > 0.0
            else [0.0] * total_steps
        )

        sequences = xr.Dataset(
            data_vars={
                "demand_kw": ("time", list(demand)),
                "pv_kw": ("time", list(pv)),
                "battery_charge_kw": ("time", battery_charge),
                "battery_discharge_kw": ("time", battery_discharge),
                "soc_kwh": ("time", soc_values),
                "soc_fraction": ("time", soc_fraction),
                "grid_import_kw": ("time", grid_import),
                "grid_export_kw": ("time", grid_export),
                "curtailment_kw": ("time", curtailed),
                "unserved_kw": ("time", unserved),
            },
            coords={"time": list(sliced.demand.timestamps)},
        )

        scalars = _build_kpis(
            demand=demand,
            pv=pv,
            grid_import=grid_import,
            grid_export=grid_export,
            battery_charge=battery_charge,
            battery_discharge=battery_discharge,
            curtailed=curtailed,
            import_prices=import_prices,
            export_prices=export_prices,
            carbon_values=carbon_values,
            battery=battery,
            dt_hours=dt_hours,
        )

        return Solution(
            status=status,
            sequences=sequences,
            scalars=scalars,
            metadata=AlgorithmMetadata(
                name=self.name,
                description=(
                    f"Receding-horizon MPC: {self._prediction_horizon}-step "
                    f"lookahead, {self._control_step}-step control interval."
                ),
                solver=self._solver,
                supports_multi_building=False,
                supports_rl_step=True,
                requires_extras=("mpc",),
                extra_info={
                    "solve_time_s": solve_time,
                    "prediction_horizon": self._prediction_horizon,
                    "prediction_window": self._prediction_horizon,
                    "control_step": self._control_step,
                    "windows_solved": windows_solved,
                    "milp_windows": milp_windows,
                    "relaxed_windows": relaxed_windows,
                    "unserved_energy_kwh": unserved_kwh,
                    "unserved_steps": unserved_steps,
                    "peak_unserved_kw": max(unserved, default=0.0),
                    "curtailed_energy_kwh": curtailed_kwh,
                },
            ),
        )

    def metadata(self) -> AlgorithmMetadata:
        return AlgorithmMetadata(
            name=self.name,
            description=(
                f"Receding-horizon MPC: {self._prediction_horizon}-step "
                f"lookahead, {self._control_step}-step control interval."
            ),
            solver=self._solver,
            supports_multi_building=False,
            supports_rl_step=True,
            requires_extras=("mpc",),
            extra_info={
                "prediction_horizon": self._prediction_horizon,
                "prediction_window": self._prediction_horizon,
                "control_step": self._control_step,
            },
        )
