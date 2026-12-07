"""Tests for EU EED (2023/1791) CHP cogeneration & spark-spread dispatch engine."""

from __future__ import annotations

import ast
import inspect
import math
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations import chp_cogeneration
from app.services.calculations.chp_cogeneration import (
    compute_eed_primary_energy_savings,
    evaluate_chp_operating_point,
    evaluate_chp_system,
    simulate_chp_dispatch,
)

# ---------------------------------------------------------------------------
# Module purity & numerical standards guards
# ---------------------------------------------------------------------------


def test_module_uses_only_allowed_stdlib_imports_and_no_bare_sum() -> None:
    """Verify stdlib-only imports and absence of bare sum() calls."""
    source = Path(inspect.getfile(chp_cogeneration)).read_text(encoding="utf-8")
    tree = ast.parse(source)
    allowed_roots = {"__future__", "math", "typing", "collections"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in allowed_roots
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            assert node.module.split(".")[0] in allowed_roots
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "sum", "Use math.fsum() instead of bare sum()"


# ---------------------------------------------------------------------------
# 1. Back-pressure CHP operating point & part-load physics
# ---------------------------------------------------------------------------


def test_back_pressure_rated_and_part_load_first_law() -> None:
    """Rated and part-load points obey Cb and exact First-Law energy balance."""
    base: dict[str, Any] = {
        "chp_type": "back_pressure",
        "p_rated_kw": 1000.0,
        "eta_e_rated": 0.40,
        "eta_th_rated": 0.45,
        "min_load_fraction": 0.40,
    }
    rated = evaluate_chp_operating_point({**base, "load_fraction": 1.0})
    assert rated["feasible"] is True
    assert rated["violations"] == []
    assert rated["is_on"] is True
    assert rated["first_law_reconciled"] is True
    assert math.isclose(rated["p_elec_kw"], 1000.0, rel_tol=1e-9)
    assert math.isclose(rated["q_fuel_kw"], 2500.0, rel_tol=1e-9)
    assert math.isclose(rated["q_useful_kw"], 1125.0, rel_tol=1e-9)
    assert math.isclose(rated["q_loss_kw"], 375.0, rel_tol=1e-9)
    assert math.isclose(rated["cb"], 0.40 / 0.45, rel_tol=1e-9)
    assert math.isclose(rated["eta_overall"], 0.85, rel_tol=1e-9)

    part = evaluate_chp_operating_point({**base, "load_fraction": 0.50})
    assert part["feasible"] is True
    assert part["first_law_reconciled"] is True
    assert part["eta_elec"] < rated["eta_elec"]
    assert part["eta_overall"] < rated["eta_overall"]
    total_out = math.fsum(
        [part["p_elec_kw"], part["q_useful_kw"], part["q_dump_kw"], part["q_loss_kw"]]
    )
    assert math.isclose(total_out, part["q_fuel_kw"], rel_tol=1e-9)

    # OFF state
    off = evaluate_chp_operating_point({**base, "load_fraction": 0.0})
    assert off["feasible"] is True
    assert off["is_on"] is False
    assert off["q_fuel_kw"] == 0.0


def test_back_pressure_heat_lookup_and_heat_dump_feasibility() -> None:
    """Solving from q_heat_kw round-trips and respects allow_heat_dump."""
    spec: dict[str, Any] = {
        "chp_type": "back_pressure",
        "p_rated_kw": 800.0,
        "eta_e_rated": 0.40,
        "eta_th_rated": 0.48,
        "min_load_fraction": 0.50,
    }
    mid = evaluate_chp_operating_point({**spec, "load_fraction": 0.75})
    by_q = evaluate_chp_operating_point({**spec, "q_heat_kw": mid["q_useful_kw"]})
    assert by_q["feasible"] is True
    assert math.isclose(by_q["load_fraction"], 0.75, rel_tol=1e-9)
    assert math.isclose(by_q["p_elec_kw"], mid["p_elec_kw"], rel_tol=1e-9)

    # Zero heat -> OFF
    zero_q = evaluate_chp_operating_point({**spec, "q_heat_kw": 0.0})
    assert zero_q["feasible"] is True
    assert zero_q["is_on"] is False

    # Below minimum load heat: infeasible without dump, feasible with dump
    low_no_dump = evaluate_chp_operating_point(
        {**spec, "q_heat_kw": 100.0, "allow_heat_dump": False}
    )
    assert low_no_dump["feasible"] is False
    assert len(low_no_dump["violations"]) >= 1

    low_with_dump = evaluate_chp_operating_point(
        {**spec, "q_heat_kw": 100.0, "allow_heat_dump": True}
    )
    assert low_with_dump["feasible"] is True
    assert math.isclose(low_with_dump["q_useful_kw"], 100.0, rel_tol=1e-9)
    assert low_with_dump["q_dump_kw"] > 0.0
    assert low_with_dump["first_law_reconciled"] is True

    # Coupled (P, Q) with Q below coupled heat
    dump_pair_fail = evaluate_chp_operating_point(
        {**spec, "p_elec_kw": 800.0, "q_heat_kw": 400.0, "allow_heat_dump": False}
    )
    assert dump_pair_fail["feasible"] is False

    dump_pair_ok = evaluate_chp_operating_point(
        {**spec, "p_elec_kw": 800.0, "q_heat_kw": 400.0, "allow_heat_dump": True}
    )
    assert dump_pair_ok["feasible"] is True
    assert math.isclose(dump_pair_ok["q_dump_kw"], 960.0 - 400.0, rel_tol=1e-9)
    assert dump_pair_ok["first_law_reconciled"] is True

    # Exceeding coupled heat or load > 1.0 is infeasible
    over_q = evaluate_chp_operating_point(
        {**spec, "p_elec_kw": 800.0, "q_heat_kw": 1200.0}
    )
    assert over_q["feasible"] is False
    over_load = evaluate_chp_operating_point({**spec, "load_fraction": 1.15})
    assert over_load["feasible"] is False
    over_q_only = evaluate_chp_operating_point({**spec, "q_heat_kw": 2000.0})
    assert over_q_only["feasible"] is False


def test_back_pressure_alternative_spec_keys() -> None:
    """Derive eta_th_rated from q_rated_kw or cb when omitted."""
    via_q = evaluate_chp_operating_point(
        {
            "chp_type": "back_pressure",
            "p_rated_kw": 500.0,
            "q_rated_kw": 625.0,
            "eta_e_rated": 0.40,
        }
    )
    assert via_q["feasible"] is True
    assert math.isclose(via_q["eta_thermal"], 0.50, rel_tol=1e-9)

    via_cb = evaluate_chp_operating_point(
        {
            "chp_type": "back_pressure",
            "p_rated_kw": 500.0,
            "cb": 0.80,
            "eta_e_rated": 0.40,
        }
    )
    assert via_cb["feasible"] is True
    assert math.isclose(via_cb["eta_thermal"], 0.50, rel_tol=1e-9)


# ---------------------------------------------------------------------------
# 2. Extraction-condensing 2D convex PQ polytope tests
# ---------------------------------------------------------------------------


def test_extraction_condensing_polytope_vertices_interior_and_exterior() -> None:
    """Verify exact 2D PQ polytope membership on vertices, interior, and exterior."""
    spec: dict[str, Any] = {
        "chp_type": "extraction_condensing",
        "p_cond_max_kw": 2000.0,
        "p_cond_min_kw": 800.0,
        "q_heat_max_kw": 4000.0,  # >= q_bp_max -> classic 4-vertex trapezoid
        "beta": 0.15,
        "cb": 0.65,
        "eta_cond_elec": 0.42,
        "part_load_e_slope": 0.0,
        "part_load_e_quad": 0.0,
    }
    rated = evaluate_chp_operating_point({**spec, "load_fraction": 1.0})
    assert rated["feasible"] is True
    assert rated["first_law_reconciled"] is True
    vertices = rated["polytope_vertices"]
    assert len(vertices) == 4

    # Every polytope vertex is feasible and reconciles First Law
    for v in vertices:
        res = evaluate_chp_operating_point(
            {**spec, "p_elec_kw": v["p_elec_kw"], "q_heat_kw": v["q_heat_kw"]}
        )
        assert res["feasible"] is True, f"Vertex {v} failed: {res['violations']}"
        assert res["first_law_reconciled"] is True
        assert res["q_loss_kw"] >= -1e-9

    # Interior point
    interior = evaluate_chp_operating_point(
        {**spec, "p_elec_kw": 1200.0, "q_heat_kw": 1000.0}
    )
    assert interior["feasible"] is True
    assert interior["first_law_reconciled"] is True
    expected_fuel = (1200.0 + 0.15 * 1000.0) / 0.42
    assert math.isclose(interior["q_fuel_kw"], expected_fuel, rel_tol=1e-9)
    assert interior["eta_overall"] > 0.42

    # OFF point
    off = evaluate_chp_operating_point({**spec, "p_elec_kw": 0.0, "q_heat_kw": 0.0})
    assert off["feasible"] is True
    assert off["is_on"] is False

    # Exterior 1: exceeds max fuel input (P + beta*Q > p_cond_max)
    over_fuel = evaluate_chp_operating_point(
        {**spec, "p_elec_kw": 1950.0, "q_heat_kw": 1000.0}
    )
    assert over_fuel["feasible"] is False
    assert any("max fuel" in msg for msg in over_fuel["violations"])

    # Exterior 2: below min condensing load (P + beta*Q < p_cond_min)
    under_fuel = evaluate_chp_operating_point(
        {**spec, "p_elec_kw": 600.0, "q_heat_kw": 500.0}
    )
    assert under_fuel["feasible"] is False
    assert any("min condensing" in msg for msg in under_fuel["violations"])

    # Exterior 3: below back-pressure line (P < cb * Q)
    below_bp = evaluate_chp_operating_point(
        {**spec, "p_elec_kw": 900.0, "q_heat_kw": 1600.0}
    )
    assert below_bp["feasible"] is False
    assert any("back-pressure" in msg for msg in below_bp["violations"])

    # Exterior 4: exceeds q_heat_max_kw (pentagon case where q_heat_max < q_bp_max)
    pent_spec = {**spec, "q_heat_max_kw": 1500.0}
    pent_rated = evaluate_chp_operating_point(pent_spec)
    assert len(pent_rated["polytope_vertices"]) == 5
    over_q_max = evaluate_chp_operating_point(
        {**pent_spec, "p_elec_kw": 1400.0, "q_heat_kw": 1600.0}
    )
    assert over_q_max["feasible"] is False
    assert any("q_heat_max_kw" in msg for msg in over_q_max["violations"])

    # Parallelogram case where q_heat_max <= q_bp_min
    para_spec = {**spec, "q_heat_max_kw": 600.0}
    para_rated = evaluate_chp_operating_point(para_spec)
    assert len(para_rated["polytope_vertices"]) == 4
    assert para_rated["feasible"] is True

    # Single-coordinate convenience calls
    cond_only = evaluate_chp_operating_point({**spec, "p_elec_kw": 1500.0})
    assert cond_only["feasible"] is True
    assert cond_only["q_useful_kw"] == 0.0

    heat_only = evaluate_chp_operating_point({**spec, "q_heat_kw": 1200.0})
    assert heat_only["feasible"] is True
    assert math.isclose(heat_only["p_elec_kw"], 0.65 * 1200.0, rel_tol=1e-9)

    heat_zero_only = evaluate_chp_operating_point({**spec, "q_heat_kw": 0.0})
    assert heat_zero_only["feasible"] is True
    assert heat_zero_only["is_on"] is False

    load_zero = evaluate_chp_operating_point({**spec, "load_fraction": 0.0})
    assert load_zero["feasible"] is True
    assert load_zero["is_on"] is False


# ---------------------------------------------------------------------------
# 3. EU EED 2023/1791 & EU 2015/2402 Primary Energy Savings tests
# ---------------------------------------------------------------------------


def test_eed_pes_exact_analytical_and_thresholds() -> None:
    """Verify exact EU EED Annex III formula and 10% / 0% qualification thresholds."""
    # Exact analytical test: chp_e=0.40, chp_h=0.45, ref_e=0.53, ref_h=0.90
    res = compute_eed_primary_energy_savings(
        {
            "chp_e_eta": 0.40,
            "chp_h_eta": 0.45,
            "ref_e_eta": 0.53,
            "ref_h_eta": 0.90,
            "p_rated_kw": 2000.0,
            "fuel_chp_kwh": 10_000.0,
            "fuel_ef_kg_per_kwh": 0.202,
            "grid_ef_kg_per_kwh": 0.389,
        }
    )
    expected_pes = (1.0 - 1.0 / (0.45 / 0.90 + 0.40 / 0.53)) * 100.0
    assert math.isclose(res["pes_pct"], expected_pes, rel_tol=1e-12)
    assert res["high_efficiency_chp"] is True
    assert res["eed_category"] == "large_scale_chp"

    # Algebraic identity: PES == primary_energy_saved_kwh / separate_ref_fuel_kwh * 100
    pes_from_fuel = (
        res["primary_energy_saved_kwh"] / res["separate_ref_fuel_kwh"] * 100.0
    )
    assert math.isclose(pes_from_fuel, res["pes_pct"], rel_tol=1e-12)

    # Exact CO2 reduction check
    expected_sep_co2 = 4000.0 * 0.389 + (4500.0 / 0.90) * 0.202
    expected_chp_co2 = 10_000.0 * 0.202
    assert math.isclose(
        res["co2_reduction_kg"], expected_sep_co2 - expected_chp_co2, rel_tol=1e-9
    )

    # Exact 10.0% PES boundary for >= 1 MWe: denom = 1 / 0.9 = 10/9
    # Choose ref_e = 0.50, ref_h = 0.90, chp_h = 0.45 (h/ref_h = 0.5),
    # then chp_e / 0.50 = 10/9 - 1/2 = 11/18 => chp_e = 11/36
    chp_e_exact_10 = 11.0 / 36.0
    at_10 = compute_eed_primary_energy_savings(
        {
            "chp_e_eta": chp_e_exact_10,
            "chp_h_eta": 0.45,
            "ref_e_eta": 0.50,
            "ref_h_eta": 0.90,
            "p_rated_kw": 1000.0,
        }
    )
    assert math.isclose(at_10["pes_pct"], 10.0, rel_tol=1e-12)
    assert at_10["high_efficiency_chp"] is True

    just_below_10 = compute_eed_primary_energy_savings(
        {
            "chp_e_eta": chp_e_exact_10 - 1e-4,
            "chp_h_eta": 0.45,
            "ref_e_eta": 0.50,
            "ref_h_eta": 0.90,
            "p_rated_kw": 1000.0,
        }
    )
    assert just_below_10["pes_pct"] < 10.0
    assert just_below_10["high_efficiency_chp"] is False

    # Small-scale (< 1 MWe) & micro-CHP (< 50 kWe): > 0.0% threshold
    # Exact 0.0%: chp_h/ref_h + chp_e/ref_e == 1.0 (0.45/0.90 + 0.25/0.50 = 1.0)
    at_zero_small = compute_eed_primary_energy_savings(
        {
            "chp_e_eta": 0.25,
            "chp_h_eta": 0.45,
            "ref_e_eta": 0.50,
            "ref_h_eta": 0.90,
            "p_rated_kw": 500.0,
        }
    )
    assert math.isclose(at_zero_small["pes_pct"], 0.0, abs_tol=1e-12)
    assert at_zero_small["eed_category"] == "small_scale_chp"
    assert at_zero_small["high_efficiency_chp"] is False

    pos_small = compute_eed_primary_energy_savings(
        {
            "chp_e_eta": 0.255,
            "chp_h_eta": 0.45,
            "ref_e_eta": 0.50,
            "ref_h_eta": 0.90,
            "p_rated_kw": 500.0,
        }
    )
    assert pos_small["pes_pct"] > 0.0
    assert pos_small["high_efficiency_chp"] is True

    pos_micro = compute_eed_primary_energy_savings(
        {
            "chp_e_eta": 0.26,
            "chp_h_eta": 0.45,
            "ref_e_eta": 0.50,
            "ref_h_eta": 0.90,
            "p_rated_kw": 25.0,
        }
    )
    assert pos_micro["eed_category"] == "micro_chp"
    assert pos_micro["high_efficiency_chp"] is True


def test_eed_2015_2402_temp_and_grid_loss_corrections_and_energy_mode() -> None:
    """Verify ambient temp correction, grid-loss factor, and energy-only invocation."""
    base = compute_eed_primary_energy_savings(
        {
            "e_chp_kwh": 3800.0,
            "h_chp_kwh": 4700.0,
            "fuel_chp_kwh": 10_000.0,
            "fuel_type": "natural_gas",
            "p_rated_kw": 1500.0,
        }
    )
    # Warmer ambient (+10 C above 15 C ISO) reduces ref_e_eta by 0.010 -> higher PES
    warm = compute_eed_primary_energy_savings(
        {
            "e_chp_kwh": 3800.0,
            "h_chp_kwh": 4700.0,
            "fuel_chp_kwh": 10_000.0,
            "fuel_type": "natural_gas",
            "ambient_temp_c": 25.0,
            "p_rated_kw": 1500.0,
        }
    )
    assert math.isclose(warm["ref_e_eta_effective"], 0.520, rel_tol=1e-12)
    assert warm["pes_pct"] > base["pes_pct"]

    # Grid-loss factor (< 1.0) lowers ref_e_eta_effective -> higher PES
    grid_corr = compute_eed_primary_energy_savings(
        {
            "e_chp_kwh": 3800.0,
            "h_chp_kwh": 4700.0,
            "fuel_chp_kwh": 10_000.0,
            "fuel_type": "natural_gas",
            "ambient_temp_c": 25.0,
            "grid_loss_factor": 0.925,
            "p_rated_kw": 1500.0,
        }
    )
    assert math.isclose(grid_corr["ref_e_eta_effective"], 0.520 * 0.925, rel_tol=1e-12)
    assert grid_corr["pes_pct"] > warm["pes_pct"]

    # Zero-fuel idle unit
    idle = compute_eed_primary_energy_savings(
        {"e_chp_kwh": 0.0, "h_chp_kwh": 0.0, "fuel_chp_kwh": 0.0, "p_rated_kw": 500.0}
    )
    assert idle["pes_pct"] == 0.0
    assert idle["high_efficiency_chp"] is False
    assert idle["co2_reduction_kg"] == 0.0


# ---------------------------------------------------------------------------
# 4. Spark-spread, heat-led, power-led dispatch & startup DP tests
# ---------------------------------------------------------------------------


def test_spark_spread_profitability_monotonicity_and_beats_baseline() -> None:
    """Spark-spread savings grow monotonically with electricity price and never lose money."""
    n = 24
    heat_demand = [900.0] * n
    elec_demand = [800.0] * n
    prices = [0.0, 0.03, 0.07, 0.12, 0.20]

    prev_savings = -math.inf
    prev_hours = -1.0
    for price in prices:
        res = simulate_chp_dispatch(
            {
                "chp_type": "back_pressure",
                "dispatch_mode": "spark_spread",
                "p_rated_kw": 1000.0,
                "eta_e_rated": 0.40,
                "eta_th_rated": 0.45,
                "min_load_fraction": 0.40,
                "heat_demand_kw": heat_demand,
                "elec_demand_kw": elec_demand,
                "elec_price_eur_per_kwh": [price] * n,
                "fuel_price_eur_per_kwh": 0.04,
                "carbon_price_eur_per_ton": 80.0,
                "eta_boiler": 0.90,
            }
        )
        assert res["energy_reconciled"] is True
        assert res["cost_reconciled"] is True
        assert res["total_system_cost_eur"] <= res["baseline_total_cost_eur"] + 1e-9
        assert res["cost_savings_eur"] >= prev_savings - 1e-9
        assert res["hours_on"] >= prev_hours - 1e-9
        prev_savings = res["cost_savings_eur"]
        prev_hours = res["hours_on"]

    assert prev_savings > 0.0


def test_startup_cost_dp_amortizes_multi_hour_window_and_skips_spike() -> None:
    """2-state DP skips short unprofitable spikes and commits once for sustained windows."""
    # Hour 0..2: unprofitable; Hour 3: 1-h spike (profitable before startup, < startup);
    # Hours 4..5: unprofitable; Hours 6..15: 10-h profitable block (total > startup)
    prices = [0.01] * 3 + [0.07] + [0.01] * 2 + [0.07] * 10
    n = len(prices)
    common: dict[str, Any] = {
        "chp_type": "back_pressure",
        "dispatch_mode": "spark_spread",
        "p_rated_kw": 500.0,
        "eta_e_rated": 0.40,
        "eta_th_rated": 0.45,
        "min_load_fraction": 0.50,
        "part_load_e_slope": 0.0,
        "part_load_e_quad": 0.0,
        "part_load_th_slope": 0.0,
        "part_load_th_quad": 0.0,
        "heat_demand_kw": [600.0] * n,
        "elec_demand_kw": [500.0] * n,
        "elec_price_eur_per_kwh": prices,
        "fuel_price_eur_per_kwh": 0.045,
        "eta_boiler": 0.90,
    }
    # Measure single-hour margin at 0.07 EUR/kWh with zero startup cost
    zero_start = simulate_chp_dispatch({**common, "startup_cost_eur": 0.0})
    single_hour_margin = (
        zero_start["timeseries"]["baseline_step_cost_eur"][3]
        - zero_start["timeseries"]["step_cost_eur"][3]
    )
    assert single_hour_margin > 0.0

    # Set startup cost to 2.5x single-hour margin: 1-h spike must stay OFF, 10-h block ON
    startup = 2.5 * single_hour_margin
    with_start = simulate_chp_dispatch({**common, "startup_cost_eur": startup})
    assert with_start["energy_reconciled"] is True
    assert with_start["cost_reconciled"] is True
    assert with_start["n_starts"] == 1
    assert with_start["timeseries"]["is_on"][3] is False
    assert all(with_start["timeseries"]["is_on"][6:16])
    assert with_start["cost_savings_eur"] > 0.0

    # With initial_on=True, starting at t=0 avoids startup cost if profitable at t=0
    init_on = simulate_chp_dispatch(
        {
            **common,
            "elec_price_eur_per_kwh": [0.07] * n,
            "startup_cost_eur": startup,
            "initial_on": True,
        }
    )
    assert init_on["n_starts"] == 0
    assert init_on["total_startup_cost_eur"] == 0.0


@pytest.mark.parametrize("chp_type", ["back_pressure", "extraction_condensing"])
def test_dispatch_modes_comparison_and_spark_spread_dominance(chp_type: str) -> None:
    """Spark-spread achieves cost <= heat_led, power_led, and separate baseline."""
    heat_demand = [
        400.0,
        500.0,
        900.0,
        1200.0,
        1100.0,
        700.0,
        200.0,
        0.0,
        350.0,
        1000.0,
        1300.0,
        800.0,
    ]
    elec_demand = [
        600.0,
        700.0,
        900.0,
        1100.0,
        1000.0,
        800.0,
        500.0,
        400.0,
        650.0,
        950.0,
        1200.0,
        750.0,
    ]
    elec_prices = [
        0.02,
        0.02,
        0.08,
        0.15,
        0.18,
        0.10,
        0.03,
        0.01,
        0.09,
        0.14,
        0.16,
        0.05,
    ]
    params: dict[str, Any] = {
        "chp_type": chp_type,
        "dispatch_mode": "spark_spread",
        "min_load_fraction": 0.40,
        "heat_demand_kw": heat_demand,
        "elec_demand_kw": elec_demand,
        "elec_price_eur_per_kwh": elec_prices,
        "elec_export_price_eur_per_kwh": [0.8 * p for p in elec_prices],
        "fuel_price_eur_per_kwh": 0.045,
        "boiler_fuel_price_eur_per_kwh": 0.048,
        "carbon_price_eur_per_ton": 65.0,
        "eta_boiler": 0.90,
        "om_var_eur_per_kwh_e": 0.005,
        "allow_heat_dump": False,
        "ambient_temp_c": 18.0,
        "grid_loss_factor": 0.945,
        "compare_modes": True,
    }
    if chp_type == "back_pressure":
        params.update(
            {
                "p_rated_kw": 1000.0,
                "eta_e_rated": 0.39,
                "eta_th_rated": 0.46,
            }
        )
    else:
        params.update(
            {
                "p_cond_max_kw": 1000.0,
                "p_cond_min_kw": 400.0,
                "q_heat_max_kw": 1400.0,
                "beta": 0.15,
                "cb": 0.60,
                "eta_cond_elec": 0.42,
            }
        )
    sys_res = evaluate_chp_system(params)
    assert sys_res["energy_reconciled"] is True
    assert sys_res["cost_reconciled"] is True
    comp = sys_res["mode_comparison"]
    assert set(comp.keys()) == {"heat_led", "power_led", "spark_spread"}

    ss_cost = comp["spark_spread"]["total_system_cost_eur"]
    hl_cost = comp["heat_led"]["total_system_cost_eur"]
    pl_cost = comp["power_led"]["total_system_cost_eur"]
    assert ss_cost <= hl_cost + 1e-6
    assert ss_cost <= pl_cost + 1e-6
    assert ss_cost <= sys_res["baseline_total_cost_eur"] + 1e-6
    for mode_data in comp.values():
        assert mode_data["energy_reconciled"] is True
        assert mode_data["cost_reconciled"] is True


def test_extraction_condensing_pq_economic_shift_and_constraints() -> None:
    """Extraction-condensing shifts along PQ polytope based on electricity vs heat value."""
    # High electricity price + zero heat demand -> pure condensing mode (P = p_cond_max, Q = 0)
    high_elec = simulate_chp_dispatch(
        {
            "chp_type": "extraction_condensing",
            "dispatch_mode": "spark_spread",
            "p_cond_max_kw": 2000.0,
            "p_cond_min_kw": 800.0,
            "q_heat_max_kw": 2500.0,
            "beta": 0.15,
            "cb": 0.65,
            "eta_cond_elec": 0.44,
            "part_load_e_slope": 0.0,
            "part_load_e_quad": 0.0,
            "heat_demand_kw": [0.0, 0.0],
            "elec_demand_kw": [2000.0, 2000.0],
            "elec_price_eur_per_kwh": [0.25, 0.25],
            "fuel_price_eur_per_kwh": 0.04,
            "allow_heat_dump": False,
        }
    )
    assert high_elec["energy_reconciled"] is True
    assert high_elec["cost_reconciled"] is True
    assert math.isclose(high_elec["total_chp_elec_kwh"], 4000.0, rel_tol=1e-9)
    assert high_elec["total_chp_heat_useful_kwh"] == 0.0

    # No-export cap and heat dump mode check on back-pressure & extraction-condensing
    no_exp = simulate_chp_dispatch(
        {
            "chp_type": "back_pressure",
            "dispatch_mode": "heat_led",
            "p_rated_kw": 1000.0,
            "eta_e_rated": 0.40,
            "eta_th_rated": 0.45,
            "min_load_fraction": 0.40,
            "heat_demand_kw": [1200.0, 200.0, 100.0],
            "elec_demand_kw": [500.0, 500.0, 200.0],
            "elec_price_eur_per_kwh": [0.15, 0.15, 0.15],
            "allow_grid_export": False,
            "allow_heat_dump": True,
        }
    )
    assert no_exp["energy_reconciled"] is True
    assert no_exp["cost_reconciled"] is True
    assert no_exp["total_grid_export_kwh"] == 0.0
    assert no_exp["total_chp_heat_dump_kwh"] > 0.0

    # Extraction-condensing power_led & heat_led with allow_grid_export=False and allow_heat_dump=True
    ec_hl_no_exp = simulate_chp_dispatch(
        {
            "chp_type": "extraction_condensing",
            "dispatch_mode": "heat_led",
            "p_cond_max_kw": 1000.0,
            "p_cond_min_kw": 400.0,
            "q_heat_max_kw": 1200.0,
            "beta": 0.15,
            "cb": 0.65,
            "eta_cond_elec": 0.42,
            "heat_demand_kw": [800.0, 100.0, 0.0],
            "elec_demand_kw": [500.0, 100.0, 500.0],
            "elec_price_eur_per_kwh": [0.12, 0.12, 0.12],
            "allow_grid_export": False,
        }
    )
    assert ec_hl_no_exp["energy_reconciled"] is True
    assert ec_hl_no_exp["total_grid_export_kwh"] == 0.0

    ec_pl_dump = simulate_chp_dispatch(
        {
            "chp_type": "extraction_condensing",
            "dispatch_mode": "power_led",
            "p_cond_max_kw": 1000.0,
            "p_cond_min_kw": 500.0,
            "q_heat_max_kw": 1200.0,
            "beta": 0.20,
            "cb": 0.65,
            "eta_cond_elec": 0.42,
            "heat_demand_kw": [50.0, 0.0, 500.0],
            "elec_demand_kw": [450.0, 450.0, 100.0],
            "elec_price_eur_per_kwh": [0.12, 0.12, 0.12],
            "allow_heat_dump": True,
        }
    )
    assert ec_pl_dump["energy_reconciled"] is True
    assert ec_pl_dump["total_chp_heat_dump_kwh"] > 0.0

    # Same power_led without heat dump turns OFF when min heat exceeds demand
    ec_pl_no_dump = simulate_chp_dispatch(
        {
            "chp_type": "extraction_condensing",
            "dispatch_mode": "power_led",
            "p_cond_max_kw": 1000.0,
            "p_cond_min_kw": 500.0,
            "q_heat_max_kw": 1200.0,
            "beta": 0.20,
            "cb": 0.65,
            "eta_cond_elec": 0.42,
            "heat_demand_kw": [50.0, 0.0, 500.0],
            "elec_demand_kw": [450.0, 450.0, 100.0],
            "elec_price_eur_per_kwh": [0.12, 0.12, 0.12],
            "allow_heat_dump": False,
        }
    )
    assert ec_pl_no_dump["energy_reconciled"] is True
    assert ec_pl_no_dump["total_chp_heat_dump_kwh"] == 0.0


# ---------------------------------------------------------------------------
# 5. Full-year 8,760h and 35,040 15-min MTU exact conservation tests
# ---------------------------------------------------------------------------


def test_annual_8760h_back_pressure_exact_conservation() -> None:
    """8,760 hourly steps reconcile First Law, electricity, heat, cost, and CO2."""
    n = 8760
    heat = [700.0 + 400.0 * math.sin(2.0 * math.pi * i / 8760.0) for i in range(n)]
    elec = [650.0 + 250.0 * math.cos(2.0 * math.pi * i / 24.0) for i in range(n)]
    price = [0.09 + 0.06 * math.sin(2.0 * math.pi * i / 24.0) for i in range(n)]

    res = simulate_chp_dispatch(
        {
            "chp_type": "back_pressure",
            "dispatch_mode": "spark_spread",
            "dt_hours": 1.0,
            "p_rated_kw": 1000.0,
            "eta_e_rated": 0.40,
            "eta_th_rated": 0.46,
            "min_load_fraction": 0.40,
            "heat_demand_kw": heat,
            "elec_demand_kw": elec,
            "elec_price_eur_per_kwh": price,
            "fuel_price_eur_per_kwh": 0.04,
            "carbon_price_eur_per_ton": 75.0,
            "startup_cost_eur": 35.0,
            "eta_boiler": 0.90,
            "include_timeseries": False,
        }
    )
    assert res["n_steps"] == 8760
    assert res["horizon_hours"] == 8760.0
    assert res["energy_reconciled"] is True
    assert res["cost_reconciled"] is True
    assert "timeseries" not in res
    assert res["cost_savings_eur"] > 0.0
    assert res["high_efficiency_chp"] is True
    assert res["annual_pes_pct"] >= 10.0

    # CO2 reduction matches EED CO2 reduction when ref_boiler_eta == eta_boiler
    assert math.isclose(
        res["co2_reduction_kg"],
        res["eed_details"]["co2_reduction_kg"],
        rel_tol=1e-9,
        abs_tol=1e-6,
    )


def test_annual_35040_15min_extraction_condensing_exact_conservation() -> None:
    """35,040 15-min steps (dt=0.25h) reconcile First Law, energy, and cost exactly."""
    n = 35_040
    heat = [900.0 + 500.0 * math.sin(2.0 * math.pi * i / n) for i in range(n)]
    elec = [1000.0 + 400.0 * math.cos(2.0 * math.pi * i / 96.0) for i in range(n)]
    price = [0.10 + 0.07 * math.sin(2.0 * math.pi * i / 96.0) for i in range(n)]

    res = simulate_chp_dispatch(
        {
            "chp_type": "extraction_condensing",
            "dispatch_mode": "spark_spread",
            "dt_hours": 0.25,
            "p_cond_max_kw": 1500.0,
            "p_cond_min_kw": 600.0,
            "q_heat_max_kw": 1800.0,
            "beta": 0.15,
            "cb": 0.60,
            "eta_cond_elec": 0.43,
            "part_load_e_slope": 0.0,
            "part_load_e_quad": 0.0,
            "heat_demand_kw": heat,
            "elec_demand_kw": elec,
            "elec_price_eur_per_kwh": price,
            "fuel_price_eur_per_kwh": 0.042,
            "carbon_price_eur_per_ton": 60.0,
            "startup_cost_eur": 25.0,
            "eta_boiler": 0.90,
            "include_timeseries": False,
        }
    )
    assert res["n_steps"] == 35_040
    assert math.isclose(res["horizon_hours"], 8760.0, rel_tol=1e-12)
    assert res["energy_reconciled"] is True
    assert res["cost_reconciled"] is True
    assert res["cost_savings_eur"] > 0.0
    assert abs(res["energy_balance_residuals"]["chp_first_law_kwh"]) <= 1e-3
    assert abs(res["energy_balance_residuals"]["electricity_balance_kwh"]) <= 1e-3
    assert abs(res["energy_balance_residuals"]["heat_balance_kwh"]) <= 1e-3


# ---------------------------------------------------------------------------
# 6. Adversarial & boundary validation tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_val",
    [math.nan, math.inf, -math.inf, True, False, "100", None],
)
def test_rejects_non_finite_and_bool_numeric_inputs(bad_val: Any) -> None:
    """Reject NaN, Inf, -Inf, bool, and non-numeric values strictly."""
    if bad_val is not None:
        with pytest.raises(ValueError):
            evaluate_chp_operating_point({"p_rated_kw": bad_val})
    with pytest.raises(ValueError):
        compute_eed_primary_energy_savings(
            {"chp_e_eta": bad_val, "chp_h_eta": 0.45} if bad_val is not None else {}
        )


def test_rejects_first_law_violations_and_invalid_parameters() -> None:
    """Reject eta_e + eta_th > 1.0, invalid capacities, prices, and mismatched series."""
    # Back-pressure First-Law violation
    with pytest.raises(ValueError, match="First-Law"):
        evaluate_chp_operating_point(
            {"chp_type": "back_pressure", "eta_e_rated": 0.55, "eta_th_rated": 0.50}
        )

    # Extraction-condensing First-Law violation on polytope vertex
    with pytest.raises(ValueError, match="First-Law"):
        evaluate_chp_operating_point(
            {
                "chp_type": "extraction_condensing",
                "p_cond_max_kw": 1000.0,
                "p_cond_min_kw": 400.0,
                "beta": 0.10,
                "cb": 0.40,
                "eta_cond_elec": 0.60,
            }
        )

    # EED First-Law violation (eta and energy forms)
    with pytest.raises(ValueError, match="First-Law"):
        compute_eed_primary_energy_savings({"chp_e_eta": 0.60, "chp_h_eta": 0.50})
    with pytest.raises(ValueError, match="First-Law"):
        compute_eed_primary_energy_savings(
            {"e_chp_kwh": 600.0, "h_chp_kwh": 500.0, "fuel_chp_kwh": 1000.0}
        )
    with pytest.raises(ValueError, match="First-Law"):
        compute_eed_primary_energy_savings(
            {"e_chp_kwh": 10.0, "h_chp_kwh": 0.0, "fuel_chp_kwh": 0.0}
        )

    # Invalid capacities, min_load_fraction, beta, choices
    with pytest.raises(ValueError):
        evaluate_chp_operating_point({"p_rated_kw": -100.0})
    with pytest.raises(ValueError):
        evaluate_chp_operating_point({"min_load_fraction": 0.0})
    with pytest.raises(ValueError):
        evaluate_chp_operating_point({"min_load_fraction": 1.2})
    with pytest.raises(ValueError):
        evaluate_chp_operating_point({"chp_type": "nuclear_fusion"})
    with pytest.raises(ValueError):
        evaluate_chp_operating_point({"chp_type": "extraction_condensing", "beta": 1.0})
    with pytest.raises(ValueError):
        evaluate_chp_operating_point(
            {"chp_type": "extraction_condensing", "p_cond_min_kw": 0.0}
        )
    with pytest.raises(ValueError):
        evaluate_chp_operating_point({"allow_heat_dump": 1})

    # Inconsistent parameter pairs
    with pytest.raises(ValueError):
        evaluate_chp_operating_point(
            {
                "chp_type": "back_pressure",
                "p_rated_kw": 1000.0,
                "eta_e_rated": 0.40,
                "eta_th_rated": 0.45,
                "q_rated_kw": 900.0,
            }
        )
    with pytest.raises(ValueError):
        evaluate_chp_operating_point(
            {
                "chp_type": "back_pressure",
                "p_rated_kw": 1000.0,
                "eta_e_rated": 0.40,
                "eta_th_rated": 0.45,
                "cb": 0.50,
            }
        )
    with pytest.raises(ValueError):
        evaluate_chp_operating_point(
            {
                "chp_type": "back_pressure",
                "p_rated_kw": 1000.0,
                "load_fraction": 0.5,
                "p_elec_kw": 700.0,
            }
        )

    # Dispatch: negative prices, mismatched lengths, empty series, missing keys
    base_disp: dict[str, Any] = {
        "heat_demand_kw": [500.0, 500.0],
        "elec_demand_kw": [500.0, 500.0],
        "elec_price_eur_per_kwh": [0.10, 0.10],
    }
    with pytest.raises(ValueError):
        simulate_chp_dispatch({**base_disp, "elec_price_eur_per_kwh": [-0.01, 0.10]})
    with pytest.raises(ValueError):
        simulate_chp_dispatch({**base_disp, "fuel_price_eur_per_kwh": -0.02})
    with pytest.raises(ValueError):
        simulate_chp_dispatch({**base_disp, "elec_demand_kw": [500.0]})
    with pytest.raises(ValueError):
        simulate_chp_dispatch({**base_disp, "heat_demand_kw": []})
    with pytest.raises(ValueError):
        simulate_chp_dispatch({**base_disp, "elec_demand_kw": "not_a_list"})
    with pytest.raises(ValueError):
        simulate_chp_dispatch({**base_disp, "dispatch_mode": "unknown_mode"})
    with pytest.raises(ValueError):
        simulate_chp_dispatch({"heat_demand_kw": [500.0]})
    with pytest.raises(ValueError):
        compute_eed_primary_energy_savings(
            {"chp_e_eta": 0.40, "chp_h_eta": 0.45, "fuel_type": "unobtainium"}
        )
    with pytest.raises(ValueError):
        evaluate_chp_operating_point("not_a_dict")  # type: ignore[arg-type]


def test_edge_cases_and_additional_validation_branches() -> None:
    """Cover spark-spread export/dump limits, zero-demand steps, and strict guards."""
    # Back-pressure spark-spread with allow_grid_export=False and allow_heat_dump=True
    bp_ss = simulate_chp_dispatch(
        {
            "chp_type": "back_pressure",
            "dispatch_mode": "spark_spread",
            "p_rated_kw": 1000.0,
            "eta_e_rated": 0.40,
            "eta_th_rated": 0.45,
            "min_load_fraction": 0.40,
            "heat_demand_kw": [600.0, 100.0, 0.0],
            "elec_demand_kw": [800.0, 200.0, 0.0],
            "elec_price_eur_per_kwh": [0.22, 0.22, 0.22],
            "fuel_price_eur_per_kwh": 0.04,
            "allow_grid_export": False,
            "allow_heat_dump": True,
        }
    )
    assert bp_ss["energy_reconciled"] is True
    assert bp_ss["cost_reconciled"] is True
    assert bp_ss["total_grid_export_kwh"] == 0.0

    # Back-pressure power-led with zero elec demand and low heat demand (no dump)
    bp_pl = simulate_chp_dispatch(
        {
            "chp_type": "back_pressure",
            "dispatch_mode": "power_led",
            "p_rated_kw": 1000.0,
            "eta_e_rated": 0.40,
            "eta_th_rated": 0.45,
            "min_load_fraction": 0.40,
            "heat_demand_kw": [800.0, 50.0, 600.0],
            "elec_demand_kw": [0.0, 700.0, 300.0],
            "elec_price_eur_per_kwh": [0.12, 0.12, 0.12],
            "allow_heat_dump": False,
        }
    )
    assert bp_pl["energy_reconciled"] is True
    assert bp_pl["hours_on"] == 0.0

    # Extraction-condensing spark-spread with allow_grid_export=False & allow_heat_dump=True
    ec_ss = simulate_chp_dispatch(
        {
            "chp_type": "extraction_condensing",
            "dispatch_mode": "spark_spread",
            "p_rated_kw": 1000.0,
            "min_load_fraction": 0.40,
            "q_heat_max_kw": 1200.0,
            "beta": 0.15,
            "cb": 0.65,
            "eta_cond_elec": 0.42,
            "heat_demand_kw": [500.0, 200.0, 0.0],
            "elec_demand_kw": [700.0, 100.0, 0.0],
            "elec_price_eur_per_kwh": [0.25, 0.25, 0.25],
            "fuel_price_eur_per_kwh": 0.04,
            "allow_grid_export": False,
            "allow_heat_dump": True,
        }
    )
    assert ec_ss["energy_reconciled"] is True
    assert ec_ss["cost_reconciled"] is True
    assert ec_ss["total_grid_export_kwh"] == 0.0

    # Additional strict validation guards
    with pytest.raises(ValueError):
        simulate_chp_dispatch(
            {
                "heat_demand_kw": [500.0],
                "elec_demand_kw": [500.0],
                "elec_price_eur_per_kwh": [0.10],
                "fuel_price_eur_per_kwh": True,
            }
        )
    with pytest.raises(ValueError):
        simulate_chp_dispatch(
            {"elec_demand_kw": [500.0], "elec_price_eur_per_kwh": [0.1]}
        )
    with pytest.raises(ValueError):
        simulate_chp_dispatch({"heat_demand_kw": [500.0], "elec_demand_kw": [500.0]})
    with pytest.raises(ValueError):
        evaluate_chp_operating_point(
            {
                "chp_type": "extraction_condensing",
                "p_cond_max_kw": 1000.0,
                "p_cond_min_kw": 400.0,
                "min_load_fraction": 0.50,
            }
        )
    with pytest.raises(ValueError):
        evaluate_chp_operating_point(
            {
                "chp_type": "back_pressure",
                "eta_e_rated": 0.40,
                "eta_th_rated": 0.45,
                "part_load_e_slope": 3.0,
            }
        )
    with pytest.raises(ValueError):
        evaluate_chp_operating_point(
            {
                "chp_type": "back_pressure",
                "eta_e_rated": 0.45,
                "eta_th_rated": 0.52,
                "part_load_th_slope": -0.5,
            }
        )
    with pytest.raises(ValueError):
        evaluate_chp_operating_point(
            {
                "chp_type": "back_pressure",
                "p_rated_kw": 1000.0,
                "eta_e_rated": 0.40,
                "q_rated_kw": 5000.0,
            }
        )
    with pytest.raises(ValueError):
        evaluate_chp_operating_point(
            {
                "chp_type": "extraction_condensing",
                "p_cond_max_kw": 1000.0,
                "p_cond_min_kw": 400.0,
                "eta_cond_elec": 0.42,
                "part_load_e_slope": 3.0,
            }
        )
    with pytest.raises(ValueError):
        compute_eed_primary_energy_savings(
            {
                "chp_e_eta": 0.40,
                "chp_h_eta": 0.45,
                "ref_e_eta": 0.99,
                "ambient_temp_c": -20.0,
            }
        )
    with pytest.raises(ValueError):
        compute_eed_primary_energy_savings(
            {
                "chp_e_eta": 0.40,
                "chp_h_eta": 0.45,
                "fuel_chp_kwh": 1000.0,
                "e_chp_kwh": 500.0,
            }
        )
    with pytest.raises(ValueError):
        compute_eed_primary_energy_savings(
            {
                "chp_e_eta": 0.40,
                "chp_h_eta": 0.45,
                "fuel_chp_kwh": 1000.0,
                "h_chp_kwh": 500.0,
            }
        )
    with pytest.raises(ValueError):
        compute_eed_primary_energy_savings({"e_chp_kwh": 400.0, "h_chp_kwh": 450.0})


def test_eed_rejects_missing_or_zero_fuel_with_energies() -> None:
    """Prevent First-Law violation & fake 100% CO2/fuel savings when fuel is omitted or zero."""
    # Positive e_chp_kwh, h_chp_kwh, or both alongside efficiencies without fuel_chp_kwh
    for energy_override in (
        {"e_chp_kwh": 4000.0},
        {"h_chp_kwh": 4500.0},
        {"e_chp_kwh": 4000.0, "h_chp_kwh": 4500.0},
        {"e_chp_kwh": 0.0, "h_chp_kwh": 0.0},
    ):
        with pytest.raises(ValueError, match="fuel_chp_kwh is required"):
            compute_eed_primary_energy_savings(
                {"chp_e_eta": 0.40, "chp_h_eta": 0.45, **energy_override}
            )

    # Zero fuel_chp_kwh with positive energy output (including sub-1e-9 positive values)
    for positive_override in (
        {"e_chp_kwh": 100.0},
        {"h_chp_kwh": 100.0},
        {"e_chp_kwh": 5e-10},
        {"h_chp_kwh": 5e-10},
    ):
        with pytest.raises(ValueError, match="First-Law"):
            compute_eed_primary_energy_savings(
                {
                    "chp_e_eta": 0.40,
                    "chp_h_eta": 0.45,
                    "fuel_chp_kwh": 0.0,
                    **positive_override,
                }
            )

    # Tiny positive fuel_chp_kwh with disproportionate energy output must be rejected
    with pytest.raises(ValueError, match="Inconsistent e_chp_kwh"):
        compute_eed_primary_energy_savings(
            {
                "chp_e_eta": 0.40,
                "chp_h_eta": 0.45,
                "fuel_chp_kwh": 1e-12,
                "e_chp_kwh": 5e-10,
            }
        )

    # Partial efficiencies must be rejected even when full energy totals are provided
    with pytest.raises(ValueError, match="chp_e_eta and chp_h_eta"):
        compute_eed_primary_energy_savings(
            {
                "chp_e_eta": 0.40,
                "e_chp_kwh": 4000.0,
                "h_chp_kwh": 4500.0,
                "fuel_chp_kwh": 10_000.0,
            }
        )
    with pytest.raises(ValueError, match="chp_e_eta and chp_h_eta"):
        compute_eed_primary_energy_savings(
            {
                "chp_h_eta": 0.45,
                "e_chp_kwh": 4000.0,
                "h_chp_kwh": 4500.0,
                "fuel_chp_kwh": 10_000.0,
            }
        )

    # Consistent efficiencies + fuel_chp_kwh + energies succeeds with exact conservation
    consistent = compute_eed_primary_energy_savings(
        {
            "chp_e_eta": 0.40,
            "chp_h_eta": 0.45,
            "fuel_chp_kwh": 10_000.0,
            "e_chp_kwh": 4000.0,
            "h_chp_kwh": 4500.0,
        }
    )
    assert math.isclose(consistent["fuel_chp_kwh"], 10_000.0, rel_tol=1e-12)
    assert math.isclose(consistent["e_chp_kwh"], 4000.0, rel_tol=1e-12)
    assert math.isclose(consistent["h_chp_kwh"], 4500.0, rel_tol=1e-12)
    assert (
        consistent["e_chp_kwh"] + consistent["h_chp_kwh"] <= consistent["fuel_chp_kwh"]
    )
    assert consistent["co2_reduction_pct"] < 100.0

    # Zero-fuel idle unit with efficiencies reports zero energy & zero CO2 savings
    idle_with_etas = compute_eed_primary_energy_savings(
        {
            "chp_e_eta": 0.40,
            "chp_h_eta": 0.45,
            "fuel_chp_kwh": 0.0,
            "e_chp_kwh": 0.0,
            "h_chp_kwh": 0.0,
        }
    )
    assert idle_with_etas["fuel_chp_kwh"] == 0.0
    assert idle_with_etas["e_chp_kwh"] == 0.0
    assert idle_with_etas["h_chp_kwh"] == 0.0
    assert idle_with_etas["primary_energy_saved_kwh"] == 0.0
    assert idle_with_etas["co2_reduction_kg"] == 0.0
    assert idle_with_etas["co2_reduction_pct"] == 0.0

    # Efficiencies-only call still works and reports zero energy & zero CO2 savings
    etas_only = compute_eed_primary_energy_savings(
        {"chp_e_eta": 0.40, "chp_h_eta": 0.45}
    )
    assert etas_only["fuel_chp_kwh"] == 0.0
    assert etas_only["e_chp_kwh"] == 0.0
    assert etas_only["h_chp_kwh"] == 0.0
    assert etas_only["primary_energy_saved_kwh"] == 0.0
    assert etas_only["co2_reduction_kg"] == 0.0
    assert etas_only["co2_reduction_pct"] == 0.0
