"""MILP-based optimal dispatch algorithm using scipy.optimize.linprog (HiGHS).

Phase C.4 — Linear / Mixed-Integer Linear Program formulation:

Variables (per step h, total 5*H continuous + optional complementarity binaries):
  grid_import[h], grid_export[h], bat_charge[h], bat_discharge[h], soc[h]

Objective:
  minimize  sum_h( (grid_import[h]*import_price[h] - grid_export[h]*export_price[h]) * dt )

Constraints:
  Energy balance (equality):
    pv[h] + grid_import[h] + bat_discharge[h]
      == demand[h] + grid_export[h] + bat_charge[h]

  SoC dynamics (equality):
    soc[h] = soc[h-1] + (bat_charge[h]*eta_c - bat_discharge[h]/eta_d) * dt
    soc[0] = initial_soc + (bat_charge[0]*eta_c - bat_discharge[0]/eta_d) * dt

  SoC bounds:
    soc_min_kwh <= soc[h] <= soc_max_kwh

  Non-negativity + grid/power limits:
    0 <= grid_import[h]   <= grid_limit_kw
    0 <= grid_export[h]   <= grid_limit_kw
    0 <= bat_charge[h]    <= bat_capacity_kw
    0 <= bat_discharge[h] <= bat_capacity_kw

  Complementarity (enforced via binary variables whenever tariffs or degeneracy
  could induce simultaneous import/export or charge/discharge):
    grid_import[h] <= grid_limit_kw * y_grid[h]
    grid_export[h] <= grid_limit_kw * (1 - y_grid[h])
    bat_charge[h]  <= bat_capacity_kw * y_bat[h]
    bat_discharge[h] <= bat_capacity_kw * (1 - y_bat[h])
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from app.services.optimization.registry import OptimizationAlgorithm, registry
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    OptimizationStatusStr,
    ProblemInputs,
    Solution,
    aggregate_batteries,
    compute_dispatch_kpis,
    normalize_zero,
    validate_initial_soc,
)

try:
    from scipy.optimize import linprog as _linprog  # type: ignore[import-untyped]
    from scipy.sparse import csc_matrix as _csc_matrix  # type: ignore[import-untyped]

    _SCIPY_AVAILABLE = True
except ImportError:
    _SCIPY_AVAILABLE = False

_BATTERY_TYPES = {"BATTERY"}
_ZERO_TOL = 1e-9
_SIMULTANEOUS_TOL = 1e-6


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


def _build_base_lp_matrices(
    n_steps: int,
    dt_hours: float,
    pv_kw: list[float],
    dem_kw: list[float],
    imp_prices: list[float],
    exp_prices: list[float],
    glim: float,
    bat_kw: float,
    soc_min_kwh: float,
    soc_max_kwh: float,
    soc_0: float,
    eta_c: float,
    eta_d: float,
    demand_charge_eur_per_kw: float = 0.0,
) -> tuple[
    np.ndarray,
    list[int],
    list[int],
    list[float],
    np.ndarray,
    list[tuple[float, float]],
]:
    """Construct objective vector, sparse equality triplets, RHS, and bounds."""
    has_peak_var = demand_charge_eur_per_kw > 0.0
    n_vars = 5 * n_steps + (1 if has_peak_var else 0)
    c = np.zeros(n_vars, dtype=np.float64)
    bounds: list[tuple[float, float]] = []

    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    b_eq = np.zeros(2 * n_steps, dtype=np.float64)

    eta_c_dt = eta_c * dt_hours
    inv_eta_d_dt = dt_hours / eta_d

    for h in range(n_steps):
        base = h * 5
        gi_col, ge_col, bc_col, bd_col, sc_col = (
            base,
            base + 1,
            base + 2,
            base + 3,
            base + 4,
        )

        c[gi_col] = imp_prices[h] * dt_hours
        c[ge_col] = -exp_prices[h] * dt_hours

        bounds.append((0.0, glim))
        bounds.append((0.0, glim))
        bounds.append((0.0, bat_kw))
        bounds.append((0.0, bat_kw))
        bounds.append((soc_min_kwh, soc_max_kwh))

        # Row h: gi - ge + bd - bc = dem - pv
        rows.extend((h, h, h, h))
        cols.extend((gi_col, ge_col, bd_col, bc_col))
        vals.extend((1.0, -1.0, 1.0, -1.0))
        b_eq[h] = dem_kw[h] - pv_kw[h]

        # Row n_steps + h: soc[h] - soc[h-1] - bc*eta_c*dt + bd*(dt/eta_d) = 0 (or soc_0)
        row_soc = n_steps + h
        rows.extend((row_soc, row_soc, row_soc))
        cols.extend((sc_col, bc_col, bd_col))
        vals.extend((1.0, -eta_c_dt, inv_eta_d_dt))
        if h == 0:
            b_eq[row_soc] = soc_0
        else:
            rows.append(row_soc)
            cols.append((h - 1) * 5 + 4)
            vals.append(-1.0)
            b_eq[row_soc] = 0.0

    if has_peak_var:
        p_peak_col = 5 * n_steps
        c[p_peak_col] = demand_charge_eur_per_kw
        bounds.append((0.0, glim))

    return c, rows, cols, vals, b_eq, bounds


def _solve_with_complementarity(
    n_steps: int,
    c: np.ndarray,
    eq_rows: list[int],
    eq_cols: list[int],
    eq_vals: list[float],
    b_eq: np.ndarray,
    bounds: list[tuple[float, float]],
    glim: float,
    bat_kw: float,
    grid_bin_hours: list[int],
    bat_bin_hours: list[int],
    *,
    has_peak_var: bool = False,
) -> Any:
    """Solve LP or MILP (with optional peak-import variable and complementarity binaries) via HiGHS."""
    n_base = int(len(c))
    n_eq = 2 * n_steps
    n_grid_bin = len(grid_bin_hours)
    n_bat_bin = len(bat_bin_hours)
    n_bin = n_grid_bin + n_bat_bin
    n_peak_ub = n_steps if has_peak_var else 0
    n_ub = n_peak_ub + 2 * n_bin

    if n_ub == 0:
        a_eq = _csc_matrix((eq_vals, (eq_rows, eq_cols)), shape=(n_eq, n_base))
        return _linprog(c, A_eq=a_eq, b_eq=b_eq, bounds=bounds, method="highs")

    n_total = n_base + n_bin
    c_ext = np.zeros(n_total, dtype=np.float64)
    c_ext[:n_base] = c
    bounds_ext = list(bounds) + [(0.0, 1.0)] * n_bin

    a_eq = _csc_matrix((eq_vals, (eq_rows, eq_cols)), shape=(n_eq, n_total))

    ub_rows: list[int] = []
    ub_cols: list[int] = []
    ub_vals: list[float] = []
    b_ub = np.zeros(n_ub, dtype=np.float64)

    row_idx = 0
    if has_peak_var:
        p_peak_col = 5 * n_steps
        for h in range(n_steps):
            gi_col = h * 5 + 0
            # gi[h] - p_peak <= 0
            ub_rows.extend((row_idx, row_idx))
            ub_cols.extend((gi_col, p_peak_col))
            ub_vals.extend((1.0, -1.0))
            b_ub[row_idx] = 0.0
            row_idx += 1

    bin_col = n_base

    for h in grid_bin_hours:
        gi_col = h * 5 + 0
        ge_col = h * 5 + 1
        # gi - glim * y <= 0
        ub_rows.extend((row_idx, row_idx))
        ub_cols.extend((gi_col, bin_col))
        ub_vals.extend((1.0, -glim))
        b_ub[row_idx] = 0.0
        row_idx += 1
        # ge + glim * y <= glim
        ub_rows.extend((row_idx, row_idx))
        ub_cols.extend((ge_col, bin_col))
        ub_vals.extend((1.0, glim))
        b_ub[row_idx] = glim
        row_idx += 1
        bin_col += 1

    for h in bat_bin_hours:
        bc_col = h * 5 + 2
        bd_col = h * 5 + 3
        # bc - bat_kw * y <= 0
        ub_rows.extend((row_idx, row_idx))
        ub_cols.extend((bc_col, bin_col))
        ub_vals.extend((1.0, -bat_kw))
        b_ub[row_idx] = 0.0
        row_idx += 1
        # bd + bat_kw * y <= bat_kw
        ub_rows.extend((row_idx, row_idx))
        ub_cols.extend((bd_col, bin_col))
        ub_vals.extend((1.0, bat_kw))
        b_ub[row_idx] = bat_kw
        row_idx += 1
        bin_col += 1

    a_ub = _csc_matrix((ub_vals, (ub_rows, ub_cols)), shape=(n_ub, n_total))
    if n_bin == 0:
        return _linprog(
            c_ext,
            A_ub=a_ub,
            b_ub=b_ub,
            A_eq=a_eq,
            b_eq=b_eq,
            bounds=bounds_ext,
            method="highs",
        )

    integrality = np.zeros(n_total, dtype=np.int8)
    integrality[n_base:] = 1
    return _linprog(
        c_ext,
        A_ub=a_ub,
        b_ub=b_ub,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=bounds_ext,
        integrality=integrality,
        method="highs",
    )


def _cleanup_degenerate_solution(
    x: np.ndarray,
    n_steps: int,
    glim: float,
    bat_kw: float,
    soc_min_kwh: float,
    soc_max_kwh: float,
    eta_c: float,
    eta_d: float,
) -> tuple[np.ndarray, list[int], list[int]]:
    """Cancel degenerate simultaneous flows and report any remaining violations."""
    cleaned = np.array(x[: 5 * n_steps], dtype=np.float64, copy=True)
    unit_roundtrip = abs(eta_c * eta_d - 1.0) <= 1e-12
    violating_grid: list[int] = []
    violating_bat: list[int] = []

    for h in range(n_steps):
        base = h * 5
        gi = min(glim, max(0.0, float(cleaned[base + 0])))
        ge = min(glim, max(0.0, float(cleaned[base + 1])))
        bc = min(bat_kw, max(0.0, float(cleaned[base + 2])))
        bd = min(bat_kw, max(0.0, float(cleaned[base + 3])))
        sc = min(soc_max_kwh, max(soc_min_kwh, float(cleaned[base + 4])))

        if gi > 0.0 and ge > 0.0:
            net_grid = gi - ge
            if net_grid >= 0.0:
                gi, ge = net_grid, 0.0
            else:
                gi, ge = 0.0, -net_grid

        if bc > _ZERO_TOL and bd > _ZERO_TOL:
            if unit_roundtrip:
                net_bat = bc - bd
                if net_bat >= 0.0:
                    bc, bd = net_bat, 0.0
                else:
                    bc, bd = 0.0, -net_bat
            elif min(bc, bd) <= _SIMULTANEOUS_TOL:
                if bc >= bd:
                    bd = 0.0
                else:
                    bc = 0.0
            else:
                violating_bat.append(h)

        if gi <= _ZERO_TOL:
            gi = 0.0
        if ge <= _ZERO_TOL:
            ge = 0.0
        if bc <= _ZERO_TOL:
            bc = 0.0
        if bd <= _ZERO_TOL:
            bd = 0.0

        if gi > _SIMULTANEOUS_TOL and ge > _SIMULTANEOUS_TOL:
            violating_grid.append(h)

        cleaned[base + 0] = gi
        cleaned[base + 1] = ge
        cleaned[base + 2] = bc
        cleaned[base + 3] = bd
        cleaned[base + 4] = sc

    return cleaned, violating_grid, violating_bat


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
        status "optimal" if scipy HiGHS succeeded, "infeasible" or
        "error" otherwise.  Falls back to rule_based with
        status="fallback" when scipy is not installed.
    """
    battery = aggregate_batteries(inputs.assets)
    soc_0 = validate_initial_soc(initial_soc, battery)

    if not _SCIPY_AVAILABLE:
        from app.services.optimization.algorithms.rule_based import solve_rule_based

        sol = solve_rule_based(inputs, initial_soc=soc_0 if battery else None)
        return Solution(
            algorithm="milp",
            status="fallback",
            dispatch=sol.dispatch,
            kpis=sol.kpis,
            solve_time_s=sol.solve_time_s,
            metadata={"fallback_reason": "scipy not available"},
        )

    t0 = time.perf_counter()
    n_steps = inputs.horizon_steps
    dt_hours = float(inputs.step_minutes) / 60.0

    if battery is not None:
        bat_kw = battery.capacity_kw
        soc_min_kwh = battery.soc_min_kwh
        soc_max_kwh = battery.soc_max_kwh
        eta_c = battery.charge_efficiency
        eta_d = battery.discharge_efficiency
        has_battery = True
    else:
        bat_kw = 0.0
        soc_min_kwh = 0.0
        soc_max_kwh = 0.0
        eta_c = 1.0
        eta_d = 1.0
        has_battery = False

    glim = inputs.grid_limit_kw
    pv_kw = [
        max(0.0, inputs.pv_forecast_p50[h] / dt_hours)
        if h < len(inputs.pv_forecast_p50)
        else 0.0
        for h in range(n_steps)
    ]
    dem_kw = [
        inputs.demand_forecast[h] / dt_hours if h < len(inputs.demand_forecast) else 0.0
        for h in range(n_steps)
    ]
    imp_prices = [
        inputs.tariffs.import_prices[h]
        if h < len(inputs.tariffs.import_prices)
        else 0.0
        for h in range(n_steps)
    ]
    exp_prices = [
        inputs.tariffs.export_prices[h]
        if h < len(inputs.tariffs.export_prices)
        else 0.0
        for h in range(n_steps)
    ]

    demand_charge = inputs.tariffs.demand_charge_eur_per_kw
    has_peak_var = demand_charge > 0.0

    c, eq_rows, eq_cols, eq_vals, b_eq, bounds = _build_base_lp_matrices(
        n_steps=n_steps,
        dt_hours=dt_hours,
        pv_kw=pv_kw,
        dem_kw=dem_kw,
        imp_prices=imp_prices,
        exp_prices=exp_prices,
        glim=glim,
        bat_kw=bat_kw,
        soc_min_kwh=soc_min_kwh,
        soc_max_kwh=soc_max_kwh,
        soc_0=soc_0,
        eta_c=eta_c,
        eta_d=eta_d,
        demand_charge_eur_per_kw=demand_charge,
    )

    # Identify hours where LP relaxation could arbitrage or burn energy via loss
    grid_bin_hours = (
        [h for h in range(n_steps) if imp_prices[h] < exp_prices[h]]
        if glim > 0.0
        else []
    )
    has_loss = eta_c * eta_d < 1.0 - 1e-12
    bat_bin_hours = (
        [h for h in range(n_steps) if imp_prices[h] <= 0.0 or exp_prices[h] <= 0.0]
        if (has_battery and bat_kw > 0.0 and has_loss)
        else []
    )

    cleaned_x: np.ndarray | None = None
    unresolved_violations = False

    try:
        result = _solve_with_complementarity(
            n_steps=n_steps,
            c=c,
            eq_rows=eq_rows,
            eq_cols=eq_cols,
            eq_vals=eq_vals,
            b_eq=b_eq,
            bounds=bounds,
            glim=glim,
            bat_kw=bat_kw,
            grid_bin_hours=grid_bin_hours,
            bat_bin_hours=bat_bin_hours,
            has_peak_var=has_peak_var,
        )
        grid_bin_set = set(grid_bin_hours)
        bat_bin_set = set(bat_bin_hours)
        max_refinements = 2 * n_steps
        refinements = 0

        while (
            result.status == 0
            and result.x is not None
            and bool(np.all(np.isfinite(result.x)))
        ):
            cleaned_x, extra_grid_bins, extra_bat_bins = _cleanup_degenerate_solution(
                result.x,
                n_steps=n_steps,
                glim=glim,
                bat_kw=bat_kw,
                soc_min_kwh=soc_min_kwh,
                soc_max_kwh=soc_max_kwh,
                eta_c=eta_c,
                eta_d=eta_d,
            )
            if not extra_grid_bins and not extra_bat_bins:
                break

            new_grid_bins = [
                h for h in extra_grid_bins if glim > 0.0 and h not in grid_bin_set
            ]
            new_bat_bins = [
                h
                for h in extra_bat_bins
                if has_battery and bat_kw > 0.0 and h not in bat_bin_set
            ]
            if (
                not new_grid_bins and not new_bat_bins
            ) or refinements >= max_refinements:
                unresolved_violations = True
                break

            grid_bin_set.update(new_grid_bins)
            bat_bin_set.update(new_bat_bins)
            grid_bin_hours = sorted(grid_bin_set)
            bat_bin_hours = sorted(bat_bin_set)
            refinements += 1

            result = _solve_with_complementarity(
                n_steps=n_steps,
                c=c,
                eq_rows=eq_rows,
                eq_cols=eq_cols,
                eq_vals=eq_vals,
                b_eq=b_eq,
                bounds=bounds,
                glim=glim,
                bat_kw=bat_kw,
                grid_bin_hours=grid_bin_hours,
                bat_bin_hours=bat_bin_hours,
                has_peak_var=has_peak_var,
            )
    except Exception as exc:
        solve_time = max(0.0, time.perf_counter() - t0)
        from app.services.optimization.algorithms.rule_based import solve_rule_based

        fallback = solve_rule_based(inputs, initial_soc=soc_0 if has_battery else None)
        return Solution(
            algorithm="milp",
            status="error",
            dispatch=fallback.dispatch,
            kpis=fallback.kpis,
            solve_time_s=normalize_zero(round(solve_time, 6)),
            metadata={"error": str(exc), "fallback": "rule_based"},
        )

    solve_time = max(0.0, time.perf_counter() - t0)

    if (
        result.status != 0
        or result.x is None
        or not bool(np.all(np.isfinite(result.x)))
        or cleaned_x is None
        or unresolved_violations
    ):
        status_map: dict[int, OptimizationStatusStr] = {
            1: "error",
            2: "infeasible",
            3: "infeasible",
            4: "error",
        }
        opt_status: OptimizationStatusStr = (
            "error" if unresolved_violations else status_map.get(result.status, "error")
        )
        from app.services.optimization.algorithms.rule_based import solve_rule_based

        fallback = solve_rule_based(inputs, initial_soc=soc_0 if has_battery else None)
        meta: dict[str, Any] = {
            "scipy_status": int(result.status),
            "scipy_message": str(result.message),
            "fallback": "rule_based",
        }
        if unresolved_violations:
            meta["complementarity_violation"] = True
        return Solution(
            algorithm="milp",
            status=opt_status,
            dispatch=fallback.dispatch,
            kpis=fallback.kpis,
            solve_time_s=normalize_zero(round(solve_time, 6)),
            metadata=meta,
        )

    dispatch: list[HourlyDispatch] = []
    for h in range(n_steps):
        base = h * 5
        dispatch.append(
            HourlyDispatch(
                hour=h,
                pv_kw=normalize_zero(round(pv_kw[h], 6)),
                battery_charge_kw=normalize_zero(round(float(cleaned_x[base + 2]), 6)),
                battery_discharge_kw=normalize_zero(
                    round(float(cleaned_x[base + 3]), 6)
                ),
                grid_import_kw=normalize_zero(round(float(cleaned_x[base + 0]), 6)),
                grid_export_kw=normalize_zero(round(float(cleaned_x[base + 1]), 6)),
                battery_soc=normalize_zero(round(float(cleaned_x[base + 4]), 6)),
            )
        )

    kpis = compute_dispatch_kpis(
        dispatch,
        inputs.tariffs,
        inputs.pv_forecast_p50,
        step_minutes=inputs.step_minutes,
    )
    n_binaries = len(grid_bin_hours) + len(bat_bin_hours)
    solution_metadata: dict[str, Any] = {
        "solver": "scipy-highs",
        "n_variables": int(len(c)) + n_binaries,
        "n_binary_variables": n_binaries,
        "n_constraints_eq": 2 * n_steps,
        "battery_count": battery.battery_count if battery is not None else 0,
    }
    if has_peak_var:
        solution_metadata["demand_charge_eur_per_kw"] = demand_charge
        solution_metadata["n_constraints_ub_peak"] = n_steps

    return Solution(
        algorithm="milp",
        status="optimal",
        dispatch=dispatch,
        kpis=kpis,
        solve_time_s=normalize_zero(round(solve_time, 6)),
        metadata=solution_metadata,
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
                "LP/MILP optimal dispatch via scipy.optimize.linprog (HiGHS backend). "
                "Minimises grid cost subject to energy balance, SoC dynamics, and "
                "non-simultaneity constraints."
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
