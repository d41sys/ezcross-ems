"""Cost-minimising battery dispatch MILP (scipy/HiGHS, no commercial licence).

Decides battery charge/discharge per step for one site under the scenario's
resolved limits. Used by the agent (on the forecast) and by the scorer (oracle
on the realisation). Charge and discharge are mutually exclusive per step.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

from ems_harness.limits import resolve_limits
from ems_harness.scenario import Scenario, Series

DispatchStatus = Literal["optimal", "infeasible", "error"]

_GI, _GE, _C, _D, _SOC, _PC, _B = range(7)
_N_VARS = 7
_EPS = 1e-5


@dataclass(frozen=True)
class Dispatch:
    status: DispatchStatus
    message: str = ""
    objective_eur: float | None = None
    series: dict[str, np.ndarray] = field(default_factory=dict)

    @property
    def charge_kw(self) -> np.ndarray:
        return self.series["charge_kw"]

    @property
    def discharge_kw(self) -> np.ndarray:
        return self.series["discharge_kw"]


def solve_dispatch(scenario: Scenario, series: Series, time_limit_s: float = 30.0) -> Dispatch:
    h = scenario.horizon
    if series.horizon != h:
        return Dispatch("error", f"series horizon {series.horizon} != scenario horizon {h}")
    dt = scenario.dt_hours
    bat = scenario.battery
    lim = resolve_limits(scenario)
    demand = np.asarray(series.demand_kw)
    pv = np.asarray(series.pv_kw)

    def ix(var: int, t: int) -> int:
        return var * h + t

    n = _N_VARS * h
    c = np.zeros(n)
    lower = np.zeros(n)
    upper = np.zeros(n)
    for t in range(h):
        c[ix(_GI, t)] = dt * series.import_price[t]
        c[ix(_GE, t)] = -dt * series.export_price[t]
        c[ix(_C, t)] = _EPS
        c[ix(_D, t)] = _EPS
        c[ix(_PC, t)] = _EPS
        upper[ix(_GI, t)] = lim.import_cap_kw[t]
        upper[ix(_GE, t)] = lim.export_cap_kw[t]
        upper[ix(_C, t)] = lim.charge_max_kw[t]
        upper[ix(_D, t)] = lim.discharge_max_kw[t]
        lower[ix(_SOC, t)] = lim.soc_min_kwh[t]
        upper[ix(_SOC, t)] = lim.soc_max_kwh[t]
        upper[ix(_PC, t)] = max(pv[t], 0.0)
        upper[ix(_B, t)] = 1.0
    lower[ix(_SOC, h - 1)] = max(lower[ix(_SOC, h - 1)], lim.terminal_soc_min_kwh)
    if np.any(lower > upper + 1e-9):
        return Dispatch("infeasible", "state-of-charge bounds conflict (min above max)")

    a = lil_matrix((4 * h, n))
    lb = np.zeros(4 * h)
    ub = np.zeros(4 * h)
    soc0 = bat.initial_soc_frac * bat.capacity_kwh
    for t in range(h):
        r = t  # energy balance: gi - ge - c + d - pc = demand - pv
        a[r, ix(_GI, t)], a[r, ix(_GE, t)], a[r, ix(_C, t)], a[r, ix(_D, t)], a[r, ix(_PC, t)] = 1, -1, -1, 1, -1
        lb[r] = ub[r] = demand[t] - pv[t]
        r = h + t  # SoC dynamics
        a[r, ix(_SOC, t)] = 1
        a[r, ix(_C, t)] = -bat.charge_efficiency * dt
        a[r, ix(_D, t)] = dt / bat.discharge_efficiency
        if t > 0:
            a[r, ix(_SOC, t - 1)] = -1
        lb[r] = ub[r] = soc0 if t == 0 else 0.0
        r = 2 * h + t  # c <= Cmax * b
        a[r, ix(_C, t)], a[r, ix(_B, t)] = 1, -lim.charge_max_kw[t]
        lb[r], ub[r] = -np.inf, 0.0
        r = 3 * h + t  # d <= Dmax * (1 - b)
        a[r, ix(_D, t)], a[r, ix(_B, t)] = 1, lim.discharge_max_kw[t]
        lb[r], ub[r] = -np.inf, lim.discharge_max_kw[t]

    integrality = np.zeros(n, dtype=int)
    integrality[_B * h : (_B + 1) * h] = 1
    result = milp(
        c=c,
        integrality=integrality,
        bounds=Bounds(lower, upper),
        constraints=LinearConstraint(a.tocsr(), lb, ub),
        options={"time_limit": time_limit_s},
    )
    if result.status == 2:
        return Dispatch("infeasible", "no schedule satisfies all constraints")
    if result.x is None:
        return Dispatch("error", f"HiGHS status {result.status}: {result.message}")

    x = np.asarray(result.x)

    def block(var: int) -> np.ndarray:
        return np.clip(x[var * h : (var + 1) * h], 0.0, None)

    out = {
        "grid_import_kw": block(_GI),
        "grid_export_kw": block(_GE),
        "charge_kw": block(_C),
        "discharge_kw": block(_D),
        "soc_kwh": block(_SOC),
        "curtail_kw": block(_PC),
    }
    cost = float(dt * (np.dot(series.import_price, out["grid_import_kw"]) - np.dot(series.export_price, out["grid_export_kw"])))
    return Dispatch("optimal", "", round(cost, 4), out)
