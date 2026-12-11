"""Comprehensive tests for two-stage stochastic & CVaR-constrained dispatch."""

from __future__ import annotations

import ast
import copy
import math
import random
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import stochastic_dispatch as sd
from app.services.calculations.stochastic_dispatch import (
    calculate_stochastic_dispatch,
    compute_cvar_pareto_frontier,
    compute_discrete_cvar,
    solve_rolling_stochastic_dispatch,
    solve_stochastic_dispatch,
)


def _base_payload(
    *,
    risk_aversion: float = 0.0,
    cvar_alpha: float = 0.90,
    battery: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a 4-hour 3-scenario asymmetric-imbalance benchmark payload."""
    return {
        "dt_hours": 1.0,
        "grid_import_limit_kw": 100.0,
        "grid_export_limit_kw": 60.0,
        "da_import_price_eur_per_kwh": [0.10, 0.15, 0.25, 0.18],
        "da_export_price_eur_per_kwh": [0.08, 0.12, 0.20, 0.14],
        "risk_aversion": risk_aversion,
        "cvar_alpha": cvar_alpha,
        "voll_eur_per_kwh": 5.0,
        "battery": battery
        if battery is not None
        else {
            "capacity_kwh": 40.0,
            "max_charge_kw": 20.0,
            "max_discharge_kw": 20.0,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "soc_min_fraction": 0.10,
            "soc_max_fraction": 0.90,
            "initial_soc_fraction": 0.50,
            "terminal_soc_mode": "at_least_initial",
            "degradation_eur_per_kwh": 0.005,
        },
        "scenarios": [
            {
                "scenario_id": "low_load",
                "probability": 0.45,
                "demand_kw": [12.0, 14.0, 18.0, 12.0],
                "pv_kw": [0.0, 10.0, 18.0, 6.0],
                "imb_deficit_price_eur_per_kwh": [0.18, 0.24, 0.36, 0.26],
                "imb_surplus_price_eur_per_kwh": [0.02, 0.02, 0.03, 0.02],
            },
            {
                "scenario_id": "nominal",
                "probability": 0.45,
                "demand_kw": [20.0, 26.0, 34.0, 24.0],
                "pv_kw": [0.0, 6.0, 10.0, 3.0],
                "imb_deficit_price_eur_per_kwh": [0.24, 0.34, 0.50, 0.35],
                "imb_surplus_price_eur_per_kwh": [0.02, 0.02, 0.04, 0.02],
            },
            {
                "scenario_id": "spike_tail",
                "probability": 0.10,
                "demand_kw": [34.0, 52.0, 72.0, 46.0],
                "pv_kw": [0.0, 1.0, 2.0, 0.0],
                "imb_deficit_price_eur_per_kwh": [0.45, 0.65, 0.95, 0.55],
                "imb_surplus_price_eur_per_kwh": [0.01, 0.01, 0.02, 0.01],
            },
        ],
    }


def _solve_dense_lp_oracle(payload: dict[str, Any]) -> dict[str, Any]:
    """Independent dense NumPy LP oracle for cross-checking the sparse solver."""
    dt = float(payload.get("dt_hours", 1.0))
    p_imp_max = float(payload.get("grid_import_limit_kw", 1000.0))
    p_exp_max = float(payload.get("grid_export_limit_kw", 1000.0))
    lam = float(payload.get("risk_aversion", 0.0))
    alpha = float(payload.get("cvar_alpha", 0.90))
    voll = float(payload.get("voll_eur_per_kwh", 5.0))
    curt_cost = float(payload.get("pv_curtailment_cost_eur_per_kwh", 0.0))
    dem_chg = float(payload.get("demand_charge_eur_per_kw", 0.0))
    allow_curt = bool(payload.get("allow_pv_curtailment", True))
    allow_shed = bool(payload.get("allow_load_shedding", True))

    bat = payload.get("battery") or {}
    e_cap = float(bat.get("capacity_kwh", 0.0))
    p_ch_max = float(bat.get("max_charge_kw", bat.get("max_power_kw", 0.0)))
    p_dis_max = float(bat.get("max_discharge_kw", bat.get("max_power_kw", 0.0)))
    eta_ch = float(bat.get("charge_efficiency", 0.95))
    eta_dis = float(bat.get("discharge_efficiency", 0.95))
    soc_min = float(bat.get("soc_min_fraction", 0.10)) * e_cap
    soc_max = float(bat.get("soc_max_fraction", 0.90)) * e_cap
    soc_init = float(bat.get("initial_soc_fraction", 0.50)) * e_cap
    rho = 1.0 - float(bat.get("self_discharge_rate_per_hour", 0.0)) * dt
    term_mode = str(bat.get("terminal_soc_mode", "free"))
    deg = float(bat.get("degradation_eur_per_kwh", 0.0))
    if e_cap == 0.0:
        p_ch_max = p_dis_max = soc_min = soc_max = soc_init = 0.0

    scens = payload["scenarios"]
    S = len(scens)
    T = len(scens[0]["demand_kw"])
    raw_probs = [float(s["probability"]) for s in scens]
    prob_sum = math.fsum(raw_probs)
    probs = [p / prob_sum for p in raw_probs]

    # Variables:
    # 0..T-1: da_buy, T..2T-1: da_sell
    # per s: imb_up(T), imb_dn(T), ch(T), dis(T), soc(T), curt(T), shed(T), peak(1)
    # tail: eta(1), u(S)
    stride = 7 * T + 1
    eta_idx = 2 * T + S * stride
    n_vars = eta_idx + 1 + S

    bounds: list[tuple[float | None, float | None]] = [(0.0, 0.0)] * n_vars
    for t in range(T):
        bounds[t] = (0.0, p_imp_max)
        bounds[T + t] = (0.0, p_exp_max)

    imb_ub = p_imp_max + p_exp_max
    for s_idx, s in enumerate(scens):
        base = 2 * T + s_idx * stride
        pv_s = s.get("pv_kw", [0.0] * T)
        for t in range(T):
            bounds[base + t] = (0.0, imb_ub)
            bounds[base + T + t] = (0.0, imb_ub)
            bounds[base + 2 * T + t] = (0.0, p_ch_max)
            bounds[base + 3 * T + t] = (0.0, p_dis_max)
            if t == T - 1 and e_cap > 0.0:
                if term_mode == "cyclic":
                    bounds[base + 4 * T + t] = (soc_init, soc_init)
                elif term_mode == "at_least_initial":
                    bounds[base + 4 * T + t] = (soc_init, soc_max)
                else:
                    bounds[base + 4 * T + t] = (soc_min, soc_max)
            else:
                bounds[base + 4 * T + t] = (soc_min, soc_max)
            bounds[base + 5 * T + t] = (0.0, float(pv_s[t]) if allow_curt else 0.0)
            bounds[base + 6 * T + t] = (
                0.0,
                float(s["demand_kw"][t]) if allow_shed else 0.0,
            )
        bounds[base + 7 * T] = (0.0, p_imp_max)

    bounds[eta_idx] = (None, None)
    for s_idx in range(S):
        bounds[eta_idx + 1 + s_idx] = (0.0, None)

    eq_rows: list[np.ndarray[Any, Any]] = []
    eq_rhs: list[float] = []
    ub_rows: list[np.ndarray[Any, Any]] = []
    ub_rhs: list[float] = []

    cost_vecs: list[np.ndarray[Any, Any]] = []
    for s_idx, s in enumerate(scens):
        base = 2 * T + s_idx * stride
        pv_s = s.get("pv_kw", [0.0] * T)
        da_imp = (
            s.get("da_import_price_eur_per_kwh")
            or payload["da_import_price_eur_per_kwh"]
        )
        da_exp = (
            s.get("da_export_price_eur_per_kwh")
            or payload.get("da_export_price_eur_per_kwh")
            or da_imp
        )
        imb_def = (
            s.get("imb_deficit_price_eur_per_kwh")
            or payload["imb_deficit_price_eur_per_kwh"]
        )
        imb_sur = (
            s.get("imb_surplus_price_eur_per_kwh")
            or payload["imb_surplus_price_eur_per_kwh"]
        )

        c_s = np.zeros(n_vars, dtype=np.float64)
        for t in range(T):
            # Energy balance: da_buy - da_sell + imb_up - imb_dn - ch + dis - curt + shed = d - pv
            row = np.zeros(n_vars, dtype=np.float64)
            row[t] = 1.0
            row[T + t] = -1.0
            row[base + t] = 1.0
            row[base + T + t] = -1.0
            row[base + 2 * T + t] = -1.0
            row[base + 3 * T + t] = 1.0
            row[base + 5 * T + t] = -1.0
            row[base + 6 * T + t] = 1.0
            eq_rows.append(row)
            eq_rhs.append(float(s["demand_kw"][t]) - float(pv_s[t]))

            # SoC balance
            srow = np.zeros(n_vars, dtype=np.float64)
            srow[base + 4 * T + t] = 1.0
            if t > 0:
                srow[base + 4 * T + t - 1] = -rho
            if e_cap > 0.0:
                srow[base + 2 * T + t] = -eta_ch * dt
                srow[base + 3 * T + t] = dt / eta_dis
            eq_rows.append(srow)
            eq_rhs.append(rho * soc_init if t == 0 else 0.0)

            # Grid import & export limits: -p_exp_max <= net_grid <= p_imp_max
            g_imp = np.zeros(n_vars, dtype=np.float64)
            g_imp[t] = 1.0
            g_imp[T + t] = -1.0
            g_imp[base + t] = 1.0
            g_imp[base + T + t] = -1.0
            ub_rows.append(g_imp)
            ub_rhs.append(p_imp_max)

            ub_rows.append(-g_imp)
            ub_rhs.append(p_exp_max)

            # Peak demand: net_grid - peak <= 0
            p_row = g_imp.copy()
            p_row[base + 7 * T] = -1.0
            ub_rows.append(p_row)
            ub_rhs.append(0.0)

            # Scenario cost coefficients
            c_s[t] += float(da_imp[t]) * dt
            c_s[T + t] -= float(da_exp[t]) * dt
            c_s[base + t] += float(imb_def[t]) * dt
            c_s[base + T + t] -= float(imb_sur[t]) * dt
            c_s[base + 2 * T + t] += deg * dt
            c_s[base + 3 * T + t] += deg * dt
            c_s[base + 5 * T + t] += curt_cost * dt
            c_s[base + 6 * T + t] += voll * dt

        c_s[base + 7 * T] += dem_chg
        cost_vecs.append(c_s)

        # CVaR epigraph: c_s^T x - eta - u_s <= 0
        cv_row = c_s.copy()
        cv_row[eta_idx] = -1.0
        cv_row[eta_idx + 1 + s_idx] = -1.0
        ub_rows.append(cv_row)
        ub_rhs.append(0.0)

    obj = np.zeros(n_vars, dtype=np.float64)
    for s_idx in range(S):
        obj += (1.0 - lam) * probs[s_idx] * cost_vecs[s_idx]
    obj[eta_idx] += lam
    for s_idx in range(S):
        obj[eta_idx + 1 + s_idx] += lam * probs[s_idx] / (1.0 - alpha)

    res = linprog(
        obj,
        A_ub=np.vstack(ub_rows),
        b_ub=np.array(ub_rhs, dtype=np.float64),
        A_eq=np.vstack(eq_rows),
        b_eq=np.array(eq_rhs, dtype=np.float64),
        bounds=bounds,
        method="highs",
    )
    assert res.success and res.x is not None
    x = np.asarray(res.x, dtype=np.float64)
    scen_costs = [float(np.dot(cost_vecs[s_idx], x)) for s_idx in range(S)]
    stats = compute_discrete_cvar(scen_costs, probs, alpha)
    return {
        "objective_eur": float(res.fun),
        "expected_cost_eur": stats["expected_cost_eur"],
        "cvar_eur": stats["cvar_eur"],
        "da_net_kw": [float(x[t] - x[T + t]) for t in range(T)],
    }


# ---------------------------------------------------------------------------
# 1. Purity & AST Hygiene Tests
# ---------------------------------------------------------------------------
class TestModulePurityAndHygiene:
    def test_zero_bare_sum_calls_and_pure_imports(self) -> None:
        source_path = Path(sd.__file__).resolve()
        tree = ast.parse(source_path.read_text(encoding="utf-8"))

        bare_sum_lines: list[int] = []
        forbidden_imports: list[str] = []
        forbidden_prefixes = (
            "sqlalchemy",
            "fastapi",
            "celery",
            "httpx",
            "requests",
            "os",
            "pathlib",
            "io",
            "logging",
            "app.models",
            "app.repositories",
            "app.db",
            "app.core",
            "app.api",
        )

        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "sum"
            ):
                bare_sum_lines.append(node.lineno)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(forbidden_prefixes):
                        forbidden_imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                if node.module.startswith(forbidden_prefixes):
                    forbidden_imports.append(node.module)

        assert bare_sum_lines == [], f"Found bare sum() calls at lines {bare_sum_lines}"
        assert forbidden_imports == [], f"Found forbidden imports: {forbidden_imports}"


# ---------------------------------------------------------------------------
# 2. Analytical Closed-Form & Dense LP Oracle Verification
# ---------------------------------------------------------------------------
class TestAnalyticalAndOracleVerification:
    def test_closed_form_newsvendor_brp_exact_ws_rp_eev_vss_evpi(self) -> None:
        """Exact hand-derived 1-step BRP imbalance benchmark."""
        payload: dict[str, Any] = {
            "dt_hours": 1.0,
            "grid_import_limit_kw": 100.0,
            "grid_export_limit_kw": 100.0,
            "da_import_price_eur_per_kwh": [0.10],
            "da_export_price_eur_per_kwh": [0.10],
            "imb_deficit_price_eur_per_kwh": [0.30],
            "imb_surplus_price_eur_per_kwh": [0.02],
            "risk_aversion": 0.0,
            "cvar_alpha": 0.70,
            "scenarios": [
                {"scenario_id": "low", "probability": 0.3, "demand_kw": [10.0]},
                {"scenario_id": "mid", "probability": 0.4, "demand_kw": [20.0]},
                {"scenario_id": "high", "probability": 0.3, "demand_kw": [40.0]},
            ],
        }
        result = calculate_stochastic_dispatch(payload)
        sv = result["stochastic_value"]

        # Critical fractile (0.30 - 0.10) / (0.30 - 0.02) = 5/7 = 0.7143 > 0.70 -> x* = 40
        assert result["dispatch"]["first_stage"]["da_buy_kw"] == pytest.approx(
            [40.0], abs=1e-7
        )
        assert result["ev_first_stage"]["da_buy_kw"] == pytest.approx([23.0], abs=1e-7)

        assert sv["ws_expected_cost_eur"] == pytest.approx(2.30, abs=1e-9)
        assert sv["ev_deterministic_cost_eur"] == pytest.approx(2.30, abs=1e-9)
        assert sv["rp_neutral_expected_cost_eur"] == pytest.approx(3.66, abs=1e-9)
        assert sv["eev_expected_cost_eur"] == pytest.approx(3.728, abs=1e-9)
        assert sv["evpi_eur"] == pytest.approx(1.36, abs=1e-9)
        assert sv["vss_eur"] == pytest.approx(0.068, abs=1e-9)
        assert sv["ws_expected_cost_eur"] < sv["rp_neutral_expected_cost_eur"]
        assert sv["rp_neutral_expected_cost_eur"] < sv["eev_expected_cost_eur"]
        assert sv["evpi_eur"] > 0.0
        assert sv["vss_eur"] > 0.0

        # Risk-neutral comparison has zero premium and zero CVaR reduction
        rc = result["risk_comparison"]
        assert rc["expected_cost_premium_eur"] == 0.0
        assert rc["cvar_reduction_eur"] == 0.0

    @pytest.mark.parametrize("risk_aversion", [0.0, 0.35, 0.75, 1.0])
    def test_matches_independent_dense_lp_oracle(self, risk_aversion: float) -> None:
        payload = _base_payload(risk_aversion=risk_aversion, cvar_alpha=0.80)
        payload["demand_charge_eur_per_kw"] = 0.15
        payload["pv_curtailment_cost_eur_per_kwh"] = 0.01
        payload["battery"]["self_discharge_rate_per_hour"] = 0.002
        # Add scenario-dependent DA prices as well
        payload["scenarios"][0]["da_import_price_eur_per_kwh"] = [
            0.09,
            0.13,
            0.22,
            0.16,
        ]
        payload["scenarios"][0]["da_export_price_eur_per_kwh"] = [
            0.07,
            0.11,
            0.18,
            0.13,
        ]
        payload["scenarios"][2]["da_import_price_eur_per_kwh"] = [
            0.12,
            0.17,
            0.28,
            0.21,
        ]
        payload["scenarios"][2]["da_export_price_eur_per_kwh"] = [
            0.09,
            0.13,
            0.22,
            0.16,
        ]

        sparse_res = solve_stochastic_dispatch(payload)
        dense_res = _solve_dense_lp_oracle(payload)

        assert sparse_res["objective_eur"] == pytest.approx(
            dense_res["objective_eur"], rel=1e-6, abs=1e-6
        )
        assert sparse_res["cvar_eur"] == pytest.approx(
            dense_res["cvar_eur"], rel=1e-5, abs=1e-5
        )
        if risk_aversion < 1.0:
            assert sparse_res["expected_cost_eur"] == pytest.approx(
                dense_res["expected_cost_eur"], rel=1e-5, abs=1e-5
            )
            assert sparse_res["first_stage"]["da_net_kw"] == pytest.approx(
                dense_res["da_net_kw"], abs=1e-4
            )
        if risk_aversion > 0.0:
            assert sparse_res["lp_cvar_eur"] is not None
            assert sparse_res["lp_cvar_eur"] == pytest.approx(
                sparse_res["cvar_eur"], rel=1e-6, abs=1e-6
            )


# ---------------------------------------------------------------------------
# 3. CVaR Exact Formula & Pareto Frontier Monotonicity
# ---------------------------------------------------------------------------
class TestCvarAndParetoFrontier:
    def test_discrete_cvar_exact_jump_and_fractional_tail(self) -> None:
        # 4 equal scenarios: costs [10, 20, 30, 50], alpha = 0.75 (exact jump at 30)
        res_jump = compute_discrete_cvar(
            [10.0, 20.0, 30.0, 50.0], [0.25, 0.25, 0.25, 0.25], alpha=0.75
        )
        assert res_jump["expected_cost_eur"] == pytest.approx(27.5, abs=1e-12)
        assert res_jump["var_eur"] == pytest.approx(30.0, abs=1e-12)
        assert res_jump["cvar_eur"] == pytest.approx(50.0, abs=1e-12)

        # alpha = 0.50 -> upper 0.50 tail is 0.25*50 + 0.25*30 -> mean 40.0
        res_half = compute_discrete_cvar(
            [10.0, 20.0, 30.0, 50.0], [0.25, 0.25, 0.25, 0.25], alpha=0.50
        )
        assert res_half["var_eur"] == pytest.approx(20.0, abs=1e-12)
        assert res_half["cvar_eur"] == pytest.approx(40.0, abs=1e-12)

        # Fractional split: probs [0.5, 0.3, 0.2], costs [10, 40, 100], alpha = 0.70
        # Upper 0.30 tail: 0.20 at 100 + 0.10 at 40 => (20 + 4) / 0.30 = 80.0
        res_frac = compute_discrete_cvar(
            [10.0, 40.0, 100.0], [0.5, 0.3, 0.2], alpha=0.70
        )
        assert res_frac["var_eur"] == pytest.approx(40.0, abs=1e-12)
        assert res_frac["cvar_eur"] == pytest.approx(80.0, abs=1e-12)
        assert res_frac["worst_case_cost_eur"] == 100.0
        assert res_frac["best_case_cost_eur"] == 10.0

    def test_pareto_frontier_monotonicity_and_strict_risk_tradeoff(self) -> None:
        payload = _base_payload(risk_aversion=0.5, cvar_alpha=0.90)
        frontier = compute_cvar_pareto_frontier(
            payload, lambdas=[0.0, 0.25, 0.5, 0.75, 1.0]
        )

        assert frontier["status"] == "optimal"
        assert frontier["is_expected_cost_monotone"] is True
        assert frontier["is_cvar_monotone"] is True
        assert len(frontier["points"]) == 5

        points = frontier["points"]
        for i in range(1, len(points)):
            assert (
                points[i]["expected_cost_eur"]
                >= points[i - 1]["expected_cost_eur"] - 1e-6
            )
            assert points[i]["cvar_eur"] <= points[i - 1]["cvar_eur"] + 1e-6

        assert frontier["max_cvar_reduction_eur"] > 0.0
        assert frontier["max_expected_cost_premium_eur"] > 0.0

        # Also test default lambdas and unsorted lambdas
        default_frontier = compute_cvar_pareto_frontier(payload)
        assert [p["risk_aversion"] for p in default_frontier["points"]] == [
            0.0,
            0.25,
            0.5,
            0.75,
            1.0,
        ]
        unsorted_frontier = compute_cvar_pareto_frontier(
            payload, lambdas=[1.0, 0.0, 0.5]
        )
        assert [p["risk_aversion"] for p in unsorted_frontier["points"]] == [
            0.0,
            0.5,
            1.0,
        ]
        assert unsorted_frontier["is_expected_cost_monotone"] is True
        assert unsorted_frontier["is_cvar_monotone"] is True

    def test_risk_averse_calculate_shows_cvar_reduction_and_premium(self) -> None:
        payload = _base_payload(risk_aversion=0.85, cvar_alpha=0.90)
        res = calculate_stochastic_dispatch(payload)

        rc = res["risk_comparison"]
        sv = res["stochastic_value"]
        assert sv["evpi_eur"] > 0.0
        assert sv["vss_eur"] > 0.0
        assert rc["cvar_reduction_eur"] > 0.0
        assert rc["expected_cost_premium_eur"] > 0.0
        assert rc["rp_cvar_eur"] < rc["rp_neutral_cvar_eur"]
        assert rc["rp_expected_cost_eur"] > rc["rp_neutral_expected_cost_eur"]
        assert res["dispatch"]["lp_cvar_eur"] == pytest.approx(
            res["dispatch"]["cvar_eur"], rel=1e-6, abs=1e-6
        )


# ---------------------------------------------------------------------------
# 4. Physical Features, Edge Cases, Diagnostics & Immutability
# ---------------------------------------------------------------------------
class TestPhysicalFeaturesAndEdgeCases:
    @pytest.mark.parametrize("mode", ["free", "cyclic", "at_least_initial"])
    def test_terminal_soc_modes_and_self_discharge(self, mode: str) -> None:
        payload = _base_payload(risk_aversion=0.25, cvar_alpha=0.80)
        payload["battery"]["terminal_soc_mode"] = mode
        payload["battery"]["self_discharge_rate_per_hour"] = 0.01
        res = solve_stochastic_dispatch(payload)

        init_soc = 0.50 * 40.0
        for s_out in res["scenarios"]:
            assert s_out["max_energy_balance_residual_kw"] < 1e-8
            assert s_out["max_soc_residual_kwh"] < 1e-8
            term = s_out["battery_terminal_soc_kwh"]
            if mode == "cyclic":
                assert term == pytest.approx(init_soc, abs=1e-6)
            elif mode == "at_least_initial":
                assert term >= init_soc - 1e-6
            else:
                assert 4.0 - 1e-6 <= term <= 36.0 + 1e-6

    def test_zero_battery_and_max_power_fallback(self) -> None:
        no_bat = _base_payload()
        no_bat["battery"] = None
        res_none = solve_stochastic_dispatch(no_bat)
        for s_out in res_none["scenarios"]:
            assert all(v == 0.0 for v in s_out["battery_charge_kw"])
            assert all(v == 0.0 for v in s_out["battery_discharge_kw"])
            assert all(v == 0.0 for v in s_out["battery_soc_kwh"])
            assert s_out["max_energy_balance_residual_kw"] < 1e-8

        zero_cap = _base_payload(battery={"capacity_kwh": 0.0, "max_power_kw": 10.0})
        res_zero = solve_stochastic_dispatch(zero_cap)
        assert res_zero["expected_cost_eur"] == pytest.approx(
            res_none["expected_cost_eur"], abs=1e-8
        )

    def test_degenerate_single_scenario_ws_equals_rp_equals_eev(self) -> None:
        payload: dict[str, Any] = {
            "dt_hours": 0.25,
            "grid_import_limit_kw": 50.0,
            "grid_export_limit_kw": 30.0,
            "da_import_price_eur_per_kwh": [0.05, 0.12, 0.25, 0.10],
            "da_export_price_eur_per_kwh": [0.04, 0.10, 0.20, 0.08],
            "imb_deficit_price_eur_per_kwh": [0.20, 0.30, 0.50, 0.25],
            "imb_surplus_price_eur_per_kwh": [0.01, 0.02, 0.03, 0.01],
            "risk_aversion": 0.6,
            "cvar_alpha": 0.95,
            "battery": {
                "capacity_kwh": 20.0,
                "max_power_kw": 10.0,
                "terminal_soc_mode": "cyclic",
            },
            "scenarios": [
                {
                    "scenario_id": "only",
                    "probability": 1.0,
                    "demand_kw": [10.0, 15.0, 22.0, 12.0],
                    "pv_kw": [0.0, 5.0, 8.0, 2.0],
                }
            ],
        }
        res = calculate_stochastic_dispatch(payload)
        sv = res["stochastic_value"]
        assert sv["ws_expected_cost_eur"] == pytest.approx(
            sv["rp_neutral_expected_cost_eur"], abs=1e-8
        )
        assert sv["eev_expected_cost_eur"] == pytest.approx(
            sv["rp_neutral_expected_cost_eur"], abs=1e-8
        )
        assert sv["evpi_eur"] == pytest.approx(0.0, abs=1e-8)
        assert sv["vss_eur"] == pytest.approx(0.0, abs=1e-8)
        assert res["dispatch"]["var_eur"] == pytest.approx(
            res["dispatch"]["expected_cost_eur"], abs=1e-8
        )
        assert res["dispatch"]["cvar_eur"] == pytest.approx(
            res["dispatch"]["expected_cost_eur"], abs=1e-8
        )

    def test_pv_curtailment_load_shedding_and_infeasibility(self) -> None:
        # Tight grid limits force both PV curtailment and load shedding
        payload: dict[str, Any] = {
            "dt_hours": 1.0,
            "grid_import_limit_kw": 10.0,
            "grid_export_limit_kw": 5.0,
            "da_import_price_eur_per_kwh": [0.10, 0.10],
            "imb_deficit_price_eur_per_kwh": [0.20, 0.20],
            "imb_surplus_price_eur_per_kwh": [0.05, 0.05],
            "voll_eur_per_kwh": 4.0,
            "pv_curtailment_cost_eur_per_kwh": 0.02,
            "cost_budget_eur": 10.0,
            "peak_threshold_kw": 9.5,
            "scenarios": [
                {
                    "scenario_id": "excess_pv",
                    "probability": 0.4,
                    "demand_kw": [0.0, 5.0],
                    "pv_kw": [20.0, 0.0],
                },
                {
                    "scenario_id": "overload",
                    "probability": 0.6,
                    "demand_kw": [25.0, 8.0],
                    "pv_kw": [0.0, 0.0],
                },
            ],
        }
        res = solve_stochastic_dispatch(payload)
        s0, s1 = res["scenarios"]
        assert s0["pv_curtailment_kw"][0] == pytest.approx(15.0, abs=1e-7)
        assert s0["curtailment_cost_eur"] == pytest.approx(15.0 * 0.02, abs=1e-7)
        assert s1["load_shedding_kw"][0] == pytest.approx(15.0, abs=1e-7)
        assert s1["load_shedding_cost_eur"] == pytest.approx(15.0 * 4.0, abs=1e-7)

        diag = res["tail_diagnostics"]
        assert diag["load_shedding_prob"] == pytest.approx(0.6, abs=1e-9)
        assert diag["expected_load_shedding_kwh"] == pytest.approx(9.0, abs=1e-7)
        assert diag["expected_pv_curtailment_kwh"] == pytest.approx(6.0, abs=1e-7)
        assert diag["cost_budget_exceedance_prob"] == pytest.approx(0.6, abs=1e-9)
        assert diag["cost_budget_exceedance_count"] == 1
        assert diag["peak_threshold_exceedance_prob"] == pytest.approx(0.6, abs=1e-9)
        assert diag["peak_threshold_exceedance_count"] == 1

        # Disabling load shedding makes overload scenario physically infeasible
        infeasible_payload = copy.deepcopy(payload)
        infeasible_payload["allow_load_shedding"] = False
        with pytest.raises(ValueError, match="failed to solve"):
            solve_stochastic_dispatch(infeasible_payload)

    def test_negative_prices_and_demand_charge(self) -> None:
        payload: dict[str, Any] = {
            "dt_hours": 1.0,
            "grid_import_limit_kw": 40.0,
            "grid_export_limit_kw": 40.0,
            "da_import_price_eur_per_kwh": [-0.08, -0.05, 0.25, 0.30],
            "da_export_price_eur_per_kwh": [-0.08, -0.05, 0.25, 0.30],
            "imb_deficit_price_eur_per_kwh": [-0.02, -0.01, 0.45, 0.50],
            "imb_surplus_price_eur_per_kwh": [-0.15, -0.10, 0.05, 0.05],
            "demand_charge_eur_per_kw": 0.50,
            "risk_aversion": 0.4,
            "cvar_alpha": 0.75,
            "battery": {
                "capacity_kwh": 50.0,
                "max_charge_kw": 25.0,
                "max_discharge_kw": 25.0,
                "degradation_eur_per_kwh": 0.01,
            },
            "scenarios": [
                {
                    "scenario_id": "windy",
                    "probability": 0.5,
                    "demand_kw": [10.0, 12.0, 20.0, 18.0],
                    "pv_kw": [0.0, 5.0, 10.0, 0.0],
                },
                {
                    "scenario_id": "calm",
                    "probability": 0.5,
                    "demand_kw": [15.0, 18.0, 35.0, 30.0],
                    "pv_kw": [0.0, 2.0, 4.0, 0.0],
                },
            ],
        }
        res = calculate_stochastic_dispatch(payload)
        sv = res["stochastic_value"]
        assert sv["evpi_eur"] >= 0.0
        assert sv["vss_eur"] >= 0.0
        for s_out in res["dispatch"]["scenarios"]:
            assert s_out["max_energy_balance_residual_kw"] < 1e-7
            assert s_out["max_soc_residual_kwh"] < 1e-7
            assert s_out["demand_charge_eur"] == pytest.approx(
                0.50 * s_out["peak_import_kw"], abs=1e-7
            )
            for ch, dis in zip(
                s_out["battery_charge_kw"],
                s_out["battery_discharge_kw"],
                strict=True,
            ):
                assert ch * dis == 0.0

    def test_negative_price_full_battery_forbids_simultaneous_charge_discharge(
        self,
    ) -> None:
        """Round 13 reproducer: full lossy battery must not burn energy as waste heat."""
        payload: dict[str, Any] = {
            "dt_hours": 1.0,
            "grid_import_limit_kw": 100.0,
            "grid_export_limit_kw": 100.0,
            "da_import_price_eur_per_kwh": [-0.20],
            "da_export_price_eur_per_kwh": [-0.20],
            "imb_deficit_price_eur_per_kwh": [-0.20],
            "imb_surplus_price_eur_per_kwh": [-0.20],
            "battery": {
                "capacity_kwh": 100.0,
                "max_charge_kw": 50.0,
                "max_discharge_kw": 50.0,
                "charge_efficiency": 0.90,
                "discharge_efficiency": 0.90,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.90,
                "initial_soc_fraction": 0.90,
                "degradation_eur_per_kwh": 0.0,
            },
            "scenarios": [
                {
                    "scenario_id": "s0",
                    "probability": 1.0,
                    "demand_kw": [0.0],
                    "pv_kw": [0.0],
                }
            ],
        }

        res = solve_stochastic_dispatch(payload)
        s0 = res["scenarios"][0]
        assert s0["battery_charge_kw"] == [0.0]
        assert s0["battery_discharge_kw"] == [0.0]
        assert s0["total_cost_eur"] == pytest.approx(0.0, abs=1e-9)
        assert s0["battery_soc_kwh"] == pytest.approx([90.0], abs=1e-9)
        assert s0["max_energy_balance_residual_kw"] < 1e-9
        assert s0["max_soc_residual_kwh"] < 1e-9

        calc = calculate_stochastic_dispatch(payload)
        assert calc["dispatch"]["scenarios"][0]["battery_charge_kw"] == [0.0]
        assert calc["dispatch"]["scenarios"][0]["battery_discharge_kw"] == [0.0]
        assert calc["dispatch"]["expected_cost_eur"] == pytest.approx(0.0, abs=1e-9)
        assert calc["stochastic_value"]["ws_expected_cost_eur"] == pytest.approx(
            0.0, abs=1e-9
        )
        assert calc["stochastic_value"]["eev_expected_cost_eur"] == pytest.approx(
            0.0, abs=1e-9
        )

        rolling = solve_rolling_stochastic_dispatch(dict(payload, block_steps=1))
        assert rolling["scenarios"][0]["battery_charge_kw"] == [0.0]
        assert rolling["scenarios"][0]["battery_discharge_kw"] == [0.0]
        assert rolling["expected_cost_eur"] == pytest.approx(0.0, abs=1e-9)

    @pytest.mark.parametrize("risk_aversion", [0.0, 0.5, 1.0])
    def test_multi_step_negative_prices_enforce_mutual_exclusion_everywhere(
        self, risk_aversion: float
    ) -> None:
        """Multi-step/multi-scenario negative prices guarantee p_ch * p_dis == 0 on all paths."""
        payload: dict[str, Any] = {
            "dt_hours": 1.0,
            "grid_import_limit_kw": 120.0,
            "grid_export_limit_kw": 100.0,
            "risk_aversion": risk_aversion,
            "cvar_alpha": 0.75,
            "battery": {
                "capacity_kwh": 100.0,
                "max_charge_kw": 50.0,
                "max_discharge_kw": 50.0,
                "charge_efficiency": 0.90,
                "discharge_efficiency": 0.90,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.90,
                "initial_soc_fraction": 0.90,
                "degradation_eur_per_kwh": 0.0,
            },
            "scenarios": [
                {
                    "scenario_id": "deep_negative",
                    "probability": 0.6,
                    "demand_kw": [0.0, 5.0, 10.0, 15.0],
                    "pv_kw": [0.0, 0.0, 5.0, 0.0],
                    "da_import_price_eur_per_kwh": [-0.25, -0.20, -0.15, 0.20],
                    "da_export_price_eur_per_kwh": [-0.25, -0.20, -0.15, 0.18],
                    "imb_deficit_price_eur_per_kwh": [-0.15, -0.12, -0.05, 0.35],
                    "imb_surplus_price_eur_per_kwh": [-0.30, -0.25, -0.20, 0.05],
                },
                {
                    "scenario_id": "mild_negative_tail",
                    "probability": 0.4,
                    "demand_kw": [20.0, 30.0, 45.0, 50.0],
                    "pv_kw": [0.0, 0.0, 0.0, 0.0],
                    "da_import_price_eur_per_kwh": [-0.18, -0.10, 0.30, 0.45],
                    "da_export_price_eur_per_kwh": [-0.20, -0.12, 0.25, 0.40],
                    "imb_deficit_price_eur_per_kwh": [-0.05, 0.05, 0.55, 0.70],
                    "imb_surplus_price_eur_per_kwh": [-0.25, -0.18, 0.05, 0.05],
                },
            ],
        }

        calc = calculate_stochastic_dispatch(payload)
        sv = calc["stochastic_value"]
        assert sv["evpi_eur"] >= 0.0
        assert sv["vss_eur"] >= 0.0
        for sol_key in ("dispatch", "rp_neutral"):
            for s_out in calc[sol_key]["scenarios"]:
                assert s_out["max_energy_balance_residual_kw"] < 1e-7
                assert s_out["max_soc_residual_kwh"] < 1e-7
                for ch, dis in zip(
                    s_out["battery_charge_kw"],
                    s_out["battery_discharge_kw"],
                    strict=True,
                ):
                    assert ch * dis == 0.0

        rolling = solve_rolling_stochastic_dispatch(dict(payload, block_steps=2))
        for s_out in rolling["scenarios"]:
            assert s_out["max_energy_balance_residual_kw"] < 1e-7
            assert s_out["max_soc_residual_kwh"] < 1e-7
            for ch, dis in zip(
                s_out["battery_charge_kw"],
                s_out["battery_discharge_kw"],
                strict=True,
            ):
                assert ch * dis == 0.0

        if risk_aversion == 0.5:
            frontier = compute_cvar_pareto_frontier(payload, lambdas=[0.0, 0.5, 1.0])
            assert frontier["is_expected_cost_monotone"] is True
            assert frontier["is_cvar_monotone"] is True

    def test_pure_cvar_tie_breaker_enforces_exclusivity_in_non_tail_scenario(
        self,
    ) -> None:
        """Pure CVaR (lambda=1.0) tie-breaker must also prevent non-tail waste-heat cycling."""
        payload: dict[str, Any] = {
            "dt_hours": 1.0,
            "grid_import_limit_kw": 100.0,
            "grid_export_limit_kw": 100.0,
            "risk_aversion": 1.0,
            "cvar_alpha": 0.80,
            "battery": {
                "capacity_kwh": 100.0,
                "max_charge_kw": 50.0,
                "max_discharge_kw": 50.0,
                "charge_efficiency": 0.90,
                "discharge_efficiency": 0.90,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.90,
                "initial_soc_fraction": 0.90,
                "degradation_eur_per_kwh": 0.0,
            },
            "scenarios": [
                {
                    "scenario_id": "non_tail_neg",
                    "probability": 0.8,
                    "demand_kw": [0.0, 0.0],
                    "pv_kw": [0.0, 0.0],
                    "da_import_price_eur_per_kwh": [0.10, 0.10],
                    "da_export_price_eur_per_kwh": [0.10, 0.10],
                    "imb_deficit_price_eur_per_kwh": [-0.20, -0.20],
                    "imb_surplus_price_eur_per_kwh": [-0.20, -0.20],
                },
                {
                    "scenario_id": "tail_pos",
                    "probability": 0.2,
                    "demand_kw": [50.0, 50.0],
                    "pv_kw": [0.0, 0.0],
                    "da_import_price_eur_per_kwh": [0.50, 0.50],
                    "da_export_price_eur_per_kwh": [0.50, 0.50],
                    "imb_deficit_price_eur_per_kwh": [0.80, 0.80],
                    "imb_surplus_price_eur_per_kwh": [0.10, 0.10],
                },
            ],
        }
        res = solve_stochastic_dispatch(payload)
        for s_out in res["scenarios"]:
            assert s_out["max_energy_balance_residual_kw"] < 1e-7
            assert s_out["max_soc_residual_kwh"] < 1e-7
            for ch, dis in zip(
                s_out["battery_charge_kw"],
                s_out["battery_discharge_kw"],
                strict=True,
            ):
                assert ch * dis == 0.0

    def test_excess_pv_curtailment_does_not_burn_waste_heat_in_battery(self) -> None:
        """Even under positive prices, costly/disallowed PV curtailment cannot exploit waste heat."""
        payload: dict[str, Any] = {
            "dt_hours": 1.0,
            "grid_import_limit_kw": 100.0,
            "grid_export_limit_kw": 0.0,
            "da_import_price_eur_per_kwh": [0.10],
            "da_export_price_eur_per_kwh": [0.10],
            "imb_deficit_price_eur_per_kwh": [0.20],
            "imb_surplus_price_eur_per_kwh": [0.05],
            "allow_pv_curtailment": True,
            "pv_curtailment_cost_eur_per_kwh": 0.50,
            "battery": {
                "capacity_kwh": 100.0,
                "max_charge_kw": 50.0,
                "max_discharge_kw": 50.0,
                "charge_efficiency": 0.90,
                "discharge_efficiency": 0.90,
                "soc_min_fraction": 0.10,
                "soc_max_fraction": 0.90,
                "initial_soc_fraction": 0.90,
            },
            "scenarios": [
                {
                    "scenario_id": "s0",
                    "probability": 1.0,
                    "demand_kw": [0.0],
                    "pv_kw": [20.0],
                }
            ],
        }
        res = solve_stochastic_dispatch(payload)
        s0 = res["scenarios"][0]
        assert s0["battery_charge_kw"] == [0.0]
        assert s0["battery_discharge_kw"] == [0.0]
        assert s0["pv_curtailment_kw"] == pytest.approx([20.0], abs=1e-7)
        assert s0["total_cost_eur"] == pytest.approx(10.0, abs=1e-7)

        infeasible_pv = copy.deepcopy(payload)
        infeasible_pv["allow_pv_curtailment"] = False
        infeasible_pv["scenarios"][0]["pv_kw"] = [5.0]
        with pytest.raises(ValueError, match="failed to solve"):
            solve_stochastic_dispatch(infeasible_pv)

    def test_non_negative_prices_stay_on_fast_lp_path_without_milp(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """MILP fallback must incur zero calls on standard non-negative price problems."""
        milp_calls = 0
        real_milp = getattr(sd, "_milp")

        def _counting_milp(*args: Any, **kwargs: Any) -> Any:
            nonlocal milp_calls
            milp_calls += 1
            return real_milp(*args, **kwargs)

        monkeypatch.setattr(sd, "_milp", _counting_milp)
        payload = _base_payload(risk_aversion=0.5, cvar_alpha=0.90)
        res = calculate_stochastic_dispatch(payload)
        assert res["status"] == "optimal"
        assert milp_calls == 0

    def test_caller_payload_is_never_mutated(self) -> None:
        payload = _base_payload(risk_aversion=0.5, cvar_alpha=0.80)
        payload["block_steps"] = 2
        snapshot = copy.deepcopy(payload)

        solve_stochastic_dispatch(payload)
        calculate_stochastic_dispatch(payload)
        compute_cvar_pareto_frontier(payload, [0.0, 0.5, 1.0])
        solve_rolling_stochastic_dispatch(payload)

        assert payload == snapshot


# ---------------------------------------------------------------------------
# 5. Randomized Fuzz Verification (160 Trials)
# ---------------------------------------------------------------------------
class TestRandomizedFuzzInvariants:
    def test_160_randomized_trials_all_invariants_hold(self) -> None:
        rng = random.Random(253)

        for trial in range(160):
            S = 1 if trial < 5 else rng.randint(2, 10)
            T = rng.choice([1, 2, 4, 6, 8, 12, 24]) if S <= 4 else rng.choice([2, 4, 6])
            dt = rng.choice([0.25, 0.5, 1.0])
            p_imp_lim = rng.uniform(25.0, 150.0)
            p_exp_lim = rng.uniform(10.0, 100.0)
            risk_av = rng.choice([0.0, 0.2, 0.5, 0.85, 1.0])
            alpha = rng.uniform(0.55, 0.95)
            has_bat = rng.random() < 0.8
            use_scen_da = rng.random() < 0.35

            raw_weights = [rng.uniform(0.1, 3.0) for _ in range(S)]
            w_sum = math.fsum(raw_weights)
            probs = [w / w_sum for w in raw_weights]

            base_da_imp = [rng.uniform(-0.08, 0.35) for _ in range(T)]
            base_da_exp = [p - rng.uniform(0.0, 0.05) for p in base_da_imp]

            scenarios: list[dict[str, Any]] = []
            for s_idx in range(S):
                d_s = [rng.uniform(0.0, p_imp_lim * 0.9) for _ in range(T)]
                pv_s = [rng.uniform(0.0, p_exp_lim * 0.8) for _ in range(T)]
                da_imp_s = (
                    [p + rng.uniform(-0.03, 0.05) for p in base_da_imp]
                    if use_scen_da
                    else base_da_imp
                )
                da_exp_s = [p - rng.uniform(0.0, 0.04) for p in da_imp_s]
                imb_def_s = [p + rng.uniform(0.02, 0.45) for p in da_imp_s]
                imb_sur_s = [p - rng.uniform(0.02, 0.20) for p in da_exp_s]
                # Ensure imb_sur <= imb_def
                imb_sur_s = [
                    min(su, df) for su, df in zip(imb_sur_s, imb_def_s, strict=True)
                ]

                entry: dict[str, Any] = {
                    "scenario_id": f"t{trial}_s{s_idx}",
                    "probability": probs[s_idx],
                    "demand_kw": d_s,
                    "pv_kw": pv_s,
                    "imb_deficit_price_eur_per_kwh": imb_def_s,
                    "imb_surplus_price_eur_per_kwh": imb_sur_s,
                }
                if use_scen_da:
                    entry["da_import_price_eur_per_kwh"] = da_imp_s
                    entry["da_export_price_eur_per_kwh"] = da_exp_s
                scenarios.append(entry)

            battery: dict[str, Any] | None = None
            if has_bat:
                cap = rng.uniform(10.0, 120.0)
                soc_min = rng.uniform(0.05, 0.25)
                soc_max = rng.uniform(0.75, 0.95)
                init_soc = rng.uniform(soc_min, soc_max)
                loss = rng.choice([0.0, 0.001, 0.005])
                term_mode = (
                    "free"
                    if loss > 0.0
                    else rng.choice(["free", "cyclic", "at_least_initial"])
                )
                battery = {
                    "capacity_kwh": cap,
                    "max_charge_kw": rng.uniform(5.0, cap * 0.6),
                    "max_discharge_kw": rng.uniform(5.0, cap * 0.6),
                    "charge_efficiency": rng.uniform(0.85, 1.0),
                    "discharge_efficiency": rng.uniform(0.85, 1.0),
                    "soc_min_fraction": soc_min,
                    "soc_max_fraction": soc_max,
                    "initial_soc_fraction": init_soc,
                    "self_discharge_rate_per_hour": loss,
                    "terminal_soc_mode": term_mode,
                    "degradation_eur_per_kwh": rng.choice([0.0, 0.005, 0.02]),
                }

            payload: dict[str, Any] = {
                "dt_hours": dt,
                "grid_import_limit_kw": p_imp_lim,
                "grid_export_limit_kw": p_exp_lim,
                "da_import_price_eur_per_kwh": base_da_imp,
                "da_export_price_eur_per_kwh": base_da_exp,
                "demand_charge_eur_per_kw": rng.choice([0.0, 0.0, 0.25]),
                "pv_curtailment_cost_eur_per_kwh": rng.choice([0.0, 0.01]),
                "voll_eur_per_kwh": rng.uniform(2.0, 8.0),
                "risk_aversion": risk_av,
                "cvar_alpha": alpha,
                "battery": battery,
                "scenarios": scenarios,
            }

            result = calculate_stochastic_dispatch(payload)
            sv = result["stochastic_value"]
            rc = result["risk_comparison"]
            disp = result["dispatch"]

            # 1. Classical stochastic programming inequalities
            assert sv["evpi_eur"] >= 0.0
            assert sv["vss_eur"] >= 0.0
            tol = 1e-5 * max(
                1.0,
                abs(sv["ws_expected_cost_eur"]),
                abs(sv["rp_neutral_expected_cost_eur"]),
                abs(sv["eev_expected_cost_eur"]),
            )
            assert (
                sv["ws_expected_cost_eur"] <= sv["rp_neutral_expected_cost_eur"] + tol
            )
            assert (
                sv["rp_neutral_expected_cost_eur"] <= sv["eev_expected_cost_eur"] + tol
            )
            if S == 1:
                assert sv["evpi_eur"] <= tol
                assert sv["vss_eur"] <= tol

            # 2. Risk-averse comparison invariants
            assert rc["expected_cost_premium_eur"] >= 0.0
            assert rc["cvar_reduction_eur"] >= 0.0
            if risk_av > 0.0:
                assert disp["lp_cvar_eur"] is not None
                assert disp["lp_cvar_eur"] == pytest.approx(
                    disp["cvar_eur"], rel=1e-5, abs=1e-5
                )

            # 3. Non-anticipativity & per-scenario physical conservation + bounds
            da_buy = disp["first_stage"]["da_buy_kw"]
            da_sell = disp["first_stage"]["da_sell_kw"]
            assert len(da_buy) == T and len(da_sell) == T
            for t in range(T):
                assert -1e-7 <= da_buy[t] <= p_imp_lim + 1e-6
                assert -1e-7 <= da_sell[t] <= p_exp_lim + 1e-6

            for s_out in disp["scenarios"]:
                assert s_out["max_energy_balance_residual_kw"] < 1e-6
                assert s_out["max_soc_residual_kwh"] < 1e-6
                for t in range(T):
                    assert (
                        -p_exp_lim - 1e-6 <= s_out["net_grid_kw"][t] <= p_imp_lim + 1e-6
                    )
                    if battery is not None:
                        cap = float(battery["capacity_kwh"])
                        assert (
                            float(battery["soc_min_fraction"]) * cap - 1e-5
                            <= s_out["battery_soc_kwh"][t]
                            <= float(battery["soc_max_fraction"]) * cap + 1e-5
                        )
                        assert (
                            s_out["battery_charge_kw"][t]
                            <= float(battery["max_charge_kw"]) + 1e-6
                        )
                        assert (
                            s_out["battery_discharge_kw"][t]
                            <= float(battery["max_discharge_kw"]) + 1e-6
                        )
                        assert not (
                            s_out["battery_charge_kw"][t] > 1e-9
                            and s_out["battery_discharge_kw"][t] > 1e-9
                        )


# ---------------------------------------------------------------------------
# 6. Large Horizon (168h x 5 Scenarios) & 8,760h Rolling Block Tests
# ---------------------------------------------------------------------------
class TestLargeAndRollingHorizons:
    def test_168h_five_scenario_weekly_stochastic_dispatch(self) -> None:
        T = 168
        da_imp = [
            0.08 + 0.06 * math.sin(2.0 * math.pi * (t % 24 - 6) / 24.0)
            for t in range(T)
        ]
        da_exp = [p - 0.02 for p in da_imp]

        multipliers = [0.75, 0.90, 1.00, 1.15, 1.35]
        probs = [0.15, 0.25, 0.30, 0.20, 0.10]
        scenarios = []
        for idx, (mult, prob) in enumerate(zip(multipliers, probs, strict=True)):
            demand = [
                max(
                    0.0,
                    mult * (20.0 + 10.0 * math.sin(2.0 * math.pi * (t % 24) / 24.0)),
                )
                for t in range(T)
            ]
            pv = [
                max(
                    0.0,
                    (1.8 - mult)
                    * 18.0
                    * math.sin(math.pi * max(0, (t % 24) - 6) / 12.0),
                )
                if 6 <= (t % 24) <= 18
                else 0.0
                for t in range(T)
            ]
            scenarios.append(
                {
                    "scenario_id": f"w{idx}",
                    "probability": prob,
                    "demand_kw": demand,
                    "pv_kw": pv,
                    "imb_deficit_price_eur_per_kwh": [p + 0.15 * mult for p in da_imp],
                    "imb_surplus_price_eur_per_kwh": [p - 0.05 * mult for p in da_exp],
                }
            )

        payload: dict[str, Any] = {
            "dt_hours": 1.0,
            "grid_import_limit_kw": 120.0,
            "grid_export_limit_kw": 80.0,
            "da_import_price_eur_per_kwh": da_imp,
            "da_export_price_eur_per_kwh": da_exp,
            "risk_aversion": 0.5,
            "cvar_alpha": 0.85,
            "battery": {
                "capacity_kwh": 100.0,
                "max_charge_kw": 40.0,
                "max_discharge_kw": 40.0,
                "terminal_soc_mode": "cyclic",
            },
            "scenarios": scenarios,
        }
        res = solve_stochastic_dispatch(payload)
        assert res["horizon_steps"] == 168
        assert res["scenario_count"] == 5
        assert res["lp_cvar_eur"] == pytest.approx(res["cvar_eur"], rel=1e-6, abs=1e-6)
        for s_out in res["scenarios"]:
            assert s_out["max_energy_balance_residual_kw"] < 1e-6
            assert s_out["max_soc_residual_kwh"] < 1e-6
            assert s_out["battery_terminal_soc_kwh"] == pytest.approx(50.0, abs=1e-5)

    def test_8760h_365_daily_blocks_rolling_exact_conservation(self) -> None:
        T = 8760
        da_imp = [
            0.09 + 0.05 * math.sin(2.0 * math.pi * (t % 24 - 6) / 24.0)
            for t in range(T)
        ]
        da_exp = [p - 0.015 for p in da_imp]

        scenarios = []
        for idx, (prob, mult) in enumerate(((0.30, 0.85), (0.50, 1.00), (0.20, 1.25))):
            demand = [
                mult * (18.0 + 7.0 * math.sin(2.0 * math.pi * (t % 24) / 24.0))
                for t in range(T)
            ]
            pv = [
                12.0 * math.sin(math.pi * ((t % 24) - 6) / 12.0)
                if 6 <= (t % 24) <= 18
                else 0.0
                for t in range(T)
            ]
            scenarios.append(
                {
                    "scenario_id": f"yr_s{idx}",
                    "probability": prob,
                    "demand_kw": demand,
                    "pv_kw": pv,
                    "imb_deficit_price_eur_per_kwh": [p + 0.12 * mult for p in da_imp],
                    "imb_surplus_price_eur_per_kwh": [p - 0.04 for p in da_exp],
                }
            )

        payload: dict[str, Any] = {
            "dt_hours": 1.0,
            "grid_import_limit_kw": 80.0,
            "grid_export_limit_kw": 50.0,
            "da_import_price_eur_per_kwh": da_imp,
            "da_export_price_eur_per_kwh": da_exp,
            "risk_aversion": 0.25,
            "cvar_alpha": 0.80,
            "block_steps": 24,
            "soc_carryover": "per_scenario",
            "battery": {
                "capacity_kwh": 60.0,
                "max_charge_kw": 25.0,
                "max_discharge_kw": 25.0,
                "terminal_soc_mode": "free",
            },
            "scenarios": scenarios,
        }
        res = solve_rolling_stochastic_dispatch(payload)
        assert res["horizon_steps"] == 8760
        assert res["block_count"] == 365
        assert len(res["first_stage"]["da_net_kw"]) == 8760
        for s_out in res["scenarios"]:
            assert len(s_out["net_grid_kw"]) == 8760
            assert len(s_out["battery_soc_kwh"]) == 8760
            assert s_out["max_energy_balance_residual_kw"] < 1e-6
            assert s_out["max_soc_residual_kwh"] < 1e-6

    @pytest.mark.parametrize("carryover", ["expected", "reset"])
    def test_rolling_expected_and_reset_carryover_modes(self, carryover: str) -> None:
        payload = _base_payload(risk_aversion=0.2, cvar_alpha=0.80)
        payload["battery"]["terminal_soc_mode"] = "free"
        payload["block_steps"] = 2
        payload["soc_carryover"] = carryover
        res = solve_rolling_stochastic_dispatch(payload)
        assert res["block_count"] == 2
        assert res["soc_carryover"] == carryover
        for s_out in res["scenarios"]:
            assert s_out["max_energy_balance_residual_kw"] < 1e-7
            assert s_out["max_soc_residual_kwh"] < 1e-7


# ---------------------------------------------------------------------------
# 7. Exhaustive Validation Tests
# ---------------------------------------------------------------------------
class TestValidationErrors:
    def test_non_mapping_payload(self) -> None:
        with pytest.raises(ValueError, match="mapping"):
            solve_stochastic_dispatch(["bad"])  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "bad_val", [math.nan, math.inf, -math.inf, True, False, "1.0"]
    )
    def test_invalid_scalar_fields_rejected(self, bad_val: Any) -> None:
        for field in (
            "dt_hours",
            "grid_import_limit_kw",
            "grid_export_limit_kw",
            "risk_aversion",
            "cvar_alpha",
            "voll_eur_per_kwh",
            "pv_curtailment_cost_eur_per_kwh",
            "demand_charge_eur_per_kw",
            "cost_budget_eur",
            "peak_threshold_kw",
        ):
            payload = _base_payload()
            payload[field] = bad_val
            with pytest.raises(ValueError):
                solve_stochastic_dispatch(payload)

    @pytest.mark.parametrize(
        ("field", "bad_val"),
        [
            ("dt_hours", 0.0),
            ("dt_hours", -1.0),
            ("grid_import_limit_kw", -1.0),
            ("grid_export_limit_kw", -1.0),
            ("allow_pv_curtailment", "yes"),
            ("allow_load_shedding", 1),
            ("pv_curtailment_cost_eur_per_kwh", -0.01),
            ("voll_eur_per_kwh", -1.0),
            ("demand_charge_eur_per_kw", -0.1),
            ("risk_aversion", -0.01),
            ("risk_aversion", 1.01),
            ("cvar_alpha", 0.0),
            ("cvar_alpha", 1.0),
            ("cvar_alpha", -0.5),
            ("peak_threshold_kw", -5.0),
            ("horizon_steps", 0),
            ("horizon_steps", True),
            ("horizon_steps", 99),
        ],
    )
    def test_top_level_domain_bounds_rejected(self, field: str, bad_val: Any) -> None:
        payload = _base_payload()
        payload[field] = bad_val
        with pytest.raises(ValueError):
            solve_stochastic_dispatch(payload)

    @pytest.mark.parametrize(
        ("bat_field", "bad_val"),
        [
            ("capacity_kwh", -1.0),
            ("max_charge_kw", -1.0),
            ("max_discharge_kw", -1.0),
            ("charge_efficiency", 0.0),
            ("charge_efficiency", 1.1),
            ("discharge_efficiency", 0.0),
            ("discharge_efficiency", 1.1),
            ("soc_min_fraction", -0.1),
            ("soc_max_fraction", 1.1),
            ("soc_min_fraction", 0.95),
            ("initial_soc_fraction", 0.05),
            ("initial_soc_fraction", 0.95),
            ("self_discharge_rate_per_hour", -0.01),
            ("self_discharge_rate_per_hour", 1.0),
            ("terminal_soc_mode", "invalid"),
            ("degradation_eur_per_kwh", -0.01),
        ],
    )
    def test_battery_validation_errors(self, bat_field: str, bad_val: Any) -> None:
        payload = _base_payload()
        payload["battery"][bat_field] = bad_val
        with pytest.raises(ValueError):
            solve_stochastic_dispatch(payload)

    def test_scenario_simplex_and_arbitrage_and_series_errors(self) -> None:
        # Empty scenarios / wrong container type
        bad_scen_values: tuple[Any, ...] = ([], "not-a-list", {"a": 1})
        for bad_scens in bad_scen_values:
            p = _base_payload()
            p["scenarios"] = bad_scens
            with pytest.raises(ValueError):
                solve_stochastic_dispatch(p)

        # Duplicate scenario_id / blank scenario_id
        p_dup = _base_payload()
        p_dup["scenarios"][1]["scenario_id"] = p_dup["scenarios"][0]["scenario_id"]
        with pytest.raises(ValueError, match="Duplicate"):
            solve_stochastic_dispatch(p_dup)

        p_blank = _base_payload()
        p_blank["scenarios"][0]["scenario_id"] = "   "
        with pytest.raises(ValueError, match="scenario_id"):
            solve_stochastic_dispatch(p_blank)

        # Zero / negative probability / sum != 1
        p_zero = _base_payload()
        p_zero["scenarios"][0]["probability"] = 0.0
        p_zero["scenarios"][1]["probability"] = 0.80
        with pytest.raises(ValueError, match="strictly > 0"):
            solve_stochastic_dispatch(p_zero)

        p_bad_sum = _base_payload()
        p_bad_sum["scenarios"][0]["probability"] = 0.10
        with pytest.raises(ValueError, match="sum to 1.0"):
            solve_stochastic_dispatch(p_bad_sum)

        # Negative demand / PV / NaN in series / mismatched length
        p_neg_d = _base_payload()
        p_neg_d["scenarios"][0]["demand_kw"][0] = -1.0
        with pytest.raises(ValueError, match=">= 0"):
            solve_stochastic_dispatch(p_neg_d)

        p_nan_pv = _base_payload()
        p_nan_pv["scenarios"][0]["pv_kw"][1] = math.nan
        with pytest.raises(ValueError, match="finite"):
            solve_stochastic_dispatch(p_nan_pv)

        p_len = _base_payload()
        p_len["scenarios"][0]["demand_kw"] = [1.0, 2.0]
        with pytest.raises(ValueError, match="length"):
            solve_stochastic_dispatch(p_len)

        # DA arbitrage (export > import)
        p_da_arb = _base_payload()
        p_da_arb["da_export_price_eur_per_kwh"][0] = 0.50
        with pytest.raises(ValueError, match="DA arbitrage"):
            solve_stochastic_dispatch(p_da_arb)

        # Imbalance arbitrage (surplus > deficit)
        p_imb_arb = _base_payload()
        p_imb_arb["scenarios"][0]["imb_surplus_price_eur_per_kwh"][0] = 0.99
        with pytest.raises(ValueError, match="imbalance arbitrage"):
            solve_stochastic_dispatch(p_imb_arb)

        # Missing price series without top-level default
        p_no_da = _base_payload()
        del p_no_da["da_import_price_eur_per_kwh"]
        with pytest.raises(ValueError, match="da_import_price"):
            solve_stochastic_dispatch(p_no_da)

        p_no_def = _base_payload()
        del p_no_def["scenarios"][0]["imb_deficit_price_eur_per_kwh"]
        with pytest.raises(ValueError, match="imb_deficit_price"):
            solve_stochastic_dispatch(p_no_def)

        p_no_sur = _base_payload()
        del p_no_sur["scenarios"][0]["imb_surplus_price_eur_per_kwh"]
        with pytest.raises(ValueError, match="imb_surplus_price"):
            solve_stochastic_dispatch(p_no_sur)

    def test_discrete_cvar_pareto_and_rolling_validation_errors(self) -> None:
        with pytest.raises(ValueError, match="equal length"):
            compute_discrete_cvar([1.0, 2.0], [1.0], 0.9)
        with pytest.raises(ValueError, match="strictly in"):
            compute_discrete_cvar([1.0], [1.0], 1.0)
        with pytest.raises(ValueError, match="strictly > 0"):
            compute_discrete_cvar([1.0, 2.0], [0.0, 1.0], 0.9)
        with pytest.raises(ValueError, match="sum to 1.0"):
            compute_discrete_cvar([1.0, 2.0], [0.2, 0.2], 0.9)
        with pytest.raises(ValueError, match="must not be empty"):
            compute_discrete_cvar([], [], 0.9)

        payload = _base_payload()
        with pytest.raises(ValueError, match="not be empty"):
            compute_cvar_pareto_frontier(payload, lambdas=[])
        with pytest.raises(ValueError, match="non-empty sequence"):
            compute_cvar_pareto_frontier(payload, lambdas="bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match=r"\[0, 1\]"):
            compute_cvar_pareto_frontier(payload, lambdas=[0.0, 1.5])
        with pytest.raises(ValueError, match="finite"):
            compute_cvar_pareto_frontier(payload, lambdas=[0.0, True])

        bad_roll = _base_payload()
        bad_roll["block_steps"] = 0
        with pytest.raises(ValueError, match="block_steps"):
            solve_rolling_stochastic_dispatch(bad_roll)

        bad_carry = _base_payload()
        bad_carry["soc_carryover"] = "invalid_mode"
        with pytest.raises(ValueError, match="soc_carryover"):
            solve_rolling_stochastic_dispatch(bad_carry)
