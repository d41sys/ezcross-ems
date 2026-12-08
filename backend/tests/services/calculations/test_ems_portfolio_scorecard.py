"""Tests for unified multi-standard baseline-delta EMS portfolio KPI scorecard.

Includes:
- AST stdlib-only & zero bare ``sum()`` static verification
- 7-pillar baseline-delta accounting, cashflow reconciliation, MAC, coverage
- >= 120 randomized financial/NPV/IRR/TOPSIS/Pareto/OAT cross-checks against
  independent SciPy (``scipy.optimize.brentq``) & NumPy references
- >= 250 edge-case fuzz trials, strict NaN/Inf/bool validation, and caller
  immutability checks.
"""

from __future__ import annotations

import ast
import copy
import inspect
import math
import random
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.optimize import brentq  # type: ignore[import-untyped]

from app.services.calculations import ems_portfolio_scorecard as mod
from app.services.calculations.ems_portfolio_scorecard import (
    PILLAR_NAMES,
    evaluate_ems_portfolio_scorecard,
    evaluate_financial_metrics,
    evaluate_scenario_scorecard,
    rank_scenarios_mcda,
)

# ---------------------------------------------------------------------------
# Reference Implementations (Independent NumPy / SciPy)
# ---------------------------------------------------------------------------


def _ref_npv(cfs: list[float], rate: float) -> float:
    arr = np.asarray(cfs, dtype=np.float64)
    t = np.arange(len(arr), dtype=np.float64)
    return float(np.sum(arr / ((1.0 + rate) ** t)))


def _ref_topsis(
    matrix: np.ndarray,
    weights: np.ndarray,
    directions: list[str],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    w = weights / np.sum(weights)
    norms = np.linalg.norm(matrix, axis=0)
    normed = np.where(norms > 0.0, matrix / np.where(norms > 0.0, norms, 1.0), 0.0)
    v = normed * w
    is_benefit = np.array([d == "benefit" for d in directions], dtype=bool)
    a_pos = np.where(is_benefit, np.max(v, axis=0), np.min(v, axis=0))
    a_neg = np.where(is_benefit, np.min(v, axis=0), np.max(v, axis=0))
    d_pos = np.linalg.norm(v - a_pos, axis=1)
    d_neg = np.linalg.norm(v - a_neg, axis=1)
    denom = d_pos + d_neg
    closeness = np.where(denom > 0.0, d_neg / np.where(denom > 0.0, denom, 1.0), 0.5)
    return closeness, d_pos, d_neg, a_pos, a_neg


def _ref_ws_minmax(
    matrix: np.ndarray, weights: np.ndarray, directions: list[str]
) -> np.ndarray:
    w = weights / np.sum(weights)
    c_min = np.min(matrix, axis=0)
    c_max = np.max(matrix, axis=0)
    span = c_max - c_min
    normed = np.ones_like(matrix, dtype=np.float64)
    for j, d in enumerate(directions):
        if span[j] > 0.0:
            if d == "benefit":
                normed[:, j] = (matrix[:, j] - c_min[j]) / span[j]
            else:
                normed[:, j] = (c_max[j] - matrix[:, j]) / span[j]
    return np.asarray(normed @ w, dtype=np.float64)


def _ref_ws_vector(
    matrix: np.ndarray, weights: np.ndarray, directions: list[str]
) -> np.ndarray:
    w = weights / np.sum(weights)
    norms = np.linalg.norm(matrix, axis=0)
    normed = np.where(norms > 0.0, matrix / np.where(norms > 0.0, norms, 1.0), 0.0)
    signs = np.array([1.0 if d == "benefit" else -1.0 for d in directions])
    return np.asarray(normed @ (w * signs), dtype=np.float64)


def _sample_full_baseline() -> dict[str, Any]:
    return {
        "electricity_markets": {
            "energy_cost_eur": 120_000.0,
            "faas_ancillary_revenue_eur": 0.0,
            "imbalance_cost_eur": 8_000.0,
            "congestion_cost_eur": 4_500.0,
            "peak_demand_kw": 450.0,
            "grid_import_kwh": 600_000.0,
            "grid_export_kwh": 20_000.0,
            "self_consumption_pct": 52.0,
            "self_sufficiency_pct": 25.0,
            "lcoe_eur_per_mwh": 145.0,
            "lcos_eur_per_mwh": 210.0,
            "provenance": {"source_module": "market_sim", "standard": "ENTSO-E"},
        },
        "heat_multi_carrier": {
            "thermal_demand_mwh": 400.0,
            "thermal_cost_eur": 36_000.0,
            "solar_thermal_mwh": 20.0,
            "heat_pump_heat_mwh": 80.0,
            "chp_heat_mwh": 50.0,
            "renewable_heat_share_pct": 25.0,
            "lcoh_eur_per_mwh": 90.0,
            "provenance": {"source_module": "thermal_network"},
        },
        "mobility_fleet": {
            "ev_energy_mwh": 150.0,
            "battery_swap_energy_mwh": 10.0,
            "charging_cost_eur": 24_000.0,
            "v2g_revenue_eur": 0.0,
            "sla_fulfillment_pct": 94.0,
            "provenance": {"source_module": "ev_fleet"},
        },
        "hydrogen_p2x": {
            "hydrogen_produced_kg": 1_000.0,
            "hydrogen_revenue_eur": 5_000.0,
            "electrolyzer_cost_eur": 7_500.0,
            "lcoh2_eur_per_kg": 7.5,
            "rfnbo_compliance_pct": 60.0,
            "provenance": {"source_module": "p2x_calc", "standard": "EU-RFNBO"},
        },
        "carbon_24_7_cfe": {
            "scope1_tco2e": 45.0,
            "scope2_tco2e": 180.0,
            "scope3_tco2e": 25.0,
            "hourly_cfe_24_7_pct": 38.0,
            "carbon_cost_eur": 12_500.0,
            "goo_revenue_eur": 500.0,
            "mac_eur_per_tco2e": 85.0,
            "provenance": {"source_module": "carbon_cfe", "standard": "GHG-Scope2"},
        },
        "resilience_adequacy": {
            "lole_hours_per_yr": 4.2,
            "eens_mwh_per_yr": 6.5,
            "voll_risk_cost_eur": 15_000.0,
            "islanded_autonomy_hours": 2.0,
            "en50160_compliance_pct": 96.5,
            "en13201_compliance_pct": 97.0,
            "provenance": {"source_module": "adequacy", "standard": "EN50160"},
        },
        "finance": {
            "capex_eur": 50_000.0,
            "opex_eur_per_yr": 10_000.0,
            "annual_operating_cost_eur": 2_000.0,
            "annual_revenue_eur": 1_000.0,
            "salvage_value_eur": 5_000.0,
            "project_lifetime_years": 15,
            "discount_rate": 0.06,
            "provenance": {"source_module": "finance_core"},
        },
    }


def _sample_full_scenario() -> dict[str, Any]:
    return {
        "electricity_markets": {
            "energy_cost_eur": 88_000.0,
            "faas_ancillary_revenue_eur": 18_500.0,
            "imbalance_cost_eur": 3_200.0,
            "congestion_cost_eur": 1_000.0,
            "peak_demand_kw": 310.0,
            "grid_import_kwh": 410_000.0,
            "grid_export_kwh": 35_000.0,
            "self_consumption_pct": 78.0,
            "self_sufficiency_pct": 52.0,
            "lcoe_eur_per_mwh": 118.0,
            "lcos_eur_per_mwh": 165.0,
            "provenance": {"source_module": "market_sim", "standard": "ENTSO-E"},
        },
        "heat_multi_carrier": {
            "thermal_demand_mwh": 400.0,
            "thermal_cost_eur": 26_000.0,
            "solar_thermal_mwh": 45.0,
            "heat_pump_heat_mwh": 195.0,
            "chp_heat_mwh": 70.0,
            "renewable_heat_share_pct": 60.0,
            "lcoh_eur_per_mwh": 65.0,
            "provenance": {"source_module": "thermal_network"},
        },
        "mobility_fleet": {
            "ev_energy_mwh": 150.0,
            "battery_swap_energy_mwh": 15.0,
            "charging_cost_eur": 16_500.0,
            "v2g_revenue_eur": 6_200.0,
            "sla_fulfillment_pct": 99.2,
            "provenance": {"source_module": "ev_fleet"},
        },
        "hydrogen_p2x": {
            "hydrogen_produced_kg": 2_400.0,
            "hydrogen_revenue_eur": 13_200.0,
            "electrolyzer_cost_eur": 10_800.0,
            "lcoh2_eur_per_kg": 4.5,
            "rfnbo_compliance_pct": 96.0,
            "provenance": {"source_module": "p2x_calc", "standard": "EU-RFNBO"},
        },
        "carbon_24_7_cfe": {
            "scope1_tco2e": 18.0,
            "scope2_tco2e": 62.0,
            "scope3_tco2e": 20.0,
            "hourly_cfe_24_7_pct": 84.5,
            "carbon_cost_eur": 4_500.0,
            "goo_revenue_eur": 2_100.0,
            "mac_eur_per_tco2e": -42.0,
            "provenance": {"source_module": "carbon_cfe", "standard": "GHG-Scope2"},
        },
        "resilience_adequacy": {
            "lole_hours_per_yr": 0.4,
            "eens_mwh_per_yr": 0.5,
            "voll_risk_cost_eur": 1_800.0,
            "islanded_autonomy_hours": 12.0,
            "en50160_compliance_pct": 99.8,
            "en13201_compliance_pct": 99.5,
            "provenance": {"source_module": "adequacy", "standard": "EN50160"},
        },
        "finance": {
            "capex_eur": 350_000.0,
            "opex_eur_per_yr": 16_000.0,
            "annual_operating_cost_eur": 1_500.0,
            "annual_revenue_eur": 2_500.0,
            "salvage_value_eur": 35_000.0,
            "project_lifetime_years": 15,
            "discount_rate": 0.06,
            "provenance": {"source_module": "finance_core"},
        },
    }


# ---------------------------------------------------------------------------
# 1. Static AST Integrity Tests (Stdlib-Only & Zero Bare sum())
# ---------------------------------------------------------------------------


def test_ast_stdlib_only_and_zero_bare_sum() -> None:
    src_path = Path(inspect.getfile(mod))
    source = src_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(src_path))

    stdlib_names = set(sys.stdlib_module_names) | {"__future__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_mod = alias.name.split(".")[0]
                assert top_mod in stdlib_names, f"Non-stdlib import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports are forbidden"
            assert node.module is not None
            top_mod = node.module.split(".")[0]
            assert top_mod in stdlib_names, f"Non-stdlib import-from: {node.module}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", "Bare sum() is forbidden; use math.fsum()"
            elif isinstance(node.func, ast.Attribute):
                assert not (
                    isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "builtins"
                    and node.func.attr == "sum"
                ), "builtins.sum() is forbidden; use math.fsum()"


# ---------------------------------------------------------------------------
# 2. Multi-Domain Baseline-Delta Normalization, Accounting & Coverage Tests
# ---------------------------------------------------------------------------


def test_full_7_pillar_scorecard_reconciliation_and_coverage() -> None:
    baseline = _sample_full_baseline()
    scenario = _sample_full_scenario()

    res = evaluate_scenario_scorecard(
        {"scenario_id": "flex_all_in", "baseline": baseline, "scenario": scenario}
    )

    assert res["scenario_id"] == "flex_all_in"
    assert set(res["pillars"].keys()) == set(PILLAR_NAMES)

    # Zero-baseline division handled cleanly (FaaS & V2G baseline == 0.0)
    faas = res["pillars"]["electricity_markets"]["metrics"][
        "faas_ancillary_revenue_eur"
    ]
    assert faas["delta"] == pytest.approx(18_500.0, abs=1e-12)
    assert faas["improvement"] == pytest.approx(18_500.0, abs=1e-12)
    assert faas["relative_delta_pct"] is None
    assert faas["improvement_pct"] is None
    assert faas["relative_status"] == "zero_baseline_nonzero_delta"

    # Cost metric improvement polarity (lower is better)
    energy = res["pillars"]["electricity_markets"]["metrics"]["energy_cost_eur"]
    assert energy["delta"] == pytest.approx(-32_000.0, abs=1e-12)
    assert energy["improvement"] == pytest.approx(32_000.0, abs=1e-12)
    assert energy["improvement_pct"] == pytest.approx(32_000.0 / 120_000.0 * 100.0)
    assert energy["relative_status"] == "computed"

    # Auto-derived Scope 1+2+3 total_tco2e
    co2 = res["pillars"]["carbon_24_7_cfe"]["metrics"]["total_tco2e"]
    assert co2["baseline"] == pytest.approx(250.0, abs=1e-12)
    assert co2["scenario"] == pytest.approx(100.0, abs=1e-12)
    assert co2["improvement"] == pytest.approx(150.0, abs=1e-12)
    assert res["pillars"]["carbon_24_7_cfe"][
        "baseline_scope_reconciliation_residual_tco2e"
    ] == pytest.approx(0.0, abs=1e-12)

    # Exact monetary reconciliation
    recon = res["cashflow_reconciliation"]
    assert abs(recon["reconciliation_residual_eur"]) < 1e-12
    pillar_sum = math.fsum(
        v["net_annual_savings_eur"] for v in recon["by_pillar"].values()
    )
    assert pillar_sum == pytest.approx(recon["annual_net_savings_eur"], abs=1e-12)

    # Financial engine consistency
    fin = res["financial_summary"]
    assert fin["cashflow_source"] == "reconciled_snapshot"
    assert fin["incremental_capex_eur"] == pytest.approx(300_000.0, abs=1e-12)
    assert fin["incremental_salvage_eur"] == pytest.approx(30_000.0, abs=1e-12)
    assert fin["npv_eur"] > 0.0
    assert fin["irr_status"] == "unique"
    assert fin["irr"] is not None
    assert abs(_ref_npv(fin["cashflows_eur"], fin["irr"])) / 300_000.0 < 1e-15
    assert (
        fin["irr_npv_residual_eur"] is not None
        and fin["irr_npv_residual_eur"] / 300_000.0 < 1e-15
    )
    assert fin["simple_payback_years"] is not None
    assert fin["discounted_payback_years"] is not None
    assert fin["simple_payback_years"] < fin["discounted_payback_years"]
    assert fin["bcr"] is not None and fin["bcr"] > 1.0

    # Levelized cost deltas
    lcd = fin["levelized_cost_deltas"]
    assert lcd["lcoe_delta_eur_per_mwh"] == pytest.approx(-27.0, abs=1e-12)
    assert lcd["lcos_delta_eur_per_mwh"] == pytest.approx(-45.0, abs=1e-12)
    assert lcd["lcoh_delta_eur_per_mwh"] == pytest.approx(-25.0, abs=1e-12)
    assert lcd["lcoh2_delta_eur_per_kg"] == pytest.approx(-3.0, abs=1e-12)

    # MAC should be net-negative (profitable decarbonization since NPV > 0)
    carb = fin["carbon_abatement"]
    assert carb["abated_tco2e_per_yr"] == pytest.approx(150.0, abs=1e-12)
    assert carb["mac_status"] == "computed"
    assert carb["computed_mac_eur_per_tco2e"] < 0.0

    # Coverage 100%
    cov = res["coverage"]
    assert cov["pillars_covered_count"] == 7
    assert cov["pillar_coverage_ratio"] == pytest.approx(1.0)
    assert cov["overall_metric_coverage_ratio"] == pytest.approx(1.0)
    assert cov["overall_provenance_coverage_ratio"] == pytest.approx(1.0)
    assert cov["missing_pillars"] == []


def test_partial_pillars_zero_baseline_and_explicit_cashflows() -> None:
    res = evaluate_scenario_scorecard(
        {
            "scenario_id": "partial_elec_carbon",
            "baseline": {
                "electricity_markets": {
                    "energy_cost_eur": 0.0,
                    "peak_demand_kw": 100.0,
                },
                "carbon_24_7_cfe": {"total_tco2e": 50.0},
            },
            "scenario": {
                "electricity_markets": {
                    "energy_cost_eur": 0.0,
                    "peak_demand_kw": 80.0,
                },
                "carbon_24_7_cfe": {"total_tco2e": 55.0},
                "finance": {
                    "cashflows_eur": [-10_000.0, 4_000.0, 4_000.0, 4_000.0],
                    "discount_rate": 0.05,
                },
            },
        }
    )

    energy = res["pillars"]["electricity_markets"]["metrics"]["energy_cost_eur"]
    assert energy["relative_status"] == "zero_baseline_zero_delta"
    assert energy["relative_delta_pct"] is None

    fin = res["financial_summary"]
    assert fin["cashflow_source"] == "explicit_schedule"
    assert fin["carbon_abatement"]["mac_status"] == "no_abatement"
    assert fin["carbon_abatement"]["computed_mac_eur_per_tco2e"] is None
    assert res["coverage"]["pillars_covered_count"] == 2
    assert len(res["coverage"]["missing_pillars"]) == 5
    assert res["coverage"]["overall_provenance_coverage_ratio"] == pytest.approx(0.0)


def test_empty_snapshots_and_negative_baseline_relative_delta() -> None:
    empty_res = evaluate_scenario_scorecard({"baseline": {}, "scenario": {}})
    assert empty_res["coverage"]["pillars_covered_count"] == 0
    assert empty_res["financial_summary"]["irr_status"] == "undefined"
    assert empty_res["financial_summary"]["npv_eur"] == pytest.approx(0.0)
    assert empty_res["financial_summary"]["simple_payback_years"] == pytest.approx(0.0)

    neg_base = evaluate_scenario_scorecard(
        {
            "baseline": {"electricity_markets": {"energy_cost_eur": -100.0}},
            "scenario": {"electricity_markets": {"energy_cost_eur": -150.0}},
        }
    )
    e = neg_base["pillars"]["electricity_markets"]["metrics"]["energy_cost_eur"]
    assert e["delta"] == pytest.approx(-50.0)
    assert e["improvement"] == pytest.approx(50.0)
    assert e["relative_delta_pct"] == pytest.approx(-50.0)
    assert e["improvement_pct"] == pytest.approx(50.0)


# ---------------------------------------------------------------------------
# 3. Exact Financial Engine & >= 120 SciPy/NumPy Cross-Checks
# ---------------------------------------------------------------------------


def test_irr_edge_cases_taxonomy() -> None:
    # 1. Undefined: all zero or single period
    r_zero = evaluate_financial_metrics({"cashflows_eur": [0.0, 0.0, 0.0]})
    assert r_zero["irr_status"] == "undefined"
    assert r_zero["irr"] is None
    assert r_zero["irr_roots"] == []

    r_single = evaluate_financial_metrics({"cashflows_eur": [-100.0]})
    assert r_single["irr_status"] == "undefined"
    assert r_single["irr"] is None
    assert r_single["bcr"] == pytest.approx(0.0)
    assert r_single["roi_pct"] == pytest.approx(-100.0)

    # 2. No root: all positive / all negative / quadratic with negative discriminant
    for cfs in (
        [100.0, 50.0, 20.0],
        [-100.0, -50.0, -20.0],
        [-100.0, 0.0, 0.0],
        [-100.0, 100.0, -50.0],
    ):
        r = evaluate_financial_metrics({"cashflows_eur": cfs})
        assert r["irr_status"] == "no_root"
        assert r["irr"] is None
        assert r["irr_roots"] == []

    # 3. Exact r == 0.0 root
    r_eq0 = evaluate_financial_metrics({"cashflows_eur": [-100.0, 40.0, 60.0]})
    assert r_eq0["irr_status"] == "unique"
    assert r_eq0["irr"] == pytest.approx(0.0, abs=1e-14)
    assert r_eq0["simple_payback_years"] == pytest.approx(2.0, abs=1e-12)

    # 4. Negative unique IRR in (-1, 0)
    r_neg = evaluate_financial_metrics({"cashflows_eur": [-100.0, 50.0]})
    assert r_neg["irr_status"] == "unique"
    assert r_neg["irr"] == pytest.approx(-0.5, abs=1e-14)
    assert r_neg["simple_payback_years"] is None

    # 5. Multiple roots (2 sign changes -> 2 real roots)
    r_multi = evaluate_financial_metrics({"cashflows_eur": [-100.0, 300.0, -200.0]})
    assert r_multi["irr_status"] == "multiple_roots"
    assert r_multi["irr"] is None
    assert r_multi["irr_sign_changes"] == 2
    assert len(r_multi["irr_roots"]) == 2
    assert r_multi["irr_roots"][0] == pytest.approx(0.0, abs=1e-12)
    assert r_multi["irr_roots"][1] == pytest.approx(1.0, abs=1e-12)
    for root in r_multi["irr_roots"]:
        assert abs(_ref_npv([-100.0, 300.0, -200.0], root)) < 1e-12

    # 6. Double tangent root at r = 0.0: -100*(1 - x)^2
    r_tan = evaluate_financial_metrics({"cashflows_eur": [-100.0, 200.0, -100.0]})
    assert r_tan["irr_status"] == "unique"
    assert r_tan["irr"] == pytest.approx(0.0, abs=1e-12)

    # 7. Cubic with tangent root at x = 0.5 (r = 1.0) and simple root at x = 0.8 (r = 0.25)
    # P(x) = (x - 0.5)^2 * (x - 0.8) = -0.2 + 1.05x - 1.8x^2 + x^3
    cfs_cubic = [-200.0, 1050.0, -1800.0, 1000.0]
    r_cubic = evaluate_financial_metrics({"cashflows_eur": cfs_cubic})
    assert r_cubic["irr_status"] == "multiple_roots"
    assert len(r_cubic["irr_roots"]) == 2
    assert r_cubic["irr_roots"][0] == pytest.approx(0.25, abs=1e-12)
    assert r_cubic["irr_roots"][1] == pytest.approx(1.0, abs=1e-12)

    # 8. Multiple sign changes but only 1 real positive root: (-100 + 150x)(1 + x^2)
    r_one = evaluate_financial_metrics(
        {"cashflows_eur": [-100.0, 150.0, -100.0, 150.0]}
    )
    assert r_one["irr_status"] == "unique"
    assert r_one["irr_sign_changes"] == 3
    assert r_one["irr"] == pytest.approx(0.5, abs=1e-12)

    # 9. High-degree (> 80 periods) multi-sign-change fallback path
    cfs_long = [-100.0] + [20.0] * 45 + [-50.0] + [15.0] * 45
    r_long = evaluate_financial_metrics({"cashflows_eur": cfs_long})
    assert r_long["irr_status"] in ("unique", "multiple_roots")
    assert len(r_long["irr_roots"]) >= 1
    for root in r_long["irr_roots"]:
        assert abs(_ref_npv(cfs_long, root)) < 1e-10


def test_irr_multiple_roots_scale_invariance_and_extreme_discounting() -> None:
    # Exact integer double-root quadratics, triple-root cubic, quadruple-root quartic
    exact_cases: list[tuple[list[float], float]] = [
        ([-4.0, 20.0, -25.0], 1.5),
        ([-1.0, 10.0, -25.0], 4.0),
        ([-1.0, 20.0, -100.0], 9.0),
        ([8.0, -60.0, 150.0, -125.0], 1.5),
        ([16.0, -160.0, 600.0, -1000.0, 625.0], 1.5),
    ]
    for cfs, expected_r in exact_cases:
        res = evaluate_financial_metrics({"cashflows_eur": cfs})
        assert res["irr_status"] == "unique", f"cfs={cfs}, res={res}"
        assert res["irr"] is not None
        assert len(res["irr_roots"]) == 1
        assert abs(res["irr"] - expected_r) < 1e-12

    # Exhaustive sweep of integer double-root quadratics -(p - q*x)^2 with p, q in [1..30]
    for p in range(1, 30):
        for q in range(1, 30):
            if p == q:
                continue
            cfs_quad = [float(-(p * p)), float(2 * p * q), float(-(q * q))]
            expected_rate = (float(q) / float(p)) - 1.0
            res_q = evaluate_financial_metrics({"cashflows_eur": cfs_quad})
            assert res_q["irr_status"] == "unique", f"p={p}, q={q}, res={res_q}"
            assert res_q["irr"] is not None
            assert abs(res_q["irr"] - expected_rate) < 1e-12

    # Sub-1e-14 scale invariance: [-1e-15, 2e-15] -> unique IRR == 1.0 (not multiple_roots)
    res_tiny = evaluate_financial_metrics({"cashflows_eur": [-1e-15, 2e-15]})
    assert res_tiny["irr_status"] == "unique"
    assert res_tiny["irr"] == pytest.approx(1.0, abs=1e-12)
    assert len(res_tiny["irr_roots"]) == 1

    # Extreme negative discount rate + long horizon -> clean ValueError (no ZeroDivisionError)
    with pytest.raises(ValueError, match="overflow"):
        evaluate_financial_metrics(
            {
                "cashflows_eur": [-100.0] + [10.0] * 400,
                "discount_rate": -0.9,
            }
        )

    # Extreme positive discount rate + long horizon -> clean finite outputs (no OverflowError)
    res_high_r = evaluate_financial_metrics(
        {
            "cashflows_eur": [-100.0] + [10.0] * 400,
            "discount_rate": 10.0,
        }
    )
    assert math.isfinite(res_high_r["npv_eur"])
    assert math.isfinite(res_high_r["pv_inflows_eur"])
    assert math.isfinite(res_high_r["pv_outflows_eur"])
    assert res_high_r["crf"] == pytest.approx(10.0, abs=1e-12)
    assert res_high_r["discounted_payback_years"] is None


def test_r3_near_tangent_polynomials_tiny_crf_and_escalation_overflow() -> None:
    # 1. Near-tangent +/- 5e-14 polynomial counterexamples
    r_no_root = evaluate_financial_metrics(
        {"cashflows_eur": [0.0625 + 5e-14, -0.5, 1.5, -2.0, 1.0]}
    )
    assert r_no_root["irr_status"] == "no_root"
    assert r_no_root["irr"] is None
    assert r_no_root["irr_roots"] == []

    cfs_split_2 = [0.0625 - 5e-14, -0.5, 1.5, -2.0, 1.0]
    r_split_2 = evaluate_financial_metrics({"cashflows_eur": cfs_split_2})
    assert r_split_2["irr_status"] == "multiple_roots"
    assert len(r_split_2["irr_roots"]) == 2
    for root in r_split_2["irr_roots"]:
        assert abs(_ref_npv(cfs_split_2, root)) < 1e-12

    cfs_one_root = [-0.128 - 5e-14, 0.8, -1.6, 1.0]
    r_one_root = evaluate_financial_metrics({"cashflows_eur": cfs_one_root})
    assert r_one_root["irr_status"] == "unique"
    assert r_one_root["irr"] is not None
    assert len(r_one_root["irr_roots"]) == 1
    assert r_one_root["irr"] == pytest.approx(0.25, abs=1e-9)
    assert abs(_ref_npv(cfs_one_root, r_one_root["irr"])) < 1e-12

    cfs_three_roots = [-0.128 + 5e-14, 0.8, -1.6, 1.0]
    r_three_roots = evaluate_financial_metrics({"cashflows_eur": cfs_three_roots})
    assert r_three_roots["irr_status"] == "multiple_roots"
    assert len(r_three_roots["irr_roots"]) == 3
    for root in r_three_roots["irr_roots"]:
        assert abs(_ref_npv(cfs_three_roots, root)) < 1e-12

    cfs_cubic_shift = [-0.125 - 5e-14, 0.75, -1.5, 1.0]
    r_cubic_shift = evaluate_financial_metrics({"cashflows_eur": cfs_cubic_shift})
    expected_cubic_r = (1.0 / (0.5 + (5e-14 ** (1.0 / 3.0)))) - 1.0
    assert r_cubic_shift["irr_status"] == "unique"
    assert r_cubic_shift["irr"] is not None
    assert abs(r_cubic_shift["irr"] - expected_cubic_r) < 1e-7
    assert abs(_ref_npv(cfs_cubic_shift, r_cubic_shift["irr"])) < 1e-15

    # 2. Cancellation-free & zero-division-free CRF for tiny discount rates
    for tiny_r in (1e-16, 1e-15, 1e-12, 1e-320):
        res_crf = evaluate_financial_metrics(
            {
                "capex_eur": 100.0,
                "annual_net_savings_eur": 20.0,
                "project_lifetime_years": 10,
                "discount_rate": tiny_r,
            }
        )
        assert res_crf["crf"] == pytest.approx(0.1, rel=1e-12)
        assert math.isfinite(res_crf["annualized_net_value_eur"])

    # 3. Overflow-safe escalation cashflow builder & safe fsum/ratio guards
    res_zero_sav = evaluate_financial_metrics(
        {
            "capex_eur": 100.0,
            "annual_net_savings_eur": 0.0,
            "project_lifetime_years": 400,
            "annual_escalation_rate": 10.0,
        }
    )
    assert math.isfinite(res_zero_sav["npv_eur"])
    assert res_zero_sav["npv_eur"] == pytest.approx(-100.0)

    with pytest.raises(ValueError, match="overflow"):
        evaluate_financial_metrics(
            {
                "capex_eur": 100.0,
                "annual_net_savings_eur": 10.0,
                "project_lifetime_years": 400,
                "annual_escalation_rate": 10.0,
            }
        )

    res_underflow_esc = evaluate_financial_metrics(
        {
            "capex_eur": 100.0,
            "annual_net_savings_eur": 10.0,
            "project_lifetime_years": 400,
            "annual_escalation_rate": -0.9,
        }
    )
    assert math.isfinite(res_underflow_esc["npv_eur"])

    with pytest.raises(ValueError, match="overflow"):
        evaluate_financial_metrics(
            {"cashflows_eur": [1e308, 1e308], "discount_rate": 0.0}
        )

    with pytest.raises(ValueError, match="overflow"):
        evaluate_financial_metrics(
            {"cashflows_eur": [-1e-308, 1e308], "discount_rate": 0.0}
        )


def test_r4_extreme_scale_irr_scorecard_and_hypot_topsis() -> None:
    # 1. Normalized IRR at +/- 1e308 without OverflowError
    r_zero = evaluate_financial_metrics(
        {"cashflows_eur": [-1e308, 1e308], "discount_rate": 0.0}
    )
    assert r_zero["irr_status"] == "unique"
    assert r_zero["irr"] == pytest.approx(0.0, abs=1e-12)
    assert r_zero["npv_eur"] == pytest.approx(0.0)

    r_half = evaluate_financial_metrics(
        {"cashflows_eur": [-1e308, 1.5e308], "discount_rate": 0.0}
    )
    assert r_half["irr_status"] == "unique"
    assert r_half["irr"] == pytest.approx(0.5, abs=1e-12)
    assert r_half["bcr"] == pytest.approx(1.5, rel=1e-12)
    assert r_half["roi_pct"] == pytest.approx(50.0, rel=1e-12)

    # 2. Scorecard zero +/-inf leak on extreme relative ratio & clean ValueError on fsum overflow
    sc_rel = evaluate_scenario_scorecard(
        {
            "baseline": {"electricity_markets": {"peak_demand_kw": 1e-308}},
            "scenario": {"electricity_markets": {"peak_demand_kw": 1e20}},
        }
    )
    peak = sc_rel["pillars"]["electricity_markets"]["metrics"]["peak_demand_kw"]
    assert peak["relative_delta_pct"] is None
    assert peak["improvement_pct"] is None
    assert peak["relative_status"] == "relative_overflow"
    assert math.isfinite(peak["delta"])

    with pytest.raises(ValueError, match="overflow"):
        evaluate_scenario_scorecard(
            {
                "baseline": {
                    "electricity_markets": {
                        "energy_cost_eur": 1e308,
                        "imbalance_cost_eur": 1e308,
                    }
                },
                "scenario": {"electricity_markets": {"energy_cost_eur": 0.0}},
            }
        )

    # MAC overflow returns None + explicit mac_status="overflow" (never +/-inf)
    sc_mac = evaluate_scenario_scorecard(
        {
            "baseline": {
                "electricity_markets": {"energy_cost_eur": 1e20},
                "carbon_24_7_cfe": {"total_tco2e": 2e-308},
            },
            "scenario": {
                "electricity_markets": {"energy_cost_eur": 0.0},
                "carbon_24_7_cfe": {"total_tco2e": 1e-308},
            },
        }
    )
    carb = sc_mac["financial_summary"]["carbon_abatement"]
    assert carb["computed_mac_eur_per_tco2e"] is None
    assert carb["mac_status"] == "overflow"
    assert "computed_mac_eur_per_tco2e" not in sc_mac["kpi_vector"]

    # 3. Overflow/underflow-safe math.hypot TOPSIS & weighted-sum at 1e200, 1e-200, 1e-308, +/-1e308
    for scale in (1e200, 1e-200, 1e-308):
        mcda_res = rank_scenarios_mcda(
            {
                "scenarios": [
                    {"scenario_id": "A", "metrics": {"m1": 1.0 * scale, "m2": 2.0}},
                    {"scenario_id": "B", "metrics": {"m1": 2.0 * scale, "m2": 1.0}},
                ],
                "criteria": [
                    {"name": "m1", "weight": 0.9, "direction": "benefit"},
                    {"name": "m2", "weight": 0.1, "direction": "benefit"},
                ],
            }
        )
        assert mcda_res["topsis"]["leaderboard"][0]["scenario_id"] == "B"
        assert mcda_res["topsis"]["ranks"] == {"B": 1, "A": 2}
        assert mcda_res["weighted_sum_vector"]["ranks"] == {"B": 1, "A": 2}
        for sid in ("A", "B"):
            c_i = mcda_res["topsis"]["closeness_coefficients"][sid]
            assert math.isfinite(c_i) and 0.0 <= c_i <= 1.0

    # Extreme span +/- 1e308 across multiple scenarios (even where raw L2 norm > 1.79e308)
    mcda_huge = rank_scenarios_mcda(
        {
            "scenarios": [
                {"scenario_id": "s1", "metrics": {"x": -1e308, "y": 1e308}},
                {"scenario_id": "s2", "metrics": {"x": 1e308, "y": 1e308}},
                {"scenario_id": "s3", "metrics": {"x": 1e308, "y": 1e308}},
                {"scenario_id": "s4", "metrics": {"x": 1e308, "y": 1e308}},
            ],
            "criteria": [
                {"name": "x", "weight": 0.5, "direction": "benefit"},
                {"name": "y", "weight": 0.5, "direction": "cost"},
            ],
        }
    )
    for sid in ("s1", "s2", "s3", "s4"):
        assert math.isfinite(mcda_huge["topsis"]["closeness_coefficients"][sid])
        assert math.isfinite(mcda_huge["weighted_sum_minmax"]["scores"][sid])
        assert math.isfinite(mcda_huge["weighted_sum_vector"]["scores"][sid])
    assert mcda_huge["topsis"]["ranks"]["s1"] == 4


def test_payback_edge_cases() -> None:
    # Exact fractional simple & discounted payback
    res = evaluate_financial_metrics(
        {"cashflows_eur": [-100.0, 40.0, 80.0], "discount_rate": 0.0}
    )
    assert res["simple_payback_years"] == pytest.approx(1.75, abs=1e-12)
    assert res["discounted_payback_years"] == pytest.approx(1.75, abs=1e-12)
    assert res["simple_payback_sustained"] is True

    # Delayed initial outlay (year 0 == 0, year 1 == -100)
    res_delayed = evaluate_financial_metrics(
        {"cashflows_eur": [0.0, -100.0, 60.0, 80.0], "discount_rate": 0.0}
    )
    assert res_delayed["simple_payback_years"] == pytest.approx(2.5, abs=1e-12)

    # Payback achieved then reversed by decommissioning cost (unsustained)
    res_unsust = evaluate_financial_metrics(
        {"cashflows_eur": [-100.0, 120.0, -50.0], "discount_rate": 0.0}
    )
    assert res_unsust["simple_payback_years"] == pytest.approx(100.0 / 120.0)
    assert res_unsust["simple_payback_sustained"] is False

    # Escalation + salvage schedule builder
    res_esc = evaluate_financial_metrics(
        {
            "capex_eur": 100_000.0,
            "annual_net_savings_eur": 20_000.0,
            "project_lifetime_years": 5,
            "salvage_value_eur": 10_000.0,
            "annual_escalation_rate": 0.03,
            "discount_rate": 0.06,
        }
    )
    assert len(res_esc["cashflows_eur"]) == 6
    assert res_esc["cashflows_eur"][-1] == pytest.approx(
        20_000.0 * (1.03**4) + 10_000.0, abs=1e-12
    )
    assert res_esc["irr_status"] == "unique"
    assert res_esc["irr"] is not None
    assert abs(_ref_npv(res_esc["cashflows_eur"], res_esc["irr"])) / 100_000.0 < 1e-15


def test_randomized_financial_scipy_crosscheck_120_trials() -> None:
    """120 randomized portfolios verified against SciPy brentq & NumPy."""
    rng = random.Random(20260354)
    for trial in range(120):
        horizon = rng.randint(2, 25)
        capex = rng.uniform(1.0, 100.0)
        discount_rate = rng.uniform(0.0, 0.15)
        cfs = [-capex] + [rng.uniform(0.1, capex * 0.6) for _ in range(horizon)]

        res = evaluate_financial_metrics(
            {"cashflows_eur": cfs, "discount_rate": discount_rate}
        )

        # 1. Exact NPV match
        expected_npv = _ref_npv(cfs, discount_rate)
        assert abs(res["npv_eur"] - expected_npv) < 1e-12

        # 2. Exact IRR match against SciPy brentq & strict |NPV(IRR)| < 1e-12
        assert res["irr_status"] == "unique", f"trial={trial}"
        irr = res["irr"]
        assert irr is not None
        assert abs(_ref_npv(cfs, irr)) < 1e-12, f"trial={trial}, irr={irr}"
        assert (
            res["irr_npv_residual_eur"] is not None
            and res["irr_npv_residual_eur"] < 1e-12
        )

        # Bracket for SciPy around discovered root
        lo = max(-0.999999, irr - 0.05)
        hi = irr + 0.05
        while _ref_npv(cfs, lo) * _ref_npv(cfs, hi) > 0.0:
            lo = max(-0.9999999, lo - 0.25)
            hi = hi * 2.0 + 1.0
        scipy_irr = float(brentq(lambda r: _ref_npv(cfs, r), lo, hi, xtol=1e-15))
        assert abs(irr - scipy_irr) < 1e-12

        # 3. Exact BCR & ROI
        pv_in = float(
            np.sum(
                [c / ((1.0 + discount_rate) ** t) for t, c in enumerate(cfs) if c > 0]
            )
        )
        pv_out = float(
            np.sum(
                [-c / ((1.0 + discount_rate) ** t) for t, c in enumerate(cfs) if c < 0]
            )
        )
        assert res["bcr"] == pytest.approx(pv_in / pv_out, rel=1e-12, abs=1e-12)
        assert res["discounted_roi_pct"] == pytest.approx(
            (expected_npv / pv_out) * 100.0, rel=1e-12, abs=1e-10
        )

        # 4. Exact discounted payback cross-check
        disc_cfs = [c / ((1.0 + discount_rate) ** t) for t, c in enumerate(cfs)]
        cum = np.cumsum(disc_cfs)
        pos_indices = np.where(cum >= 0.0)[0]
        if len(pos_indices) == 0:
            assert res["discounted_payback_years"] is None
        else:
            t_hit = int(pos_indices[0])
            expected_pb = (t_hit - 1) + (-cum[t_hit - 1]) / disc_cfs[t_hit]
            assert res["discounted_payback_years"] == pytest.approx(
                float(expected_pb), rel=1e-12, abs=1e-12
            )

    # Scale-invariance check at multi-million EUR scale (relative residual < 1e-14)
    for _ in range(30):
        capex = rng.uniform(1e5, 1e7)
        cfs_big = [-capex] + [rng.uniform(0.05 * capex, 0.4 * capex) for _ in range(15)]
        res_big = evaluate_financial_metrics({"cashflows_eur": cfs_big})
        assert res_big["irr_status"] == "unique"
        assert res_big["irr"] is not None
        assert abs(_ref_npv(cfs_big, res_big["irr"])) / capex < 1e-14


# ---------------------------------------------------------------------------
# 4. Exact MCDA, TOPSIS, Pareto Frontier & OAT Sensitivity Tests
# ---------------------------------------------------------------------------


def test_mcda_degenerate_cases_and_rank_reversal() -> None:
    # Single scenario
    single = rank_scenarios_mcda(
        {
            "scenarios": [
                {"scenario_id": "solo", "metrics": {"npv": 100.0, "co2": 5.0}}
            ],
            "criteria": [
                {"name": "npv", "weight": 0.6, "direction": "maximize"},
                {"name": "co2", "weight": 0.4, "direction": "minimize"},
            ],
        }
    )
    assert single["topsis"]["degenerate_all_equal"] is True
    assert single["topsis"]["closeness_coefficients"]["solo"] == pytest.approx(0.5)
    assert single["weighted_sum_minmax"]["scores"]["solo"] == pytest.approx(1.0)
    assert single["pareto"]["pareto_frontier"] == ["solo"]
    assert single["oat_sensitivity"]["top_rank_stability_rate"] == pytest.approx(1.0)

    # Identical scenarios + all-zero column
    identical = rank_scenarios_mcda(
        {
            "scenarios": [
                {"scenario_id": "s1", "metrics": {"a": 10.0, "z": 0.0}},
                {"scenario_id": "s2", "metrics": {"a": 10.0, "z": 0.0}},
            ],
            "criteria": [
                {"name": "a", "weight": 0.7, "direction": "benefit"},
                {"name": "z", "weight": 0.3, "direction": "cost"},
            ],
        }
    )
    assert identical["topsis"]["degenerate_all_equal"] is True
    assert identical["topsis"]["ranks"] == {"s1": 1, "s2": 1}
    assert identical["weighted_sum_minmax"]["scores"] == {"s1": 1.0, "s2": 1.0}
    assert identical["pareto"]["pareto_frontier"] == ["s1", "s2"]
    assert identical["oat_sensitivity"]["most_sensitive_criterion"] is None

    # Constructed rank-reversal scenario under OAT +/- 0.25 perturbation
    reversal = rank_scenarios_mcda(
        {
            "scenarios": [
                {"scenario_id": "high_npv", "metrics": {"npv": 102.0, "cfe": 50.0}},
                {"scenario_id": "high_cfe", "metrics": {"npv": 50.0, "cfe": 100.0}},
            ],
            "criteria": [
                {"name": "npv", "weight": 0.5, "direction": "benefit"},
                {"name": "cfe", "weight": 0.5, "direction": "benefit"},
            ],
            "oat_delta": 0.25,
            "oat_method": "topsis",
            "oat_perturbation_mode": "relative",
        }
    )
    assert reversal["topsis"]["leaderboard"][0]["scenario_id"] == "high_npv"
    assert reversal["oat_sensitivity"]["rank_reversal_detected"] is True
    assert reversal["oat_sensitivity"]["top_rank_stability_rate"] < 1.0

    # Additive OAT mode with weighted_sum_minmax & weighted_sum_vector
    for method in ("weighted_sum_minmax", "weighted_sum_vector"):
        res_m = rank_scenarios_mcda(
            {
                "scenarios": [
                    {"scenario_id": "a", "metrics": {"c1": 10.0, "c2": 2.0}},
                    {"scenario_id": "b", "metrics": {"c1": 5.0, "c2": 1.0}},
                ],
                "criteria": [
                    {"name": "c1", "weight": 0.5, "direction": "benefit"},
                    {"name": "c2", "weight": 0.5, "direction": "cost"},
                ],
                "oat_delta": 0.20,
                "oat_method": method,
                "oat_perturbation_mode": "additive",
            }
        )
        assert res_m["oat_sensitivity"]["method"] == method
        assert res_m["oat_sensitivity"]["total_trials"] == 4
        for t in res_m["oat_sensitivity"]["trials"]:
            assert math.fsum(t["perturbed_weights"].values()) == pytest.approx(
                1.0, abs=1e-12
            )

    # Single criterion with large additive negative delta -> weight renormalization safe
    single_crit = rank_scenarios_mcda(
        {
            "scenarios": [
                {"scenario_id": "x", "metrics": {"k": 2.0}},
                {"scenario_id": "y", "metrics": {"k": 1.0}},
            ],
            "criteria": [{"name": "k", "weight": 1.0, "direction": "benefit"}],
            "oat_delta": 0.99,
            "oat_perturbation_mode": "additive",
        }
    )
    assert single_crit["oat_sensitivity"]["top_rank_stability_rate"] == pytest.approx(
        1.0
    )


def test_randomized_mcda_topsis_pareto_oat_120_trials() -> None:
    """120 randomized multi-scenario MCDA portfolios verified against NumPy."""
    rng = random.Random(20263540)
    for _ in range(120):
        m = rng.randint(2, 10)
        n = rng.randint(2, 6)
        sids = [f"scen_{i}" for i in range(m)]
        cnames = [f"crit_{j}" for j in range(n)]
        directions = [rng.choice(["benefit", "cost"]) for _ in range(n)]
        weights = [rng.uniform(0.05, 5.0) for _ in range(n)]
        mat = np.array(
            [[rng.uniform(-50.0, 500.0) for _ in range(n)] for _ in range(m)],
            dtype=np.float64,
        )
        delta = rng.uniform(0.05, 0.35)

        res = rank_scenarios_mcda(
            {
                "scenarios": [
                    {
                        "scenario_id": sids[i],
                        "metrics": {cnames[j]: float(mat[i, j]) for j in range(n)},
                    }
                    for i in range(m)
                ],
                "criteria": [
                    {
                        "name": cnames[j],
                        "weight": weights[j],
                        "direction": directions[j],
                    }
                    for j in range(n)
                ],
                "oat_delta": delta,
            }
        )

        w_arr = np.asarray(weights, dtype=np.float64)
        c_ref, dp_ref, dm_ref, ap_ref, an_ref = _ref_topsis(mat, w_arr, directions)
        ws_mm_ref = _ref_ws_minmax(mat, w_arr, directions)
        ws_vec_ref = _ref_ws_vector(mat, w_arr, directions)

        # Normalized weights sum to 1
        assert math.fsum(res["normalized_weights"].values()) == pytest.approx(
            1.0, abs=1e-12
        )

        # Exact TOPSIS & weighted-sum cross-checks (< 1e-12)
        for i, sid in enumerate(sids):
            c_val = res["topsis"]["closeness_coefficients"][sid]
            assert 0.0 <= c_val <= 1.0
            assert abs(c_val - float(c_ref[i])) < 1e-12
            assert abs(res["topsis"]["d_plus"][sid] - float(dp_ref[i])) < 1e-12
            assert abs(res["topsis"]["d_minus"][sid] - float(dm_ref[i])) < 1e-12
            assert (
                abs(res["weighted_sum_minmax"]["scores"][sid] - float(ws_mm_ref[i]))
                < 1e-12
            )
            assert (
                abs(res["weighted_sum_vector"]["scores"][sid] - float(ws_vec_ref[i]))
                < 1e-12
            )

        for j, cname in enumerate(cnames):
            assert (
                abs(res["topsis"]["ideal_positive"][cname] - float(ap_ref[j])) < 1e-12
            )
            assert (
                abs(res["topsis"]["ideal_negative"][cname] - float(an_ref[j])) < 1e-12
            )

        # Pareto strict partial order invariants: irreflexive, asymmetric, transitive
        dom = res["pareto"]["dominance_matrix"]
        for a in sids:
            assert dom[a][a] is False
            for b in sids:
                if dom[a][b]:
                    assert dom[b][a] is False
                    for c in sids:
                        if dom[b][c]:
                            assert dom[a][c] is True

        # Frontier & layers soundness
        frontier = set(res["pareto"]["pareto_frontier"])
        assert len(frontier) >= 1
        for sid in sids:
            assert (sid in frontier) == (len(res["pareto"]["dominated_by"][sid]) == 0)
        flattened_layers = [
            sid for layer in res["pareto"]["pareto_layers"] for sid in layer
        ]
        assert sorted(flattened_layers) == sorted(sids)
        assert set(res["pareto"]["pareto_layers"][0]) == frontier

        # OAT sensitivity invariants
        oat = res["oat_sensitivity"]
        assert oat["total_trials"] == 2 * n
        assert 0.0 <= oat["top_rank_stability_rate"] <= 1.0
        assert 0.0 <= oat["full_order_stability_rate"] <= 1.0
        for trial_entry in oat["trials"]:
            assert math.fsum(
                trial_entry["perturbed_weights"].values()
            ) == pytest.approx(1.0, abs=1e-12)


# ---------------------------------------------------------------------------
# 5. End-to-End Unified Portfolio Synthesis + Caller Immutability
# ---------------------------------------------------------------------------


def test_unified_portfolio_scorecard_end_to_end_and_immutability() -> None:
    baseline = _sample_full_baseline()
    s1 = _sample_full_scenario()
    s2 = copy.deepcopy(s1)
    s2["finance"]["capex_eur"] = 220_000.0
    s2["electricity_markets"]["energy_cost_eur"] = 96_000.0
    s2["carbon_24_7_cfe"]["scope2_tco2e"] = 90.0

    s3 = copy.deepcopy(s1)
    s3["finance"]["capex_eur"] = 500_000.0
    s3["electricity_markets"]["energy_cost_eur"] = 115_000.0
    s3["carbon_24_7_cfe"]["scope2_tco2e"] = 170.0

    payload: dict[str, Any] = {
        "baseline": baseline,
        "scenarios": [
            {"scenario_id": "deep_flex", "pillars": s1},
            {"scenario_id": "balanced_flex", **s2},
            {"scenario_id": "overbuilt_flex", "pillars": s3},
        ],
        "discount_rate": 0.06,
        "project_lifetime_years": 15,
    }
    payload_snapshot = copy.deepcopy(payload)

    res = evaluate_ems_portfolio_scorecard(payload)

    # Caller input strictly untouched
    assert payload == payload_snapshot

    # Mutating returned dict does not affect caller input
    res["scenario_scorecards"]["deep_flex"]["coverage"]["by_pillar"][
        "electricity_markets"
    ]["baseline_provenance"]["source_module"] = "mutated"
    assert payload == payload_snapshot

    assert res["scenario_count"] == 3
    assert res["scenario_ids"] == ["deep_flex", "balanced_flex", "overbuilt_flex"]
    assert "overbuilt_flex" not in res["portfolio_summary"]["pareto_frontier"]
    assert res["portfolio_summary"]["best_topsis_scenario_id"] in {
        "deep_flex",
        "balanced_flex",
    }
    assert res["portfolio_summary"]["mean_metric_coverage_ratio"] == pytest.approx(1.0)


def test_portfolio_default_criteria_minimal_fallback() -> None:
    res = evaluate_ems_portfolio_scorecard(
        {
            "baseline": {"finance": {"capex_eur": 0.0}},
            "scenarios": [
                {"scenario_id": "a", "finance": {"capex_eur": 100.0}},
                {"scenario_id": "b", "finance": {"capex_eur": 200.0}},
            ],
        }
    )
    assert "npv_eur" in res["mcda_ranking"]["normalized_weights"]
    assert "annual_net_savings_eur" in res["mcda_ranking"]["normalized_weights"]


def test_portfolio_best_npv_tie_picks_first_scenario_like_mcda() -> None:
    # Identical scenarios tie on every metric; every "best" must name the same
    # scenario (smallest scenario_id, as in the MCDA leaderboards).
    res = evaluate_ems_portfolio_scorecard(
        {"baseline": {}, "scenarios": [{"scenario_id": "a"}, {"scenario_id": "b"}]}
    )
    summary = res["portfolio_summary"]
    assert summary["best_npv_scenario_id"] == "a"
    assert summary["best_topsis_scenario_id"] == "a"
    assert summary["best_weighted_sum_scenario_id"] == "a"


def _exact_npv(cfs: list[float], rate: str) -> Fraction:
    r = Fraction(rate)
    return sum(
        (Fraction(c) / (1 + r) ** t for t, c in enumerate(cfs)), start=Fraction(0)
    )


def test_irr_keeps_genuine_roots_near_minus_one() -> None:
    # Capex, ten years of savings, small decommissioning cost: two sign changes.
    # Exact NPV changes sign on [-0.91, -0.90], so a second IRR exists near -0.909
    # besides the ~3.3% one, and the IRR must be flagged as ambiguous.
    multi = [-100000.0] + [12000.0] * 10 + [-1200.0]
    assert _exact_npv(multi, "-0.91") * _exact_npv(multi, "-0.90") < 0
    res = evaluate_financial_metrics({"cashflows_eur": multi})
    assert res["irr_status"] == "multiple_roots"
    assert res["irr"] is None
    assert len(res["irr_roots"]) == 2
    assert -0.91 < res["irr_roots"][0] < -0.90
    assert res["irr_roots"][1] == pytest.approx(0.0329468, abs=1e-6)

    scorecard = evaluate_scenario_scorecard(
        {"baseline": {}, "scenario": {"finance": {"cashflows_eur": multi}}}
    )
    assert "irr" not in scorecard["kpi_vector"]

    # One sign change: Descartes guarantees exactly one root, here r ~ -10/11.
    single = [-100.0] * 10 + [10.0]
    res = evaluate_financial_metrics({"cashflows_eur": single})
    assert res["irr_status"] == "unique"
    assert res["irr"] == pytest.approx(-10.0 / 11.0, rel=1e-8)


# ---------------------------------------------------------------------------
# 6. >= 250 Edge-Case Fuzz Trials & Strict Validation Guards
# ---------------------------------------------------------------------------


def test_edge_case_fuzz_250_trials() -> None:
    """250 deterministic fuzz trials covering partial pillars, zeros, negatives,
    single/identical scenarios, multi-sign-change cashflows, and immutability."""
    rng = random.Random(3542026)

    for trial in range(250):
        # 1. Partial/random pillar snapshots
        chosen_pillars = rng.sample(list(PILLAR_NAMES), k=rng.randint(0, 7))
        baseline: dict[str, Any] = {}
        scen_list: list[dict[str, Any]] = []
        n_scens = rng.choice([1, 2, 3, 4])
        identical_mode = trial % 11 == 0
        zero_base_mode = trial % 7 == 0

        for p in chosen_pillars:
            if p == "electricity_markets":
                baseline[p] = {
                    "energy_cost_eur": 0.0
                    if zero_base_mode
                    else rng.uniform(-500, 5000),
                    "peak_demand_kw": 0.0 if zero_base_mode else rng.uniform(0, 500),
                    "self_consumption_pct": rng.uniform(0, 100),
                }
            elif p == "carbon_24_7_cfe":
                baseline[p] = {
                    "scope1_tco2e": 0.0 if zero_base_mode else rng.uniform(0, 100),
                    "scope2_tco2e": 0.0 if zero_base_mode else rng.uniform(0, 200),
                    "hourly_cfe_24_7_pct": rng.uniform(0, 100),
                }
            elif p == "resilience_adequacy":
                baseline[p] = {
                    "lole_hours_per_yr": rng.uniform(0, 10),
                    "islanded_autonomy_hours": rng.uniform(0, 24),
                }
            elif p == "finance":
                baseline[p] = {
                    "capex_eur": 0.0 if zero_base_mode else rng.uniform(0, 10_000),
                    "opex_eur_per_yr": rng.uniform(0, 1_000),
                }
            elif p == "heat_multi_carrier":
                baseline[p] = {"thermal_cost_eur": rng.uniform(-100, 3_000)}
            elif p == "mobility_fleet":
                baseline[p] = {
                    "charging_cost_eur": rng.uniform(0, 2_000),
                    "v2g_revenue_eur": rng.uniform(0, 500),
                }
            elif p == "hydrogen_p2x":
                baseline[p] = {
                    "hydrogen_produced_kg": rng.uniform(0, 1_000),
                    "rfnbo_compliance_pct": rng.uniform(0, 100),
                }

        template_scen: dict[str, Any] | None = None
        for k in range(n_scens):
            if identical_mode and template_scen is not None:
                s_body = copy.deepcopy(template_scen)
            else:
                s_body = {}
                for p in chosen_pillars:
                    if p == "electricity_markets":
                        s_body[p] = {
                            "energy_cost_eur": rng.uniform(-500, 5000),
                            "peak_demand_kw": rng.uniform(0, 500),
                            "self_consumption_pct": rng.uniform(0, 100),
                        }
                    elif p == "carbon_24_7_cfe":
                        s_body[p] = {
                            "scope1_tco2e": rng.uniform(0, 100),
                            "scope2_tco2e": rng.uniform(0, 200),
                            "hourly_cfe_24_7_pct": rng.uniform(0, 100),
                        }
                    elif p == "resilience_adequacy":
                        s_body[p] = {
                            "lole_hours_per_yr": rng.uniform(0, 10),
                            "islanded_autonomy_hours": rng.uniform(0, 24),
                        }
                    elif p == "finance":
                        s_body[p] = {
                            "capex_eur": rng.uniform(0, 20_000),
                            "opex_eur_per_yr": rng.uniform(0, 2_000),
                        }
                        if trial % 9 == 0:
                            # Multi-sign-change cashflow schedule
                            s_body[p]["cashflows_eur"] = [
                                rng.uniform(-5_000, 5_000)
                                for _ in range(rng.randint(2, 8))
                            ]
                    elif p == "heat_multi_carrier":
                        s_body[p] = {"thermal_cost_eur": rng.uniform(-100, 3_000)}
                    elif p == "mobility_fleet":
                        s_body[p] = {
                            "charging_cost_eur": rng.uniform(0, 2_000),
                            "v2g_revenue_eur": rng.uniform(0, 1_000),
                        }
                    elif p == "hydrogen_p2x":
                        s_body[p] = {
                            "hydrogen_produced_kg": rng.uniform(0, 2_000),
                            "rfnbo_compliance_pct": rng.uniform(0, 100),
                        }
                template_scen = copy.deepcopy(s_body)

            scen_list.append({"scenario_id": f"fuzz_{k}", "pillars": s_body})

        payload = {
            "baseline": baseline,
            "scenarios": scen_list,
            "discount_rate": rng.uniform(-0.2, 0.25),
            "project_lifetime_years": rng.randint(1, 30),
        }
        before = copy.deepcopy(payload)
        out = evaluate_ems_portfolio_scorecard(payload)

        # Immutability + finite invariants
        assert payload == before
        for sid, sc in out["scenario_scorecards"].items():
            assert (
                abs(sc["cashflow_reconciliation"]["reconciliation_residual_eur"])
                < 1e-10
            )
            fin = sc["financial_summary"]
            assert math.isfinite(fin["npv_eur"])
            assert fin["irr_status"] in {
                "unique",
                "multiple_roots",
                "no_root",
                "undefined",
            }
            if fin["irr"] is not None:
                assert math.isfinite(fin["irr"])
                assert fin["irr"] > -1.0
            for p_data in sc["pillars"].values():
                for m_data in p_data["metrics"].values():
                    for field in ("delta", "improvement", "relative_delta_pct"):
                        val = m_data[field]
                        if val is not None:
                            assert math.isfinite(val)

        for sid, c_val in out["mcda_ranking"]["topsis"][
            "closeness_coefficients"
        ].items():
            assert 0.0 <= c_val <= 1.0


@pytest.mark.parametrize("bad_val", [math.nan, math.inf, -math.inf, True, False, "10"])
def test_strict_rejection_of_nan_inf_bool_and_strings(bad_val: Any) -> None:
    with pytest.raises(ValueError):
        evaluate_financial_metrics({"cashflows_eur": [-100.0, bad_val]})

    with pytest.raises(ValueError):
        evaluate_financial_metrics(
            {"cashflows_eur": [-100.0, 120.0], "discount_rate": bad_val}
        )

    with pytest.raises(ValueError):
        evaluate_scenario_scorecard(
            {
                "baseline": {"electricity_markets": {"energy_cost_eur": bad_val}},
                "scenario": {"electricity_markets": {"energy_cost_eur": 10.0}},
            }
        )

    with pytest.raises(ValueError):
        rank_scenarios_mcda(
            {
                "scenarios": [{"scenario_id": "s1", "metrics": {"x": bad_val}}],
                "criteria": [{"name": "x", "weight": 1.0, "direction": "benefit"}],
            }
        )


def test_validation_error_branches() -> None:
    # Non-mapping top-level payloads
    with pytest.raises(ValueError):
        evaluate_financial_metrics(["not", "a", "dict"])  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        evaluate_scenario_scorecard("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        rank_scenarios_mcda(None)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        evaluate_ems_portfolio_scorecard(123)  # type: ignore[arg-type]

    # Financial validation errors
    with pytest.raises(ValueError):
        evaluate_financial_metrics({"cashflows_eur": []})
    with pytest.raises(ValueError):
        evaluate_financial_metrics({"cashflows_eur": "123"})
    with pytest.raises(ValueError):
        evaluate_financial_metrics({"cashflows_eur": [-100, 50], "discount_rate": -1.0})
    with pytest.raises(ValueError):
        evaluate_financial_metrics({"project_lifetime_years": 0})
    with pytest.raises(ValueError):
        evaluate_financial_metrics({"project_lifetime_years": True})

    # Pillar validation errors
    with pytest.raises(ValueError):
        evaluate_scenario_scorecard(
            {
                "baseline": {"electricity_markets": {"unknown_metric": 1.0}},
                "scenario": {},
            }
        )
    with pytest.raises(ValueError):
        evaluate_scenario_scorecard(
            {
                "baseline": {"electricity_markets": {"peak_demand_kw": -5.0}},
                "scenario": {},
            }
        )
    with pytest.raises(ValueError):
        evaluate_scenario_scorecard(
            {
                "baseline": {"electricity_markets": {"self_consumption_pct": 105.0}},
                "scenario": {},
            }
        )
    with pytest.raises(ValueError):
        evaluate_scenario_scorecard(
            {"scenario_id": "   ", "baseline": {}, "scenario": {}}
        )

    # MCDA validation errors
    base_scen = [{"scenario_id": "s1", "metrics": {"k": 1.0}}]
    base_crit = [{"name": "k", "weight": 1.0, "direction": "benefit"}]
    with pytest.raises(ValueError):
        rank_scenarios_mcda({"scenarios": [], "criteria": base_crit})
    with pytest.raises(ValueError):
        rank_scenarios_mcda({"scenarios": base_scen, "criteria": []})
    with pytest.raises(ValueError):
        rank_scenarios_mcda(
            {"scenarios": base_scen, "criteria": base_crit, "oat_delta": 0.0}
        )
    with pytest.raises(ValueError):
        rank_scenarios_mcda(
            {"scenarios": base_scen, "criteria": base_crit, "oat_delta": 1.0}
        )
    with pytest.raises(ValueError):
        rank_scenarios_mcda(
            {"scenarios": base_scen, "criteria": base_crit, "oat_method": "invalid"}
        )
    with pytest.raises(ValueError):
        rank_scenarios_mcda(
            {
                "scenarios": base_scen,
                "criteria": base_crit,
                "oat_perturbation_mode": "invalid",
            }
        )
    with pytest.raises(ValueError):
        rank_scenarios_mcda(
            {
                "scenarios": base_scen,
                "criteria": [{"name": "k", "weight": 0.0, "direction": "benefit"}],
            }
        )
    with pytest.raises(ValueError):
        rank_scenarios_mcda(
            {
                "scenarios": base_scen,
                "criteria": [
                    {"name": "k", "weight": 1.0, "direction": "benefit"},
                    {"name": "k", "weight": 1.0, "direction": "cost"},
                ],
            }
        )
    with pytest.raises(ValueError):
        rank_scenarios_mcda(
            {
                "scenarios": base_scen,
                "criteria": [{"name": "k", "weight": 1.0, "direction": "sideways"}],
            }
        )
    with pytest.raises(ValueError):
        rank_scenarios_mcda(
            {
                "scenarios": base_scen,
                "criteria": [{"name": "k", "weight": 1.0, "direction": 42}],
            }
        )
    with pytest.raises(ValueError):
        rank_scenarios_mcda(
            {
                "scenarios": [
                    {"scenario_id": "dup", "metrics": {"k": 1.0}},
                    {"scenario_id": "dup", "metrics": {"k": 2.0}},
                ],
                "criteria": base_crit,
            }
        )
    with pytest.raises(ValueError):
        rank_scenarios_mcda(
            {
                "scenarios": [{"scenario_id": "s1", "metrics": {}}],
                "criteria": base_crit,
            }
        )

    # Portfolio validation errors
    with pytest.raises(ValueError):
        evaluate_ems_portfolio_scorecard({"baseline": {}, "scenarios": []})
    with pytest.raises(ValueError):
        evaluate_ems_portfolio_scorecard(
            {
                "baseline": {},
                "scenarios": [
                    {"scenario_id": "dup"},
                    {"scenario_id": "dup"},
                ],
            }
        )
