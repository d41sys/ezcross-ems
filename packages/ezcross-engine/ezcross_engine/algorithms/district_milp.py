"""District-level (LEC) MILP dispatch — mirrors TROEF_LEC_opt_model.py.

Coordinates ALL buildings in a District within a single mixed-integer linear
program, enforcing the shared MV/LV transformer limit and per-house BESS
physics. This is the multi-building analogue of ``milp.py`` (single building).

Reference: TROEF_DT_Platform/python/lec/TROEF_LEC_opt_model.py

Decision variables (per house i, per hour t)
--------------------------------------------
* ``alpha[i,t]`` PV-use factor in [0,1]  (1 = use all PV, <1 = curtail)
* ``beta[i,t]``  demand-serve factor in [0,1] (1 = serve all demand)
* ``PH[i,t]``    power at house point of common connection (import +, export -)
* ``Pess_ch/dis[i,t]`` BESS charge/discharge power (kW), with binary ``mu_Pess``
* ``SoC[i,t]``   state of charge (fraction)
Per hour (shared transformer)
* ``PS_imp[t]`` / ``PS_exp[t]`` transformer import/export, binary ``mu_PS``

Objective
---------
minimise  Σ_t dT·price[t]·(PS_imp[t] − ε·PS_exp[t])
          + Σ_{i,t} (w_pv·(1−alpha) + w_dr·(1−beta))

Falls back to per-building rule-based dispatch when Pyomo or a MIP solver is
unavailable, returning ``status="fallback"`` so the engine never crashes.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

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
    from ezcross_engine.data import ForecastBundle
    from ezcross_engine.district import District

# PV-curtailment and demand-response penalty weights (mirror TROEF: 100 / 1000)
_W_PV_CURTAIL = 100.0
_W_DEMAND_RESPONSE = 1000.0
# Tiny export weight so the solver prefers self-consumption over export churn.
_EXPORT_EPS = 1e-6
# Solver preference order (first available wins).
_SOLVER_ORDER = ("gurobi", "appsi_highs", "highs", "cbc", "glpk")


@dataclass(frozen=True, slots=True)
class _HouseInputs:
    """Per-building parameters extracted for the district MILP."""

    name: str
    demand: tuple[float, ...]  # kW per hour
    pv: tuple[float, ...]  # kW per hour (pre-curtailment)
    ph_limit_kw: float  # |PH[i,t]| connection limit
    # BESS (zero-capacity => no storage at this house)
    capacity_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    soc_min: float  # fraction
    soc_max: float  # fraction
    soc_initial: float  # fraction
    charge_efficiency: float
    discharge_efficiency: float
    ramp_kw: float | None
    cycle_budget: float | None  # equivalent full cycles over horizon

    @property
    def has_storage(self) -> bool:
        return self.capacity_kwh > 0.0 and (
            self.max_charge_kw > 0.0 or self.max_discharge_kw > 0.0
        )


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


def _building_pv_demand(
    building: Any,  # ezcross_engine.building.Building
    fallback_demand: tuple[float, ...],
    fallback_pv: tuple[float, ...],
    offset: int,
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Return (demand_kw, pv_kw) for a building.

    Prefer the building's own attached profiles; fall back to the district-level
    forecast split evenly is NOT done here — callers pass per-building or shared
    series explicitly.
    """
    profile = getattr(building, "energy_profile", None)
    demand = (
        tuple(float(v) for v in profile.values[offset:])
        if profile is not None and profile.values[offset:]
        else fallback_demand
    )
    pv_gen = getattr(building, "pv_generation", None)
    pv = (
        tuple(float(v) for v in pv_gen.values[offset:])
        if pv_gen is not None and pv_gen.values[offset:]
        else fallback_pv
    )
    return demand, pv


def _house_inputs(
    scenario: Scenario, horizon: int, dt_hours: float
) -> list[_HouseInputs]:
    """Build per-house inputs from the district's buildings.

    When a building lacks its own profile, the shared district forecast is used
    and split evenly across buildings (so a single-forecast District still
    solves sensibly).
    """
    sliced = scenario.slice_forecasts()
    shared_demand = tuple(float(v) for v in sliced.demand.values)
    shared_pv = tuple(float(v) for v in sliced.pv.values)
    buildings = scenario.district.buildings
    n = max(1, len(buildings))

    # Even split of shared series when buildings have no own profile.
    even_demand = tuple(v / n for v in shared_demand)
    even_pv = tuple(v / n for v in shared_pv)

    houses: list[_HouseInputs] = []
    for building in buildings:
        demand, pv = _building_pv_demand(
            building, even_demand, even_pv, scenario.start_offset_hours
        )
        demand = _fit_length(demand, horizon)
        pv = _fit_length(pv, horizon)

        battery = getattr(building, "battery", None)
        ph_limit = float(
            getattr(building, "grid_connection_kw", 0.0)
            or scenario.district.grid_limit_kw
        )
        if battery is None:
            houses.append(
                _HouseInputs(
                    name=getattr(building, "name", "building"),
                    demand=demand,
                    pv=pv,
                    ph_limit_kw=ph_limit,
                    capacity_kwh=0.0,
                    max_charge_kw=0.0,
                    max_discharge_kw=0.0,
                    soc_min=0.0,
                    soc_max=0.0,
                    soc_initial=0.0,
                    charge_efficiency=1.0,
                    discharge_efficiency=1.0,
                    ramp_kw=None,
                    cycle_budget=None,
                )
            )
            continue

        cycle_budget = (
            float(battery.max_cycles_per_day) * horizon * dt_hours / 24.0
            if getattr(battery, "max_cycles_per_day", None)
            else None
        )
        houses.append(
            _HouseInputs(
                name=getattr(building, "name", "building"),
                demand=demand,
                pv=pv,
                ph_limit_kw=ph_limit,
                capacity_kwh=float(battery.capacity_kwh),
                max_charge_kw=float(battery.max_charge_kw),
                max_discharge_kw=float(battery.max_discharge_kw),
                soc_min=float(battery.soc_min),
                soc_max=float(battery.soc_max),
                soc_initial=float(battery.soc_initial),
                charge_efficiency=float(battery.charge_efficiency),
                discharge_efficiency=float(battery.discharge_efficiency),
                ramp_kw=(
                    float(battery.ramp_kw_per_hour)
                    if getattr(battery, "ramp_kw_per_hour", None) is not None
                    else None
                ),
                cycle_budget=cycle_budget,
            )
        )
    return houses


def _fit_length(values: tuple[float, ...], horizon: int) -> tuple[float, ...]:
    """Pad (with last value) or truncate a series to exactly ``horizon``."""
    if len(values) == horizon:
        return values
    if len(values) > horizon:
        return values[:horizon]
    pad = values[-1] if values else 0.0
    return values + tuple(pad for _ in range(horizon - len(values)))


try:
    from pyomo.environ import (
        ConcreteModel,
        Set,
        Param,
        Var,
        Objective,
        Constraint,
        Binary,
        NonNegativeReals,
        Reals,
        minimize,
        SolverFactory,
        value,
    )

    _PYOMO_AVAILABLE = True
except ImportError:
    _PYOMO_AVAILABLE = False


def _build_model(
    houses: list[_HouseInputs],
    price: tuple[float, ...],
    export_price: tuple[float, ...],
    ps_limit_kw: float,
    dt_hours: float,
    horizon: int,
) -> Any:  # ConcreteModel
    """Build the district MILP in Pyomo mirroring TROEF_LEC_opt_model.py structure."""
    if not _PYOMO_AVAILABLE:
        raise ImportError("Pyomo unavailable — fallback triggered earlier")

    model = ConcreteModel()

    # ── Sets ──────────────────────────────────────────────────────────────────
    model.Time = Set(initialize=range(1, horizon + 1), ordered=True)
    model.Houses = Set(initialize=range(len(houses)), ordered=True)

    # ── Parameters ────────────────────────────────────────────────────────────
    # Per house
    pv_dict = {
        (i, t): houses[i].pv[t - 1] for i in model.Houses for t in model.Time
    }
    pd_dict = {
        (i, t): houses[i].demand[t - 1] for i in model.Houses for t in model.Time
    }
    model.PV = Param(model.Houses, model.Time, initialize=pv_dict, mutable=False)
    model.PD = Param(model.Houses, model.Time, initialize=pd_dict, mutable=False)
    model.PH_limit = Param(
        model.Houses,
        initialize={i: houses[i].ph_limit_kw for i in model.Houses},
        mutable=False,
    )
    model.SoC_ini = Param(
        model.Houses,
        initialize={i: houses[i].soc_initial for i in model.Houses},
        mutable=False,
    )
    model.SoC_max = Param(
        model.Houses,
        initialize={i: houses[i].soc_max for i in model.Houses},
        mutable=False,
    )
    model.SoC_min = Param(
        model.Houses,
        initialize={i: houses[i].soc_min for i in model.Houses},
        mutable=False,
    )
    model.Pch_limit = Param(
        model.Houses,
        initialize={i: houses[i].max_charge_kw for i in model.Houses},
        mutable=False,
    )
    model.Pdis_limit = Param(
        model.Houses,
        initialize={i: houses[i].max_discharge_kw for i in model.Houses},
        mutable=False,
    )
    model.EC = Param(
        model.Houses,
        initialize={i: max(houses[i].capacity_kwh, 1e-6) for i in model.Houses},
        mutable=False,
    )
    model.eff_ch = Param(
        model.Houses,
        initialize={i: houses[i].charge_efficiency for i in model.Houses},
        mutable=False,
    )
    model.eff_dis = Param(
        model.Houses,
        initialize={i: houses[i].discharge_efficiency for i in model.Houses},
        mutable=False,
    )
    # Shared (transformer level)
    model.PS_limit = ps_limit_kw
    model.dT = Param(
        model.Time, initialize={t: dt_hours for t in model.Time}, mutable=False
    )
    model.price = Param(
        model.Time, initialize={t: price[t - 1] for t in model.Time}, mutable=False
    )

    # ── Decision Variables ────────────────────────────────────────────────────
    # PV curtailment / demand response
    model.alpha = Var(model.Houses, model.Time, within=NonNegativeReals, bounds=(0, 1))
    model.beta = Var(model.Houses, model.Time, within=NonNegativeReals, bounds=(0, 1))
    # House power exchange
    model.PH = Var(model.Houses, model.Time, within=Reals, initialize=0)
    # Transformer import/export (shared across LEC)
    model.PS_imp = Var(model.Time, within=NonNegativeReals, bounds=(0, ps_limit_kw))
    model.PS_exp = Var(model.Time, within=NonNegativeReals, bounds=(0, ps_limit_kw))
    model.mu_PS = Var(model.Time, within=Binary)
    # BESS
    model.SoC = Var(model.Houses, model.Time, within=NonNegativeReals)
    model.Pess_ch = Var(model.Houses, model.Time, within=NonNegativeReals)
    model.Pess_dis = Var(model.Houses, model.Time, within=NonNegativeReals)
    model.mu_Pess = Var(model.Houses, model.Time, within=Binary)

    # ── Objective ─────────────────────────────────────────────────────────────
    def obj_rule(m):
        cost = sum(
            m.dT[t] * m.price[t] * (m.PS_imp[t] - _EXPORT_EPS * m.PS_exp[t])
            for t in m.Time
        )
        penalty = sum(
            _W_PV_CURTAIL * (1 - m.alpha[i, t]) + _W_DEMAND_RESPONSE * (1 - m.beta[i, t])
            for i in m.Houses
            for t in m.Time
        )
        return cost + penalty

    model.obj = Objective(rule=obj_rule, sense=minimize)

    # ── Network Constraints ───────────────────────────────────────────────────
    # PV curtailment bounds (alpha ∈ [0,1] already enforced by Var bounds)
    # Demand response bounds (beta ∈ [0,1] already enforced by Var bounds)

    # House power balance: PH = -alpha*PV + beta*PD + (Pess_ch - Pess_dis)
    def ph_balance_rule(m, i, t):
        return m.PH[i, t] == -m.alpha[i, t] * m.PV[i, t] + m.beta[i, t] * m.PD[i, t] + (
            m.Pess_ch[i, t] - m.Pess_dis[i, t]
        )

    model.P_house_balance = Constraint(model.Houses, model.Time, rule=ph_balance_rule)

    # Transformer balance (LEC coordination): PS_imp - PS_exp = Σ PH
    def ps_balance_rule(m, t):
        return m.PS_imp[t] - m.PS_exp[t] == sum(m.PH[i, t] for i in m.Houses)

    model.PS_balance = Constraint(model.Time, rule=ps_balance_rule)

    # House limit: |PH| ≤ PH_limit
    def ph_limit_rule(m, i, t):
        return (-m.PH_limit[i], m.PH[i, t], m.PH_limit[i])

    model.P_house_limit = Constraint(model.Houses, model.Time, rule=ph_limit_rule)

    # Transformer import limit (binary anti-simultaneity)
    def ps_imp_limit_rule(m, t):
        return m.PS_imp[t] <= m.mu_PS[t] * m.PS_limit

    model.PS_imp_limit = Constraint(model.Time, rule=ps_imp_limit_rule)

    # Transformer export limit (binary anti-simultaneity)
    def ps_exp_limit_rule(m, t):
        return m.PS_exp[t] <= (1 - m.mu_PS[t]) * m.PS_limit

    model.PS_exp_limit = Constraint(model.Time, rule=ps_exp_limit_rule)

    # ── BESS Constraints ──────────────────────────────────────────────────────
    # SoC dynamics
    def soc_dynamics_rule(m, i, t):
        if t == 1:
            return m.SoC[i, t] == m.SoC_ini[i] + m.dT[t] / m.EC[i] * (
                m.Pess_ch[i, t] * m.eff_ch[i] - m.Pess_dis[i, t] / m.eff_dis[i]
            )
        else:
            prev_t = t - 1
            return m.SoC[i, t] == m.SoC[i, prev_t] + m.dT[t] / m.EC[i] * (
                m.Pess_ch[i, t] * m.eff_ch[i] - m.Pess_dis[i, t] / m.eff_dis[i]
            )

    model.SoC_dynamics = Constraint(model.Houses, model.Time, rule=soc_dynamics_rule)

    # Terminal SoC = initial (cyclic)
    def soc_end_rule(m, i, t):
        if t == horizon:
            return m.SoC[i, t] == m.SoC_ini[i]
        else:
            return Constraint.Skip

    model.SoC_end = Constraint(model.Houses, model.Time, rule=soc_end_rule)

    # SoC bounds
    def soc_limit_rule(m, i, t):
        return (m.SoC_min[i], m.SoC[i, t], m.SoC_max[i])

    model.SoC_limit = Constraint(model.Houses, model.Time, rule=soc_limit_rule)

    # Charge limit (binary anti-simultaneity)
    def pess_ch_limit_rule(m, i, t):
        return m.Pess_ch[i, t] <= m.mu_Pess[i, t] * m.Pch_limit[i]

    model.Pess_ch_limit = Constraint(model.Houses, model.Time, rule=pess_ch_limit_rule)

    # Discharge limit (binary anti-simultaneity)
    def pess_dis_limit_rule(m, i, t):
        return m.Pess_dis[i, t] <= (1 - m.mu_Pess[i, t]) * m.Pdis_limit[i]

    model.Pess_dis_limit = Constraint(
        model.Houses, model.Time, rule=pess_dis_limit_rule
    )

    # Ramp limits (optional; kW/h scaled to the step length)
    def pess_ch_ramp_rule(m, i, t):
        ramp = houses[i].ramp_kw
        if ramp is None or t == 1:
            return Constraint.Skip
        step = ramp * dt_hours
        return (-step, m.Pess_ch[i, t] - m.Pess_ch[i, t - 1], step)

    model.Pess_ch_ramp = Constraint(model.Houses, model.Time, rule=pess_ch_ramp_rule)

    def pess_dis_ramp_rule(m, i, t):
        ramp = houses[i].ramp_kw
        if ramp is None or t == 1:
            return Constraint.Skip
        step = ramp * dt_hours
        return (-step, m.Pess_dis[i, t] - m.Pess_dis[i, t - 1], step)

    model.Pess_dis_ramp = Constraint(model.Houses, model.Time, rule=pess_dis_ramp_rule)

    # Lifecycle constraint (optional, only if cycle_budget specified)
    def bess_lifecycle_rule(m, i, t):
        house = houses[i]
        if house.cycle_budget is None or house.capacity_kwh == 0:
            return Constraint.Skip
        return (
            sum((m.Pess_ch[i, tt] + m.Pess_dis[i, tt]) * m.dT[tt] for tt in m.Time)
            / (2.0 * m.EC[i])
            <= house.cycle_budget
        )

    model.BESS_lifecycle = Constraint(model.Houses, model.Time, rule=bess_lifecycle_rule)

    return model


def _find_solver() -> tuple[str, Any] | None:
    """Return (solver_name, solver_factory) for the first available solver."""
    if not _PYOMO_AVAILABLE:
        return None
    for name in _SOLVER_ORDER:
        try:
            factory = SolverFactory(name)
            if factory.available():
                return (name, factory)
        except Exception:
            continue
    return None


def _extract_solution(
    model: Any,
    houses: list[_HouseInputs],
    price: tuple[float, ...],
    export_price: tuple[float, ...],
    dt_hours: float,
    horizon: int,
) -> dict[str, np.ndarray]:
    """Extract arrays from solved Pyomo model (per-building sequences)."""
    n = len(houses)
    # Aggregate district-level sequences
    ps_imp = np.array([value(model.PS_imp[t]) for t in model.Time], dtype=float)
    ps_exp = np.array([value(model.PS_exp[t]) for t in model.Time], dtype=float)

    # Per-building arrays (stacked)
    demand = np.zeros((n, horizon), dtype=float)
    pv_available = np.zeros((n, horizon), dtype=float)
    pv_used = np.zeros((n, horizon), dtype=float)
    alpha_vals = np.zeros((n, horizon), dtype=float)
    beta_vals = np.zeros((n, horizon), dtype=float)
    ph_vals = np.zeros((n, horizon), dtype=float)
    bess_ch = np.zeros((n, horizon), dtype=float)
    bess_dis = np.zeros((n, horizon), dtype=float)
    soc = np.zeros((n, horizon), dtype=float)

    for i in model.Houses:
        for t in model.Time:
            idx = t - 1
            demand[i, idx] = houses[i].demand[idx]
            pv_available[i, idx] = houses[i].pv[idx]
            alpha_vals[i, idx] = value(model.alpha[i, t])
            beta_vals[i, idx] = value(model.beta[i, t])
            ph_vals[i, idx] = value(model.PH[i, t])
            bess_ch[i, idx] = value(model.Pess_ch[i, t])
            bess_dis[i, idx] = value(model.Pess_dis[i, t])
            soc[i, idx] = value(model.SoC[i, t])
            pv_used[i, idx] = alpha_vals[i, idx] * pv_available[i, idx]

    # Aggregate for district-level KPIs
    total_demand = demand.sum(axis=0)
    total_pv_available = pv_available.sum(axis=0)
    total_pv_used = pv_used.sum(axis=0)
    total_bess_ch = bess_ch.sum(axis=0)
    total_bess_dis = bess_dis.sum(axis=0)

    # Grid import/export per building (for individual dispatch if needed)
    # For now, return aggregates; per-building dispatch = PH
    return {
        "ps_imp": ps_imp,
        "ps_exp": ps_exp,
        "demand": total_demand,
        "pv_available": total_pv_available,
        "pv_used": total_pv_used,
        "pv_curtailed": total_pv_available - total_pv_used,
        "battery_charge_kw": total_bess_ch,
        "battery_discharge_kw": total_bess_dis,
        "soc_kwh": (
            soc * np.array([houses[i].capacity_kwh for i in range(n)])[:, None]
        ).sum(axis=0),
        "grid_import_kw": ps_imp,
        "grid_export_kw": ps_exp,
        # Per-building detail (optional; for multi-building dispatch breakdown)
        "per_building": {
            "PH": ph_vals,
            "bess_ch": bess_ch,
            "bess_dis": bess_dis,
            "soc_fraction": soc,
            "alpha": alpha_vals,
            "beta": beta_vals,
        },
    }


def _compute_kpis(
    solution_arrays: dict[str, np.ndarray],
    houses: list[_HouseInputs],
    price: tuple[float, ...],
    export_price: tuple[float, ...],
    dt_hours: float,
) -> dict[str, float]:
    """Compute KPIs from solution arrays."""
    grid_import = solution_arrays["grid_import_kw"]
    grid_export = solution_arrays["grid_export_kw"]
    demand = solution_arrays["demand"]
    pv_available = solution_arrays["pv_available"]
    pv_used = solution_arrays["pv_used"]
    pv_curtailed = solution_arrays["pv_curtailed"]
    bess_ch = solution_arrays["battery_charge_kw"]
    bess_dis = solution_arrays["battery_discharge_kw"]

    price_arr = np.asarray(price)
    export_arr = np.asarray(export_price)

    total_import_kwh = float(grid_import.sum() * dt_hours)
    total_export_kwh = float(grid_export.sum() * dt_hours)
    total_pv_kwh = float(pv_available.sum() * dt_hours)
    total_pv_used_kwh = float(pv_used.sum() * dt_hours)
    total_pv_curtailed_kwh = float(pv_curtailed.sum() * dt_hours)
    total_demand_kwh = float(demand.sum() * dt_hours)
    cost = float(((grid_import * price_arr) - (grid_export * export_arr)).sum() * dt_hours)
    peak_import = float(grid_import.max(initial=0.0))

    # Self-consumption / self-sufficiency
    onsite_pv_used = max(0.0, total_pv_used_kwh - total_export_kwh)
    sc_pct = (
        min(100.0, onsite_pv_used / total_pv_kwh * 100.0) if total_pv_kwh > 0 else 0.0
    )
    ss_pct = (
        min(100.0, onsite_pv_used / total_demand_kwh * 100.0)
        if total_demand_kwh > 0
        else 0.0
    )

    # BESS cycles (aggregate across all houses)
    total_capacity_kwh = sum(h.capacity_kwh for h in houses)
    throughput_kwh = float((bess_ch.sum() + bess_dis.sum()) * dt_hours)
    bess_cycles = (
        throughput_kwh / (2.0 * total_capacity_kwh) if total_capacity_kwh > 0 else 0.0
    )
    bess_util = (
        min(100.0, throughput_kwh / total_capacity_kwh * 100.0)
        if total_capacity_kwh > 0
        else 0.0
    )

    # Peak reduction (vs no-storage baseline)
    no_storage_peak = max(
        (max(0.0, d - p) for d, p in zip(demand, pv_used)), default=0.0
    )
    peak_reduction = (
        (no_storage_peak - peak_import) / no_storage_peak * 100.0
        if no_storage_peak > 0
        else 0.0
    )

    return {
        "total_cost_eur": cost,
        "peak_import_kw": peak_import,
        "grid_import_kwh": total_import_kwh,
        "grid_export_kwh": total_export_kwh,
        "pv_generation_kwh": total_pv_kwh,
        "pv_curtailed_kwh": total_pv_curtailed_kwh,
        "self_consumption_pct": sc_pct,
        "self_sufficiency_pct": ss_pct,
        "bess_cycles": bess_cycles,
        "bess_utilisation_pct": bess_util,
        "co2_kg": 0.0,
        "co2_reduction_kg": 0.0,
        "peak_reduction_pct": peak_reduction,
    }


class DistrictMILP(OptimizationAlgorithm):
    """LEC-level MILP coordinating all buildings under one transformer.

    Mirrors TROEF_LEC_opt_model.py: per-house BESS + curtailment/DR decisions,
    shared transformer import/export with binary anti-simultaneity, solved as a
    single MILP via Pyomo (Gurobi/HiGHS/CBC/GLPK).

    Falls back to the engine's rule-based dispatch (status="fallback") when
    Pyomo or a MIP solver is unavailable.
    """

    def __init__(self, time_limit_s: float = 120.0, mip_gap: float = 0.01) -> None:
        self._time_limit_s = time_limit_s
        self._mip_gap = mip_gap

    @property
    def name(self) -> str:
        return "district_milp"

    def solve(
        self,
        district: District | Scenario,
        forecast: ForecastBundle | None = None,
    ) -> Solution:
        scenario = _coerce_scenario(district, forecast)
        sliced = scenario.slice_forecasts()
        horizon = scenario.horizon_hours
        dt_hours = sliced.demand.cadence_minutes / 60.0

        price = tuple(
            float(v) for v in (sliced.price.values if sliced.price else [0.1] * horizon)
        )
        export_price = tuple(
            float(v)
            for v in (
                sliced.pricing_export.values
                if sliced.pricing_export
                else [0.05] * horizon
            )
        )
        price = _fit_length(price, horizon)
        export_price = _fit_length(export_price, horizon)

        if not _PYOMO_AVAILABLE or _find_solver() is None:
            return self._fallback(scenario, reason="pyomo/solver unavailable")

        houses = _house_inputs(scenario, horizon, dt_hours)
        transformer_limit = scenario.district.transformer_limit_kw
        ps_limit = float(
            scenario.district.grid_limit_kw
            if transformer_limit is None
            else transformer_limit
        )

        try:
            t0 = time.perf_counter()
            model = _build_model(
                houses, price, export_price, ps_limit, dt_hours, horizon
            )
            solver_info = _find_solver()
            assert solver_info is not None
            solver_name, solver = solver_info
            # Load only after checking termination: some solvers (appsi_highs)
            # raise when asked to load an infeasible result.
            results = solver.solve(model, tee=False, load_solutions=False)
            solve_time = round(time.perf_counter() - t0, 4)

            term = str(results.solver.termination_condition).lower()
            if "optimal" in term:
                status = OptimisationStatus.OPTIMAL
            elif term == "feasible":
                status = OptimisationStatus.FEASIBLE
            else:
                return self._fallback(
                    scenario, reason=f"solver termination: {term}"
                )
            model.solutions.load_from(results)

            arrays = _extract_solution(
                model, houses, price, export_price, dt_hours, horizon
            )
            scalars = _compute_kpis(arrays, houses, price, export_price, dt_hours)
            sequences = self._build_sequences(arrays, sliced.demand.timestamps)

            return Solution(
                status=status,
                sequences=sequences,
                scalars=scalars,
                metadata=AlgorithmMetadata(
                    name=self.name,
                    description=(
                        "LEC-level MILP coordinating all buildings under a shared "
                        "transformer (mirrors TROEF_LEC_opt_model)."
                    ),
                    solver=solver_name,
                    supports_multi_building=True,
                    supports_rl_step=False,
                    requires_extras=("milp",),
                    extra_info={
                        "solve_time_s": solve_time,
                        "n_buildings": len(houses),
                        "transformer_limit_kw": ps_limit,
                        "termination": term,
                    },
                ),
            )
        except Exception as exc:  # noqa: BLE001 — never crash the engine
            return self._fallback(scenario, reason=f"{type(exc).__name__}: {exc}")

    def _build_sequences(
        self, arrays: dict[str, np.ndarray], timestamps: tuple
    ) -> xr.Dataset:
        """Pack district-aggregate arrays into an xarray Dataset."""
        n_capacity = 1.0  # soc_kwh already aggregated in _extract_solution
        data_vars = {
            "demand_kw": ("time", arrays["demand"].tolist()),
            "pv_kw": ("time", arrays["pv_available"].tolist()),
            "battery_charge_kw": ("time", arrays["battery_charge_kw"].tolist()),
            "battery_discharge_kw": ("time", arrays["battery_discharge_kw"].tolist()),
            "soc_kwh": ("time", arrays["soc_kwh"].tolist()),
            "grid_import_kw": ("time", arrays["grid_import_kw"].tolist()),
            "grid_export_kw": ("time", arrays["grid_export_kw"].tolist()),
        }
        return xr.Dataset(data_vars=data_vars, coords={"time": list(timestamps)})

    def _fallback(self, scenario: Scenario, reason: str) -> Solution:
        """Per-building rule-based dispatch summed to district level."""
        from ezcross_engine.algorithms.rule_based import RuleBasedDispatch

        base = RuleBasedDispatch().solve(scenario)
        return Solution(
            status=OptimisationStatus.FALLBACK,
            sequences=base.sequences,
            scalars=base.scalars,
            metadata=AlgorithmMetadata(
                name=self.name,
                description="District MILP fallback to rule-based dispatch.",
                solver="rule_based",
                supports_multi_building=True,
                supports_rl_step=False,
                requires_extras=("milp",),
                extra_info={
                    "fallback_reason": reason,
                    "fallback_algorithm": "rule_based",
                },
            ),
        )

    def metadata(self) -> AlgorithmMetadata:
        return AlgorithmMetadata(
            name=self.name,
            description=(
                "LEC-level MILP: coordinates all buildings under a shared "
                "transformer with per-house BESS, PV curtailment, and demand "
                "response (mirrors TROEF_LEC_opt_model.py)."
            ),
            solver="pyomo",
            supports_multi_building=True,
            supports_rl_step=False,
            requires_extras=("milp",),
            extra_info={"solver_order": list(_SOLVER_ORDER)},
        )
