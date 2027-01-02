"""Network-level (multi-LEC) MILP — third optimisation tier.

Coordinates ALL buildings across ALL districts in a single mixed-integer linear
program with two nested network layers:

* **District/transformer layer** — per district ``d``: the MV/LV transformer
  balance ``PT_imp[d,t] - PT_exp[d,t] == Σ_i PH[d,i,t]`` with the district's
  ``transformer_limit_kw`` (binary anti-simultaneity ``mu_PT``).
* **Network/substation layer** — the HV/MV substation balance
  ``PS_imp[t] - PS_exp[t] == Σ_d (PT_imp[d,t] - PT_exp[d,t])`` with the
  network's ``substation_limit_kw`` (binary anti-simultaneity ``mu_PS``).

This is the multi-level analogue of ``district_milp.py``: where DistrictMILP
coordinates buildings under one transformer, NetworkMILP coordinates districts
under one substation while still enforcing every transformer limit — a single
coupled optimum rather than independent per-district solves.

Operates on a :class:`~ezcross_engine.network.Network` (not a District), so it
is invoked directly rather than through the District-scoped algorithm registry.
Falls back to per-district rule-based dispatch when Pyomo / a MIP solver is
unavailable, returning ``status="fallback"`` so callers never crash.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
import xarray as xr

from ezcross_engine.results import AlgorithmMetadata, OptimisationStatus, Solution

if TYPE_CHECKING:
    from ezcross_engine.network import Network

# Penalty weights mirror DistrictMILP (PV curtailment / demand response).
_W_PV_CURTAIL = 100.0
_W_DEMAND_RESPONSE = 1000.0
_EXPORT_EPS = 1e-6
_SOLVER_ORDER = ("gurobi", "appsi_highs", "highs", "cbc", "glpk")


@dataclass(frozen=True, slots=True)
class _House:
    """Per-building parameters within a district (flattened (d, i) index)."""

    district: int
    name: str
    demand: tuple[float, ...]
    pv: tuple[float, ...]
    ph_limit_kw: float
    capacity_kwh: float
    max_charge_kw: float
    max_discharge_kw: float
    soc_min: float
    soc_max: float
    soc_initial: float
    charge_efficiency: float
    discharge_efficiency: float
    ramp_kw: float | None
    cycle_budget: float | None


def _fit_length(values: tuple[float, ...], horizon: int) -> tuple[float, ...]:
    """Pad (with last value) or truncate a series to exactly ``horizon``."""
    if len(values) == horizon:
        return values
    if len(values) > horizon:
        return values[:horizon]
    pad = values[-1] if values else 0.0
    return values + tuple(pad for _ in range(horizon - len(values)))


def _profile(values: tuple[float, ...] | None, horizon: int) -> tuple[float, ...]:
    if not values:
        return tuple(0.0 for _ in range(horizon))
    return _fit_length(tuple(float(v) for v in values), horizon)


def _collect_houses(network: Network, horizon: int, dt_hours: float) -> list[_House]:
    """Flatten every building in every district into a (district, house) list."""
    houses: list[_House] = []
    for d_idx, district in enumerate(network.districts):
        for building in district.buildings:
            demand = _profile(
                getattr(getattr(building, "energy_profile", None), "values", None),
                horizon,
            )
            pv = _profile(
                getattr(getattr(building, "pv_generation", None), "values", None),
                horizon,
            )
            battery = getattr(building, "battery", None)
            ph_limit = float(district.grid_limit_kw)
            if battery is None:
                houses.append(
                    _House(
                        district=d_idx,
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
            houses.append(
                _House(
                    district=d_idx,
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
                    ramp_kw=battery.ramp_kw_per_hour,
                    cycle_budget=(
                        float(battery.max_cycles_per_day) * horizon * dt_hours / 24.0
                    ),
                )
            )
    return houses


try:
    from pyomo.environ import (
        Binary,
        ConcreteModel,
        Constraint,
        NonNegativeReals,
        Objective,
        Param,
        Reals,
        Set,
        SolverFactory,
        Var,
        minimize,
        value,
    )

    _PYOMO_AVAILABLE = True
except ImportError:
    _PYOMO_AVAILABLE = False


def _find_solver() -> tuple[str, Any] | None:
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


def _build_model(
    houses: list[_House],
    n_districts: int,
    transformer_limits: list[float],
    substation_limit_kw: float,
    price: tuple[float, ...],
    dt_hours: float,
    horizon: int,
) -> Any:
    """Build the coupled network MILP (substation + per-district transformers)."""
    if not _PYOMO_AVAILABLE:
        raise ImportError("Pyomo unavailable — fallback triggered earlier")

    model = ConcreteModel()
    model.Time = Set(initialize=range(1, horizon + 1), ordered=True)
    model.Houses = Set(initialize=range(len(houses)), ordered=True)
    model.Districts = Set(initialize=range(n_districts), ordered=True)

    house_district = {i: houses[i].district for i in range(len(houses))}

    model.PV = Param(
        model.Houses,
        model.Time,
        initialize={
            (i, t): houses[i].pv[t - 1] for i in model.Houses for t in model.Time
        },
        mutable=False,
    )
    model.PD = Param(
        model.Houses,
        model.Time,
        initialize={
            (i, t): houses[i].demand[t - 1] for i in model.Houses for t in model.Time
        },
        mutable=False,
    )
    model.dT = dt_hours
    model.price = Param(
        model.Time, initialize={t: price[t - 1] for t in model.Time}, mutable=False
    )

    # ── Decision variables ──────────────────────────────────────────────────
    model.alpha = Var(model.Houses, model.Time, within=NonNegativeReals, bounds=(0, 1))
    model.beta = Var(model.Houses, model.Time, within=NonNegativeReals, bounds=(0, 1))
    model.PH = Var(model.Houses, model.Time, within=Reals, initialize=0)
    # Per-district transformer import/export + anti-simultaneity binary.
    model.PT_imp = Var(model.Districts, model.Time, within=NonNegativeReals)
    model.PT_exp = Var(model.Districts, model.Time, within=NonNegativeReals)
    model.mu_PT = Var(model.Districts, model.Time, within=Binary)
    # Substation import/export + anti-simultaneity binary.
    model.PS_imp = Var(model.Time, within=NonNegativeReals, bounds=(0, substation_limit_kw))
    model.PS_exp = Var(model.Time, within=NonNegativeReals, bounds=(0, substation_limit_kw))
    model.mu_PS = Var(model.Time, within=Binary)
    # BESS
    model.SoC = Var(model.Houses, model.Time, within=NonNegativeReals)
    model.Pess_ch = Var(model.Houses, model.Time, within=NonNegativeReals)
    model.Pess_dis = Var(model.Houses, model.Time, within=NonNegativeReals)
    model.mu_Pess = Var(model.Houses, model.Time, within=Binary)

    # ── Objective: substation import cost + curtailment/DR penalties ─────────
    def obj_rule(m):
        cost = sum(
            m.dT * m.price[t] * (m.PS_imp[t] - _EXPORT_EPS * m.PS_exp[t])
            for t in m.Time
        )
        penalty = sum(
            _W_PV_CURTAIL * (1 - m.alpha[i, t]) + _W_DEMAND_RESPONSE * (1 - m.beta[i, t])
            for i in m.Houses
            for t in m.Time
        )
        return cost + penalty

    model.obj = Objective(rule=obj_rule, sense=minimize)

    # ── House power balance: PH = -alpha*PV + beta*PD + (ch - dis) ───────────
    def ph_balance_rule(m, i, t):
        return m.PH[i, t] == -m.alpha[i, t] * m.PV[i, t] + m.beta[i, t] * m.PD[i, t] + (
            m.Pess_ch[i, t] - m.Pess_dis[i, t]
        )

    model.P_house_balance = Constraint(model.Houses, model.Time, rule=ph_balance_rule)

    def ph_limit_rule(m, i, t):
        return (-houses[i].ph_limit_kw, m.PH[i, t], houses[i].ph_limit_kw)

    model.P_house_limit = Constraint(model.Houses, model.Time, rule=ph_limit_rule)

    # ── District transformer balance: PT_imp - PT_exp = Σ_{i∈d} PH ───────────
    def pt_balance_rule(m, d, t):
        return m.PT_imp[d, t] - m.PT_exp[d, t] == sum(
            m.PH[i, t] for i in m.Houses if house_district[i] == d
        )

    model.PT_balance = Constraint(model.Districts, model.Time, rule=pt_balance_rule)

    def pt_imp_limit_rule(m, d, t):
        return m.PT_imp[d, t] <= m.mu_PT[d, t] * transformer_limits[d]

    model.PT_imp_limit = Constraint(model.Districts, model.Time, rule=pt_imp_limit_rule)

    def pt_exp_limit_rule(m, d, t):
        return m.PT_exp[d, t] <= (1 - m.mu_PT[d, t]) * transformer_limits[d]

    model.PT_exp_limit = Constraint(model.Districts, model.Time, rule=pt_exp_limit_rule)

    # ── Substation balance: PS_imp - PS_exp = Σ_d (PT_imp - PT_exp) ──────────
    def ps_balance_rule(m, t):
        return m.PS_imp[t] - m.PS_exp[t] == sum(
            m.PT_imp[d, t] - m.PT_exp[d, t] for d in m.Districts
        )

    model.PS_balance = Constraint(model.Time, rule=ps_balance_rule)

    def ps_imp_limit_rule(m, t):
        return m.PS_imp[t] <= m.mu_PS[t] * substation_limit_kw

    model.PS_imp_limit = Constraint(model.Time, rule=ps_imp_limit_rule)

    def ps_exp_limit_rule(m, t):
        return m.PS_exp[t] <= (1 - m.mu_PS[t]) * substation_limit_kw

    model.PS_exp_limit = Constraint(model.Time, rule=ps_exp_limit_rule)

    # ── BESS dynamics ────────────────────────────────────────────────────────
    def soc_dynamics_rule(m, i, t):
        ec = max(houses[i].capacity_kwh, 1e-6)
        prev = houses[i].soc_initial if t == 1 else m.SoC[i, t - 1]
        return m.SoC[i, t] == prev + m.dT / ec * (
            m.Pess_ch[i, t] * houses[i].charge_efficiency
            - m.Pess_dis[i, t] / houses[i].discharge_efficiency
        )

    model.SoC_dynamics = Constraint(model.Houses, model.Time, rule=soc_dynamics_rule)

    def soc_end_rule(m, i, t):
        if t == horizon and houses[i].capacity_kwh > 0:
            return m.SoC[i, t] == houses[i].soc_initial
        return Constraint.Skip

    model.SoC_end = Constraint(model.Houses, model.Time, rule=soc_end_rule)

    def soc_limit_rule(m, i, t):
        if houses[i].capacity_kwh <= 0:
            return (0.0, m.SoC[i, t], 0.0)
        return (houses[i].soc_min, m.SoC[i, t], houses[i].soc_max)

    model.SoC_limit = Constraint(model.Houses, model.Time, rule=soc_limit_rule)

    def pess_ch_limit_rule(m, i, t):
        return m.Pess_ch[i, t] <= m.mu_Pess[i, t] * houses[i].max_charge_kw

    model.Pess_ch_limit = Constraint(model.Houses, model.Time, rule=pess_ch_limit_rule)

    def pess_dis_limit_rule(m, i, t):
        return m.Pess_dis[i, t] <= (1 - m.mu_Pess[i, t]) * houses[i].max_discharge_kw

    model.Pess_dis_limit = Constraint(
        model.Houses, model.Time, rule=pess_dis_limit_rule
    )

    def pess_ch_ramp_rule(m, i, t):
        ramp = houses[i].ramp_kw
        if ramp is None or t == 1:
            return Constraint.Skip
        step = ramp * m.dT
        return (-step, m.Pess_ch[i, t] - m.Pess_ch[i, t - 1], step)

    model.Pess_ch_ramp = Constraint(model.Houses, model.Time, rule=pess_ch_ramp_rule)

    def pess_dis_ramp_rule(m, i, t):
        ramp = houses[i].ramp_kw
        if ramp is None or t == 1:
            return Constraint.Skip
        step = ramp * m.dT
        return (-step, m.Pess_dis[i, t] - m.Pess_dis[i, t - 1], step)

    model.Pess_dis_ramp = Constraint(model.Houses, model.Time, rule=pess_dis_ramp_rule)

    def bess_lifecycle_rule(m, i):
        house = houses[i]
        if house.cycle_budget is None or house.capacity_kwh <= 0:
            return Constraint.Skip
        return (
            sum((m.Pess_ch[i, t] + m.Pess_dis[i, t]) * m.dT for t in m.Time)
            / (2.0 * house.capacity_kwh)
            <= house.cycle_budget
        )

    model.BESS_lifecycle = Constraint(model.Houses, rule=bess_lifecycle_rule)

    return model


def _extract(model: Any, houses: list[_House], horizon: int) -> dict[str, np.ndarray]:
    ps_imp = np.array([value(model.PS_imp[t]) for t in model.Time], dtype=float)
    ps_exp = np.array([value(model.PS_exp[t]) for t in model.Time], dtype=float)
    n = len(houses)
    demand = np.zeros(horizon)
    pv_avail = np.zeros(horizon)
    pv_used = np.zeros(horizon)
    ch = np.zeros(horizon)
    dis = np.zeros(horizon)
    soc_kwh = np.zeros(horizon)
    for i in model.Houses:
        cap = houses[i].capacity_kwh
        for t in model.Time:
            idx = t - 1
            demand[idx] += houses[i].demand[idx]
            pv_avail[idx] += houses[i].pv[idx]
            pv_used[idx] += value(model.alpha[i, t]) * houses[i].pv[idx]
            ch[idx] += value(model.Pess_ch[i, t])
            dis[idx] += value(model.Pess_dis[i, t])
            soc_kwh[idx] += value(model.SoC[i, t]) * cap
    return {
        "demand": demand,
        "pv_available": pv_avail,
        "pv_used": pv_used,
        "battery_charge_kw": ch,
        "battery_discharge_kw": dis,
        "soc_kwh": soc_kwh,
        "grid_import_kw": ps_imp,
        "grid_export_kw": ps_exp,
    }


def _kpis(
    arrays: dict[str, np.ndarray],
    houses: list[_House],
    price: tuple[float, ...],
    dt_hours: float,
) -> dict[str, float]:
    gi = arrays["grid_import_kw"]
    ge = arrays["grid_export_kw"]
    demand = arrays["demand"]
    pv_avail = arrays["pv_available"]
    pv_used = arrays["pv_used"]
    price_arr = np.asarray(price)
    total_pv = float(pv_avail.sum() * dt_hours)
    total_demand = float(demand.sum() * dt_hours)
    onsite = max(0.0, float((pv_used.sum() - ge.sum()) * dt_hours))
    cost = float((gi * price_arr).sum() * dt_hours)
    peak = float(gi.max(initial=0.0))
    total_cap = sum(h.capacity_kwh for h in houses)
    throughput = float(
        (arrays["battery_charge_kw"].sum() + arrays["battery_discharge_kw"].sum())
        * dt_hours
    )
    no_storage_peak = max(
        (max(0.0, d - p) for d, p in zip(demand, pv_used)), default=0.0
    )
    return {
        "total_cost_eur": cost,
        "peak_import_kw": peak,
        "grid_import_kwh": float(gi.sum() * dt_hours),
        "grid_export_kwh": float(ge.sum() * dt_hours),
        "pv_generation_kwh": total_pv,
        "pv_curtailed_kwh": float((pv_avail - pv_used).sum() * dt_hours),
        "self_consumption_pct": (
            min(100.0, onsite / total_pv * 100.0) if total_pv > 0 else 0.0
        ),
        "self_sufficiency_pct": (
            min(100.0, onsite / total_demand * 100.0) if total_demand > 0 else 0.0
        ),
        "bess_cycles": throughput / (2.0 * total_cap) if total_cap > 0 else 0.0,
        "bess_utilisation_pct": (
            min(100.0, throughput / total_cap * 100.0) if total_cap > 0 else 0.0
        ),
        "co2_kg": 0.0,
        "co2_reduction_kg": 0.0,
        "peak_reduction_pct": (
            (no_storage_peak - peak) / no_storage_peak * 100.0
            if no_storage_peak > 0
            else 0.0
        ),
    }


class NetworkMILP:
    """Coupled multi-LEC MILP coordinating districts under one substation.

    Enforces every district transformer limit AND the network substation limit
    in a single MILP. Not an ``OptimizationAlgorithm`` subclass — it operates on
    a :class:`Network` rather than a District — so it is called directly.
    """

    name = "network_milp"

    def __init__(self, time_limit_s: float = 180.0, mip_gap: float = 0.01) -> None:
        self._time_limit_s = time_limit_s
        self._mip_gap = mip_gap

    def solve(
        self,
        network: Network,
        price: tuple[float, ...] | None = None,
    ) -> Solution:
        horizon = network.horizon_hours
        dt_hours = network.timestep_minutes / 60.0
        prices = _fit_length(
            tuple(price) if price else tuple(0.1 for _ in range(horizon)), horizon
        )

        if not _PYOMO_AVAILABLE or _find_solver() is None:
            return self._fallback(network, prices, reason="pyomo/solver unavailable")

        houses = _collect_houses(network, horizon, dt_hours)
        transformer_limits = [
            float(
                d.grid_limit_kw
                if d.transformer_limit_kw is None
                else d.transformer_limit_kw
            )
            for d in network.districts
        ]
        substation_limit = float(
            sum(transformer_limits)
            if network.substation_limit_kw is None
            else network.substation_limit_kw
        )

        try:
            t0 = time.perf_counter()
            model = _build_model(
                houses,
                network.n_districts,
                transformer_limits,
                substation_limit,
                prices,
                dt_hours,
                horizon,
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
                    network, prices, reason=f"solver termination: {term}"
                )
            model.solutions.load_from(results)

            arrays = _extract(model, houses, horizon)
            scalars = _kpis(arrays, houses, prices, dt_hours)
            sequences = xr.Dataset(
                data_vars={
                    "demand_kw": ("time", arrays["demand"].tolist()),
                    "pv_kw": ("time", arrays["pv_available"].tolist()),
                    "battery_charge_kw": ("time", arrays["battery_charge_kw"].tolist()),
                    "battery_discharge_kw": (
                        "time",
                        arrays["battery_discharge_kw"].tolist(),
                    ),
                    "soc_kwh": ("time", arrays["soc_kwh"].tolist()),
                    "grid_import_kw": ("time", arrays["grid_import_kw"].tolist()),
                    "grid_export_kw": ("time", arrays["grid_export_kw"].tolist()),
                },
                coords={"time": list(range(horizon))},
            )
            return Solution(
                status=status,
                sequences=sequences,
                scalars=scalars,
                metadata=AlgorithmMetadata(
                    name=self.name,
                    description=(
                        "Network-level MILP coordinating districts under one "
                        "substation, enforcing every transformer limit."
                    ),
                    solver=solver_name,
                    supports_multi_building=True,
                    supports_rl_step=False,
                    requires_extras=("milp",),
                    extra_info={
                        "solve_time_s": solve_time,
                        "n_districts": network.n_districts,
                        "n_buildings": len(houses),
                        "substation_limit_kw": substation_limit,
                        "termination": term,
                    },
                ),
            )
        except Exception as exc:  # noqa: BLE001 — never crash callers
            return self._fallback(network, prices, reason=f"{type(exc).__name__}: {exc}")

    def _fallback(
        self, network: Network, price: tuple[float, ...], reason: str
    ) -> Solution:
        """Sum per-district rule-based dispatch into a network-level Solution."""
        from ezcross_engine.algorithms.rule_based import RuleBasedDispatch
        from ezcross_engine.data import EnergyProfile, ForecastBundle
        from ezcross_engine.scenario import Scenario

        horizon = network.horizon_hours
        dt_hours = network.timestep_minutes / 60.0
        houses = _collect_houses(network, horizon, dt_hours)
        agg: dict[str, np.ndarray] = {}
        for d_idx, district in enumerate(network.districts):
            members = [h for h in houses if h.district == d_idx]
            demand = tuple(sum(h.demand[t] for h in members) for t in range(horizon))
            pv = tuple(sum(h.pv[t] for h in members) for t in range(horizon))
            # Build via EnergyProfile.to_timeseries so TimeSeries gets the
            # required timestamps (a bare TimeSeries(...) without timestamps
            # fails validation).
            forecast = ForecastBundle(
                demand=EnergyProfile(
                    values=demand,
                    unit="kW",
                    cadence_minutes=district.timestep_minutes,
                ).to_timeseries(kind="electric_demand"),
                pv=EnergyProfile(
                    values=pv,
                    unit="kW",
                    cadence_minutes=district.timestep_minutes,
                ).to_timeseries(kind="pv_generation"),
            )
            scenario = Scenario(
                name=district.name,
                district=district,
                forecasts=forecast,
                horizon_hours=horizon,
            )
            sol = RuleBasedDispatch().solve(scenario)
            for key in (
                "demand_kw",
                "pv_kw",
                "battery_charge_kw",
                "battery_discharge_kw",
                "soc_kwh",
                "grid_import_kw",
                "grid_export_kw",
            ):
                if key in sol.sequences:
                    vals = np.asarray(sol.sequences[key].values, dtype=float)
                    agg[key] = agg.get(key, np.zeros(len(vals))) + vals

        sequences = xr.Dataset(
            data_vars={k: ("time", v.tolist()) for k, v in agg.items()},
            coords={"time": list(range(horizon))},
        )
        gi = agg.get("grid_import_kw", np.zeros(horizon))
        scalars = {
            "total_cost_eur": float((gi * np.asarray(price)).sum() * dt_hours),
            "peak_import_kw": float(gi.max(initial=0.0)),
            "grid_import_kwh": float(gi.sum() * dt_hours),
            "grid_export_kwh": float(
                agg.get("grid_export_kw", np.zeros(horizon)).sum() * dt_hours
            ),
            "pv_generation_kwh": float(
                agg.get("pv_kw", np.zeros(horizon)).sum() * dt_hours
            ),
            "pv_curtailed_kwh": 0.0,
            "self_consumption_pct": 0.0,
            "self_sufficiency_pct": 0.0,
            "bess_cycles": 0.0,
            "bess_utilisation_pct": 0.0,
            "co2_kg": 0.0,
            "co2_reduction_kg": 0.0,
            "peak_reduction_pct": 0.0,
        }
        return Solution(
            status=OptimisationStatus.FALLBACK,
            sequences=sequences,
            scalars=scalars,
            metadata=AlgorithmMetadata(
                name=self.name,
                description="Network MILP fallback to per-district rule-based dispatch.",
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
                "Network-level MILP: coordinates multiple LEC districts under a "
                "shared substation, enforcing each district transformer limit "
                "and the substation limit in one coupled program."
            ),
            solver="pyomo",
            supports_multi_building=True,
            supports_rl_step=False,
            requires_extras=("milp",),
            extra_info={"solver_order": list(_SOLVER_ORDER)},
        )
