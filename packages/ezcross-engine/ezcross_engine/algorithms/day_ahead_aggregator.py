"""Day-Ahead Aggregator multi-building optimization engine.

Implements bilevel day-ahead aggregator coordination with prosumer response,
binding customer bill protection, exact McCormick envelope linearization, and
strong duality prosumer optimality, solved natively via open-source HiGHS
(scipy.optimize.milp).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
import xarray as xr

from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.results import (
    AlgorithmMetadata,
    OptimisationStatus,
    Solution,
)
from ezcross_engine.scenario import Scenario

if TYPE_CHECKING:
    from ezcross_engine.data import ForecastBundle
    from ezcross_engine.district import District

try:
    from scipy.optimize import (  # type: ignore[import-untyped]
        Bounds,
        LinearConstraint,
        milp,
    )
    from scipy.sparse import lil_matrix  # type: ignore[import-untyped]

    _SCIPY_AVAILABLE = True
except ImportError:
    _SCIPY_AVAILABLE = False

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _BuildingParams:
    name: str
    index: int
    demand: np.ndarray  # kW
    pv: np.ndarray  # kW
    p_grid_max: float
    capacity_kwh: float
    p_ch_max: float
    p_dis_max: float
    soc_min: float
    soc_max: float
    soc_initial: float
    eta_ch: float
    eta_dis: float

    @property
    def has_battery(self) -> bool:
        return self.capacity_kwh > 0.0 and (self.p_ch_max > 0.0 or self.p_dis_max > 0.0)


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


def _get_float_param(scenario: Scenario, *keys: str, default: float) -> float:
    for k in keys:
        if k in scenario.overrides:
            return float(scenario.overrides[k])
        if k in scenario.metadata:
            val = scenario.metadata[k]
            if isinstance(val, (int, float)):
                return float(val)
    return default


def _extract_building_params(
    scenario: Scenario,
    horizon: int,
    shared_demand: tuple[float, ...],
    shared_pv: tuple[float, ...],
) -> list[_BuildingParams]:
    params: list[_BuildingParams] = []
    district = scenario.district
    fallback_demand = shared_demand[:horizon]
    fallback_pv = shared_pv[:horizon] if shared_pv else tuple([0.0] * horizon)
    # A building's own profile is the source of truth; the district forecast is
    # only split across buildings when none of them carries its own PV profile.
    has_pv_profiles = any(
        b.pv_generation is not None and len(b.pv_generation.values) >= horizon
        for b in district.buildings
    )

    for idx, b in enumerate(district.buildings):
        profile = getattr(b, "energy_profile", None)
        if profile is not None and len(profile.values) >= horizon:
            dem = np.array(profile.values[:horizon], dtype=float)
        elif len(district.buildings) > 1:
            dem = np.array(fallback_demand, dtype=float) / len(district.buildings)
        else:
            dem = np.array(fallback_demand, dtype=float)

        pv_prof = getattr(b, "pv_generation", None)
        if pv_prof is not None and len(pv_prof.values) >= horizon:
            pv = np.array(pv_prof.values[:horizon], dtype=float)
        elif has_pv_profiles:
            pv = np.zeros(horizon)
        elif len(district.buildings) > 1:
            pv = np.array(fallback_pv, dtype=float) / len(district.buildings)
        else:
            pv = np.array(fallback_pv, dtype=float)

        p_grid = float(
            getattr(b, "grid_limit_kw", None) or district.grid_limit_kw or 50.0
        )

        battery = getattr(b, "battery", None)
        if battery is not None and battery.capacity_kwh > 0:
            cap = float(battery.capacity_kwh)
            p_ch = float(battery.max_charge_kw)
            p_dis = float(battery.max_discharge_kw)
            soc_min = float(battery.soc_min)
            soc_max = float(battery.soc_max)
            soc_init = float(battery.soc_initial)
            eta_ch = float(getattr(battery, "charge_efficiency", 0.95))
            eta_dis = float(getattr(battery, "discharge_efficiency", 0.95))
        else:
            cap = 0.0
            p_ch = 0.0
            p_dis = 0.0
            soc_min = 0.0
            soc_max = 0.0
            soc_init = 0.0
            eta_ch = 1.0
            eta_dis = 1.0

        params.append(
            _BuildingParams(
                name=b.name,
                index=idx,
                demand=dem,
                pv=pv,
                p_grid_max=p_grid,
                capacity_kwh=cap,
                p_ch_max=p_ch,
                p_dis_max=p_dis,
                soc_min=soc_min,
                soc_max=soc_max,
                soc_initial=soc_init,
                eta_ch=eta_ch,
                eta_dis=eta_dis,
            )
        )
    return params


def _pv_usable(bp: _BuildingParams) -> np.ndarray:
    """PV that the primal balance can absorb; the rest is curtailed.

    ponytail: without a battery, PV beyond demand + export capacity has
    nowhere to go — cap usable PV input so the primal balance stays
    feasible instead of curtailing implicitly via infeasibility. Assumes
    full charge headroom every hour (ignores mid-episode SOC state);
    upgrade path: an explicit curtailment variable + matching KKT terms.
    """
    usable: np.ndarray = np.minimum(bp.pv, bp.demand + bp.p_ch_max + bp.p_grid_max)
    return usable


def _solve_episode(
    buildings: list[_BuildingParams],
    pi_da: np.ndarray,
    dt: float,
    current_soc_inits: list[float],
    pi_bands: np.ndarray,
    d_pi_exp: float,
    pi_baseline: float,
    c_deg: float,
    max_peak_hours: float,
    p_sub_max: float,
    time_limit: float = 15.0,
    mip_rel_gap: float = 0.01,
) -> dict[str, Any]:
    """Solve a single rolling episode using HiGHS."""
    T = len(pi_da)
    B = len(buildings)
    K = len(pi_bands)

    # 1. Uncoordinated baseline bill for customer bill protection
    bill_baseline = 0.0
    for i in range(B):
        # Same physical export ceiling as the coordinated model: an
        # uncoordinated prosumer can't export PV beyond its own grid
        # connection limit either.
        p_uncoord_exp = np.minimum(
            np.maximum(0.0, buildings[i].pv - buildings[i].demand),
            buildings[i].p_grid_max,
        )
        p_uncoord_imp = np.maximum(0.0, buildings[i].demand - buildings[i].pv)
        bill_baseline += float(
            np.sum(
                p_uncoord_imp * pi_baseline - p_uncoord_exp * (pi_baseline - d_pi_exp)
            )
            * dt
        )

    # Indexing variables
    idx = 0
    delta_idx = {(k, t): idx + k * T + t for k in range(K) for t in range(T)}
    idx += K * T
    u_sub_idx = {t: idx + t for t in range(T)}
    idx += T
    p_sub_imp_idx = {t: idx + t for t in range(T)}
    idx += T
    p_sub_exp_idx = {t: idx + t for t in range(T)}
    idx += T

    p_imp_idx: dict[tuple[int, int], int] = {}
    p_exp_idx: dict[tuple[int, int], int] = {}
    p_ch_idx: dict[tuple[int, int], int] = {}
    p_dis_idx: dict[tuple[int, int], int] = {}
    e_idx: dict[tuple[int, int], int] = {}
    w_imp_idx: dict[tuple[int, int, int], int] = {}
    w_exp_idx: dict[tuple[int, int, int], int] = {}
    lam_idx: dict[tuple[int, int], int] = {}
    gam_idx: dict[tuple[int, int], int] = {}
    nu_imp_idx: dict[tuple[int, int], int] = {}
    nu_exp_idx: dict[tuple[int, int], int] = {}
    nu_ch_idx: dict[tuple[int, int], int] = {}
    nu_dis_idx: dict[tuple[int, int], int] = {}
    nu_emax_idx: dict[tuple[int, int], int] = {}
    mu_emin_idx: dict[tuple[int, int], int] = {}

    for i in range(B):
        for t in range(T):
            p_imp_idx[(i, t)] = idx
            idx += 1
            p_exp_idx[(i, t)] = idx
            idx += 1
            p_ch_idx[(i, t)] = idx
            idx += 1
            p_dis_idx[(i, t)] = idx
            idx += 1
            e_idx[(i, t)] = idx
            idx += 1
            for k in range(K):
                w_imp_idx[(i, k, t)] = idx
                idx += 1
                w_exp_idx[(i, k, t)] = idx
                idx += 1
            lam_idx[(i, t)] = idx
            idx += 1
            gam_idx[(i, t)] = idx
            idx += 1
            nu_imp_idx[(i, t)] = idx
            idx += 1
            nu_exp_idx[(i, t)] = idx
            idx += 1
            nu_ch_idx[(i, t)] = idx
            idx += 1
            nu_dis_idx[(i, t)] = idx
            idx += 1
            nu_emax_idx[(i, t)] = idx
            idx += 1
            mu_emin_idx[(i, t)] = idx
            idx += 1

    n_vars = idx
    c = np.zeros(n_vars)

    # Objective: maximize Aggregator Margin -> minimize -Margin
    for t in range(T):
        c[p_sub_imp_idx[t]] += pi_da[t] * dt
        c[p_sub_exp_idx[t]] -= pi_da[t] * dt
        for i in range(B):
            for k in range(K):
                c[w_imp_idx[(i, k, t)]] -= pi_bands[k] * dt
                c[w_exp_idx[(i, k, t)]] += (pi_bands[k] - d_pi_exp) * dt

    lb = np.zeros(n_vars)
    ub = np.full(n_vars, np.inf)
    integrality = np.zeros(n_vars)

    # Binaries: delta
    for k in range(K):
        for t in range(T):
            j = delta_idx[(k, t)]
            lb[j] = 0.0
            ub[j] = 1.0
            integrality[j] = 1

    # Substation binaries / bounds
    for t in range(T):
        j = u_sub_idx[t]
        lb[j] = 0.0
        ub[j] = 1.0
        integrality[j] = 1
        lb[p_sub_imp_idx[t]] = 0.0
        ub[p_sub_imp_idx[t]] = p_sub_max
        lb[p_sub_exp_idx[t]] = 0.0
        ub[p_sub_exp_idx[t]] = p_sub_max

    # Building bounds
    for i in range(B):
        bp = buildings[i]
        e_min = bp.soc_min * bp.capacity_kwh
        e_max = bp.soc_max * bp.capacity_kwh
        for t in range(T):
            lb[p_imp_idx[(i, t)]] = 0.0
            ub[p_imp_idx[(i, t)]] = bp.p_grid_max
            lb[p_exp_idx[(i, t)]] = 0.0
            ub[p_exp_idx[(i, t)]] = bp.p_grid_max
            lb[p_ch_idx[(i, t)]] = 0.0
            ub[p_ch_idx[(i, t)]] = bp.p_ch_max
            lb[p_dis_idx[(i, t)]] = 0.0
            ub[p_dis_idx[(i, t)]] = bp.p_dis_max
            lb[e_idx[(i, t)]] = e_min
            ub[e_idx[(i, t)]] = max(e_min, e_max)
            for k in range(K):
                lb[w_imp_idx[(i, k, t)]] = 0.0
                ub[w_imp_idx[(i, k, t)]] = bp.p_grid_max
                lb[w_exp_idx[(i, k, t)]] = 0.0
                ub[w_exp_idx[(i, k, t)]] = bp.p_grid_max
            lb[lam_idx[(i, t)]] = -np.inf
            ub[lam_idx[(i, t)]] = np.inf
            lb[gam_idx[(i, t)]] = -np.inf
            ub[gam_idx[(i, t)]] = np.inf
            lb[nu_imp_idx[(i, t)]] = 0.0
            lb[nu_exp_idx[(i, t)]] = 0.0
            lb[nu_ch_idx[(i, t)]] = 0.0
            lb[nu_dis_idx[(i, t)]] = 0.0
            lb[nu_emax_idx[(i, t)]] = 0.0
            lb[mu_emin_idx[(i, t)]] = 0.0

    row_list: list[dict[int, float]] = []
    lhs_list: list[float] = []
    rhs_list: list[float] = []

    def add_con(coeffs: dict[int, float], l_bound: float, u_bound: float) -> None:
        row_list.append(coeffs)
        lhs_list.append(l_bound)
        rhs_list.append(u_bound)

    # 1. Delta sum to 1
    for t in range(T):
        add_con({delta_idx[(k, t)]: 1.0 for k in range(K)}, 1.0, 1.0)

    # 2. Peak hour quota: sum_t delta[K-1, t] <= max_peak_hours / dt
    add_con(
        {delta_idx[(K - 1, t)]: 1.0 for t in range(T)}, 0.0, float(max_peak_hours / dt)
    )

    # 3. Substation anti-simultaneity
    for t in range(T):
        add_con({p_sub_imp_idx[t]: 1.0, u_sub_idx[t]: -p_sub_max}, -np.inf, 0.0)
        add_con({p_sub_exp_idx[t]: 1.0, u_sub_idx[t]: p_sub_max}, -np.inf, p_sub_max)
        coeffs_sub = {p_sub_imp_idx[t]: -1.0, p_sub_exp_idx[t]: 1.0}
        for i in range(B):
            coeffs_sub[p_imp_idx[(i, t)]] = 1.0
            coeffs_sub[p_exp_idx[(i, t)]] = -1.0
        add_con(coeffs_sub, 0.0, 0.0)

    # 4. Customer bill protection constraint
    coeffs_bill: dict[int, float] = {}
    for t in range(T):
        for i in range(B):
            for k in range(K):
                coeffs_bill[w_imp_idx[(i, k, t)]] = pi_bands[k] * dt
                coeffs_bill[w_exp_idx[(i, k, t)]] = -(pi_bands[k] - d_pi_exp) * dt
    add_con(coeffs_bill, -np.inf, float(bill_baseline))

    # 5. Building level constraints
    for i in range(B):
        bp = buildings[i]
        e_init = current_soc_inits[i] * bp.capacity_kwh
        e_min = bp.soc_min * bp.capacity_kwh
        e_max = bp.soc_max * bp.capacity_kwh
        pv_usable = _pv_usable(bp)

        for t in range(T):
            net_l = float(bp.demand[t] - pv_usable[t])
            # Primal power balance
            add_con(
                {
                    p_imp_idx[(i, t)]: 1.0,
                    p_exp_idx[(i, t)]: -1.0,
                    p_dis_idx[(i, t)]: 1.0,
                    p_ch_idx[(i, t)]: -1.0,
                },
                net_l,
                net_l,
            )

            # Primal storage dynamics
            coeffs_e = {
                e_idx[(i, t)]: 1.0,
                p_ch_idx[(i, t)]: -bp.eta_ch * dt,
                p_dis_idx[(i, t)]: (dt / bp.eta_dis),
            }
            if t == 0:
                rhs_e = e_init
            else:
                coeffs_e[e_idx[(i, t - 1)]] = -1.0
                rhs_e = 0.0
            add_con(coeffs_e, rhs_e, rhs_e)

            # McCormick envelopes
            for k in range(K):
                add_con(
                    {w_imp_idx[(i, k, t)]: 1.0, p_imp_idx[(i, t)]: -1.0}, -np.inf, 0.0
                )
                add_con(
                    {w_imp_idx[(i, k, t)]: 1.0, delta_idx[(k, t)]: -bp.p_grid_max},
                    -np.inf,
                    0.0,
                )
                add_con(
                    {
                        w_imp_idx[(i, k, t)]: 1.0,
                        p_imp_idx[(i, t)]: -1.0,
                        delta_idx[(k, t)]: -bp.p_grid_max,
                    },
                    -bp.p_grid_max,
                    np.inf,
                )

                add_con(
                    {w_exp_idx[(i, k, t)]: 1.0, p_exp_idx[(i, t)]: -1.0}, -np.inf, 0.0
                )
                add_con(
                    {w_exp_idx[(i, k, t)]: 1.0, delta_idx[(k, t)]: -bp.p_grid_max},
                    -np.inf,
                    0.0,
                )
                add_con(
                    {
                        w_exp_idx[(i, k, t)]: 1.0,
                        p_exp_idx[(i, t)]: -1.0,
                        delta_idx[(k, t)]: -bp.p_grid_max,
                    },
                    -bp.p_grid_max,
                    np.inf,
                )

            # McCormick sums
            coeffs_w_sum = {w_imp_idx[(i, k, t)]: 1.0 for k in range(K)}
            coeffs_w_sum[p_imp_idx[(i, t)]] = -1.0
            add_con(coeffs_w_sum, 0.0, 0.0)

            coeffs_w_exp_sum = {w_exp_idx[(i, k, t)]: 1.0 for k in range(K)}
            coeffs_w_exp_sum[p_exp_idx[(i, t)]] = -1.0
            add_con(coeffs_w_exp_sum, 0.0, 0.0)

            # Dual feasibility
            coeffs_d_imp = {lam_idx[(i, t)]: 1.0, nu_imp_idx[(i, t)]: -1.0}
            for k in range(K):
                coeffs_d_imp[delta_idx[(k, t)]] = -dt * pi_bands[k]
            add_con(coeffs_d_imp, -np.inf, 0.0)

            coeffs_d_exp = {lam_idx[(i, t)]: 1.0, nu_exp_idx[(i, t)]: 1.0}
            for k in range(K):
                coeffs_d_exp[delta_idx[(k, t)]] = -dt * (pi_bands[k] - d_pi_exp)
            add_con(coeffs_d_exp, 0.0, np.inf)

            add_con(
                {
                    lam_idx[(i, t)]: -1.0,
                    gam_idx[(i, t)]: -bp.eta_ch * dt,
                    nu_ch_idx[(i, t)]: -1.0,
                },
                -np.inf,
                c_deg * dt,
            )
            add_con(
                {
                    lam_idx[(i, t)]: 1.0,
                    gam_idx[(i, t)]: (dt / bp.eta_dis),
                    nu_dis_idx[(i, t)]: -1.0,
                },
                -np.inf,
                c_deg * dt,
            )

            # Storage energy dual continuity
            if t < T - 1:
                add_con(
                    {
                        gam_idx[(i, t)]: 1.0,
                        gam_idx[(i, t + 1)]: -1.0,
                        nu_emax_idx[(i, t)]: -1.0,
                        mu_emin_idx[(i, t)]: 1.0,
                    },
                    0.0,
                    0.0,
                )
            else:
                add_con(
                    {
                        gam_idx[(i, t)]: 1.0,
                        nu_emax_idx[(i, t)]: -1.0,
                        mu_emin_idx[(i, t)]: 1.0,
                    },
                    0.0,
                    0.0,
                )

        # Strong duality equality: PrimalCost_i - DualObj_i <= 0
        coeffs_sd: dict[int, float] = {}
        for t in range(T):
            net_l = float(bp.demand[t] - pv_usable[t])
            for k in range(K):
                coeffs_sd[w_imp_idx[(i, k, t)]] = (
                    coeffs_sd.get(w_imp_idx[(i, k, t)], 0.0) + pi_bands[k] * dt
                )
                coeffs_sd[w_exp_idx[(i, k, t)]] = (
                    coeffs_sd.get(w_exp_idx[(i, k, t)], 0.0)
                    - (pi_bands[k] - d_pi_exp) * dt
                )
            coeffs_sd[p_ch_idx[(i, t)]] = (
                coeffs_sd.get(p_ch_idx[(i, t)], 0.0) + c_deg * dt
            )
            coeffs_sd[p_dis_idx[(i, t)]] = (
                coeffs_sd.get(p_dis_idx[(i, t)], 0.0) + c_deg * dt
            )

            coeffs_sd[lam_idx[(i, t)]] = coeffs_sd.get(lam_idx[(i, t)], 0.0) - net_l
            coeffs_sd[nu_imp_idx[(i, t)]] = (
                coeffs_sd.get(nu_imp_idx[(i, t)], 0.0) + bp.p_grid_max
            )
            coeffs_sd[nu_exp_idx[(i, t)]] = (
                coeffs_sd.get(nu_exp_idx[(i, t)], 0.0) + bp.p_grid_max
            )
            coeffs_sd[nu_ch_idx[(i, t)]] = (
                coeffs_sd.get(nu_ch_idx[(i, t)], 0.0) + bp.p_ch_max
            )
            coeffs_sd[nu_dis_idx[(i, t)]] = (
                coeffs_sd.get(nu_dis_idx[(i, t)], 0.0) + bp.p_dis_max
            )
            coeffs_sd[nu_emax_idx[(i, t)]] = (
                coeffs_sd.get(nu_emax_idx[(i, t)], 0.0) + e_max
            )
            coeffs_sd[mu_emin_idx[(i, t)]] = (
                coeffs_sd.get(mu_emin_idx[(i, t)], 0.0) - e_min
            )

        coeffs_sd[gam_idx[(i, 0)]] = coeffs_sd.get(gam_idx[(i, 0)], 0.0) - e_init
        add_con(coeffs_sd, -np.inf, 0.0)

    # Sparse matrix assembly
    A = lil_matrix((len(row_list), n_vars))
    for r, coeffs in enumerate(row_list):
        for col, val in coeffs.items():
            A[r, col] = val

    constraints = LinearConstraint(A.tocsc(), np.array(lhs_list), np.array(rhs_list))
    bounds = Bounds(lb, ub)
    options = {"mip_rel_gap": mip_rel_gap, "time_limit": time_limit}

    res = milp(
        c=c,
        integrality=integrality,
        bounds=bounds,
        constraints=constraints,
        options=options,
    )

    if res.x is None:
        raise RuntimeError(f"MILP solver failed without solution: status={res.status}")

    x = res.x

    # Extract results
    sub_imp = np.array([x[p_sub_imp_idx[t]] for t in range(T)])
    sub_exp = np.array([x[p_sub_exp_idx[t]] for t in range(T)])

    tariff_imp_t = np.zeros(T)
    tariff_exp_t = np.zeros(T)
    for t in range(T):
        chosen_k = int(np.argmax([x[delta_idx[(k, t)]] for k in range(K)]))
        tariff_imp_t[t] = pi_bands[chosen_k]
        tariff_exp_t[t] = pi_bands[chosen_k] - d_pi_exp

    building_res: list[dict[str, np.ndarray]] = []
    terminal_socs: list[float] = []

    for i in range(B):
        bp = buildings[i]
        b_p_imp = np.array([x[p_imp_idx[(i, t)]] for t in range(T)])
        b_p_exp = np.array([x[p_exp_idx[(i, t)]] for t in range(T)])
        b_p_ch = np.array([x[p_ch_idx[(i, t)]] for t in range(T)])
        b_p_dis = np.array([x[p_dis_idx[(i, t)]] for t in range(T)])
        b_e = np.array([x[e_idx[(i, t)]] for t in range(T)])
        b_soc = b_e / bp.capacity_kwh if bp.capacity_kwh > 0 else np.zeros(T)

        terminal_socs.append(float(b_soc[-1]) if len(b_soc) > 0 else 0.0)

        building_res.append(
            {
                "demand_kw": bp.demand,
                "pv_kw": bp.pv,
                "grid_import_kw": b_p_imp,
                "grid_export_kw": b_p_exp,
                "battery_charge_kw": b_p_ch,
                "battery_discharge_kw": b_p_dis,
                "soc_kwh": b_e,
                "soc": b_soc,
                "net_load_kw": b_p_imp - b_p_exp,
                "pv_curtailed_kw": bp.pv - _pv_usable(bp),
            }
        )

    # Compute episode bill and margin
    prosumer_bill = 0.0
    for i in range(B):
        for t in range(T):
            for k in range(K):
                prosumer_bill += float(
                    (
                        x[w_imp_idx[(i, k, t)]] * pi_bands[k]
                        - x[w_exp_idx[(i, k, t)]] * (pi_bands[k] - d_pi_exp)
                    )
                    * dt
                )

    wholesale_cost = float(np.sum(sub_imp * pi_da - sub_exp * pi_da) * dt)
    aggregator_margin = float(prosumer_bill - wholesale_cost)

    return {
        "status": res.status,
        "success": bool(res.success or res.status in (0, 1)),
        "objective": float(-res.fun) if res.fun is not None else aggregator_margin,
        "aggregator_margin": aggregator_margin,
        "prosumer_bill": prosumer_bill,
        "bill_baseline": bill_baseline,
        "coordination_savings": bill_baseline - prosumer_bill,
        "substation_import_kw": sub_imp,
        "substation_export_kw": sub_exp,
        "substation_net_kw": sub_imp - sub_exp,
        "retail_tariff_imp": tariff_imp_t,
        "retail_tariff_exp": tariff_exp_t,
        "buildings": building_res,
        "terminal_socs": terminal_socs,
        "time_steps": T,
    }


class DayAheadAggregator(OptimizationAlgorithm):
    """Day-Ahead bilevel aggregator optimization with customer bill protection."""

    @property
    def name(self) -> str:
        return "day_ahead_aggregator"

    def solve(
        self,
        district: District | Scenario,
        forecast: ForecastBundle | None = None,
    ) -> Solution:
        scenario = _coerce_scenario(district, forecast)
        sliced = scenario.slice_forecasts()
        dt_hours = sliced.demand.cadence_minutes / 60.0
        total_steps = int(len(sliced.demand.values))

        if not _SCIPY_AVAILABLE:
            return self._fallback(scenario, reason="scipy unavailable")

        # Configurable parameters
        pi_bands = np.array(
            scenario.overrides.get("dynamic_tariff_tiers")
            or scenario.metadata.get("dynamic_tariff_tiers")
            or (0.12, 0.22, 0.32),
            dtype=float,
        )
        d_pi_exp = _get_float_param(
            scenario, "delta_pi_exp", "prosumer_retail_export_discount", default=0.05
        )
        pi_baseline = _get_float_param(
            scenario, "pi_baseline", "prosumer_baseline_tariff", default=0.25
        )
        c_deg = _get_float_param(scenario, "c_deg", "degradation_cost", default=0.001)
        max_peak_hours = _get_float_param(scenario, "max_peak_hours", default=4.0)
        p_sub_max = float(
            scenario.district.transformer_limit_kw
            or scenario.district.grid_limit_kw
            or 50.0
        )
        time_limit = _get_float_param(scenario, "time_limit", default=15.0)
        mip_rel_gap = _get_float_param(scenario, "mip_rel_gap", default=0.01)

        shared_demand = tuple(float(v) for v in sliced.demand.values)
        shared_pv = (
            tuple(float(v) for v in sliced.pv.values)
            if sliced.pv is not None
            else tuple([0.0] * total_steps)
        )

        buildings = _extract_building_params(
            scenario, total_steps, shared_demand, shared_pv
        )
        if not buildings:
            return self._fallback(scenario, reason="district has no buildings")

        price_series = (
            sliced.price.values
            if sliced.price is not None
            else tuple([0.15] * total_steps)
        )
        pi_da_all = np.array(price_series[:total_steps], dtype=float)

        # Rolling 24-hour episodes
        episode_steps = max(1, int(round(24.0 / dt_hours)))
        current_socs = [b.soc_initial for b in buildings]

        agg_import_list: list[np.ndarray] = []
        agg_export_list: list[np.ndarray] = []
        agg_net_list: list[np.ndarray] = []
        retail_imp_list: list[np.ndarray] = []
        retail_exp_list: list[np.ndarray] = []

        building_data_accum: list[dict[str, list[np.ndarray]]] = [
            {
                "demand_kw": [],
                "pv_kw": [],
                "grid_import_kw": [],
                "grid_export_kw": [],
                "battery_charge_kw": [],
                "battery_discharge_kw": [],
                "soc_kwh": [],
                "soc": [],
                "net_load_kw": [],
                "pv_curtailed_kw": [],
            }
            for _ in range(len(buildings))
        ]

        total_margin = 0.0
        total_bill = 0.0
        total_baseline = 0.0
        t0 = time.perf_counter()
        all_optimal = True

        try:
            start_step = 0
            while start_step < total_steps:
                end_step = min(total_steps, start_step + episode_steps)
                pi_da_ep = pi_da_all[start_step:end_step]

                ep_buildings = [
                    _BuildingParams(
                        name=b.name,
                        index=b.index,
                        demand=b.demand[start_step:end_step],
                        pv=b.pv[start_step:end_step],
                        p_grid_max=b.p_grid_max,
                        capacity_kwh=b.capacity_kwh,
                        p_ch_max=b.p_ch_max,
                        p_dis_max=b.p_dis_max,
                        soc_min=b.soc_min,
                        soc_max=b.soc_max,
                        soc_initial=current_socs[b_i],
                        eta_ch=b.eta_ch,
                        eta_dis=b.eta_dis,
                    )
                    for b_i, b in enumerate(buildings)
                ]

                ep_res = _solve_episode(
                    buildings=ep_buildings,
                    pi_da=pi_da_ep,
                    dt=dt_hours,
                    current_soc_inits=current_socs,
                    pi_bands=pi_bands,
                    d_pi_exp=d_pi_exp,
                    pi_baseline=pi_baseline,
                    c_deg=c_deg,
                    max_peak_hours=max_peak_hours,
                    p_sub_max=p_sub_max,
                    time_limit=time_limit,
                    mip_rel_gap=mip_rel_gap,
                )

                if not ep_res["success"]:
                    all_optimal = False
                if ep_res["status"] != 0:
                    all_optimal = False

                agg_import_list.append(ep_res["substation_import_kw"])
                agg_export_list.append(ep_res["substation_export_kw"])
                agg_net_list.append(ep_res["substation_net_kw"])
                retail_imp_list.append(ep_res["retail_tariff_imp"])
                retail_exp_list.append(ep_res["retail_tariff_exp"])

                for b_i in range(len(buildings)):
                    b_dict = ep_res["buildings"][b_i]
                    for k_name, arr in b_dict.items():
                        building_data_accum[b_i][k_name].append(arr)

                current_socs = ep_res["terminal_socs"]
                total_margin += ep_res["aggregator_margin"]
                total_bill += ep_res["prosumer_bill"]
                total_baseline += ep_res["bill_baseline"]

                start_step = end_step

            solve_time_s = round(time.perf_counter() - t0, 4)

            # Concatenate full horizon
            agg_import = np.concatenate(agg_import_list)
            agg_export = np.concatenate(agg_export_list)
            agg_net = np.concatenate(agg_net_list)
            retail_imp = np.concatenate(retail_imp_list)
            retail_exp = np.concatenate(retail_exp_list)

            # Building 2D arrays: (time, building)
            b_demands = np.column_stack(
                [
                    np.concatenate(building_data_accum[b_i]["demand_kw"])
                    for b_i in range(len(buildings))
                ]
            )
            b_pvs = np.column_stack(
                [
                    np.concatenate(building_data_accum[b_i]["pv_kw"])
                    for b_i in range(len(buildings))
                ]
            )
            b_imps = np.column_stack(
                [
                    np.concatenate(building_data_accum[b_i]["grid_import_kw"])
                    for b_i in range(len(buildings))
                ]
            )
            b_exps = np.column_stack(
                [
                    np.concatenate(building_data_accum[b_i]["grid_export_kw"])
                    for b_i in range(len(buildings))
                ]
            )
            b_chs = np.column_stack(
                [
                    np.concatenate(building_data_accum[b_i]["battery_charge_kw"])
                    for b_i in range(len(buildings))
                ]
            )
            b_diss = np.column_stack(
                [
                    np.concatenate(building_data_accum[b_i]["battery_discharge_kw"])
                    for b_i in range(len(buildings))
                ]
            )
            b_soc_kwhs = np.column_stack(
                [
                    np.concatenate(building_data_accum[b_i]["soc_kwh"])
                    for b_i in range(len(buildings))
                ]
            )
            b_socs = np.column_stack(
                [
                    np.concatenate(building_data_accum[b_i]["soc"])
                    for b_i in range(len(buildings))
                ]
            )
            b_nets = np.column_stack(
                [
                    np.concatenate(building_data_accum[b_i]["net_load_kw"])
                    for b_i in range(len(buildings))
                ]
            )
            b_curts = np.column_stack(
                [
                    np.concatenate(building_data_accum[b_i]["pv_curtailed_kw"])
                    for b_i in range(len(buildings))
                ]
            )

            timestamps = list(sliced.demand.timestamps[:total_steps])
            b_names = [b.name for b in buildings]

            # Sequences xarray.Dataset
            sequences = xr.Dataset(
                data_vars={
                    "substation_import_kw": ("time", agg_import),
                    "substation_export_kw": ("time", agg_export),
                    "substation_net_kw": ("time", agg_net),
                    "retail_tariff_imp": ("time", retail_imp),
                    "retail_tariff_exp": ("time", retail_exp),
                    "day_ahead_price": ("time", pi_da_all[:total_steps]),
                    # Aggregate series for standard dispatch / HourlyDispatch
                    "demand_kw": ("time", np.sum(b_demands, axis=1)),
                    "pv_kw": ("time", np.sum(b_pvs, axis=1)),
                    "battery_charge_kw": ("time", np.sum(b_chs, axis=1)),
                    "battery_discharge_kw": ("time", np.sum(b_diss, axis=1)),
                    "grid_import_kw": ("time", agg_import),
                    "grid_export_kw": ("time", agg_export),
                    "soc_kwh": ("time", np.sum(b_soc_kwhs, axis=1)),
                    "curtailment_kw": ("time", np.sum(b_curts, axis=1)),
                    # Per-building variables with coordinate dimension 'building'
                    "building_demand_kw": (("time", "building"), b_demands),
                    "building_pv_kw": (("time", "building"), b_pvs),
                    "building_battery_charge_kw": (("time", "building"), b_chs),
                    "building_battery_discharge_kw": (("time", "building"), b_diss),
                    "building_grid_import_kw": (("time", "building"), b_imps),
                    "building_grid_export_kw": (("time", "building"), b_exps),
                    "building_soc_kwh": (("time", "building"), b_soc_kwhs),
                    "building_soc": (("time", "building"), b_socs),
                    "building_soe": (("time", "building"), b_soc_kwhs),
                    "building_net_load_kw": (("time", "building"), b_nets),
                    "building_pv_curtailed_kw": (("time", "building"), b_curts),
                },
                coords={
                    "time": timestamps,
                    "building": b_names,
                },
            )

            # KPIs
            total_wholesale_cost = float(
                np.sum(
                    agg_import * pi_da_all[:total_steps]
                    - agg_export * pi_da_all[:total_steps]
                )
                * dt_hours
            )
            pv_total_kwh = float(np.sum(b_pvs) * dt_hours)
            demand_total_kwh = float(np.sum(b_demands) * dt_hours)
            grid_import_kwh = float(np.sum(agg_import) * dt_hours)
            grid_export_kwh = float(np.sum(agg_export) * dt_hours)
            pv_curtailed_kwh = float(np.sum(b_curts) * dt_hours)

            sc_pct = (
                float(
                    np.clip(
                        100.0
                        * (pv_total_kwh - grid_export_kwh - pv_curtailed_kwh)
                        / pv_total_kwh,
                        0.0,
                        100.0,
                    )
                )
                if pv_total_kwh > 0.0
                else 0.0
            )
            ss_pct = (
                float(
                    np.clip(
                        100.0 * (demand_total_kwh - grid_import_kwh) / demand_total_kwh,
                        0.0,
                        100.0,
                    )
                )
                if demand_total_kwh > 0.0
                else 0.0
            )

            no_storage_peak_kw = float(
                np.max(np.sum(np.maximum(0.0, b_demands - b_pvs), axis=1))
            )
            peak_import_kw = float(np.max(agg_import))
            peak_reduction_pct = (
                (no_storage_peak_kw - peak_import_kw) / no_storage_peak_kw * 100.0
                if no_storage_peak_kw > 0.0
                else 0.0
            )

            scalars = {
                "total_cost_eur": round(total_wholesale_cost, 4),
                "aggregator_margin_eur": round(total_margin, 4),
                "bill_baseline_eur": round(total_baseline, 4),
                "prosumer_bill_eur": round(total_bill, 4),
                "coordination_savings_eur": round(total_baseline - total_bill, 4),
                "peak_import_kw": round(peak_import_kw, 4),
                "grid_import_kwh": round(grid_import_kwh, 4),
                "grid_export_kwh": round(grid_export_kwh, 4),
                "pv_generation_kwh": round(pv_total_kwh, 4),
                "pv_curtailed_kwh": round(pv_curtailed_kwh, 4),
                "self_consumption_pct": round(sc_pct, 2),
                "self_sufficiency_pct": round(ss_pct, 2),
                "bess_cycles": round(
                    float(
                        np.sum(b_chs)
                        * dt_hours
                        / max(1.0, sum(b.capacity_kwh for b in buildings))
                    ),
                    2,
                ),
                "bess_utilisation_pct": round(
                    min(
                        100.0,
                        float(
                            100.0
                            * np.sum(b_chs)
                            * dt_hours
                            / max(1.0, sum(b.capacity_kwh for b in buildings))
                        ),
                    ),
                    2,
                ),
                "co2_kg": round(grid_import_kwh * 0.40, 2),
                "co2_reduction_kg": 0.0,
                "peak_reduction_pct": round(peak_reduction_pct, 2),
            }

            status = (
                OptimisationStatus.OPTIMAL
                if all_optimal
                else OptimisationStatus.FEASIBLE
            )

            return Solution(
                status=status,
                sequences=sequences,
                scalars=scalars,
                metadata=AlgorithmMetadata(
                    name=self.name,
                    description=(
                        "Day-Ahead Aggregator bilevel coordination with customer bill "
                        "protection and exact HiGHS optimization."
                    ),
                    solver="highs",
                    supports_multi_building=True,
                    supports_rl_step=False,
                    requires_extras=("milp",),
                    extra_info={
                        "solve_time_s": solve_time_s,
                        "n_buildings": len(buildings),
                        "transformer_limit_kw": p_sub_max,
                        "aggregator_margin_eur": total_margin,
                        "coordination_savings_eur": total_baseline - total_bill,
                    },
                ),
            )

        except Exception as exc:
            LOGGER.exception(
                "day_ahead_aggregator MILP solve failed; falling back to rule_based"
            )
            return self._fallback(scenario, reason=f"{type(exc).__name__}: {exc}")

    def _fallback(self, scenario: Scenario, reason: str) -> Solution:
        from ezcross_engine.algorithms.rule_based import RuleBasedDispatch

        base = RuleBasedDispatch().solve(scenario)
        return Solution(
            status=OptimisationStatus.FALLBACK,
            sequences=base.sequences,
            scalars=base.scalars,
            metadata=AlgorithmMetadata(
                name=self.name,
                description="Day-Ahead Aggregator fallback to rule-based dispatch.",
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
                "Day-Ahead Aggregator: bilevel multi-building coordination with "
                "prosumer response, customer bill protection, exact McCormick "
                "linearization, and strong duality prosumer optimality via HiGHS."
            ),
            solver="highs",
            supports_multi_building=True,
            supports_rl_step=False,
            requires_extras=("milp",),
            extra_info={"formulation": "bilevel_strong_duality_mccormick"},
        )


def generate_dataframe_parity_rows(
    solution: Solution,
    district: District | Scenario,
    forecast: ForecastBundle | None = None,
) -> list[dict[str, Any]]:
    """Generate 25-col DataFrame rows matching 01-day-ahead notebook."""
    seq = solution.sequences
    if "substation_import_kw" not in seq:
        return []

    horizon = int(seq.sizes.get("time", 0))
    episode = 0
    episode_start_time_step = 0
    episode_end_time_step = horizon

    status_name = solution.status.value.upper()
    obj_val = float(solution.scalars.get("aggregator_margin_eur", 0.0))
    mip_gap = 0.0

    sub_imp = seq["substation_import_kw"].values
    sub_exp = seq["substation_export_kw"].values
    sub_net = (
        seq["substation_net_kw"].values
        if "substation_net_kw" in seq
        else (sub_imp - sub_exp)
    )

    pi_da = (
        seq["day_ahead_price"].values if "day_ahead_price" in seq else np.zeros(horizon)
    )

    rows: list[dict[str, Any]] = []

    # 1. Aggregator level rows (level = 'aggregator')
    for t in range(horizon):
        rows.append(
            {
                "episode": episode,
                "episode_start_time_step": episode_start_time_step,
                "episode_end_time_step": episode_end_time_step,
                "time_step": t,
                "level": "aggregator",
                "building_index": -1,
                "building_name": "aggregator",
                "optimization_status": status_name,
                "optimization_objective": obj_val,
                "optimization_mip_gap": mip_gap,
                "aggregator_energy_import": round(float(sub_imp[t]), 4),
                "aggregator_energy_export": round(float(sub_exp[t]), 4),
                "aggregator_net_electricity_consumption": round(float(sub_net[t]), 4),
                "day_ahead_electricity_pricing": None,
                "energy_import": None,
                "energy_export": None,
                "solar_generation": None,
                "non_shiftable_load_electricity_consumption": None,
                "electrical_storage_charge": None,
                "electrical_storage_discharge": None,
                "day_ahead_electrical_storage_soc": None,
                "day_ahead_electrical_storage_soe": None,
                "day_ahead_electrical_storage_electricity_consumption": None,
                "day_ahead_net_electricity_consumption": round(float(sub_net[t]), 4),
                "day_ahead_net_electricity_consumption_cost": None,
            }
        )

    # 2. Building level rows
    b_names = list(seq.coords["building"].values) if "building" in seq.coords else []
    if not b_names:
        b_names = [b.name for b in getattr(district, "buildings", [])]

    for b_i, b_name in enumerate(b_names):
        b_dem = (
            seq["building_demand_kw"].sel(building=b_name).values
            if "building_demand_kw" in seq
            else np.zeros(horizon)
        )
        b_pv = (
            seq["building_pv_kw"].sel(building=b_name).values
            if "building_pv_kw" in seq
            else np.zeros(horizon)
        )
        b_imp = (
            seq["building_grid_import_kw"].sel(building=b_name).values
            if "building_grid_import_kw" in seq
            else np.zeros(horizon)
        )
        b_exp = (
            seq["building_grid_export_kw"].sel(building=b_name).values
            if "building_grid_export_kw" in seq
            else np.zeros(horizon)
        )
        b_ch = (
            seq["building_battery_charge_kw"].sel(building=b_name).values
            if "building_battery_charge_kw" in seq
            else np.zeros(horizon)
        )
        b_dis = (
            seq["building_battery_discharge_kw"].sel(building=b_name).values
            if "building_battery_discharge_kw" in seq
            else np.zeros(horizon)
        )
        b_soc = (
            seq["building_soc"].sel(building=b_name).values
            if "building_soc" in seq
            else np.zeros(horizon)
        )
        b_soe = (
            seq["building_soc_kwh"].sel(building=b_name).values
            if "building_soc_kwh" in seq
            else np.zeros(horizon)
        )
        b_net = b_imp - b_exp

        for t in range(horizon):
            da_p = float(pi_da[t]) if t < len(pi_da) else 0.0
            cost = float(da_p * b_imp[t] - da_p * b_exp[t])
            rows.append(
                {
                    "episode": episode,
                    "episode_start_time_step": episode_start_time_step,
                    "episode_end_time_step": episode_end_time_step,
                    "time_step": t,
                    "level": "building",
                    "building_index": b_i,
                    "building_name": b_name,
                    "optimization_status": status_name,
                    "optimization_objective": obj_val,
                    "optimization_mip_gap": mip_gap,
                    "aggregator_energy_import": None,
                    "aggregator_energy_export": None,
                    "aggregator_net_electricity_consumption": None,
                    "day_ahead_electricity_pricing": round(da_p, 4),
                    "energy_import": round(float(b_imp[t]), 4),
                    "energy_export": round(float(b_exp[t]), 4),
                    "solar_generation": round(float(b_pv[t]), 4),
                    "non_shiftable_load_electricity_consumption": round(
                        float(b_dem[t]), 4
                    ),
                    "electrical_storage_charge": round(float(b_ch[t]), 4),
                    "electrical_storage_discharge": round(float(b_dis[t]), 4),
                    "day_ahead_electrical_storage_soc": round(float(b_soc[t]), 4),
                    "day_ahead_electrical_storage_soe": round(float(b_soe[t]), 4),
                    "day_ahead_electrical_storage_electricity_consumption": round(
                        float(b_ch[t] - b_dis[t]), 4
                    ),
                    "day_ahead_net_electricity_consumption": round(float(b_net[t]), 4),
                    "day_ahead_net_electricity_consumption_cost": round(cost, 4),
                }
            )

    return rows
