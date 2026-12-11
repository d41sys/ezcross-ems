"""Tests for ENTSO-E EBGL multi-market ancillary service stacking engine."""

from __future__ import annotations

import ast
import math
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.ancillary_service_stack import (
    allocate_ancillary_stack,
    evaluate_ancillary_stack_value,
    simulate_ancillary_service_stack,
    validate_ancillary_stack_feasibility,
)


def _base_bess(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a clean 2 MWh / 1 MW BESS parameter baseline."""
    params: dict[str, Any] = {
        "energy_capacity_kwh": 2000.0,
        "p_charge_max_kw": 1000.0,
        "p_discharge_max_kw": 1000.0,
        "soc_min_kwh": 200.0,
        "soc_max_kwh": 1800.0,
        "soc_initial_kwh": 1000.0,
        "eta_charge": 0.95,
        "eta_discharge": 0.95,
        "dt_hours": 1.0,
        "fcr_ler_duration_h": 0.5,
        "afrr_reserve_h": 0.25,
        "mfrr_reserve_h": 0.25,
        "fcr_block_hours": 4.0,
        "enforce_fcr_blocks": True,
    }
    if overrides:
        params.update(overrides)
    return params


# ---------------------------------------------------------------------------
# Static Compliance Guards (Stdlib-only imports & zero bare sum())
# ---------------------------------------------------------------------------


def test_module_uses_only_allowed_stdlib_imports_and_no_bare_sum() -> None:
    module_path = (
        Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "ancillary_service_stack.py"
    )
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    allowed = {"__future__", "math", "typing", "collections"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root in allowed, f"Disallowed import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            root = node.module.split(".")[0]
            assert root in allowed, f"Disallowed from-import: {node.module}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", "Bare sum() is forbidden; use math.fsum()"


# ---------------------------------------------------------------------------
# 1. Feasibility Validator: Power Ceilings, FCR LER SoC, Blocks, Min Bids
# ---------------------------------------------------------------------------


def test_feasibility_analytical_fcr_ler_soc_boundaries() -> None:
    eta_c = 0.90
    eta_d = 0.80
    ler_h = 0.5
    afrr_h = 0.25
    mfrr_h = 0.25
    p_fcr = 400.0
    p_afrr_up = 200.0
    p_mfrr_up = 100.0
    p_afrr_dn = 150.0
    p_mfrr_dn = 100.0

    req_up = (ler_h * p_fcr + afrr_h * p_afrr_up + mfrr_h * p_mfrr_up) / eta_d
    req_dn = (ler_h * p_fcr + afrr_h * p_afrr_dn + mfrr_h * p_mfrr_dn) * eta_c
    soc_min = 100.0
    soc_exact = soc_min + req_up
    soc_max = soc_exact + req_dn

    params = _base_bess(
        {
            "energy_capacity_kwh": soc_max + 50.0,
            "soc_min_kwh": soc_min,
            "soc_max_kwh": soc_max,
            "soc_initial_kwh": soc_exact,
            "eta_charge": eta_c,
            "eta_discharge": eta_d,
            "fcr_ler_duration_h": ler_h,
            "afrr_reserve_h": afrr_h,
            "mfrr_reserve_h": mfrr_h,
            "p_fcr_kw": [p_fcr] * 4,
            "p_afrr_up_kw": [p_afrr_up] * 4,
            "p_mfrr_up_kw": [p_mfrr_up] * 4,
            "p_afrr_down_kw": [p_afrr_dn] * 4,
            "p_mfrr_down_kw": [p_mfrr_dn] * 4,
            "soc_kwh": [soc_exact] * 4,
        }
    )
    res = validate_ancillary_stack_feasibility(params)
    assert res["feasible"] is True
    assert res["total_violations"] == 0
    assert math.isclose(res["min_soc_up_margin_kwh"], 0.0, abs_tol=1e-9)
    assert math.isclose(res["min_soc_down_margin_kwh"], 0.0, abs_tol=1e-9)

    # Slightly drop SoC at step 1 -> upward LER violation at index 1
    bad_up = dict(params)
    bad_up["soc_kwh"] = [soc_exact, soc_exact - 1.0, soc_exact, soc_exact]
    res_up = validate_ancillary_stack_feasibility(bad_up)
    assert res_up["feasible"] is False
    assert res_up["soc_up_violations"] == 1
    assert res_up["soc_up_violation_indices"] == [1]
    assert math.isclose(res_up["soc_up_margin_kwh"][1], -1.0, rel_tol=1e-9)

    # Slightly raise SoC at step 2 -> downward LER violation at index 2
    bad_dn = dict(params)
    bad_dn["soc_kwh"] = [soc_exact, soc_exact, soc_exact + 1.5, soc_exact]
    res_dn = validate_ancillary_stack_feasibility(bad_dn)
    assert res_dn["feasible"] is False
    assert res_dn["soc_down_violations"] == 1
    assert res_dn["soc_down_violation_indices"] == [2]
    assert math.isclose(res_dn["soc_down_margin_kwh"][2], -1.5, rel_tol=1e-9)


def test_feasibility_power_stacking_and_grid_limits() -> None:
    params = _base_bess(
        {
            "p_discharge_max_kw": 1000.0,
            "p_charge_max_kw": 1000.0,
            "grid_export_limit_kw": 800.0,
            "grid_import_limit_kw": 700.0,
            "p_fcr_kw": [300.0, 300.0, 300.0, 300.0],
            "p_afrr_up_kw": [200.0, 200.0, 200.0, 200.0],
            "p_mfrr_up_kw": [100.0, 100.0, 100.0, 100.0],
            "p_da_export_kw": [100.0, 150.0, 0.0, 100.0],
            "p_peak_shave_kw": [100.0, 100.0, 0.0, 100.0],  # step 1 total = 850 > 800
            "p_afrr_down_kw": [200.0, 200.0, 200.0, 200.0],
            "p_mfrr_down_kw": [100.0, 100.0, 100.0, 100.0],
            "p_da_import_kw": [100.0, 0.0, 150.0, 100.0],  # step 2 total = 750 > 700
        }
    )
    res = validate_ancillary_stack_feasibility(params)
    assert res["feasible"] is False
    assert res["effective_p_discharge_max_kw"] == 800.0
    assert res["effective_p_charge_max_kw"] == 700.0
    assert res["power_up_violations"] == 1
    assert res["power_up_violation_indices"] == [1]
    assert math.isclose(res["power_up_margin_kw"][1], -50.0, rel_tol=1e-9)
    assert res["power_down_violations"] == 1
    assert res["power_down_violation_indices"] == [2]
    assert math.isclose(res["power_down_margin_kw"][2], -50.0, rel_tol=1e-9)


def test_feasibility_signed_p_da_kw_and_default_soc() -> None:
    params = _base_bess(
        {
            "p_fcr_kw": [400.0] * 4,
            "p_da_kw": [600.0, -600.0, 600.0, -600.0],
        }
    )
    res = validate_ancillary_stack_feasibility(params)
    assert res["feasible"] is True
    assert math.isclose(res["min_power_up_margin_kw"], 0.0, abs_tol=1e-9)
    assert math.isclose(res["min_power_down_margin_kw"], 0.0, abs_tol=1e-9)


def test_feasibility_fcr_4h_block_constancy_and_min_bids() -> None:
    # Step 2 deviates inside block [0..3], step 5 deviates inside block [4..7]
    params = _base_bess(
        {
            "p_fcr_kw": [200.0, 200.0, 250.0, 200.0, 100.0, 50.0, 100.0, 100.0],
            "p_afrr_up_kw": [0.0, 80.0, 100.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            "min_bid_kw": 100.0,
        }
    )
    res = validate_ancillary_stack_feasibility(params)
    assert res["feasible"] is False
    assert res["block_constancy_violations"] == 2
    assert res["block_constancy_violation_indices"] == [2, 5]
    # p_afrr_up[1]=80 < 100 and p_fcr[5]=50 < 100
    assert res["min_bid_violations"] == 2
    assert res["min_bid_violation_indices"] == [1, 5]

    # Disabling enforce_fcr_blocks removes block constancy violations
    relaxed = dict(params)
    relaxed["enforce_fcr_blocks"] = False
    res_relaxed = validate_ancillary_stack_feasibility(relaxed)
    assert res_relaxed["block_constancy_violations"] == 0
    assert res_relaxed["min_bid_violations"] == 2


def test_feasibility_15min_mtu_block_constancy() -> None:
    # 16 steps = one 4h block at dt_hours=0.25
    p_fcr = [300.0] * 16
    p_fcr[15] = 290.0
    params = _base_bess({"dt_hours": 0.25, "p_fcr_kw": p_fcr})
    res = validate_ancillary_stack_feasibility(params)
    assert res["block_constancy_violations"] == 1
    assert res["block_constancy_violation_indices"] == [15]


# ---------------------------------------------------------------------------
# 2. Allocator: Priority, Block Constancy, Min Bid, Peak Shaving, Feasibility
# ---------------------------------------------------------------------------


def test_allocate_fcr_dominant_respects_blocks_and_ler() -> None:
    # Energy-constrained 0.5h battery: usable = 400 kWh -> LER caps FCR below 1000 kW
    params = _base_bess(
        {
            "energy_capacity_kwh": 500.0,
            "soc_min_kwh": 50.0,
            "soc_max_kwh": 450.0,
            "soc_initial_kwh": 250.0,
            "fcr_capacity_eur_per_mw_h": [35.0] * 24,
            "afrr_up_capacity_eur_per_mw_h": [5.0] * 24,
            "afrr_down_capacity_eur_per_mw_h": [5.0] * 24,
            "da_price_eur_per_mwh": [60.0] * 24,
            "min_bid_kw": 50.0,
        }
    )
    alloc = allocate_ancillary_stack(params)
    expected_fcr = (250.0 - 50.0) * 0.95 / 0.5  # 380 kW upward LER-limited
    assert all(math.isclose(v, expected_fcr, rel_tol=1e-9) for v in alloc["p_fcr_kw"])
    # Downward LER still has spare headroom -> aFRR down stacks on top!
    assert alloc["total_afrr_down_mw_h"] > 0.0

    feas = validate_ancillary_stack_feasibility(
        {
            **params,
            "p_fcr_kw": alloc["p_fcr_kw"],
            "p_afrr_up_kw": alloc["p_afrr_up_kw"],
            "p_afrr_down_kw": alloc["p_afrr_down_kw"],
            "p_mfrr_up_kw": alloc["p_mfrr_up_kw"],
            "p_mfrr_down_kw": alloc["p_mfrr_down_kw"],
            "p_da_kw": alloc["p_da_kw"],
            "p_peak_shave_kw": alloc["p_peak_shave_kw"],
            "soc_kwh": alloc["scheduled_soc_kwh"],
        }
    )
    assert feas["feasible"] is True


def test_allocate_asymmetric_beats_fcr_and_orders_afrr_vs_mfrr() -> None:
    params = _base_bess(
        {
            "fcr_capacity_eur_per_mw_h": [10.0] * 8,
            "afrr_up_capacity_eur_per_mw_h": [25.0] * 4 + [5.0] * 4,
            "afrr_down_capacity_eur_per_mw_h": [20.0] * 4 + [5.0] * 4,
            "mfrr_up_capacity_eur_per_mw_h": [5.0] * 4 + [30.0] * 4,
            "mfrr_down_capacity_eur_per_mw_h": [5.0] * 4 + [28.0] * 4,
            "da_price_eur_per_mwh": [70.0] * 8,
        }
    )
    alloc = allocate_ancillary_stack(params)
    # First 4h: aFRR wins both directions; second 4h: mFRR wins both directions
    assert all(math.isclose(v, 1000.0, rel_tol=1e-9) for v in alloc["p_afrr_up_kw"][:4])
    assert all(
        math.isclose(v, 1000.0, rel_tol=1e-9) for v in alloc["p_afrr_down_kw"][:4]
    )
    assert all(math.isclose(v, 1000.0, rel_tol=1e-9) for v in alloc["p_mfrr_up_kw"][4:])
    assert all(
        math.isclose(v, 1000.0, rel_tol=1e-9) for v in alloc["p_mfrr_down_kw"][4:]
    )
    assert alloc["total_fcr_mw_h"] == 0.0

    feas = validate_ancillary_stack_feasibility(
        {
            **params,
            **{
                k: alloc[k]
                for k in (
                    "p_fcr_kw",
                    "p_afrr_up_kw",
                    "p_afrr_down_kw",
                    "p_mfrr_up_kw",
                    "p_mfrr_down_kw",
                    "p_da_kw",
                    "p_peak_shave_kw",
                )
            },
            "soc_kwh": alloc["scheduled_soc_kwh"],
        }
    )
    assert feas["feasible"] is True


def test_allocate_residual_fcr_after_asymmetric_zero_reserve_hours() -> None:
    # Asymmetric reserve has reserve_h=0 and only downward priced; upward is free
    # while FCR also earns when asymmetric prices are zero in one block.
    params = _base_bess(
        {
            "fcr_capacity_eur_per_mw_h": [8.0] * 8,
            "afrr_up_capacity_eur_per_mw_h": [0.0] * 8,
            "afrr_down_capacity_eur_per_mw_h": [20.0] * 4 + [0.0] * 4,
            "da_price_eur_per_mwh": [50.0] * 8,
            "afrr_reserve_h": 0.0,
            "mfrr_reserve_h": 0.0,
            "fcr_ler_duration_h": 0.0,
            "enable_da": False,
        }
    )
    alloc = allocate_ancillary_stack(params)
    # Block 0: aFRR_down takes 1000 kW (20 > 8); Block 1: FCR takes 1000 kW (8 > 0)
    assert all(
        math.isclose(v, 1000.0, rel_tol=1e-9) for v in alloc["p_afrr_down_kw"][:4]
    )
    assert all(math.isclose(v, 1000.0, rel_tol=1e-9) for v in alloc["p_fcr_kw"][4:])


def test_allocate_residual_fcr_in_da_first_mode() -> None:
    # Single-step negative DA price + positive FCR with zero LER duration
    params = _base_bess(
        {
            "da_price_eur_per_mwh": [-200.0],
            "fcr_capacity_eur_per_mw_h": [20.0],
            "p_charge_max_kw": 1000.0,
            "p_discharge_max_kw": 1000.0,
            "soc_initial_kwh": 1600.0,
            "soc_max_kwh": 1800.0,
            "enforce_fcr_blocks": False,
            "fcr_ler_duration_h": 0.0,
        }
    )
    alloc = allocate_ancillary_stack(params)
    # Charges ~210.53 kW on negative DA price, leaving ~789.47 kW for residual FCR
    assert alloc["p_da_import_kw"][0] > 0.0
    assert alloc["p_fcr_kw"][0] > 0.0
    assert math.isclose(
        alloc["p_da_import_kw"][0] + alloc["p_fcr_kw"][0], 1000.0, rel_tol=1e-9
    )


def test_allocate_peak_shaving_and_zero_power_asset() -> None:
    load = [400.0] * 10 + [900.0, 950.0] + [400.0] * 12
    params = _base_bess(
        {
            "da_price_eur_per_mwh": [60.0] * 24,
            "fcr_capacity_eur_per_mw_h": [15.0] * 24,
            "site_load_kw": load,
            "peak_threshold_kw": 600.0,
            "capacity_tariff_eur_per_kw": 12.0,
        }
    )
    alloc = allocate_ancillary_stack(params)
    assert math.isclose(alloc["p_peak_shave_kw"][10], 300.0, rel_tol=1e-9)
    assert math.isclose(alloc["p_peak_shave_kw"][11], 350.0, rel_tol=1e-9)
    assert alloc["expected_peak_shaving_savings_eur"] == pytest.approx(
        350.0 * 12.0, rel=1e-9
    )

    # Zero-power asset produces zero bids cleanly
    zero_bess = _base_bess(
        {
            "p_charge_max_kw": 0.0,
            "p_discharge_max_kw": 0.0,
            "fcr_capacity_eur_per_mw_h": [25.0] * 4,
            "da_price_eur_per_mwh": [20.0, 20.0, 200.0, 200.0],
        }
    )
    zero_alloc = allocate_ancillary_stack(zero_bess)
    assert zero_alloc["total_fcr_mw_h"] == 0.0
    assert zero_alloc["total_da_export_kwh"] == 0.0


def test_allocate_fcr_plus_da_and_midblock_peak_shaving_stays_feasible() -> None:
    # Asymmetric inverter (1000 kW discharge / 400 kW charge): FCR capped at 400 kW,
    # leaving 600 kW upward headroom for DA discharge + mid-block peak shaving.
    params = _base_bess(
        {
            "energy_capacity_kwh": 4000.0,
            "p_charge_max_kw": 400.0,
            "p_discharge_max_kw": 1000.0,
            "soc_min_kwh": 400.0,
            "soc_max_kwh": 3600.0,
            "soc_initial_kwh": 2000.0,
            "fcr_capacity_eur_per_mw_h": [100.0] * 8,
            "da_price_eur_per_mwh": [
                40.0,
                40.0,
                140.0,
                140.0,
                40.0,
                40.0,
                140.0,
                140.0,
            ],
            "site_load_kw": [300.0, 300.0, 300.0, 900.0, 300.0, 300.0, 300.0, 300.0],
            "peak_threshold_kw": 600.0,
            "capacity_tariff_eur_per_kw": 15.0,
        }
    )
    val = evaluate_ancillary_stack_value(params)
    assert val["feasible"] is True
    assert val["energy_reconciled"] is True
    assert val["revenue_reconciled"] is True
    assert val["fcr_capacity_eur"] > 0.0
    assert val["da_arbitrage_eur"] > 0.0
    assert val["peak_shaving_savings_eur"] > 0.0


def test_simulate_narrow_ler_band_and_upper_boundary_guard() -> None:
    # Very small energy window where ler_low > ler_high clamps to midpoint recovery
    params = _base_bess(
        {
            "energy_capacity_kwh": 500.0,
            "soc_min_kwh": 100.0,
            "soc_max_kwh": 400.0,
            "soc_initial_kwh": 250.0,
            "p_fcr_kw": [400.0, 400.0, 400.0, 400.0],
            "fcr_activation_frac": [0.25, 0.0, -0.25, 0.0],
            "enable_ler_recovery": True,
        }
    )
    sim = simulate_ancillary_service_stack(params)
    assert sim["energy_reconciled"] is True
    assert sim["ler_recovery_charge_kwh"] > 0.0
    assert sim["ler_recovery_discharge_kwh"] > 0.0


# ---------------------------------------------------------------------------
# 3. Activation Delivery, Shortfall Penalties, LER Recovery, Conservation
# ---------------------------------------------------------------------------


def test_simulate_full_delivery_and_exact_soc_conservation() -> None:
    params = _base_bess(
        {
            "p_fcr_kw": [400.0] * 8,
            "p_afrr_up_kw": [200.0] * 8,
            "p_afrr_down_kw": [200.0] * 8,
            "p_mfrr_up_kw": [100.0] * 8,
            "p_mfrr_down_kw": [100.0] * 8,
            "fcr_activation_frac": [0.5, -0.5, 0.25, -0.25, 0.0, 0.5, -0.5, 0.0],
            "afrr_up_activation_frac": [0.5, 0.0, 0.5, 0.0, 0.0, 0.0, 0.0, 0.0],
            "afrr_down_activation_frac": [0.0, 0.5, 0.0, 0.5, 0.0, 0.0, 0.0, 0.0],
            "mfrr_up_activation_frac": [0.0, 0.0, 0.5, 0.0, 0.0, 0.0, 0.0, 0.0],
            "mfrr_down_activation_frac": [0.0, 0.0, 0.0, 0.5, 0.0, 0.0, 0.0, 0.0],
            "degradation_eur_per_kwh": 0.02,
            "enable_ler_recovery": False,
        }
    )
    sim = simulate_ancillary_service_stack(params)
    assert sim["energy_reconciled"] is True
    assert abs(sim["soc_balance_residual_kwh"]) < 1e-11
    assert math.isclose(sim["availability_factor"], 1.0, rel_tol=1e-9)
    assert sim["shortfall_activation_kwh"] == 0.0
    assert sim["non_delivery_penalty_eur"] == 0.0
    assert math.isclose(
        sim["degradation_cost_eur"],
        sim["total_throughput_kwh"] * 0.02,
        rel_tol=1e-9,
    )
    expected_final = 1000.0 + (
        sim["total_charge_kwh"] * 0.95 - sim["total_discharge_kwh"] / 0.95
    )
    assert math.isclose(sim["soc_final_kwh"], expected_final, rel_tol=1e-9)


def test_simulate_upward_and_downward_shortfall_and_penalties() -> None:
    # Upward shortfall: starts near soc_min with only 100 kWh usable -> 95 kWh AC out
    up_params = _base_bess(
        {
            "soc_min_kwh": 200.0,
            "soc_initial_kwh": 300.0,
            "p_fcr_kw": [200.0],
            "p_afrr_up_kw": [200.0],
            "p_mfrr_up_kw": [100.0],
            "p_da_export_kw": [50.0],
            "p_peak_shave_kw": [50.0],
            "fcr_activation_frac": [1.0],
            "afrr_up_activation_frac": [1.0],
            "mfrr_up_activation_frac": [1.0],
            "enforce_fcr_blocks": False,
            "enable_ler_recovery": False,
            "non_delivery_penalty_eur_per_kwh": 0.60,
        }
    )
    sim_up = simulate_ancillary_service_stack(up_params)
    assert sim_up["energy_reconciled"] is True
    # Total requested reserve = 500 kW, DA+PS = 100 kW; max physical discharge = 95 kW
    # DA & PS shed completely, mFRR & aFRR shed completely, FCR delivers 95 kW (105 kW short)
    assert math.isclose(sim_up["discharge_kw"][0], 95.0, rel_tol=1e-9)
    assert sim_up["delivered_da_export_kw"][0] == 0.0
    assert sim_up["delivered_peak_shave_kw"][0] == 0.0
    assert sim_up["delivered_mfrr_up_kw"][0] == 0.0
    assert sim_up["delivered_afrr_up_kw"][0] == 0.0
    assert math.isclose(sim_up["delivered_fcr_up_kw"][0], 95.0, rel_tol=1e-9)
    assert math.isclose(sim_up["shortfall_activation_kwh"], 405.0, rel_tol=1e-9)
    assert math.isclose(sim_up["availability_factor"], 95.0 / 500.0, rel_tol=1e-9)
    assert math.isclose(sim_up["non_delivery_penalty_eur"], 405.0 * 0.60, rel_tol=1e-9)

    # Downward shortfall: starts near soc_max with 95 kWh room -> 100 kWh AC in
    dn_params = _base_bess(
        {
            "soc_max_kwh": 1800.0,
            "soc_initial_kwh": 1705.0,
            "p_fcr_kw": [200.0],
            "p_afrr_down_kw": [200.0],
            "p_mfrr_down_kw": [100.0],
            "p_da_import_kw": [100.0],
            "fcr_activation_frac": [-1.0],
            "afrr_down_activation_frac": [1.0],
            "mfrr_down_activation_frac": [1.0],
            "enforce_fcr_blocks": False,
            "enable_ler_recovery": False,
            "non_delivery_penalty_eur_per_kwh": 0.40,
        }
    )
    sim_dn = simulate_ancillary_service_stack(dn_params)
    assert sim_dn["energy_reconciled"] is True
    assert math.isclose(sim_dn["charge_kw"][0], 100.0, rel_tol=1e-9)
    assert sim_dn["delivered_da_import_kw"][0] == 0.0
    assert sim_dn["delivered_mfrr_down_kw"][0] == 0.0
    assert sim_dn["delivered_afrr_down_kw"][0] == 0.0
    assert math.isclose(sim_dn["delivered_fcr_down_kw"][0], 100.0, rel_tol=1e-9)
    assert math.isclose(sim_dn["shortfall_activation_kwh"], 400.0, rel_tol=1e-9)
    assert math.isclose(sim_dn["availability_factor"], 100.0 / 500.0, rel_tol=1e-9)
    assert math.isclose(sim_dn["non_delivery_penalty_eur"], 400.0 * 0.40, rel_tol=1e-9)


def test_simulate_ler_automatic_recovery_charge_and_discharge() -> None:
    # Step 0: full FCR upward activation pulls SoC below ler_low (200 + 0.5*600/0.95 = 515.79)
    # Step 1: activation = 0 -> LER recovery automatically recharges back to ler_low
    params_low = _base_bess(
        {
            "soc_initial_kwh": 600.0,
            "p_fcr_kw": [600.0, 600.0, 600.0, 600.0],
            "fcr_activation_frac": [0.5, 0.0, 0.0, 0.0],
            "enable_ler_recovery": True,
            "ler_recovery_power_kw": 200.0,
        }
    )
    sim_low = simulate_ancillary_service_stack(params_low)
    ler_low = 200.0 + 0.5 * 600.0 / 0.95
    assert sim_low["energy_reconciled"] is True
    assert sim_low["ler_recovery_charge_kwh"] > 0.0
    assert sim_low["ler_recovery_kw"][1] < 0.0
    assert math.isclose(sim_low["soc_final_kwh"], ler_low, rel_tol=1e-9)

    # Step 0: downward FCR activation pushes SoC above ler_high (1800 - 0.5*600*0.95 = 1515)
    # Step 1: activation = 0 -> LER recovery discharges back down to ler_high
    params_high = _base_bess(
        {
            "soc_initial_kwh": 1400.0,
            "p_fcr_kw": [600.0, 600.0, 600.0, 600.0],
            "fcr_activation_frac": [-0.5, 0.0, 0.0, 0.0],
            "enable_ler_recovery": True,
            "ler_recovery_power_kw": 200.0,
        }
    )
    sim_high = simulate_ancillary_service_stack(params_high)
    ler_high = 1800.0 - 0.5 * 600.0 * 0.95
    assert sim_high["energy_reconciled"] is True
    assert sim_high["ler_recovery_discharge_kwh"] > 0.0
    assert sim_high["ler_recovery_kw"][1] > 0.0
    assert math.isclose(sim_high["soc_final_kwh"], ler_high, rel_tol=1e-9)


# ---------------------------------------------------------------------------
# 4. Revenue Breakdown, Additivity Reconciliation, & Stacking Uplift
# ---------------------------------------------------------------------------


def test_evaluate_exact_itemized_revenue_and_reconciliation() -> None:
    params = _base_bess(
        {
            "p_fcr_kw": [200.0] * 4,
            "p_afrr_up_kw": [100.0] * 4,
            "p_afrr_down_kw": [100.0] * 4,
            "p_mfrr_up_kw": [100.0] * 4,
            "p_mfrr_down_kw": [100.0] * 4,
            "p_da_kw": [100.0, -100.0, 0.0, 0.0],
            "p_peak_shave_kw": [0.0, 0.0, 200.0, 0.0],
            "fcr_capacity_eur_per_mw_h": [15.0] * 4,
            "afrr_up_capacity_eur_per_mw_h": [20.0] * 4,
            "afrr_down_capacity_eur_per_mw_h": [10.0] * 4,
            "mfrr_up_capacity_eur_per_mw_h": [12.0] * 4,
            "mfrr_down_capacity_eur_per_mw_h": [8.0] * 4,
            "afrr_up_energy_eur_per_mwh": [150.0] * 4,
            "afrr_down_energy_eur_per_mwh": [-30.0] * 4,  # paid to absorb surplus
            "mfrr_up_energy_eur_per_mwh": [180.0] * 4,
            "mfrr_down_energy_eur_per_mwh": [20.0] * 4,
            "da_price_eur_per_mwh": [120.0, 40.0, 80.0, 80.0],
            "afrr_up_activation_frac": [0.5, 0.0, 0.0, 0.0],
            "afrr_down_activation_frac": [0.0, 0.5, 0.0, 0.0],
            "mfrr_up_activation_frac": [0.0, 0.0, 0.5, 0.0],
            "mfrr_down_activation_frac": [0.0, 0.0, 0.0, 0.5],
            "site_load_kw": [500.0, 500.0, 900.0, 500.0],
            "capacity_tariff_eur_per_kw": 10.0,
            "degradation_eur_per_kwh": 0.01,
            "enable_ler_recovery": False,
        }
    )
    val = evaluate_ancillary_stack_value(params)
    assert val["feasible"] is True
    assert val["energy_reconciled"] is True
    assert val["revenue_reconciled"] is True

    # Hand-calculated exact values:
    # FCR cap: 4 * 0.2 MW * 15 = 12.0 EUR
    # aFRR cap: 4 * (0.1*20 + 0.1*10) = 12.0 EUR
    # aFRR energy: +0.05*150 - 0.05*(-30) = 7.5 + 1.5 = 9.0 EUR
    # mFRR cap: 4 * (0.1*12 + 0.1*8) = 8.0 EUR
    # mFRR energy: +0.05*180 - 0.05*20 = 9.0 - 1.0 = 8.0 EUR
    # DA arbitrage: +0.1*120 - 0.1*40 = 8.0 EUR
    # Peak shaving: (900 - 700) * 10 = 2000.0 EUR
    assert math.isclose(val["fcr_capacity_eur"], 12.0, rel_tol=1e-9)
    assert math.isclose(val["afrr_capacity_eur"], 12.0, rel_tol=1e-9)
    assert math.isclose(val["afrr_energy_eur"], 9.0, rel_tol=1e-9)
    assert math.isclose(val["mfrr_capacity_eur"], 8.0, rel_tol=1e-9)
    assert math.isclose(val["mfrr_energy_eur"], 8.0, rel_tol=1e-9)
    assert math.isclose(val["da_arbitrage_eur"], 8.0, rel_tol=1e-9)
    assert math.isclose(val["peak_shaving_savings_eur"], 2000.0, rel_tol=1e-9)
    assert math.isclose(val["gross_revenue_eur"], 2057.0, rel_tol=1e-9)
    assert val["non_delivery_penalty_eur"] == 0.0
    assert val["degradation_cost_eur"] > 0.0
    assert math.isclose(
        val["net_value_eur"],
        val["gross_revenue_eur"] - val["degradation_cost_eur"],
        rel_tol=1e-9,
    )


def test_evaluate_stacking_uplift_vs_da_only_across_market_regimes() -> None:
    # Regime 1: Strong DA spread + profitable ancillary prices
    da_curve = [
        30.0,
        25.0,
        20.0,
        25.0,
        40.0,
        50.0,
        70.0,
        90.0,
        85.0,
        75.0,
        65.0,
        60.0,
        55.0,
        60.0,
        70.0,
        85.0,
        140.0,
        180.0,
        200.0,
        170.0,
        120.0,
        80.0,
        55.0,
        40.0,
    ]
    params_mixed = _base_bess(
        {
            "da_price_eur_per_mwh": da_curve,
            "fcr_capacity_eur_per_mw_h": [18.0] * 24,
            "afrr_up_capacity_eur_per_mw_h": [15.0] * 24,
            "afrr_down_capacity_eur_per_mw_h": [12.0] * 24,
            "mfrr_up_capacity_eur_per_mw_h": [6.0] * 24,
            "mfrr_down_capacity_eur_per_mw_h": [5.0] * 24,
            "degradation_eur_per_kwh": 0.01,
        }
    )
    res_mixed = evaluate_ancillary_stack_value(params_mixed)
    assert res_mixed["feasible"] is True
    assert res_mixed["energy_reconciled"] is True
    assert res_mixed["revenue_reconciled"] is True
    assert res_mixed["da_only_net_value_eur"] > 0.0
    assert res_mixed["stacking_uplift_eur"] > 0.0
    assert res_mixed["stacking_uplift_pct"] is not None
    assert res_mixed["stacking_uplift_pct"] > 0.0

    # Regime 2: Flat DA prices (DA-only = 0), positive FCR -> uplift > 0, pct is None
    params_flat = _base_bess(
        {
            "da_price_eur_per_mwh": [60.0] * 24,
            "fcr_capacity_eur_per_mw_h": [20.0] * 24,
        }
    )
    res_flat = evaluate_ancillary_stack_value(params_flat)
    assert res_flat["da_only_net_value_eur"] == 0.0
    assert res_flat["stacking_uplift_eur"] > 0.0
    assert res_flat["stacking_uplift_pct"] is None

    # Regime 3: Flat DA prices + zero ancillary prices -> zero uplift, pct == 0.0
    params_zero = _base_bess(
        {
            "da_price_eur_per_mwh": [60.0] * 24,
            "fcr_capacity_eur_per_mw_h": [0.0] * 24,
        }
    )
    res_zero = evaluate_ancillary_stack_value(params_zero)
    assert res_zero["stacking_uplift_eur"] == 0.0
    assert res_zero["stacking_uplift_pct"] == 0.0


# ---------------------------------------------------------------------------
# 5. Full-Year Scale & Exact Conservation: 8,760h AND 35,040 15-min MTU Steps
# ---------------------------------------------------------------------------


def test_full_year_8760h_exact_conservation_and_uplift() -> None:
    n = 8760
    da_price = [
        70.0 + 55.0 * math.sin(2.0 * math.pi * (t % 24 - 6) / 24.0) for t in range(n)
    ]
    fcr_price = [14.0 + 4.0 * ((t // 4) % 3) for t in range(n)]
    afrr_up_price = [
        10.0 + 8.0 * (1.0 if 16 <= (t % 24) <= 20 else 0.0) for t in range(n)
    ]
    afrr_dn_price = [8.0 + 6.0 * (1.0 if (t % 24) <= 5 else 0.0) for t in range(n)]
    fcr_act = [0.25 * math.sin(2.0 * math.pi * t / 12.0) for t in range(n)]
    afrr_up_act = [0.10 if (t % 24) in (17, 18) else 0.0 for t in range(n)]
    afrr_dn_act = [0.10 if (t % 24) in (2, 3) else 0.0 for t in range(n)]

    params = _base_bess(
        {
            "dt_hours": 1.0,
            "da_price_eur_per_mwh": da_price,
            "fcr_capacity_eur_per_mw_h": fcr_price,
            "afrr_up_capacity_eur_per_mw_h": afrr_up_price,
            "afrr_down_capacity_eur_per_mw_h": afrr_dn_price,
            "fcr_activation_frac": fcr_act,
            "afrr_up_activation_frac": afrr_up_act,
            "afrr_down_activation_frac": afrr_dn_act,
            "degradation_eur_per_kwh": 0.005,
        }
    )
    res = evaluate_ancillary_stack_value(params)
    assert res["n_steps"] == 8760
    assert res["feasible"] is True
    assert res["energy_reconciled"] is True
    assert res["revenue_reconciled"] is True
    assert abs(res["simulation"]["soc_balance_residual_kwh"]) < 1e-8
    assert res["stacking_uplift_eur"] >= 0.0


def test_full_year_35040_15min_mtu_exact_conservation() -> None:
    n = 35040  # 365 days * 96 15-min MTUs/day
    da_price = [
        65.0 + 45.0 * math.sin(2.0 * math.pi * (t % 96 - 24) / 96.0) for t in range(n)
    ]
    fcr_price = [16.0] * n
    afrr_up_price = [12.0] * n
    afrr_dn_price = [9.0] * n
    fcr_act = [0.20 * math.sin(2.0 * math.pi * t / 16.0) for t in range(n)]

    params = _base_bess(
        {
            "dt_hours": 0.25,
            "fcr_block_hours": 4.0,
            "enforce_fcr_blocks": True,
            "da_price_eur_per_mwh": da_price,
            "fcr_capacity_eur_per_mw_h": fcr_price,
            "afrr_up_capacity_eur_per_mw_h": afrr_up_price,
            "afrr_down_capacity_eur_per_mw_h": afrr_dn_price,
            "fcr_activation_frac": fcr_act,
        }
    )
    res = evaluate_ancillary_stack_value(params)
    assert res["n_steps"] == 35040
    assert res["feasible"] is True
    assert res["feasibility"]["block_constancy_violations"] == 0
    assert res["energy_reconciled"] is True
    assert res["revenue_reconciled"] is True
    assert abs(res["simulation"]["soc_balance_residual_kwh"]) < 1e-8
    assert res["stacking_uplift_eur"] > 0.0


# ---------------------------------------------------------------------------
# 6. Adversarial & Strict Input Boundary Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_override",
    [
        {"energy_capacity_kwh": 0.0},
        {"energy_capacity_kwh": -100.0},
        {"energy_capacity_kwh": float("nan")},
        {"energy_capacity_kwh": float("inf")},
        {"energy_capacity_kwh": True},
        {"p_charge_max_kw": -1.0},
        {"p_discharge_max_kw": float("-inf")},
        {"soc_min_kwh": -10.0},
        {"soc_max_kwh": 2500.0},
        {"soc_min_kwh": 1500.0, "soc_max_kwh": 1000.0},
        {"soc_initial_kwh": 100.0},
        {"soc_initial_kwh": 1900.0},
        {"eta_charge": 0.0},
        {"eta_charge": 1.05},
        {"eta_discharge": -0.5},
        {"grid_import_limit_kw": -5.0},
        {"grid_export_limit_kw": float("nan")},
        {"dt_hours": 0.0},
        {"fcr_ler_duration_h": -0.1},
        {"afrr_reserve_h": -0.1},
        {"mfrr_reserve_h": -0.1},
        {"fcr_block_hours": 0.0},
        {"fcr_block_hours": 3.5, "dt_hours": 1.0, "enforce_fcr_blocks": True},
        {"enforce_fcr_blocks": "yes"},
        {"min_bid_kw": -10.0},
        {"p_fcr_kw": []},
        {"p_fcr_kw": [-10.0, 0.0, 0.0, 0.0]},
        {"p_fcr_kw": [float("nan"), 0.0, 0.0, 0.0]},
        {"p_fcr_kw": [True, 0.0, 0.0, 0.0]},
        {"p_fcr_kw": "not_a_list"},
        {"p_fcr_kw": [100.0] * 4, "p_afrr_up_kw": [100.0] * 3},
        {"p_da_kw": [10.0] * 4, "p_da_export_kw": [10.0] * 4},
        {"p_fcr_kw": [100.0] * 4, "soc_kwh": [-1.0, 500.0, 500.0, 500.0]},
        {"p_fcr_kw": [100.0] * 4, "soc_kwh": [2500.0, 500.0, 500.0, 500.0]},
    ],
)
def test_validation_rejects_invalid_feasibility_inputs(
    bad_override: dict[str, Any],
) -> None:
    params = _base_bess({"p_fcr_kw": [100.0] * 4})
    params.update(bad_override)
    with pytest.raises(ValueError):
        validate_ancillary_stack_feasibility(params)


def test_validation_rejects_non_dict_and_missing_required() -> None:
    with pytest.raises(ValueError):
        validate_ancillary_stack_feasibility("bad")  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        validate_ancillary_stack_feasibility({"p_fcr_kw": [100.0] * 4})

    with pytest.raises(ValueError):
        validate_ancillary_stack_feasibility(_base_bess())  # no series


@pytest.mark.parametrize(
    "bad_override",
    [
        {"fcr_activation_frac": [1.1, 0.0, 0.0, 0.0]},
        {"fcr_activation_frac": [-1.1, 0.0, 0.0, 0.0]},
        {"afrr_up_activation_frac": [-0.01, 0.0, 0.0, 0.0]},
        {"afrr_down_activation_frac": [1.01, 0.0, 0.0, 0.0]},
        {"mfrr_up_activation_frac": [float("nan"), 0.0, 0.0, 0.0]},
        {"mfrr_down_activation_frac": [True, 0.0, 0.0, 0.0]},
        {"non_delivery_penalty_eur_per_kwh": -1.0},
        {"degradation_eur_per_kwh": -0.01},
        {"ler_recovery_power_kw": -10.0},
        {"enable_ler_recovery": 1},
    ],
)
def test_validation_rejects_invalid_simulation_inputs(
    bad_override: dict[str, Any],
) -> None:
    params = _base_bess({"p_fcr_kw": [100.0] * 4})
    params.update(bad_override)
    with pytest.raises(ValueError):
        simulate_ancillary_service_stack(params)


@pytest.mark.parametrize(
    "bad_override",
    [
        {"fcr_capacity_eur_per_mw_h": [-5.0] * 4},
        {"site_load_kw": [-1.0] * 4},
        {"peak_threshold_kw": -10.0},
        {"capacity_tariff_eur_per_kw": -1.0},
        {"enable_fcr": "true"},
        {"da_price_eur_per_mwh": [float("inf")] * 4},
    ],
)
def test_validation_rejects_invalid_allocation_and_evaluation_inputs(
    bad_override: dict[str, Any],
) -> None:
    params = _base_bess({"da_price_eur_per_mwh": [50.0] * 4})
    params.update(bad_override)
    with pytest.raises(ValueError):
        allocate_ancillary_stack(params)
    with pytest.raises(ValueError):
        evaluate_ancillary_stack_value(params)
