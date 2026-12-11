"""Tests for EN 50549-1 / EU 2016/631 / EN 50160 / IEC 60076-7 DER compliance engine."""

from __future__ import annotations

import ast
import math
import pathlib
import sys
from typing import Any

import pytest

from app.services.calculations import grid_code_compliance as gcc
from app.services.calculations.grid_code_compliance import (
    compute_frequency_watt_droop,
    compute_inverter_volt_var_watt,
    evaluate_feeder_en50160,
    evaluate_grid_code_compliance,
    simulate_transformer_iec60076_7,
)


def _assert_all_finite(obj: Any, path: str = "root") -> None:
    """Recursively verify zero NaN/Inf leakage in nested return structures."""
    if isinstance(obj, float):
        assert math.isfinite(obj), f"Non-finite float at {path}: {obj}"
    elif isinstance(obj, dict):
        for key, val in obj.items():
            _assert_all_finite(val, f"{path}.{key}")
    elif isinstance(obj, (list, tuple)):
        for idx, val in enumerate(obj):
            _assert_all_finite(val, f"{path}[{idx}]")


# ---------------------------------------------------------------------------
# AST stdlib purity test
# ---------------------------------------------------------------------------


def test_module_stdlib_purity_ast() -> None:
    """Verify grid_code_compliance.py imports strictly pure Python stdlib modules."""
    module_path = pathlib.Path(gcc.__file__)
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(module_path))

    forbidden_io_modules = {
        "os",
        "sys",
        "pathlib",
        "io",
        "socket",
        "urllib",
        "http",
        "subprocess",
        "logging",
        "sqlite3",
        "shutil",
        "tempfile",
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
    for root in imported_roots:
        assert root in sys.stdlib_module_names, f"Non-stdlib import detected: {root}"
        assert root not in forbidden_io_modules, f"I/O stdlib import detected: {root}"


# ---------------------------------------------------------------------------
# 1. EU 2016/631 (RfG) & EN 50549-1 LFSM-O / LFSM-U Frequency-Watt Droop
# ---------------------------------------------------------------------------


def test_lfsm_o_exact_40_pct_per_hz_at_5_pct_droop() -> None:
    """At f_nom=50 Hz, f_over=50.2 Hz, s=5%, +1 Hz above threshold => exact -40% P."""
    res_1hz = compute_frequency_watt_droop(
        {"frequency_hz": 51.2, "p_avail_kw": 100.0, "s_pct": 5.0}
    )
    _assert_all_finite(res_1hz)
    assert res_1hz["mode"] == "lfsm_o"
    assert res_1hz["delta_p_pct"] == pytest.approx(-40.0, abs=1e-9)
    assert res_1hz["p_target_kw"] == pytest.approx(60.0, abs=1e-9)
    assert res_1hz["p_curtailed_kw"] == pytest.approx(40.0, abs=1e-9)
    assert res_1hz["p_support_kw"] == pytest.approx(0.0, abs=1e-9)

    # Half Hz above 50.2 Hz => -20%
    res_half = compute_frequency_watt_droop(
        {"frequency_hz": 50.7, "p_avail_kw": 250.0, "s_pct": 5.0}
    )
    assert res_half["p_target_kw"] == pytest.approx(200.0, abs=1e-9)
    assert res_half["delta_p_pct"] == pytest.approx(-20.0, abs=1e-9)

    # Extreme overfrequency saturates cleanly at 0 kW for PV
    res_sat = compute_frequency_watt_droop(
        {"frequency_hz": 53.5, "p_avail_kw": 100.0, "s_pct": 5.0}
    )
    assert res_sat["mode"] == "lfsm_o"
    assert res_sat["p_target_kw"] == pytest.approx(0.0, abs=1e-9)
    assert res_sat["p_curtailed_kw"] == pytest.approx(100.0, abs=1e-9)
    assert res_sat["delta_p_pct"] == pytest.approx(-100.0, abs=1e-9)


def test_lfsm_deadband_invariance_and_boundaries() -> None:
    """Frequencies inside [49.8, 50.2] Hz produce zero active-power deviation."""
    for freq in (49.8, 49.95, 50.0, 50.15, 50.2):
        res = compute_frequency_watt_droop({"frequency_hz": freq, "p_avail_kw": 80.0})
        _assert_all_finite(res)
        assert res["mode"] == "normal"
        assert res["p_target_kw"] == pytest.approx(80.0, abs=1e-9)
        assert res["p_curtailed_kw"] == pytest.approx(0.0, abs=1e-9)
        assert res["delta_p_pct"] == pytest.approx(0.0, abs=1e-9)


def test_lfsm_u_upward_support_headroom_and_bess_bidirectional() -> None:
    """LFSM-U boosts output up to p_max_kw; BESS supports negative charging clamp."""
    # LFSM-U with headroom: p_avail=60, p_max=100, f=49.3 (-0.5 Hz below 49.8) => +20% of 100 = +20 kW
    res_u = compute_frequency_watt_droop(
        {
            "frequency_hz": 49.3,
            "p_avail_kw": 60.0,
            "p_max_kw": 100.0,
            "s_pct": 5.0,
        }
    )
    _assert_all_finite(res_u)
    assert res_u["mode"] == "lfsm_u"
    assert res_u["p_target_kw"] == pytest.approx(80.0, abs=1e-9)
    assert res_u["p_support_kw"] == pytest.approx(20.0, abs=1e-9)
    assert res_u["p_curtailed_kw"] == pytest.approx(0.0, abs=1e-9)

    # LFSM-U saturates at p_max_kw
    res_u_sat = compute_frequency_watt_droop(
        {
            "frequency_hz": 47.5,
            "p_avail_kw": 60.0,
            "p_max_kw": 100.0,
            "s_pct": 5.0,
        }
    )
    assert res_u_sat["p_target_kw"] == pytest.approx(100.0, abs=1e-9)

    # BESS at idle (0 kW) can absorb power down to p_min_kw=-100 kW during LFSM-O
    res_bess = compute_frequency_watt_droop(
        {
            "frequency_hz": 51.2,
            "p_avail_kw": 0.0,
            "p_min_kw": -100.0,
            "p_max_kw": 100.0,
            "s_pct": 5.0,
        }
    )
    assert res_bess["mode"] == "lfsm_o"
    assert res_bess["p_target_kw"] == pytest.approx(-40.0, abs=1e-9)

    # Explicit p_ref_kw and zero-power edge case (no ZeroDivisionError)
    res_explicit = compute_frequency_watt_droop(
        {
            "frequency_hz": 50.7,
            "p_avail_kw": 50.0,
            "p_ref_kw": 100.0,
            "s_pct": 5.0,
        }
    )
    assert res_explicit["p_target_kw"] == pytest.approx(30.0, abs=1e-9)

    res_zero = compute_frequency_watt_droop({"frequency_hz": 51.0, "p_avail_kw": 0.0})
    assert res_zero["p_target_kw"] == 0.0
    assert res_zero["delta_p_pct"] == 0.0


# ---------------------------------------------------------------------------
# 2. EN 50549-1 Volt-Var Q(U) & Volt-Watt P(U) with Capability Circle
# ---------------------------------------------------------------------------


def test_volt_var_breakpoints_and_monotonicity() -> None:
    """Q(U) injects capacitive Q below u2, deadbands in [u2, u3], absorbs above u3."""
    s_rated = 100.0
    q_max = s_rated * math.sin(math.acos(0.90))

    cases = [
        (0.88, q_max, "undervoltage_sat"),
        (0.92, q_max, "undervoltage_sat"),
        (0.945, 0.5 * q_max, "undervoltage_ramp"),
        (0.97, 0.0, "deadband"),
        (1.00, 0.0, "deadband"),
        (1.03, 0.0, "deadband"),
        (1.055, -0.5 * q_max, "overvoltage_ramp"),
        (1.08, -q_max, "overvoltage_sat"),
        (1.12, -q_max, "overvoltage_sat"),
    ]

    prev_q = float("inf")
    for u_pu, expected_q, expected_region in cases:
        res = compute_inverter_volt_var_watt(
            {
                "voltage_pu": u_pu,
                "p_avail_kw": 50.0,
                "s_rated_kva": s_rated,
                "pf_min": 0.90,
                "volt_watt_enabled": False,
            }
        )
        _assert_all_finite(res)
        assert res["q_out_kvar"] == pytest.approx(expected_q, abs=1e-9)
        assert res["volt_var_region"] == expected_region
        assert res["q_out_kvar"] <= prev_q + 1e-12
        prev_q = float(res["q_out_kvar"])


def test_volt_watt_breakpoints_and_monotonicity() -> None:
    """P(U) curtails active power linearly between u_start and u_stop down to p_min_pu."""
    s_rated = 100.0
    voltages = [1.00, 1.06, 1.07, 1.08, 1.09, 1.10, 1.12]
    expected_p = [100.0, 100.0, 80.0, 60.0, 40.0, 20.0, 20.0]

    for u_pu, exp_p in zip(voltages, expected_p, strict=True):
        res = compute_inverter_volt_var_watt(
            {
                "voltage_pu": u_pu,
                "p_avail_kw": 100.0,
                "s_rated_kva": s_rated,
                "p_u_points": [1.06, 1.10],
                "p_min_pu": 0.2,
                "volt_var_enabled": False,
            }
        )
        _assert_all_finite(res)
        assert res["volt_var_region"] == "disabled"
        assert res["p_out_kw"] == pytest.approx(exp_p, abs=1e-9)
        assert res["q_out_kvar"] == pytest.approx(0.0, abs=1e-9)


def test_capability_circle_watt_vs_var_priority_and_sweep_invariant() -> None:
    """Verify watt vs var priority clamping and strict P^2 + Q^2 <= S_rated^2 sweep."""
    s_rated = 100.0
    q_max = s_rated * math.sin(math.acos(0.90))

    # At U = 1.055 pu, Q_req = -0.5 * q_max, P_avail = 100 kW (full rated power)
    res_watt = compute_inverter_volt_var_watt(
        {
            "voltage_pu": 1.055,
            "p_avail_kw": 100.0,
            "s_rated_kva": s_rated,
            "priority": "watt",
        }
    )
    assert res_watt["clamped_by_apparent_power"] is True
    assert res_watt["p_out_kw"] == pytest.approx(100.0, abs=1e-9)
    assert res_watt["q_out_kvar"] == pytest.approx(0.0, abs=1e-9)

    res_var = compute_inverter_volt_var_watt(
        {
            "voltage_pu": 1.055,
            "p_avail_kw": 100.0,
            "s_rated_kva": s_rated,
            "priority": "var",
        }
    )
    assert res_var["clamped_by_apparent_power"] is True
    assert res_var["q_out_kvar"] == pytest.approx(-0.5 * q_max, abs=1e-9)
    assert res_var["p_out_kw"] == pytest.approx(
        math.sqrt(s_rated**2 - (0.5 * q_max) ** 2), abs=1e-9
    )

    # Zero-power idle case: pf_actual = 1.0 when S_out == 0
    res_idle = compute_inverter_volt_var_watt(
        {"voltage_pu": 1.00, "p_avail_kw": 0.0, "s_rated_kva": s_rated}
    )
    assert res_idle["s_out_kva"] == 0.0
    assert res_idle["pf_actual"] == 1.0

    # Exhaustive sweep across voltages, ratings, power factors, and priorities
    for s_val in (10.0, 50.0, 250.0):
        for pf_min in (0.85, 0.90, 0.95):
            for prio in ("watt", "var"):
                for step in range(30):
                    u_pu = 0.86 + step * 0.01
                    for p_frac in (0.0, 0.5, 0.95, 1.0, 1.2):
                        res = compute_inverter_volt_var_watt(
                            {
                                "voltage_pu": u_pu,
                                "p_avail_kw": p_frac * s_val,
                                "s_rated_kva": s_val,
                                "pf_min": pf_min,
                                "priority": prio,
                            }
                        )
                        _assert_all_finite(res)
                        assert (
                            math.hypot(float(res["p_out_kw"]), float(res["q_out_kvar"]))
                            <= s_val + 1e-9
                        )


# ---------------------------------------------------------------------------
# 3. EN 50160 Voltage Quality & Linearized DistFlow Hosting Capacity
# ---------------------------------------------------------------------------


def test_en50160_95_pct_threshold_boundary_and_hard_violations() -> None:
    """95.0% in [0.90, 1.10] with dips in [0.85, 0.90) PASSES; 94.9% or hard dip FAILS."""
    # R = 0.16 ohm, U_n = 400 V => 100 kW gives +/-0.10 pu; -120 kW gives -0.12 pu (u = 0.88 pu)
    p_pass = [0.0] * 950 + [
        -120.0
    ] * 50  # 95.0% in [0.90, 1.10], 5.0% at 0.88 (within hard >= 0.85)
    res_pass = evaluate_feeder_en50160(
        {"p_net_kw": p_pass, "r_ohm": 0.16, "x_ohm": 0.08, "u_nominal_v": 400.0}
    )
    _assert_all_finite(res_pass)
    assert res_pass["within_normal_band_pct"] == pytest.approx(95.0, abs=1e-9)
    assert res_pass["hard_violation_count"] == 0
    assert res_pass["undervoltage_count"] == 50
    assert res_pass["en50160_compliant"] is True

    # 94.9% in normal band => FAIL
    p_fail_pct = [0.0] * 949 + [-120.0] * 51
    res_fail_pct = evaluate_feeder_en50160(
        {"p_net_kw": p_fail_pct, "r_ohm": 0.16, "x_ohm": 0.08}
    )
    assert res_fail_pct["within_normal_band_pct"] == pytest.approx(94.9, abs=1e-9)
    assert res_fail_pct["hard_violation_count"] == 0
    assert res_fail_pct["en50160_compliant"] is False

    # 99.9% in normal band, but 1 hard overvoltage (> 1.10 pu) => FAIL
    p_fail_hard = [0.0] * 999 + [120.0]  # 1.12 pu
    res_fail_hard = evaluate_feeder_en50160(
        {"p_net_kw": p_fail_hard, "r_ohm": 0.16, "x_ohm": 0.08}
    )
    assert res_fail_hard["overvoltage_count"] == 1
    assert res_fail_hard["hard_violation_count"] == 1
    assert res_fail_hard["en50160_compliant"] is False


def test_distflow_voltage_sign_export_limits_and_hosting_capacity() -> None:
    """Verify export raises voltage, load drops voltage, zero-export & hosting capacity."""
    # R = 0.16 ohm, X = 0.08 ohm, U_n = 400 V
    # Export +50 kW, Q = 0 => dU = +0.05 pu (1.05 pu)
    # Load -50 kW, Q = 0 => dU = -0.05 pu (0.95 pu)
    # Export +50 kW, inductive Q = -50 kvar => dU = (8 - 4)*1000/160000 = +0.025 pu
    res = evaluate_feeder_en50160(
        {
            "p_net_kw": [50.0, -50.0, 50.0],
            "q_net_kvar": [0.0, 0.0, -50.0],
            "r_ohm": 0.16,
            "x_ohm": 0.08,
            "u_nominal_v": 400.0,
            "u_source_pu": 1.0,
            "i_max_a": 200.0,
            "export_limit_kw": 0.0,  # zero-export
        }
    )
    _assert_all_finite(res)
    assert res["voltages_pu"][0] == pytest.approx(1.05, abs=1e-9)
    assert res["voltages_pu"][1] == pytest.approx(0.95, abs=1e-9)
    assert res["voltages_pu"][2] == pytest.approx(1.025, abs=1e-9)
    assert res["export_limit_violation_count"] == 2
    assert res["max_export_excess_kw"] == pytest.approx(50.0, abs=1e-9)
    assert res["export_limit_compliant"] is False

    # Voltage hosting capacity: 0.10 * 400^2 / (1000 * 0.16) = 100.0 kW
    # Thermal hosting capacity: sqrt(3) * 400 * 200 / 1000 = 138.564 kW
    assert res["hosting_capacity_voltage_kw"] == pytest.approx(100.0, abs=1e-9)
    assert res["hosting_capacity_thermal_kw"] == pytest.approx(
        math.sqrt(3.0) * 400.0 * 200.0 / 1000.0, abs=1e-9
    )
    assert res["hosting_capacity_kw"] == pytest.approx(100.0, abs=1e-9)
    assert res["hosting_capacity_binding"] == "voltage"

    # Thermal-binding hosting capacity & thermal current violation
    res_th = evaluate_feeder_en50160(
        {
            "p_net_kw": [80.0],
            "r_ohm": 0.05,
            "x_ohm": 0.02,
            "i_max_a": 100.0,
        }
    )
    assert res_th["hosting_capacity_binding"] == "thermal"
    assert res_th["thermal_violation_count"] == 1

    # R == 0 with thermal limit only, and unconstrained (R == 0, i_max_a None => None, NOT inf)
    res_r0_th = evaluate_feeder_en50160(
        {"p_net_kw": [10.0], "r_ohm": 0.0, "x_ohm": 0.0, "i_max_a": 100.0}
    )
    assert res_r0_th["hosting_capacity_binding"] == "thermal"
    assert res_r0_th["hosting_capacity_voltage_kw"] is None

    res_unc = evaluate_feeder_en50160({"p_net_kw": [10.0], "r_ohm": 0.0, "x_ohm": 0.0})
    _assert_all_finite(res_unc)
    assert res_unc["hosting_capacity_kw"] is None
    assert res_unc["hosting_capacity_binding"] == "unconstrained"


# ---------------------------------------------------------------------------
# 4. IEC 60076-7 Transformer Thermal Loading & Insulation Aging
# ---------------------------------------------------------------------------


def test_iec60076_7_steady_state_rated_load_exact() -> None:
    """At K=1.0, T_amb=20 C (ONAN defaults): exact theta_o=75 C, theta_h=98 C, V=1.0."""
    res = simulate_transformer_iec60076_7(
        {
            "s_load_kva": [400.0] * 16,
            "s_rated_kva": 400.0,
            "ambient_temp_c": 20.0,
            "dt_hours": 0.25,
        }
    )
    _assert_all_finite(res)
    assert all(k == pytest.approx(1.0, abs=1e-12) for k in res["load_factor_k"])
    assert all(to == pytest.approx(75.0, abs=1e-9) for to in res["top_oil_temp_c"])
    assert all(th == pytest.approx(98.0, abs=1e-9) for th in res["hot_spot_temp_c"])
    assert all(v == pytest.approx(1.0, abs=1e-9) for v in res["relative_aging_rate"])
    assert res["loss_of_life_hours"] == pytest.approx(4.0, abs=1e-9)
    assert res["equivalent_aging_factor"] == pytest.approx(1.0, abs=1e-9)
    assert res["overload_detected"] is False


def test_iec60076_7_cold_start_convergence_and_thermal_monotonicity() -> None:
    """Cold start converges exponentially to steady state; temps are strictly monotonic."""
    res_cold = simulate_transformer_iec60076_7(
        {
            "s_load_kva": [400.0] * 200,  # 50 hours >> tau_oil=3h
            "s_rated_kva": 400.0,
            "ambient_temp_c": 20.0,
            "dt_hours": 0.25,
            "initial_top_oil_temp_c": 20.0,
            "initial_hot_spot_gradient_k": 0.0,
        }
    )
    _assert_all_finite(res_cold)
    # Monotonically rising toward 75 C / 98 C
    assert res_cold["top_oil_temp_c"][0] > 20.0
    assert res_cold["top_oil_temp_c"][-1] == pytest.approx(75.0, abs=1e-4)
    assert res_cold["hot_spot_temp_c"][-1] == pytest.approx(98.0, abs=1e-4)

    # Thermal monotonicity with load
    res_low = simulate_transformer_iec60076_7(
        {"s_load_kva": [200.0] * 4, "s_rated_kva": 400.0, "ambient_temp_c": 20.0}
    )
    res_high = simulate_transformer_iec60076_7(
        {"s_load_kva": [480.0] * 4, "s_rated_kva": 400.0, "ambient_temp_c": 20.0}
    )
    assert res_high["peak_top_oil_temp_c"] > res_low["peak_top_oil_temp_c"]
    assert res_high["peak_hot_spot_temp_c"] > res_low["peak_hot_spot_temp_c"]
    assert res_high["equivalent_aging_factor"] > res_low["equivalent_aging_factor"]

    # Thermal monotonicity with ambient temperature
    res_hot_amb = simulate_transformer_iec60076_7(
        {"s_load_kva": [400.0] * 4, "s_rated_kva": 400.0, "ambient_temp_c": 35.0}
    )
    assert res_hot_amb["peak_hot_spot_temp_c"] == pytest.approx(113.0, abs=1e-9)
    assert res_hot_amb["overload_detected"] is True
    assert res_hot_amb["max_recommended_curtailment_kva"] > 0.0


def test_iec60076_7_kraft_vs_thermally_upgraded_and_overload() -> None:
    """Compare Kraft 6K doubling vs thermally upgraded Arrhenius formula and overload."""
    # At T_amb=26 C, K=1.0 => theta_h = 104 C => Kraft V = 2^((104-98)/6) = 2.0
    res_kraft = simulate_transformer_iec60076_7(
        {
            "s_load_kva": [400.0] * 4,
            "s_rated_kva": 400.0,
            "ambient_temp_c": 26.0,
            "thermally_upgraded": False,
        }
    )
    assert res_kraft["relative_aging_rate"][0] == pytest.approx(2.0, abs=1e-9)

    # At T_amb=32 C, K=1.0 => theta_h = 110 C => thermally upgraded V = exp(0) = 1.0
    res_upg = simulate_transformer_iec60076_7(
        {
            "s_load_kva": [400.0] * 4,
            "s_rated_kva": 400.0,
            "ambient_temp_c": 32.0,
            "thermally_upgraded": True,
        }
    )
    _assert_all_finite(res_upg)
    assert res_upg["hot_spot_temp_c"][0] == pytest.approx(110.0, abs=1e-9)
    assert res_upg["relative_aging_rate"][0] == pytest.approx(1.0, abs=1e-9)
    assert res_upg["hot_spot_limit_c"] == pytest.approx(120.0, abs=1e-9)
    assert res_upg["overload_detected"] is False

    # Extreme ambient above hot-spot limit => safe load factor is 0 => recommend full load shed
    res_extreme = simulate_transformer_iec60076_7(
        {
            "s_load_kva": [100.0],
            "s_rated_kva": 400.0,
            "ambient_temp_c": 115.0,
            "thermally_upgraded": False,
        }
    )
    assert res_extreme["overload_detected"] is True
    assert res_extreme["recommended_curtailment_kva"][0] == pytest.approx(
        100.0, abs=1e-9
    )


def test_iec60076_7_top_oil_only_overload_curtailment_and_reason() -> None:
    """Top-oil overload (with hot-spot within limit) computes nonzero curtailment and accurate reason."""
    tx_cfg = {
        "s_rated_kva": 100.0,
        "ambient_temp_c": 42.0,
        "thermally_upgraded": True,
        "delta_theta_or_k": 65.0,
        "delta_theta_hr_k": 8.0,
    }
    res_tx = simulate_transformer_iec60076_7({**tx_cfg, "s_load_kva": [100.0]})
    _assert_all_finite(res_tx)
    assert res_tx["peak_top_oil_temp_c"] == pytest.approx(107.0, abs=1e-9)
    assert res_tx["peak_hot_spot_temp_c"] == pytest.approx(115.0, abs=1e-9)
    assert res_tx["top_oil_limit_c"] == pytest.approx(105.0, abs=1e-9)
    assert res_tx["hot_spot_limit_c"] == pytest.approx(120.0, abs=1e-9)
    assert res_tx["overload_detected"] is True
    curtail_kva = res_tx["recommended_curtailment_kva"][0]
    assert curtail_kva > 0.0
    assert curtail_kva < 100.0

    # Applying the recommended curtailment brings top-oil back to/within limit
    res_curtailed = simulate_transformer_iec60076_7(
        {**tx_cfg, "s_load_kva": [100.0 - curtail_kva]}
    )
    assert res_curtailed["overload_detected"] is False
    assert res_curtailed["peak_top_oil_temp_c"] == pytest.approx(105.0, abs=1e-4)
    assert res_curtailed["peak_hot_spot_temp_c"] <= 120.0

    # No-load top-oil >= top_oil_limit_c while < hot_spot_limit_c => full load shed
    res_noload_oil = simulate_transformer_iec60076_7(
        {
            "s_load_kva": [100.0],
            "s_rated_kva": 100.0,
            "ambient_temp_c": 95.0,
            "thermally_upgraded": True,
            "delta_theta_or_k": 65.0,
            "delta_theta_hr_k": 8.0,
        }
    )
    assert res_noload_oil["overload_detected"] is True
    assert res_noload_oil["recommended_curtailment_kva"][0] == pytest.approx(
        100.0, abs=1e-9
    )

    # End-to-end orchestrator reports top-oil breach only (never a false hot-spot breach)
    res_eval = evaluate_grid_code_compliance(
        {
            "p_der_avail_kw": [100.0],
            "inverter": {
                "s_rated_kva": 100.0,
                "volt_var_enabled": False,
                "volt_watt_enabled": False,
            },
            "feeder": {"r_ohm": 0.01, "x_ohm": 0.01, "i_max_a": 500.0},
            "transformer": tx_cfg,
        }
    )
    _assert_all_finite(res_eval)
    assert res_eval["verdict"] == "FAIL"
    assert res_eval["transformer"]["recommended_curtailment_kva"][0] > 0.0
    assert (
        "Transformer thermal overload detected (peak top-oil 107.00 C > limit 105.00 C)"
        in res_eval["reasons"]
    )
    assert not any("peak hot-spot" in reason for reason in res_eval["reasons"])

    # When both hot-spot and top-oil limits are exceeded, both breaches are reported
    res_both = evaluate_grid_code_compliance(
        {
            "p_der_avail_kw": [100.0],
            "inverter": {
                "s_rated_kva": 100.0,
                "volt_var_enabled": False,
                "volt_watt_enabled": False,
            },
            "feeder": {"r_ohm": 0.01, "x_ohm": 0.01, "i_max_a": 500.0},
            "transformer": {**tx_cfg, "delta_theta_hr_k": 20.0},
        }
    )
    assert res_both["verdict"] == "FAIL"
    assert (
        "Transformer thermal overload detected "
        "(peak hot-spot 127.00 C > limit 120.00 C, "
        "peak top-oil 107.00 C > limit 105.00 C)"
    ) in res_both["reasons"]


# ---------------------------------------------------------------------------
# 5. Unified 96-Step Grid-Code Compliance Orchestrator
# ---------------------------------------------------------------------------


def _build_96_step_pv_profile(peak_kw: float) -> list[float]:
    """Generate a smooth 24h @ 15-min (96-step) solar PV generation curve."""
    profile: list[float] = []
    for step in range(96):
        hour = step * 0.25
        if 6.0 <= hour <= 18.0:
            val = peak_kw * math.sin(math.pi * (hour - 6.0) / 12.0)
            profile.append(max(0.0, val))
        else:
            profile.append(0.0)
    return profile


def test_unified_96_step_volt_var_watt_lowers_peak_voltage() -> None:
    """96-step (24h @ 15-min) PV export: Volt-Var/Volt-Watt lowers feeder peak voltage."""
    pv_profile = _build_96_step_pv_profile(peak_kw=120.0)
    load_profile = [10.0 + 5.0 * math.sin(2.0 * math.pi * i / 96.0) for i in range(96)]
    ambient_profile = [
        18.0 + 7.0 * math.sin(math.pi * max(0.0, (i * 0.25 - 6.0) / 12.0))
        for i in range(96)
    ]

    result = evaluate_grid_code_compliance(
        {
            "p_der_avail_kw": pv_profile,
            "p_load_kw": load_profile,
            "q_load_kvar": [2.0] * 96,
            "frequency_hz": 50.0,
            "dt_hours": 0.25,
            "inverter": {
                "s_rated_kva": 120.0,
                "pf_min": 0.90,
                "q_u_points": [0.92, 0.97, 1.03, 1.08],
                "p_u_points": [1.06, 1.10],
                "p_min_pu": 0.0,
                "priority": "var",
            },
            "feeder": {
                "r_ohm": 0.16,
                "x_ohm": 0.10,
                "u_nominal_v": 400.0,
                "u_source_pu": 1.01,
                "i_max_a": 250.0,
            },
            "transformer": {
                "s_rated_kva": 250.0,
                "ambient_temp_c": ambient_profile,
            },
        }
    )
    _assert_all_finite(result)

    # Uncontrolled feeder violates > 1.10 pu; controlled feeder brings peak voltage down!
    assert result["uncontrolled_peak_voltage_pu"] > 1.10
    assert result["controlled_peak_voltage_pu"] < result["uncontrolled_peak_voltage_pu"]
    assert result["peak_voltage_reduction_pu"] > 0.02
    assert result["controlled_feeder"]["en50160_compliant"] is True
    assert result["en50160_compliance_pct"] == pytest.approx(100.0, abs=1e-9)
    assert result["total_curtailed_energy_kwh"] > 0.0
    assert result["verdict"] == "WARN"  # compliant but curtailment applied
    assert len(result["inverter_p_kw"]) == 96
    assert len(result["inverter_q_kvar"]) == 96

    # Apparent-power invariant holds across every single timestep
    for p_out, q_out in zip(
        result["inverter_p_kw"], result["inverter_q_kvar"], strict=True
    ):
        assert math.hypot(p_out, q_out) <= 120.0 + 1e-9


def test_unified_verdict_pass_and_fail_paths_and_undervoltage_boost() -> None:
    """Verify PASS verdict, FAIL verdicts (export, transformer, feeder), and undervoltage Q boost."""
    # Clean PASS scenario: low export, comfortable voltage & transformer margin
    res_pass = evaluate_grid_code_compliance(
        {
            "p_der_avail_kw": [20.0] * 8,
            "p_load_kw": [10.0] * 8,
            "inverter": {"s_rated_kva": 50.0},
            "feeder": {"r_ohm": 0.10, "x_ohm": 0.05, "i_max_a": 200.0},
            "transformer": {"s_rated_kva": 200.0, "ambient_temp_c": 20.0},
        }
    )
    _assert_all_finite(res_pass)
    assert res_pass["verdict"] == "PASS"
    assert res_pass["reasons"] == []
    assert res_pass["total_curtailed_energy_kwh"] == pytest.approx(0.0, abs=1e-9)

    # FAIL scenario: zero-export breach + transformer overload + thermal current violation + LFSM-O event
    res_fail = evaluate_grid_code_compliance(
        {
            "p_der_avail_kw": [100.0] * 8,
            "frequency_hz": [50.0, 50.0, 50.7, 50.7, 50.0, 50.0, 50.0, 50.0],
            "inverter": {
                "s_rated_kva": 100.0,
                "volt_var_enabled": False,
                "volt_watt_enabled": False,
            },
            "feeder": {
                "r_ohm": 0.20,
                "x_ohm": 0.05,
                "i_max_a": 100.0,
                "export_limit_kw": 0.0,
            },
            "transformer": {"s_rated_kva": 60.0, "ambient_temp_c": 35.0},
        }
    )
    _assert_all_finite(res_fail)
    assert res_fail["verdict"] == "FAIL"
    assert res_fail["export_limit_violations"] == 8
    assert res_fail["droop_curtailed_energy_kwh"] > 0.0
    assert res_fail["droop_modes"][2] == "lfsm_o"
    assert len(res_fail["reasons"]) >= 4

    # Undervoltage capacitive reactive boost equilibrium (heavy load pulls U < 0.97 pu)
    res_uv = evaluate_grid_code_compliance(
        {
            "p_der_avail_kw": [10.0] * 4,
            "p_load_kw": [80.0] * 4,
            "inverter": {"s_rated_kva": 60.0, "pf_min": 0.90, "priority": "var"},
            "feeder": {"r_ohm": 0.16, "x_ohm": 0.12, "u_source_pu": 0.98},
            "transformer": {"s_rated_kva": 200.0, "ambient_temp_c": 20.0},
        }
    )
    _assert_all_finite(res_uv)
    assert res_uv["inverter_q_kvar"][0] > 0.0
    assert (
        res_uv["controlled_feeder"]["min_voltage_pu"]
        > res_uv["uncontrolled_feeder"]["min_voltage_pu"]
    )


# ---------------------------------------------------------------------------
# 6. Strict Input Validation (NaN, Inf, Inverted Breakpoints, Invalid Domains)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_val", [float("nan"), float("inf"), float("-inf"), True, "50"]
)
def test_rejects_non_finite_and_invalid_types(bad_val: Any) -> None:
    with pytest.raises(ValueError):
        compute_frequency_watt_droop({"frequency_hz": bad_val, "p_avail_kw": 100.0})
    with pytest.raises(ValueError):
        compute_inverter_volt_var_watt(
            {"voltage_pu": bad_val, "p_avail_kw": 50.0, "s_rated_kva": 100.0}
        )


def test_validation_domain_errors() -> None:
    # Non-dict payload & missing key
    with pytest.raises(ValueError):
        compute_frequency_watt_droop("invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        compute_frequency_watt_droop({"frequency_hz": 50.0})

    # Droop out of [2, 12]%, inverted frequency thresholds, negative PV power without p_min_kw, p_min > p_max
    with pytest.raises(ValueError):
        compute_frequency_watt_droop(
            {"frequency_hz": 50.5, "p_avail_kw": 100.0, "s_pct": 1.5}
        )
    with pytest.raises(ValueError):
        compute_frequency_watt_droop(
            {"frequency_hz": 50.5, "p_avail_kw": 100.0, "s_pct": 15.0}
        )
    with pytest.raises(ValueError):
        compute_frequency_watt_droop(
            {"frequency_hz": 50.0, "p_avail_kw": 100.0, "f_over_hz": 49.5}
        )
    with pytest.raises(ValueError):
        compute_frequency_watt_droop({"frequency_hz": 50.0, "p_avail_kw": -10.0})
    with pytest.raises(ValueError):
        compute_frequency_watt_droop(
            {
                "frequency_hz": 50.0,
                "p_avail_kw": 10.0,
                "p_min_kw": 50.0,
                "p_max_kw": 20.0,
            }
        )

    # Inverter validation: non-positive rating, inverted Q(U)/P(U) points, bad pf_min/p_min_pu/priority/bool
    with pytest.raises(ValueError):
        compute_inverter_volt_var_watt(
            {"voltage_pu": 1.0, "p_avail_kw": 10.0, "s_rated_kva": 0.0}
        )
    with pytest.raises(ValueError):
        compute_inverter_volt_var_watt(
            {
                "voltage_pu": 1.0,
                "p_avail_kw": 10.0,
                "s_rated_kva": 50.0,
                "q_u_points": [0.97, 0.92, 1.03, 1.08],
            }
        )
    with pytest.raises(ValueError):
        compute_inverter_volt_var_watt(
            {
                "voltage_pu": 1.0,
                "p_avail_kw": 10.0,
                "s_rated_kva": 50.0,
                "q_u_points": [0.92, 0.97, 1.08],
            }
        )
    with pytest.raises(ValueError):
        compute_inverter_volt_var_watt(
            {
                "voltage_pu": 1.0,
                "p_avail_kw": 10.0,
                "s_rated_kva": 50.0,
                "p_u_points": [1.10, 1.06],
            }
        )
    with pytest.raises(ValueError):
        compute_inverter_volt_var_watt(
            {
                "voltage_pu": 1.0,
                "p_avail_kw": 10.0,
                "s_rated_kva": 50.0,
                "p_u_points": [1.06],
            }
        )
    with pytest.raises(ValueError):
        compute_inverter_volt_var_watt(
            {"voltage_pu": 1.0, "p_avail_kw": 10.0, "s_rated_kva": 50.0, "pf_min": 1.2}
        )
    with pytest.raises(ValueError):
        compute_inverter_volt_var_watt(
            {
                "voltage_pu": 1.0,
                "p_avail_kw": 10.0,
                "s_rated_kva": 50.0,
                "p_min_pu": 1.5,
            }
        )
    with pytest.raises(ValueError):
        compute_inverter_volt_var_watt(
            {
                "voltage_pu": 1.0,
                "p_avail_kw": 10.0,
                "s_rated_kva": 50.0,
                "priority": "other",
            }
        )
    with pytest.raises(ValueError):
        compute_inverter_volt_var_watt(
            {
                "voltage_pu": 1.0,
                "p_avail_kw": 10.0,
                "s_rated_kva": 50.0,
                "priority": 123,
            }
        )
    with pytest.raises(ValueError):
        compute_inverter_volt_var_watt(
            {
                "voltage_pu": 1.0,
                "p_avail_kw": 10.0,
                "s_rated_kva": 50.0,
                "volt_var_enabled": "yes",
            }
        )

    # Feeder validation: empty series, length mismatch, bad limits/threshold, negative impedance
    with pytest.raises(ValueError):
        evaluate_feeder_en50160({"p_net_kw": [], "r_ohm": 0.1, "x_ohm": 0.05})
    with pytest.raises(ValueError):
        evaluate_feeder_en50160(
            {"p_net_kw": [10.0, 20.0], "q_net_kvar": [0.0], "r_ohm": 0.1, "x_ohm": 0.05}
        )
    with pytest.raises(ValueError):
        evaluate_feeder_en50160({"p_net_kw": [10.0], "r_ohm": -0.1, "x_ohm": 0.05})
    with pytest.raises(ValueError):
        evaluate_feeder_en50160(
            {"p_net_kw": [10.0], "r_ohm": 0.1, "x_ohm": 0.05, "u_min_pu": 1.15}
        )
    with pytest.raises(ValueError):
        evaluate_feeder_en50160(
            {
                "p_net_kw": [10.0],
                "r_ohm": 0.1,
                "x_ohm": 0.05,
                "compliance_threshold_pct": 105.0,
            }
        )
    with pytest.raises(ValueError):
        evaluate_feeder_en50160(
            {"p_net_kw": [10.0], "r_ohm": 0.1, "x_ohm": 0.05, "export_limit_kw": -5.0}
        )
    with pytest.raises(ValueError):
        evaluate_feeder_en50160(
            {"p_net_kw": [10.0], "r_ohm": 0.1, "x_ohm": 0.05, "u_source_pu": 0.0}
        )

    # Transformer validation: negative load, bad s_rated, overflow protection
    with pytest.raises(ValueError):
        simulate_transformer_iec60076_7(
            {"s_load_kva": [-10.0], "s_rated_kva": 400.0, "ambient_temp_c": 20.0}
        )
    with pytest.raises(ValueError):
        simulate_transformer_iec60076_7(
            {"s_load_kva": [100.0], "s_rated_kva": 0.0, "ambient_temp_c": 20.0}
        )
    with pytest.raises(ValueError):
        simulate_transformer_iec60076_7(
            {"s_load_kva": [1e6], "s_rated_kva": 1.0, "ambient_temp_c": 20.0}
        )

    # Orchestrator validation: invalid max_control_iterations
    with pytest.raises(ValueError):
        evaluate_grid_code_compliance(
            {
                "p_der_avail_kw": [10.0],
                "inverter": {"s_rated_kva": 50.0},
                "feeder": {"r_ohm": 0.1, "x_ohm": 0.05},
                "transformer": {"s_rated_kva": 200.0, "ambient_temp_c": 20.0},
                "max_control_iterations": 0,
            }
        )
