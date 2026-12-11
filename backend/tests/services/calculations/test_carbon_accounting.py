"""Unit, invariant, purity, and integration tests for carbon_accounting.py."""

from __future__ import annotations

import ast
import math
import sys
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.carbon_accounting import (
    ASSET_EMBODIED_CARBON_DEFAULTS,
    COUNTRY_EMISSION_DEFAULTS,
    compute_247_cfe_matching,
    compute_lifecycle_carbon_payback,
    compute_marginal_emissions_delta,
    compute_scope2_dual_reporting,
    evaluate_carbon_accounting,
)

MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "carbon_accounting.py"
)


def _assert_all_numbers_finite(obj: Any, path: str = "root") -> None:
    """Recursively verify no NaN or Inf leaks anywhere in an output dict."""
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return
    if isinstance(obj, (int, float)):
        assert math.isfinite(obj), f"Non-finite number at {path}: {obj!r}"
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_all_numbers_finite(v, f"{path}.{k}")
        return
    if isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _assert_all_numbers_finite(item, f"{path}[{idx}]")


# ---------------------------------------------------------------------------
# Purity & Reference Defaults
# ---------------------------------------------------------------------------


def test_module_uses_python_stdlib_only() -> None:
    """AST purity check: zero DB, ORM, FastAPI, Pydantic, numpy, or I/O imports."""
    source = MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(MODULE_PATH))

    forbidden_modules = {
        "sqlalchemy",
        "fastapi",
        "pydantic",
        "numpy",
        "scipy",
        "pandas",
        "os",
        "pathlib",
        "io",
        "httpx",
        "requests",
        "app",
    }
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports are forbidden in pure calc module"
            assert node.module is not None
            imported_roots.add(node.module.split(".")[0])

    assert imported_roots, "Expected at least one stdlib import"
    assert not (imported_roots & forbidden_modules), (
        f"Forbidden imports found: {imported_roots & forbidden_modules}"
    )
    for mod in imported_roots:
        assert mod in sys.stdlib_module_names, f"Non-stdlib import: {mod}"


def test_country_emission_defaults_are_well_formed() -> None:
    expected_countries = {"NL", "SE", "BE", "DE", "EU"}
    assert expected_countries.issubset(COUNTRY_EMISSION_DEFAULTS.keys())
    for code, entry in COUNTRY_EMISSION_DEFAULTS.items():
        assert entry["is_reference_default"] is True
        assert isinstance(entry["reference_note"], str) and entry["reference_note"]
        grid_avg = entry["grid_avg_g_per_kwh"]
        residual = entry["residual_mix_g_per_kwh"]
        marginal = entry["marginal_g_per_kwh"]
        assert grid_avg > 0.0
        assert residual > grid_avg, f"{code}: residual mix should exceed grid avg"
        assert marginal > 0.0
    assert (
        COUNTRY_EMISSION_DEFAULTS["SE"]["grid_avg_g_per_kwh"]
        < (COUNTRY_EMISSION_DEFAULTS["NL"]["grid_avg_g_per_kwh"])
    )
    assert {"pv_kwp", "bess_kwh", "heat_pump_kw_th", "ev_charger_kw"}.issubset(
        ASSET_EMBODIED_CARBON_DEFAULTS.keys()
    )


# ---------------------------------------------------------------------------
# 1. GHG Protocol Scope 2 Dual Reporting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("country", ["NL", "SE", "BE", "DE", "EU", "nl"])
def test_scope2_country_defaults_and_strict_separation(country: str) -> None:
    res = compute_scope2_dual_reporting(
        {
            "country": country,
            "grid_import_kwh": [10.0, 20.0, 30.0, 40.0],
            "self_consumed_cfe_kwh": [5.0, 5.0, 0.0, 0.0],
        }
    )
    _assert_all_numbers_finite(res)
    norm = country.upper()
    defaults = COUNTRY_EMISSION_DEFAULTS[norm]

    assert res["country"] == norm
    assert res["accounting_boundary"] == "scope2_attributional"
    assert res["used_default_grid_avg"] is True
    assert res["used_default_residual_mix"] is True

    expected_loc_kg = 100.0 * defaults["grid_avg_g_per_kwh"] / 1000.0
    expected_mkt_kg = 100.0 * defaults["residual_mix_g_per_kwh"] / 1000.0

    assert res["location_based"]["emissions_kg"] == pytest.approx(expected_loc_kg)
    assert res["location_based"]["emissions_t"] == pytest.approx(
        expected_loc_kg / 1000.0
    )
    assert res["location_based"]["weighted_intensity_g_per_kwh"] == pytest.approx(
        defaults["grid_avg_g_per_kwh"]
    )
    assert res["market_based"]["emissions_kg"] == pytest.approx(expected_mkt_kg)
    assert res["market_based"]["emissions_t"] == pytest.approx(expected_mkt_kg / 1000.0)
    assert res["market_based"]["weighted_intensity_g_per_kwh"] == pytest.approx(
        defaults["residual_mix_g_per_kwh"]
    )
    # With zero contracted GCs, residual mix exceeds grid average
    assert res["market_based"]["emissions_kg"] > res["location_based"]["emissions_kg"]
    assert res["market_minus_location_kg"] == pytest.approx(
        expected_mkt_kg - expected_loc_kg
    )

    rec = res["energy_reconciliation"]
    assert rec["reconciled"] is True
    assert rec["matched_cfe_kwh"] + rec["residual_import_kwh"] == pytest.approx(
        rec["grid_import_kwh"] + rec["self_consumed_cfe_kwh"]
    )


def test_scope2_interval_matched_gc_capping_and_custom_series() -> None:
    """Excess GCs in one interval must NOT spill over to another interval."""
    res = compute_scope2_dual_reporting(
        {
            "grid_import_kwh": [10.0, 20.0, 15.0],
            "self_consumed_cfe_kwh": [5.0, 0.0, 5.0],
            "contracted_gc_kwh": [18.0, 5.0, 15.0],  # 8 kWh excess in t=0
            "grid_avg_factor_g_per_kwh": [300.0, 400.0, 200.0],
            "residual_mix_factor_g_per_kwh": [500.0, 500.0, 500.0],
            "contracted_factor_g_per_kwh": [0.0, 20.0, 10.0],
        }
    )
    _assert_all_numbers_finite(res)
    assert res["used_default_grid_avg"] is False
    assert res["used_default_residual_mix"] is False

    # Location: (10*300 + 20*400 + 15*200) / 1000 = (3000 + 8000 + 3000)/1000 = 14.0 kg
    assert res["location_based"]["emissions_kg"] == pytest.approx(14.0)

    # Market interval matching:
    # t=0: matched_gc=10, excess_gc=8, residual=0 -> contracted=0, residual=0
    # t=1: matched_gc=5,  excess_gc=0, residual=15 -> contracted=0.1, residual=7.5
    # t=2: matched_gc=15, excess_gc=0, residual=0 -> contracted=0.15, residual=0
    assert res["market_based"]["matched_contracted_gc_kwh"] == pytest.approx(30.0)
    assert res["market_based"]["excess_contracted_gc_kwh"] == pytest.approx(8.0)
    assert res["market_based"]["residual_import_kwh"] == pytest.approx(15.0)
    assert res["market_based"]["contracted_emissions_kg"] == pytest.approx(0.25)
    assert res["market_based"]["residual_emissions_kg"] == pytest.approx(7.5)
    assert res["market_based"]["emissions_kg"] == pytest.approx(7.75)

    # Reconciliation: matched_cfe (10 self + 30 gc = 40) + residual (15) == 45 import + 10 self == 55
    rec = res["energy_reconciliation"]
    assert rec["matched_cfe_kwh"] == pytest.approx(40.0)
    assert rec["residual_import_kwh"] == pytest.approx(15.0)
    assert rec["total_consumption_kwh"] == pytest.approx(55.0)
    assert rec["reconciled"] is True
    assert res["location_based"]["consumption_intensity_g_per_kwh"] == pytest.approx(
        14.0 * 1000.0 / 55.0
    )


def test_scope2_zero_import_safe_intensities() -> None:
    res = compute_scope2_dual_reporting(
        {
            "grid_import_kwh": [0.0, 0.0],
            "self_consumed_cfe_kwh": [0.0, 0.0],
        }
    )
    _assert_all_numbers_finite(res)
    assert res["location_based"]["emissions_kg"] == 0.0
    assert res["location_based"]["weighted_intensity_g_per_kwh"] == 0.0
    assert res["location_based"]["consumption_intensity_g_per_kwh"] == 0.0
    assert res["market_based"]["emissions_kg"] == 0.0
    assert res["market_based"]["weighted_intensity_g_per_kwh"] == 0.0
    assert res["market_based"]["consumption_intensity_g_per_kwh"] == 0.0
    assert res["energy_reconciliation"]["reconciled"] is True


# ---------------------------------------------------------------------------
# 2. EnergyTag 24/7 CFE Hourly Matching
# ---------------------------------------------------------------------------


def test_247_cfe_solar_midday_evening_peak_temporal_gap_theorem() -> None:
    """100% annual volumetric match with midday PV and evening load has <100% 24/7 CFE."""
    # 6-interval day: morning, midday x2, afternoon, evening x2
    demand = [10.0, 10.0, 10.0, 10.0, 30.0, 30.0]  # total = 100 kWh
    solar = [0.0, 45.0, 45.0, 10.0, 0.0, 0.0]  # total = 100 kWh (100% annual!)

    res = compute_247_cfe_matching(
        {
            "demand_kwh": demand,
            "cfe_generation_kwh": solar,
        }
    )
    _assert_all_numbers_finite(res)

    # Interval matches: [0, 10, 10, 10, 0, 0] = 30 kWh matched, 70 kWh surplus, 70 kWh uncovered
    assert res["annual_volumetric_match_pct"] == pytest.approx(100.0)
    assert res["cfe_247_pct"] == pytest.approx(30.0)
    assert res["temporal_gap_pct"] == pytest.approx(70.0)
    assert res["cfe_247_pct"] < res["annual_volumetric_match_pct"]
    assert res["surplus_cfe_kwh"] == pytest.approx(70.0)
    assert res["uncovered_demand_kwh"] == pytest.approx(70.0)
    assert res["cfe_utilization_pct"] == pytest.approx(30.0)
    assert res["fully_matched_intervals"] == 3
    assert res["zero_cfe_intervals"] == 3
    assert res["partial_cfe_intervals"] == 0
    assert res["zero_demand_intervals"] == 0
    assert res["energy_reconciliation"]["reconciled"] is True


def test_247_cfe_perfect_alignment_and_bess_load_shifting_uplift() -> None:
    # Perfectly aligned -> 100% 24/7 CFE and 0% temporal gap
    perfect = compute_247_cfe_matching(
        {
            "demand_kwh": [5.0, 15.0, 20.0, 10.0],
            "cfe_generation_kwh": [5.0, 15.0, 20.0, 10.0],
        }
    )
    assert perfect["cfe_247_pct"] == pytest.approx(100.0)
    assert perfect["annual_volumetric_match_pct"] == pytest.approx(100.0)
    assert perfect["temporal_gap_pct"] == pytest.approx(0.0)
    assert perfect["cfe_utilization_pct"] == pytest.approx(100.0)
    assert perfect["fully_matched_intervals"] == 4

    # BESS shifts 30 kWh of midday solar into evening peak (90% RTE -> 27 kWh evening CFE)
    demand = [10.0, 10.0, 30.0, 30.0]  # 80 kWh
    baseline_cfe = compute_247_cfe_matching(
        {"demand_kwh": demand, "cfe_generation_kwh": [40.0, 40.0, 0.0, 0.0]}
    )
    shifted_cfe = compute_247_cfe_matching(
        {"demand_kwh": demand, "cfe_generation_kwh": [25.0, 25.0, 13.5, 13.5]}
    )
    assert shifted_cfe["cfe_247_pct"] > baseline_cfe["cfe_247_pct"]
    assert shifted_cfe["temporal_gap_pct"] < baseline_cfe["temporal_gap_pct"]
    assert shifted_cfe["cfe_utilization_pct"] > baseline_cfe["cfe_utilization_pct"]


@pytest.mark.parametrize(
    ("demand", "cfe"),
    [
        ([10.0, 20.0, 30.0], [30.0, 20.0, 10.0]),
        ([10.0, 0.0, 15.0, 5.0], [0.0, 50.0, 5.0, 10.0]),
        ([100.0, 100.0], [10.0, 10.0]),
        ([10.0, 10.0], [100.0, 100.0]),
        ([0.0, 0.0, 0.0], [0.0, 10.0, 0.0]),
    ],
)
def test_247_cfe_invariant_bound_without_grid_share(
    demand: list[float],
    cfe: list[float],
) -> None:
    res = compute_247_cfe_matching({"demand_kwh": demand, "cfe_generation_kwh": cfe})
    _assert_all_numbers_finite(res)
    assert 0.0 <= res["cfe_247_pct"] <= res["annual_volumetric_match_pct"] + 1e-12
    assert res["temporal_gap_pct"] >= 0.0
    assert res["temporal_gap_pct"] == pytest.approx(
        res["annual_volumetric_match_pct"] - res["cfe_247_pct"]
    )
    assert res["energy_reconciliation"]["reconciled"] is True
    assert res["fully_matched_intervals"] + res["partial_cfe_intervals"] + res[
        "zero_cfe_intervals"
    ] + res["zero_demand_intervals"] == len(demand)


def test_247_cfe_with_background_grid_cfe_share() -> None:
    res = compute_247_cfe_matching(
        {
            "demand_kwh": [10.0, 10.0, 10.0, 0.0],
            "cfe_generation_kwh": [20.0, 4.0, 0.0, 5.0],
            "grid_cfe_share": [0.5, 0.5, 0.25, 0.5],
        }
    )
    _assert_all_numbers_finite(res)
    # t=0: matched=10 (full), bg=0
    # t=1: contractual=4, uncovered=6, bg=3 -> total=7 (partial)
    # t=2: contractual=0, uncovered=10, bg=2.5 -> total=2.5 (partial)
    # t=3: d=0 (zero demand)
    assert res["contractual_matched_cfe_kwh"] == pytest.approx(14.0)
    assert res["grid_background_cfe_kwh"] == pytest.approx(5.5)
    assert res["matched_cfe_kwh"] == pytest.approx(19.5)
    assert res["residual_fossil_import_kwh"] == pytest.approx(10.5)
    assert res["cfe_247_pct"] == pytest.approx(65.0)
    assert res["contractual_cfe_247_pct"] == pytest.approx(14.0 / 30.0 * 100.0)
    assert res["fully_matched_intervals"] == 1
    assert res["partial_cfe_intervals"] == 2
    assert res["zero_cfe_intervals"] == 0
    assert res["zero_demand_intervals"] == 1
    assert res["energy_reconciliation"]["reconciled"] is True


# ---------------------------------------------------------------------------
# 3. Consequential Marginal Emissions (MEF) Delta
# ---------------------------------------------------------------------------


def test_mef_load_shifting_same_total_kwh_saves_emissions() -> None:
    """Shifting 100 kWh from 500 g/kWh peak to 150 g/kWh off-peak saves 35 kg CO2."""
    res = compute_marginal_emissions_delta(
        {
            "baseline_net_import_kwh": [0.0, 100.0],
            "controlled_net_import_kwh": [100.0, 0.0],
            "marginal_factor_g_per_kwh": [150.0, 500.0],
        }
    )
    _assert_all_numbers_finite(res)
    assert res["accounting_boundary"] == "consequential_mef"
    assert res["baseline_emissions_kg"] == pytest.approx(50.0)
    assert res["controlled_emissions_kg"] == pytest.approx(15.0)
    assert res["avoided_emissions_kg"] == pytest.approx(35.0)
    assert res["avoided_emissions_t"] == pytest.approx(0.035)
    assert res["import_reduction_avoided_kg"] == pytest.approx(35.0)
    assert res["export_displacement_avoided_kg"] == pytest.approx(0.0)
    assert res["reduction_pct"] == pytest.approx(70.0)
    assert res["energy_summary"]["net_import_delta_kwh"] == pytest.approx(0.0)
    assert res["reconciliation"]["reconciled"] is True


def test_mef_export_credits_enabled_vs_disabled_and_custom_export_factor() -> None:
    payload = {
        "baseline_net_import_kwh": [20.0, -10.0],
        "controlled_net_import_kwh": [10.0, -25.0],
        "marginal_factor_g_per_kwh": [400.0, 300.0],
    }
    credited = compute_marginal_emissions_delta({**payload, "credit_exports": True})
    # Baseline: 20*0.4 - 10*0.3 = 8 - 3 = 5 kg
    # Controlled: 10*0.4 - 25*0.3 = 4 - 7.5 = -3.5 kg
    # Avoided: 8.5 kg = 4.0 (import reduction) + 4.5 (export displacement)
    assert credited["baseline_emissions_kg"] == pytest.approx(5.0)
    assert credited["controlled_emissions_kg"] == pytest.approx(-3.5)
    assert credited["import_reduction_avoided_kg"] == pytest.approx(4.0)
    assert credited["export_displacement_avoided_kg"] == pytest.approx(4.5)
    assert credited["avoided_emissions_kg"] == pytest.approx(8.5)
    assert credited["reconciliation"]["reconciled"] is True

    uncredited = compute_marginal_emissions_delta({**payload, "credit_exports": False})
    assert uncredited["baseline_export_credit_kg"] == 0.0
    assert uncredited["controlled_export_credit_kg"] == 0.0
    assert uncredited["export_displacement_avoided_kg"] == 0.0
    assert uncredited["avoided_emissions_kg"] == pytest.approx(4.0)

    custom_exp = compute_marginal_emissions_delta(
        {**payload, "export_credit_factor_g_per_kwh": 200.0}
    )
    # Export displacement: (25 - 10) * 200 / 1000 = 3.0 kg
    assert custom_exp["export_displacement_avoided_kg"] == pytest.approx(3.0)
    assert custom_exp["avoided_emissions_kg"] == pytest.approx(7.0)


def test_mef_zero_or_negative_baseline_returns_none_reduction_pct() -> None:
    # Net exporter baseline -> negative baseline_emissions_kg -> reduction_pct is None
    res = compute_marginal_emissions_delta(
        {
            "country": "NL",
            "baseline_net_import_kwh": [-10.0, -5.0],
            "controlled_net_import_kwh": [-20.0, -5.0],
        }
    )
    _assert_all_numbers_finite(res)
    assert res["used_default_mef"] is True
    assert res["baseline_emissions_kg"] < 0.0
    assert res["reduction_pct"] is None
    assert res["avoided_emissions_kg"] > 0.0


# ---------------------------------------------------------------------------
# 4. Lifecycle Embodied Carbon Payback & MAC
# ---------------------------------------------------------------------------


def test_lifecycle_payback_positive_savings_and_mac() -> None:
    res = compute_lifecycle_carbon_payback(
        {
            "assets": [
                {"type": "pv_kwp", "capacity_unit_value": 10.0},
                {"type": "bess_kwh", "capacity_unit_value": 20.0},
                {
                    "type": "custom_electrolyzer_kw",
                    "capacity_unit_value": 5.0,
                    "embodied_kg_per_unit": 200.0,
                    "lifetime_years": 10.0,
                },
            ],
            "annual_operational_avoided_kg": 4000.0,
            "annualized_net_cost_eur": 300.0,
        }
    )
    _assert_all_numbers_finite(res)

    # Embodied: PV 10*700=7000 (280/yr), BESS 20*95=1900 (1900/12 /yr), custom 5*200=1000 (100/yr)
    expected_embodied = 7000.0 + 1900.0 + 1000.0
    expected_ann_embodied = 7000.0 / 25.0 + 1900.0 / 12.0 + 1000.0 / 10.0
    expected_net_annual = 4000.0 - expected_ann_embodied

    assert res["total_embodied_kg"] == pytest.approx(expected_embodied)
    assert res["annualized_embodied_kg"] == pytest.approx(expected_ann_embodied)
    assert res["net_annual_carbon_benefit_kg"] == pytest.approx(expected_net_annual)
    assert res["carbon_payback_years"] == pytest.approx(expected_embodied / 4000.0)
    assert res["analysis_horizon_years"] == pytest.approx(25.0)
    assert res["net_lifetime_carbon_savings_kg"] == pytest.approx(
        expected_net_annual * 25.0
    )
    assert res["marginal_abatement_cost_eur_per_tco2"] == pytest.approx(
        300.0 / (expected_net_annual / 1000.0)
    )


def test_lifecycle_payback_zero_negative_and_insufficient_savings() -> None:
    # Zero operational savings -> payback None, MAC None
    zero_res = compute_lifecycle_carbon_payback(
        {
            "assets": [{"type": "bess_kwh", "capacity_unit_value": 10.0}],
            "annual_operational_avoided_kg": 0.0,
            "annualized_net_cost_eur": 500.0,
        }
    )
    _assert_all_numbers_finite(zero_res)
    assert zero_res["carbon_payback_years"] is None
    assert zero_res["marginal_abatement_cost_eur_per_tco2"] is None
    assert zero_res["net_annual_carbon_benefit_kg"] < 0.0

    # Negative operational savings (induced emissions) -> payback None, MAC None
    neg_res = compute_lifecycle_carbon_payback(
        {
            "assets": [{"type": "heat_pump_kw_th", "capacity_unit_value": 8.0}],
            "annual_operational_avoided_kg": -250.0,
            "annualized_net_cost_eur": 100.0,
        }
    )
    _assert_all_numbers_finite(neg_res)
    assert neg_res["carbon_payback_years"] is None
    assert neg_res["marginal_abatement_cost_eur_per_tco2"] is None

    # Positive operational savings smaller than annualized embodied -> payback finite, MAC None
    low_res = compute_lifecycle_carbon_payback(
        {
            "assets": [
                {"type": "bess_kwh", "capacity_unit_value": 100.0}
            ],  # 9500/12=791.67/yr
            "annual_operational_avoided_kg": 200.0,
            "annualized_net_cost_eur": 1000.0,
            "analysis_horizon_years": 15.0,
        }
    )
    _assert_all_numbers_finite(low_res)
    assert low_res["carbon_payback_years"] == pytest.approx(9500.0 / 200.0)
    assert low_res["net_annual_carbon_benefit_kg"] < 0.0
    assert low_res["marginal_abatement_cost_eur_per_tco2"] is None
    assert low_res["analysis_horizon_years"] == pytest.approx(15.0)

    # Empty asset list with positive savings -> 0.0 payback years, no crash
    empty_res = compute_lifecycle_carbon_payback(
        {
            "assets": [],
            "annual_operational_avoided_kg": 500.0,
            "annualized_net_cost_eur": -100.0,
        }
    )
    assert empty_res["total_embodied_kg"] == 0.0
    assert empty_res["carbon_payback_years"] == 0.0
    assert empty_res["marginal_abatement_cost_eur_per_tco2"] == pytest.approx(-200.0)


# ---------------------------------------------------------------------------
# 5. Unified 96-step (24h @ 15-min MTU) Integration Test
# ---------------------------------------------------------------------------


def test_evaluate_carbon_accounting_96_step_15min_mtu_district_bess() -> None:
    """Full 24h @ 15-min MTU NL district PV + BESS flexibility audit."""
    n = 96  # 24 hours x 4 intervals/hour
    demand: list[float] = []
    pv_gen: list[float] = []
    grid_avg: list[float] = []
    residual_mix: list[float] = []
    mef: list[float] = []

    for step in range(n):
        hour = step / 4.0
        # Residential + commercial evening peak (kWh per 15-min MTU)
        if 17.0 <= hour < 22.0:
            d = 4.5
        elif 7.0 <= hour < 17.0:
            d = 2.0
        else:
            d = 1.2
        # Midday bell-shaped PV (kWh per 15-min MTU)
        if 8.0 <= hour < 17.0:
            pv = 6.0 * math.sin(math.pi * (hour - 8.0) / 9.0)
        else:
            pv = 0.0
        # Low-carbon midday grid, high-carbon gas/peaker evening grid
        if 10.0 <= hour < 16.0:
            g_avg = 190.0
            r_mix = 320.0
            m_fac = 210.0
        elif 17.0 <= hour < 22.0:
            g_avg = 410.0
            r_mix = 540.0
            m_fac = 560.0
        else:
            g_avg = 310.0
            r_mix = 450.0
            m_fac = 390.0

        demand.append(d)
        pv_gen.append(pv)
        grid_avg.append(g_avg)
        residual_mix.append(r_mix)
        mef.append(m_fac)

    # Baseline: no BESS — self-consume PV directly, export surplus, import deficit
    b_self = [min(d, pv) for d, pv in zip(demand, pv_gen)]
    b_imp = [max(0.0, d - pv) for d, pv in zip(demand, pv_gen)]
    b_exp = [max(0.0, pv - d) for d, pv in zip(demand, pv_gen)]
    # Small flat wind PPA Granular Certificates during night/morning
    gc_series = [0.5 if step < 32 else 0.0 for step in range(n)]

    # Controlled: 60 kWh BESS captures midday PV surplus (90% RTE) and discharges in evening
    soc = 0.0
    max_soc = 60.0
    rte = 0.90
    c_self: list[float] = []
    c_imp: list[float] = []
    c_exp: list[float] = []
    c_cfe_gen: list[float] = []

    for step in range(n):
        d = demand[step]
        pv = pv_gen[step]
        hour = step / 4.0
        direct_pv = min(d, pv)
        surplus_pv = max(0.0, pv - d)
        deficit = max(0.0, d - pv)

        charge = min(surplus_pv, max_soc - soc, 3.75)  # 15 kW max charge
        soc += charge
        remaining_export = surplus_pv - charge

        discharge = 0.0
        if 17.0 <= hour < 22.0 and deficit > 0.0 and soc > 0.0:
            max_usable = soc * rte
            discharge = min(deficit, max_usable, 3.75)
            soc -= discharge / rte

        self_cfe = direct_pv + discharge
        imp = deficit - discharge

        c_self.append(self_cfe)
        c_imp.append(imp)
        c_exp.append(remaining_export)
        # Available interval CFE for 24/7 matching: onsite self-consumed (incl. stored PV)
        # + remaining unstored PV export + contracted GCs
        c_cfe_gen.append(self_cfe + remaining_export + gc_series[step])

    b_cfe_gen = [pv_gen[s] + gc_series[s] for s in range(n)]

    audit = evaluate_carbon_accounting(
        {
            "country": "NL",
            "interval_minutes": 15.0,
            "baseline": {
                "demand_kwh": demand,
                "grid_import_kwh": b_imp,
                "grid_export_kwh": b_exp,
                "self_consumed_cfe_kwh": b_self,
                "contracted_gc_kwh": gc_series,
                "cfe_generation_kwh": b_cfe_gen,
            },
            "controlled": {
                "demand_kwh": demand,
                "grid_import_kwh": c_imp,
                "grid_export_kwh": c_exp,
                "self_consumed_cfe_kwh": c_self,
                "contracted_gc_kwh": gc_series,
                "cfe_generation_kwh": c_cfe_gen,
            },
            "grid_avg_factor_g_per_kwh": grid_avg,
            "residual_mix_factor_g_per_kwh": residual_mix,
            "marginal_factor_g_per_kwh": mef,
            "assets": [
                {"type": "bess_kwh", "capacity_unit_value": 60.0},
            ],
            "annualized_net_cost_eur": 450.0,
        }
    )
    _assert_all_numbers_finite(audit)

    assert audit["country"] == "NL"
    assert audit["intervals"] == 96
    assert audit["interval_minutes"] == pytest.approx(15.0)
    assert audit["horizon_hours"] == pytest.approx(24.0)

    # Scope 2 reductions (both location and market improve by replacing high-carbon evening import)
    assert audit["scope2_dual_reporting"]["location_based_avoided_kg"] > 0.0
    assert audit["scope2_dual_reporting"]["market_based_avoided_kg"] > 0.0

    # 24/7 CFE uplift from BESS shifting midday PV into evening peak
    assert audit["cfe_247_matching"]["cfe_247_uplift_pct_points"] > 10.0
    assert audit["cfe_247_matching"]["temporal_gap_reduction_pct_points"] > 0.0
    assert audit["cfe_247_matching"]["additional_matched_cfe_kwh"] > 0.0

    # Consequential MEF delta is positive because evening MEF (560) >> midday MEF (210)
    assert audit["consequential_mef"]["avoided_emissions_kg"] > 0.0
    assert audit["consequential_mef"]["reconciliation"]["reconciled"] is True

    # Lifecycle payback auto-annualized by 365.0 (8760 / 24)
    lifecycle = audit["lifecycle_payback"]
    assert lifecycle is not None
    assert lifecycle["annualization_factor"] == pytest.approx(365.0)
    assert lifecycle["carbon_payback_years"] is not None
    assert lifecycle["carbon_payback_years"] > 0.0
    assert lifecycle["marginal_abatement_cost_eur_per_tco2"] is not None

    # All reconciliation receipts exact
    assert audit["reconciliation"]["all_balances_reconciled"] is True
    assert "must not be summed" in audit["reconciliation"]["separation_notice"]


def test_evaluate_carbon_accounting_optional_branches() -> None:
    """Covers no-assets branch, default cfe_generation fallback, and explicit annualization."""
    base_payload: dict[str, Any] = {
        "country": "BE",
        "baseline": {
            "demand_kwh": [10.0, 10.0],
            "grid_import_kwh": [10.0, 10.0],
        },
        "controlled": {
            "demand_kwh": [10.0, 10.0],
            "grid_import_kwh": [5.0, 10.0],
            "self_consumed_cfe_kwh": [5.0, 0.0],
        },
    }
    no_assets = evaluate_carbon_accounting(base_payload)
    _assert_all_numbers_finite(no_assets)
    assert no_assets["lifecycle_payback"] is None
    assert no_assets["reconciliation"]["all_balances_reconciled"] is True

    with_overrides = evaluate_carbon_accounting(
        {
            **base_payload,
            "assets": [{"type": "ev_charger_kw", "capacity_unit_value": 11.0}],
            "annualization_factor": 1.0,
            "annual_operational_avoided_kg": 100.0,
        }
    )
    assert with_overrides["lifecycle_payback"] is not None
    assert with_overrides["lifecycle_payback"]["annualization_factor"] == 1.0
    assert with_overrides["lifecycle_payback"]["annual_operational_avoided_kg"] == 100.0


def test_evaluate_carbon_accounting_8760_step_annual_district_reconciliation() -> None:
    """8,760-step (1-year hourly) district profile reconciles without float64 drift."""
    n = 8760
    demand: list[float] = []
    pv_gen: list[float] = []
    gc_series: list[float] = []
    grid_avg: list[float] = []
    residual_mix: list[float] = []
    mef: list[float] = []

    for h in range(n):
        hod = h % 24
        doy = h // 24
        season = 1.0 + 0.35 * math.cos(2.0 * math.pi * (doy - 15) / 365.0)
        solar_season = 1.0 - 0.55 * math.cos(2.0 * math.pi * (doy - 15) / 365.0)

        base_d = 187.37 if 17 <= hod < 22 else (113.29 if 7 <= hod < 17 else 74.13)
        demand.append(base_d * season)

        if 7 <= hod < 18:
            pv = 240.7 * solar_season * math.sin(math.pi * (hod - 7) / 11.0)
        else:
            pv = 0.0
        pv_gen.append(pv)

        gc_series.append(35.3 + 20.7 * math.sin(2.0 * math.pi * h / 48.0 + 0.4))
        grid_avg.append(280.0 + 95.0 * math.sin(2.0 * math.pi * (hod - 12) / 24.0))
        residual_mix.append(440.0 + 85.0 * math.sin(2.0 * math.pi * (hod - 12) / 24.0))
        mef.append(360.0 + 180.0 * math.sin(2.0 * math.pi * (hod - 13) / 24.0))

    b_self = [min(d, pv) for d, pv in zip(demand, pv_gen)]
    b_imp = [max(0.0, d - pv) for d, pv in zip(demand, pv_gen)]
    b_exp = [max(0.0, pv - d) for d, pv in zip(demand, pv_gen)]
    b_cfe = [pv + gc for pv, gc in zip(pv_gen, gc_series)]

    soc = 0.0
    max_soc = 500.0
    rte = 0.90
    c_self: list[float] = []
    c_imp: list[float] = []
    c_exp: list[float] = []
    c_cfe: list[float] = []

    for h in range(n):
        hod = h % 24
        d = demand[h]
        pv = pv_gen[h]
        direct = min(d, pv)
        surplus = max(0.0, pv - d)
        deficit = max(0.0, d - pv)

        charge = min(surplus, max_soc - soc, 125.0)
        soc += charge
        rem_exp = surplus - charge

        discharge = 0.0
        if 17 <= hod < 22 and deficit > 0.0 and soc > 0.0:
            discharge = min(deficit, soc * rte, 125.0)
            soc -= discharge / rte

        self_cfe = direct + discharge
        c_self.append(self_cfe)
        c_imp.append(deficit - discharge)
        c_exp.append(rem_exp)
        c_cfe.append(self_cfe + rem_exp + gc_series[h])

    audit = evaluate_carbon_accounting(
        {
            "country": "NL",
            "interval_minutes": 60.0,
            "baseline": {
                "demand_kwh": demand,
                "grid_import_kwh": b_imp,
                "grid_export_kwh": b_exp,
                "self_consumed_cfe_kwh": b_self,
                "contracted_gc_kwh": gc_series,
                "cfe_generation_kwh": b_cfe,
            },
            "controlled": {
                "demand_kwh": demand,
                "grid_import_kwh": c_imp,
                "grid_export_kwh": c_exp,
                "self_consumed_cfe_kwh": c_self,
                "contracted_gc_kwh": gc_series,
                "cfe_generation_kwh": c_cfe,
            },
            "grid_avg_factor_g_per_kwh": grid_avg,
            "residual_mix_factor_g_per_kwh": residual_mix,
            "marginal_factor_g_per_kwh": mef,
            "assets": [{"type": "bess_kwh", "capacity_unit_value": 500.0}],
            "annualized_net_cost_eur": 3500.0,
        }
    )
    _assert_all_numbers_finite(audit)

    assert audit["intervals"] == 8760
    assert audit["horizon_hours"] == pytest.approx(8760.0)
    assert (
        audit["scope2_dual_reporting"]["baseline"]["energy_reconciliation"][
            "reconciled"
        ]
        is True
    )
    assert (
        audit["scope2_dual_reporting"]["controlled"]["energy_reconciliation"][
            "reconciled"
        ]
        is True
    )
    assert (
        audit["cfe_247_matching"]["baseline"]["energy_reconciliation"]["reconciled"]
        is True
    )
    assert (
        audit["cfe_247_matching"]["controlled"]["energy_reconciliation"]["reconciled"]
        is True
    )
    assert audit["consequential_mef"]["reconciliation"]["reconciled"] is True
    assert audit["reconciliation"]["all_balances_reconciled"] is True
    assert audit["cfe_247_matching"]["cfe_247_uplift_pct_points"] > 0.0
    assert audit["consequential_mef"]["avoided_emissions_kg"] > 0.0
    assert audit["lifecycle_payback"] is not None
    assert audit["lifecycle_payback"]["annualization_factor"] == pytest.approx(1.0)


def test_annual_35040_step_15min_mtu_cfe_scope2_and_mef_reconciliation() -> None:
    """35,040-step (1-year 15-min MTU) regression test for float64 accumulation."""
    n = 35040
    demand = [27.13 + 11.7 * math.sin(2.0 * math.pi * i / 96.0) for i in range(n)]
    cfe_gen = [
        max(0.0, 41.37 * math.sin(2.0 * math.pi * (i % 96 - 24) / 96.0))
        for i in range(n)
    ]
    grid_share = [0.22 + 0.15 * math.cos(2.0 * math.pi * i / 96.0) for i in range(n)]

    cfe_res = compute_247_cfe_matching(
        {
            "demand_kwh": demand,
            "cfe_generation_kwh": cfe_gen,
            "grid_cfe_share": grid_share,
        }
    )
    _assert_all_numbers_finite(cfe_res)
    assert cfe_res["intervals"] == 35040
    assert cfe_res["energy_reconciliation"]["reconciled"] is True

    grid_imp = [max(0.0, d - g) for d, g in zip(demand, cfe_gen)]
    self_cfe = [min(d, g) for d, g in zip(demand, cfe_gen)]
    gc_kwh = [6.37 if (i % 96) < 40 else 1.13 for i in range(n)]
    scope2_res = compute_scope2_dual_reporting(
        {
            "country": "DE",
            "grid_import_kwh": grid_imp,
            "self_consumed_cfe_kwh": self_cfe,
            "contracted_gc_kwh": gc_kwh,
        }
    )
    _assert_all_numbers_finite(scope2_res)
    assert scope2_res["energy_reconciliation"]["reconciled"] is True

    baseline_net = [d - g for d, g in zip(demand, cfe_gen)]
    # Controlled profile shifts 5 kWh from evening steps into midday steps
    controlled_net = [
        net + (4.7 if 36 <= (i % 96) < 56 else (-4.7 if 68 <= (i % 96) < 88 else 0.0))
        for i, net in enumerate(baseline_net)
    ]
    mef_series = [
        480.0 if 68 <= (i % 96) < 88 else (195.0 if 36 <= (i % 96) < 56 else 340.0)
        for i in range(n)
    ]
    mef_res = compute_marginal_emissions_delta(
        {
            "baseline_net_import_kwh": baseline_net,
            "controlled_net_import_kwh": controlled_net,
            "marginal_factor_g_per_kwh": mef_series,
        }
    )
    _assert_all_numbers_finite(mef_res)
    assert mef_res["intervals"] == 35040
    assert mef_res["reconciliation"]["reconciled"] is True
    assert mef_res["avoided_emissions_kg"] > 0.0


# ---------------------------------------------------------------------------
# 6. Strict Validation (NaN, Inf, bool, negative, types, lengths)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_val", [math.nan, math.inf, -math.inf, True, False, "10"])
def test_rejects_nan_inf_bool_and_non_numeric_values(bad_val: Any) -> None:
    with pytest.raises(ValueError):
        compute_scope2_dual_reporting({"grid_import_kwh": [bad_val]})
    with pytest.raises(ValueError):
        compute_247_cfe_matching(
            {"demand_kwh": [10.0], "cfe_generation_kwh": [bad_val]}
        )
    with pytest.raises(ValueError):
        compute_marginal_emissions_delta(
            {
                "baseline_net_import_kwh": [bad_val],
                "controlled_net_import_kwh": [0.0],
            }
        )
    with pytest.raises(ValueError):
        compute_lifecycle_carbon_payback(
            {
                "assets": [{"type": "pv_kwp", "capacity_unit_value": 1.0}],
                "annual_operational_avoided_kg": bad_val,
            }
        )


def test_domain_and_schema_validation_errors() -> None:
    # Non-mapping payload
    with pytest.raises(ValueError, match="mapping"):
        compute_scope2_dual_reporting("not-a-dict")  # type: ignore[arg-type]

    # Missing required keys
    with pytest.raises(ValueError, match="grid_import_kwh"):
        compute_scope2_dual_reporting({})
    with pytest.raises(ValueError, match="demand_kwh"):
        compute_247_cfe_matching({"cfe_generation_kwh": [1.0]})
    with pytest.raises(ValueError, match="cfe_generation_kwh"):
        compute_247_cfe_matching({"demand_kwh": [1.0]})
    with pytest.raises(ValueError, match="baseline_net_import_kwh"):
        compute_marginal_emissions_delta({"controlled_net_import_kwh": [1.0]})
    with pytest.raises(ValueError, match="controlled_net_import_kwh"):
        compute_marginal_emissions_delta({"baseline_net_import_kwh": [1.0]})
    with pytest.raises(ValueError, match="assets"):
        compute_lifecycle_carbon_payback({"annual_operational_avoided_kg": 10.0})
    with pytest.raises(ValueError, match="annual_operational_avoided_kg"):
        compute_lifecycle_carbon_payback({"assets": []})
    with pytest.raises(ValueError, match="baseline"):
        evaluate_carbon_accounting({"controlled": {}})
    with pytest.raises(ValueError, match="controlled"):
        evaluate_carbon_accounting({"baseline": {}})

    # Empty, string, negative, out-of-range, mismatched lengths, invalid country
    with pytest.raises(ValueError, match="non-empty"):
        compute_scope2_dual_reporting({"grid_import_kwh": []})
    with pytest.raises(ValueError, match="sequence"):
        compute_scope2_dual_reporting({"grid_import_kwh": "123"})
    with pytest.raises(ValueError, match=">= 0.0"):
        compute_scope2_dual_reporting({"grid_import_kwh": [-1.0]})
    with pytest.raises(ValueError, match="length"):
        compute_scope2_dual_reporting(
            {"grid_import_kwh": [1.0, 2.0], "contracted_gc_kwh": [1.0]}
        )
    with pytest.raises(ValueError, match="Unsupported country"):
        compute_scope2_dual_reporting({"grid_import_kwh": [1.0], "country": "ZZ"})
    with pytest.raises(ValueError, match="country must be a string"):
        compute_scope2_dual_reporting({"grid_import_kwh": [1.0], "country": 123})
    with pytest.raises(ValueError, match="<= 1.0"):
        compute_247_cfe_matching(
            {
                "demand_kwh": [10.0],
                "cfe_generation_kwh": [5.0],
                "grid_cfe_share": 1.2,
            }
        )
    with pytest.raises(ValueError, match="credit_exports must be a bool"):
        compute_marginal_emissions_delta(
            {
                "baseline_net_import_kwh": [10.0],
                "controlled_net_import_kwh": [5.0],
                "credit_exports": 1,
            }
        )

    # Asset validation errors
    with pytest.raises(ValueError, match="sequence"):
        compute_lifecycle_carbon_payback(
            {"assets": "pv_kwp", "annual_operational_avoided_kg": 100.0}
        )
    with pytest.raises(ValueError, match="non-empty string"):
        compute_lifecycle_carbon_payback(
            {
                "assets": [{"type": "", "capacity_unit_value": 1.0}],
                "annual_operational_avoided_kg": 100.0,
            }
        )
    with pytest.raises(ValueError, match="capacity_unit_value"):
        compute_lifecycle_carbon_payback(
            {
                "assets": [{"type": "pv_kwp"}],
                "annual_operational_avoided_kg": 100.0,
            }
        )
    with pytest.raises(ValueError, match="embodied_kg_per_unit"):
        compute_lifecycle_carbon_payback(
            {
                "assets": [{"type": "unknown_asset", "capacity_unit_value": 1.0}],
                "annual_operational_avoided_kg": 100.0,
            }
        )
    with pytest.raises(ValueError, match="lifetime_years"):
        compute_lifecycle_carbon_payback(
            {
                "assets": [
                    {
                        "type": "unknown_asset",
                        "capacity_unit_value": 1.0,
                        "embodied_kg_per_unit": 50.0,
                    }
                ],
                "annual_operational_avoided_kg": 100.0,
            }
        )
    with pytest.raises(ValueError, match="> 0"):
        compute_lifecycle_carbon_payback(
            {
                "assets": [
                    {
                        "type": "pv_kwp",
                        "capacity_unit_value": 1.0,
                        "lifetime_years": 0.0,
                    }
                ],
                "annual_operational_avoided_kg": 100.0,
            }
        )

    # Scenario validation in orchestrator
    with pytest.raises(ValueError, match="demand_kwh"):
        evaluate_carbon_accounting(
            {
                "baseline": {"grid_import_kwh": [1.0]},
                "controlled": {"demand_kwh": [1.0], "grid_import_kwh": [1.0]},
            }
        )
    with pytest.raises(ValueError, match="grid_import_kwh"):
        evaluate_carbon_accounting(
            {
                "baseline": {"demand_kwh": [1.0]},
                "controlled": {"demand_kwh": [1.0], "grid_import_kwh": [1.0]},
            }
        )
    with pytest.raises(ValueError, match="length"):
        evaluate_carbon_accounting(
            {
                "baseline": {"demand_kwh": [1.0, 2.0], "grid_import_kwh": [1.0, 2.0]},
                "controlled": {"demand_kwh": [1.0], "grid_import_kwh": [1.0]},
            }
        )
