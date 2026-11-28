"""MILP-based optimal dispatch algorithm using scipy.optimize.linprog.

Phase C.4 — Linear program formulation:

Variables (per hour h, total n*H):
  grid_import[h], grid_export[h], bat_charge[h], bat_discharge[h], soc[h]

Objective:
  minimize  sum_h( grid_import[h]*import_price[h] - grid_export[h]*export_price[h] )

Constraints:
  Energy balance (equality):
    pv[h] + grid_import[h] + bat_discharge[h]
      == demand[h] + grid_export[h] + bat_charge[h]

  SoC dynamics (equality):
    soc[h] = soc[h-1] + bat_charge[h]*eta_c - bat_discharge[h]/eta_d
    soc[0]  = initial_soc + bat_charge[0]*eta_c - bat_discharge[0]/eta_d

  SoC bounds:
    soc_min_kwh <= soc[h] <= soc_max_kwh

  Non-negativity + grid limits:
    0 <= grid_import[h]   <= grid_limit_kw
    0 <= grid_export[h]   <= grid_limit_kw
    0 <= bat_charge[h]    <= bat_capacity_kw
    0 <= bat_discharge[h] <= bat_capacity_kw
    0 <= soc[h]           <= capacity_kwh

If no battery is present, bat_* and soc variables are still created but
bounded to zero, keeping the LP structure uniform.
"""

import time
from typing import Any

import numpy as np

from app.services.optimization.kpi import compute_kpis
from app.services.optimization.registry import OptimizationAlgorithm, registry
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    ProblemInputs,
    Solution,
)

try:
    from scipy.optimize import linprog as _linprog  # type: ignore[import-untyped]

    _SCIPY_AVAILABLE = True
except ImportError:
    _SCIPY_AVAILABLE = False

_BATTERY_TYPES = {"BATTERY"}
_BIG_M = 1e6  # fallback upper bound when grid_limit is not a binding constraint


def _find_battery(assets: list[AssetSpec]) -> AssetSpec | None:
    for asset in assets:
        if asset.asset_type in _BATTERY_TYPES:
            return asset
    return None


def solve_milp(
    inputs: ProblemInputs,
    initial_soc: float | None = None,
) -> Solution:
    """Pure-function MILP dispatch solver.

    Parameters
    ----------
    inputs:
        Validated problem specification.
    initial_soc:
        Override for the initial battery SoC (kWh).  When ``None`` the
        battery is assumed to start at its midpoint SoC.

    Returns
    -------
    Solution
        status "optimal" if scipy linprog succeeded, "infeasible" or
        "error" otherwise.  Falls back to rule_based with
        status="fallback" when scipy is not installed.
    """
    if not _SCIPY_AVAILABLE:
        from app.services.optimization.algorithms.rule_based import solve_rule_based

        sol = solve_rule_based(inputs)
        # Return as immutable new Solution (no mutation)
        return Solution(
            algorithm="milp",
            status="fallback",
            dispatch=sol.dispatch,
            kpis=sol.kpis,
            solve_time_s=sol.solve_time_s,
            metadata={"fallback_reason": "scipy not available"},
        )

    t0 = time.perf_counter()
    H = inputs.horizon_hours
    battery = _find_battery(inputs.assets)

    # Battery parameters
    if battery is not None and battery.capacity_kwh is not None:
        cap_kwh = battery.capacity_kwh
        bat_kw = battery.capacity_kw
        soc_min_kwh = battery.soc_min * cap_kwh
        soc_max_kwh = battery.soc_max * cap_kwh
        eta_c = battery.charge_efficiency
        eta_d = battery.discharge_efficiency
        has_battery = True
    else:
        cap_kwh = 0.0
        bat_kw = 0.0
        soc_min_kwh = 0.0
        soc_max_kwh = 0.0
        eta_c = 1.0
        eta_d = 1.0
        has_battery = False

    if initial_soc is None:
        soc_0 = (soc_min_kwh + soc_max_kwh) / 2.0 if has_battery else 0.0
    else:
        soc_0 = float(initial_soc)

    glim = inputs.grid_limit_kw

    # Variable ordering per hour h:
    #   gi[h] = h*5 + 0   (grid_import)
    #   ge[h] = h*5 + 1   (grid_export)
    #   bc[h] = h*5 + 2   (bat_charge)
    #   bd[h] = h*5 + 3   (bat_discharge)
    #   sc[h] = h*5 + 4   (soc)
    N = 5 * H

    def _idx(h: int, var: int) -> int:
        return h * 5 + var

    GI, GE, BC, BD, SC = 0, 1, 2, 3, 4

    # ── Objective coefficients ───────────────────────────────────────────────
    c = np.zeros(N)
    import_prices = inputs.tariffs.import_prices
    export_prices = inputs.tariffs.export_prices
    for h in range(H):
        imp_p = import_prices[h] if h < len(import_prices) else 0.0
        exp_p = export_prices[h] if h < len(export_prices) else 0.0
        c[_idx(h, GI)] = imp_p
        c[_idx(h, GE)] = -exp_p

    # ── Bounds ───────────────────────────────────────────────────────────────
    bounds: list[tuple[float, float]] = []
    for _h in range(H):
        bounds.append((0.0, glim))  # grid_import
        bounds.append((0.0, glim))  # grid_export
        bounds.append((0.0, bat_kw))  # bat_charge
        bounds.append((0.0, bat_kw))  # bat_discharge
        bounds.append((soc_min_kwh, soc_max_kwh))  # soc

    # ── Equality constraints ─────────────────────────────────────────────────
    # (1) Energy balance: gi + bd + pv == demand + ge + bc
    #     => gi - ge + bd - bc = demand - pv  (RHS can be negative)
    # (2) SoC dynamics: soc[h] = soc[h-1] + bc[h]*eta_c - bd[h]/eta_d
    #     => soc[h] - soc[h-1] - bc[h]*eta_c + bd[h]/eta_d = 0
    #     For h==0: soc[0] - bc[0]*eta_c + bd[0]/eta_d = soc_0

    n_eq = 2 * H
    A_eq = np.zeros((n_eq, N))
    b_eq = np.zeros(n_eq)

    for h in range(H):
        pv_h = inputs.pv_forecast_p50[h] if h < len(inputs.pv_forecast_p50) else 0.0
        dem_h = inputs.demand_forecast[h] if h < len(inputs.demand_forecast) else 0.0

        # Row (h): energy balance
        row_bal = h
        A_eq[row_bal, _idx(h, GI)] = 1.0
        A_eq[row_bal, _idx(h, GE)] = -1.0
        A_eq[row_bal, _idx(h, BD)] = 1.0
        A_eq[row_bal, _idx(h, BC)] = -1.0
        b_eq[row_bal] = dem_h - pv_h

        # Row (H + h): SoC dynamics
        row_soc = H + h
        A_eq[row_soc, _idx(h, SC)] = 1.0
        A_eq[row_soc, _idx(h, BC)] = -eta_c
        A_eq[row_soc, _idx(h, BD)] = 1.0 / eta_d if eta_d > 0.0 else _BIG_M
        if h == 0:
            b_eq[row_soc] = soc_0
        else:
            A_eq[row_soc, _idx(h - 1, SC)] = -1.0
            b_eq[row_soc] = 0.0

    # ── Solve ─────────────────────────────────────────────────────────────────
    try:
        result = _linprog(c, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
    except Exception as exc:
        solve_time = time.perf_counter() - t0
        from app.services.optimization.algorithms.rule_based import solve_rule_based

        fallback = solve_rule_based(inputs)
        return Solution(
            algorithm="milp",
            status="error",
            dispatch=fallback.dispatch,
            kpis=fallback.kpis,
            solve_time_s=round(solve_time, 6),
            metadata={"error": str(exc), "fallback": "rule_based"},
        )

    solve_time = time.perf_counter() - t0

    if result.status != 0:  # 0 = optimal
        status_map = {1: "infeasible", 2: "infeasible", 3: "infeasible"}
        opt_status = status_map.get(result.status, "error")
        from app.services.optimization.algorithms.rule_based import solve_rule_based

        fallback = solve_rule_based(inputs)
        return Solution(
            algorithm="milp",
            status=opt_status,  # type: ignore[arg-type]
            dispatch=fallback.dispatch,
            kpis=fallback.kpis,
            solve_time_s=round(solve_time, 6),
            metadata={
                "scipy_status": result.status,
                "scipy_message": result.message,
                "fallback": "rule_based",
            },
        )

    x = result.x
    dispatch: list[HourlyDispatch] = []
    for h in range(H):
        dispatch.append(
            HourlyDispatch(
                hour=h,
                pv_kw=round(
                    max(
                        0.0,
                        (
                            inputs.pv_forecast_p50[h]
                            if h < len(inputs.pv_forecast_p50)
                            else 0.0
                        ),
                    ),
                    6,
                ),
                battery_charge_kw=round(max(0.0, x[_idx(h, BC)]), 6),
                battery_discharge_kw=round(max(0.0, x[_idx(h, BD)]), 6),
                grid_import_kw=round(max(0.0, x[_idx(h, GI)]), 6),
                grid_export_kw=round(max(0.0, x[_idx(h, GE)]), 6),
                battery_soc=round(max(0.0, x[_idx(h, SC)]), 6),
            )
        )

    kpis = compute_kpis(dispatch, inputs.tariffs, inputs.pv_forecast_p50)
    return Solution(
        algorithm="milp",
        status="optimal",
        dispatch=dispatch,
        kpis=kpis,
        solve_time_s=round(solve_time, 6),
        metadata={
            "solver": "scipy-highs",
            "n_variables": N,
            "n_constraints_eq": n_eq,
        },
    )


class MILPAlgorithm(OptimizationAlgorithm):
    """Linear-programming-based optimal dispatch (scipy HiGHS solver)."""

    @property
    def name(self) -> str:
        """Unique identifier for the MILP algorithm in the registry."""
        return "milp"

    def solve(self, inputs: ProblemInputs) -> Solution:
        """Run linear programming optimization using the HiGHS solver."""
        return solve_milp(inputs)

    def metadata(self) -> dict[str, Any]:
        """Return algorithm capabilities and performance characteristics."""
        return {
            "description": (
                "LP optimal dispatch via scipy.optimize.linprog (HiGHS backend). "
                "Minimises grid cost subject to energy balance and SoC dynamics."
            ),
            "supports_battery": True,
            "solve_complexity": "O(H * 5 variables + 2H constraints)",
            "typical_solve_time_ms": 50,
            "requires_scipy": True,
            "scipy_available": _SCIPY_AVAILABLE,
        }


# Module-level instance used by auto_discover() and the singleton registration.
_ALGORITHM: OptimizationAlgorithm = MILPAlgorithm()

# Register on the module-level singleton (idempotent: only runs on first import).
registry.register(_ALGORITHM)
