"""Comprehensive test suite for ISO 13790 5R1C thermal envelope & EN 16798-1 flexibility engine."""

from __future__ import annotations

import ast
import math
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.thermal_envelope_5r1c import (
    build_5r1c_parameters,
    evaluate_building_thermal_flex,
    quantify_thermal_flexibility,
    simulate_thermal_envelope,
    step_5r1c_network,
)

_MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "thermal_envelope_5r1c.py"
)


def _sample_building(construction_class: str = "medium") -> dict[str, Any]:
    """Return a realistic 120 m^2 residential building specification."""
    return {
        "floor_area_m2": 120.0,
        "construction_class": construction_class,
        "h_tr_op_w_per_k": 85.0,
        "h_tr_w_w_per_k": 35.0,
        "h_ve_w_per_k": 45.0,
    }


# ---------------------------------------------------------------------------
# 1. AST stdlib purity verification
# ---------------------------------------------------------------------------
def test_module_imports_strictly_allowed_stdlib_only() -> None:
    """Module must import only allowed Python stdlib modules (zero DB/ORM/numpy/IO)."""
    source = _MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)
    allowed_roots = {"__future__", "math", "collections", "typing"}
    found_roots: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, (
                "Relative imports are forbidden in pure calc module."
            )
            assert node.module is not None
            found_roots.add(node.module.split(".")[0])

    assert found_roots <= allowed_roots, (
        f"Disallowed imports detected: {found_roots - allowed_roots}"
    )


# ---------------------------------------------------------------------------
# 2. ISO 13790 §C.2 parameterization tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("cls_name", "expected_cm_spec", "expected_am_ratio"),
    [
        ("very_light", 80_000.0, 2.5),
        ("light", 110_000.0, 2.5),
        ("medium", 165_000.0, 2.5),
        ("heavy", 260_000.0, 3.0),
        ("very_heavy", 370_000.0, 3.5),
    ],
)
def test_build_5r1c_parameters_iso13790_table12_classes(
    cls_name: str,
    expected_cm_spec: float,
    expected_am_ratio: float,
) -> None:
    """Every ISO 13790 Table 12 class computes exact C_m, A_m, A_tot, and conductances."""
    af = 150.0
    params = build_5r1c_parameters(
        {
            "floor_area_m2": af,
            "construction_class": cls_name,
            "h_tr_op_w_per_k": 90.0,
            "h_tr_w_w_per_k": 40.0,
            "h_ve_w_per_k": 50.0,
        }
    )

    expected_a_tot = 4.5 * af
    expected_a_m = expected_am_ratio * af
    expected_h_is = 3.45 * expected_a_tot
    expected_h_ms = 9.1 * expected_a_m
    expected_h_em = 1.0 / ((1.0 / 90.0) - (1.0 / expected_h_ms))
    expected_h_1 = 1.0 / ((1.0 / 50.0) + (1.0 / expected_h_is))
    expected_h_2 = expected_h_1 + 40.0
    expected_h_3 = 1.0 / ((1.0 / expected_h_2) + (1.0 / expected_h_ms))

    assert params["construction_class"] == cls_name
    assert params["c_m_j_per_k"] == pytest.approx(expected_cm_spec * af, rel=1e-12)
    assert params["a_m_m2"] == pytest.approx(expected_a_m, rel=1e-12)
    assert params["a_tot_m2"] == pytest.approx(expected_a_tot, rel=1e-12)
    assert params["h_tr_is_w_per_k"] == pytest.approx(expected_h_is, rel=1e-12)
    assert params["h_tr_ms_w_per_k"] == pytest.approx(expected_h_ms, rel=1e-12)
    assert params["h_tr_em_w_per_k"] == pytest.approx(expected_h_em, rel=1e-12)
    assert params["h_tr_1_w_per_k"] == pytest.approx(expected_h_1, rel=1e-12)
    assert params["h_tr_2_w_per_k"] == pytest.approx(expected_h_2, rel=1e-12)
    assert params["h_tr_3_w_per_k"] == pytest.approx(expected_h_3, rel=1e-12)
    assert math.isclose(
        params["gain_split_mass_fraction"]
        + params["gain_split_surface_fraction"]
        + params["gain_split_window_loss_fraction"],
        1.0,
        rel_tol=1e-12,
    )
    assert params["time_constant_hours"] > 0.0


def test_build_5r1c_parameters_geometry_and_custom_overrides() -> None:
    """Supports U*A opaque/window, ACH*volume ventilation, and explicit overrides."""
    params_geom = build_5r1c_parameters(
        {
            "floor_area_m2": 100.0,
            "u_opaque_w_per_m2k": 0.35,
            "a_opaque_m2": 220.0,
            "u_window_w_per_m2k": 1.4,
            "a_window_m2": 25.0,
            "ach": 0.5,
            "volume_m3": 270.0,
        }
    )
    assert params_geom["h_tr_op_w_per_k"] == pytest.approx(77.0, rel=1e-12)
    assert params_geom["h_tr_w_w_per_k"] == pytest.approx(35.0, rel=1e-12)
    assert params_geom["h_ve_w_per_k"] == pytest.approx(45.0, rel=1e-12)

    params_custom = build_5r1c_parameters(
        {
            "c_m_j_per_k": 2.5e7,
            "a_m_m2": 300.0,
            "a_tot_m2": 500.0,
            "h_is_w_per_m2k": 3.5,
            "h_ms_w_per_m2k": 9.0,
            "h_tr_op_w_per_k": 100.0,
        }
    )
    assert params_custom["floor_area_m2"] is None
    assert params_custom["c_m_j_per_k"] == pytest.approx(2.5e7, rel=1e-12)
    assert params_custom["h_tr_is_w_per_k"] == pytest.approx(1750.0, rel=1e-12)
    assert params_custom["h_tr_ms_w_per_k"] == pytest.approx(2700.0, rel=1e-12)
    assert params_custom["h_tr_w_w_per_k"] == 0.0
    assert params_custom["h_ve_w_per_k"] == 0.0
    assert params_custom["h_tr_1_w_per_k"] == 0.0
    assert params_custom["h_tr_2_w_per_k"] == 0.0
    assert params_custom["h_tr_3_w_per_k"] == 0.0


def test_build_5r1c_parameters_zero_ventilation_edge_case() -> None:
    """H_ve = 0 sets H_tr_1 = 0 cleanly and keeps step_5r1c_network exact."""
    params = build_5r1c_parameters(
        {
            "floor_area_m2": 100.0,
            "h_tr_op_w_per_k": 80.0,
            "h_tr_w_w_per_k": 25.0,
            "h_ve_w_per_k": 0.0,
        }
    )
    assert params["h_tr_1_w_per_k"] == 0.0
    assert params["h_tr_2_w_per_k"] == pytest.approx(25.0, rel=1e-12)

    step = step_5r1c_network(
        {
            "params": params,
            "t_m_prev_c": 20.0,
            "t_out_c": 5.0,
            "phi_int_w": 300.0,
            "phi_sol_w": 500.0,
            "phi_hc_w": 2000.0,
        }
    )
    assert step["ventilation_loss_w"] == 0.0
    assert step["energy_balance_reconciled"] is True
    assert abs(step["energy_balance_residual_kwh_th"]) < 1e-12


def test_build_5r1c_parameters_validation_errors() -> None:
    """Rejects H_tr_op >= H_tr_ms, NaN/Inf/bools, invalid class, and missing fields."""
    # H_tr_op >= H_tr_ms must fail so H_tr_em stays strictly positive
    # For floor_area_m2=100, medium: A_m=250, H_tr_ms = 9.1 * 250 = 2275 W/K
    with pytest.raises(ValueError, match="strictly less than"):
        build_5r1c_parameters({"floor_area_m2": 100.0, "h_tr_op_w_per_k": 2275.0})
    with pytest.raises(ValueError, match="strictly less than"):
        build_5r1c_parameters({"floor_area_m2": 100.0, "h_tr_op_w_per_k": 3000.0})

    # Non-dict payload
    with pytest.raises(ValueError, match="must be a dict"):
        build_5r1c_parameters("not-a-dict")  # type: ignore[arg-type]

    # Invalid construction class
    with pytest.raises(ValueError, match="construction_class"):
        build_5r1c_parameters(
            {
                "floor_area_m2": 100.0,
                "construction_class": "ultra_light",
                "h_tr_op_w_per_k": 80.0,
            }
        )

    # Missing floor_area_m2 when c_m / a_m / a_tot not provided
    with pytest.raises(ValueError, match="floor_area_m2"):
        build_5r1c_parameters({"h_tr_op_w_per_k": 80.0})
    with pytest.raises(ValueError, match="floor_area_m2"):
        build_5r1c_parameters({"c_m_j_per_k": 1e7, "h_tr_op_w_per_k": 80.0})
    with pytest.raises(ValueError, match="floor_area_m2"):
        build_5r1c_parameters(
            {"c_m_j_per_k": 1e7, "a_m_m2": 200.0, "h_tr_op_w_per_k": 80.0}
        )

    # a_m > a_tot
    with pytest.raises(ValueError, match="must not exceed"):
        build_5r1c_parameters(
            {
                "c_m_j_per_k": 1e7,
                "a_m_m2": 500.0,
                "a_tot_m2": 400.0,
                "h_tr_op_w_per_k": 80.0,
            }
        )

    # Missing opaque conductance
    with pytest.raises(ValueError, match="h_tr_op_w_per_k"):
        build_5r1c_parameters({"floor_area_m2": 100.0})

    # NaN, Inf, bool rejection & negative non-negative conductance rejection
    for bad_val in (float("nan"), float("inf"), float("-inf"), True, False, -10.0, 0.0):
        with pytest.raises(ValueError):
            build_5r1c_parameters({"floor_area_m2": bad_val, "h_tr_op_w_per_k": 80.0})

    with pytest.raises(ValueError, match=">= 0.0"):
        build_5r1c_parameters(
            {
                "floor_area_m2": 100.0,
                "h_tr_op_w_per_k": 80.0,
                "h_ve_w_per_k": -5.0,
            }
        )


# ---------------------------------------------------------------------------
# 3. ISO 13790 §C.3 analytical steady-state & single-step tests
# ---------------------------------------------------------------------------
def test_steady_state_zero_input_equilibrium() -> None:
    """With zero gains and zero HVAC, all nodes converge to T_out to < 1e-12."""
    params = build_5r1c_parameters(_sample_building("very_light"))
    t_out = 7.5
    t_m = 24.0
    last_step: dict[str, Any] = {}
    for _ in range(1500):
        last_step = step_5r1c_network(
            {
                "params": params,
                "t_m_prev_c": t_m,
                "t_out_c": t_out,
                "phi_int_w": 0.0,
                "phi_sol_w": 0.0,
                "phi_hc_w": 0.0,
            }
        )
        t_m = last_step["t_m_next_c"]

    assert last_step["t_m_next_c"] == pytest.approx(t_out, abs=1e-11)
    assert last_step["t_s_c"] == pytest.approx(t_out, abs=1e-11)
    assert last_step["t_air_c"] == pytest.approx(t_out, abs=1e-11)
    assert last_step["t_op_c"] == pytest.approx(t_out, abs=1e-11)
    assert last_step["envelope_loss_w"] == pytest.approx(0.0, abs=1e-9)


def test_steady_state_constant_heating_matches_analytical_iso13790_solution() -> None:
    """Constant T_out + constant Phi_hc converges to exact 5R1C analytical steady state < 1e-9."""
    params = build_5r1c_parameters(_sample_building("light"))
    t_out = 2.0
    phi_hc = 3000.0

    # Exact analytical 5R1C steady-state solution (dT_m/dt = 0, T_sup = T_out, Phi_int=Phi_sol=0):
    h_is = params["h_tr_is_w_per_k"]
    h_ms = params["h_tr_ms_w_per_k"]
    h_op = params["h_tr_op_w_per_k"]
    h_em = params["h_tr_em_w_per_k"]
    h_w = params["h_tr_w_w_per_k"]
    h_ve = params["h_ve_w_per_k"]

    h_tr_tot = h_w + h_op
    h_eff_air = h_ve + (h_is * h_tr_tot) / (h_is + h_tr_tot)
    expected_t_air = t_out + phi_hc / h_eff_air
    expected_t_s = t_out + (h_is / (h_is + h_tr_tot)) * (expected_t_air - t_out)
    expected_t_m = t_out + (h_ms / (h_ms + h_em)) * (expected_t_s - t_out)
    expected_t_op = 0.3 * expected_t_air + 0.7 * expected_t_s

    sim = simulate_thermal_envelope(
        {
            "params": params,
            "t_m_init_c": 10.0,
            "t_out_c": [t_out] * 2500,
            "mode": "explicit_dispatch",
            "phi_hc_w": phi_hc,
        }
    )

    series = sim["series"]
    assert series["t_m_c"][-1] == pytest.approx(expected_t_m, abs=1e-9)
    assert series["t_s_c"][-1] == pytest.approx(expected_t_s, abs=1e-9)
    assert series["t_air_c"][-1] == pytest.approx(expected_t_air, abs=1e-9)
    assert series["t_op_c"][-1] == pytest.approx(expected_t_op, abs=1e-9)
    assert series["envelope_loss_w"][-1] == pytest.approx(phi_hc, rel=1e-9)
    assert sim["energy_balance_reconciled"] is True


def test_step_5r1c_network_gain_split_custom_supply_and_subhourly() -> None:
    """Verifies ISO 13790 gain split, window gain loss, custom T_sup, and 15-min dt."""
    raw_building = _sample_building("medium")
    step = step_5r1c_network(
        {
            "params": raw_building,  # auto-built from raw building dict
            "t_m_prev_c": 21.0,
            "t_out_c": 0.0,
            "t_sup_c": 16.0,  # HRV pre-heated ventilation supply
            "phi_int_w": 600.0,
            "phi_sol_w": 1200.0,
            "phi_hc_w": 1500.0,
            "dt_seconds": 900.0,  # 15-min MTU
        }
    )

    # Gain split identity: Phi_ia + Phi_st + Phi_m + window_gain_loss == Phi_int + Phi_sol
    total_split = math.fsum(
        [
            step["phi_ia_w"],
            step["phi_st_w"],
            step["phi_m_w"],
            step["window_gain_loss_w"],
        ]
    )
    assert total_split == pytest.approx(1800.0, rel=1e-12)
    assert step["phi_ia_w"] == pytest.approx(300.0, rel=1e-12)
    assert step["window_gain_loss_w"] > 0.0
    assert step["energy_balance_reconciled"] is True
    assert abs(step["energy_balance_residual_kwh_th"]) < 1e-12
    assert step["dt_seconds"] == 900.0


def test_step_5r1c_network_zero_ventilation_and_zero_windows() -> None:
    """When H_ve = 0 and H_tr_w = 0, H_tr_2 = H_tr_3 = 0 yet energy closes cleanly."""
    params = build_5r1c_parameters(
        {
            "floor_area_m2": 100.0,
            "h_tr_op_w_per_k": 75.0,
            "h_tr_w_w_per_k": 0.0,
            "h_ve_w_per_k": 0.0,
        }
    )
    step = step_5r1c_network(
        {
            "params": params,
            "t_m_prev_c": 19.0,
            "t_out_c": 4.0,
            "phi_int_w": 400.0,
            "phi_sol_w": 300.0,
            "phi_hc_w": 1200.0,
        }
    )
    assert step["window_gain_loss_w"] == 0.0
    assert step["ventilation_loss_w"] == 0.0
    assert step["window_loss_w"] == 0.0
    assert step["energy_balance_reconciled"] is True


# ---------------------------------------------------------------------------
# 4. Multi-step simulation: 24h & 8,760-step annual energy conservation & control
# ---------------------------------------------------------------------------
def _synthetic_annual_weather(
    steps: int = 8760,
) -> tuple[list[float], list[float], list[float]]:
    """Generate realistic deterministic seasonal + diurnal weather and gain profiles."""
    t_out: list[float] = []
    phi_sol: list[float] = []
    phi_int: list[float] = []
    for hour in range(steps):
        day_angle = 2.0 * math.pi * (hour % 24) / 24.0
        year_angle = 2.0 * math.pi * (hour / 8760.0)
        temp = 10.5 - 9.5 * math.cos(year_angle) - 4.0 * math.cos(day_angle)
        solar_peak = 2500.0 * (0.6 - 0.4 * math.cos(year_angle))
        solar = max(0.0, -math.cos(day_angle)) * solar_peak
        internal = 450.0 if 7 <= (hour % 24) <= 22 else 200.0
        t_out.append(temp)
        phi_sol.append(solar)
        phi_int.append(internal)
    return t_out, phi_sol, phi_int


@pytest.mark.parametrize(
    "mode", ["free_float", "setpoint_control", "explicit_dispatch"]
)
def test_simulate_8760_annual_energy_conservation(mode: str) -> None:
    """8,760-step annual simulation reconciles exact discrete energy balance in every mode."""
    params = build_5r1c_parameters(_sample_building("heavy"))
    t_out, phi_sol, phi_int = _synthetic_annual_weather(8760)

    payload: dict[str, Any] = {
        "params": params,
        "t_m_init_c": 20.0,
        "t_out_c": t_out,
        "phi_sol_w": phi_sol,
        "phi_int_w": phi_int,
        "mode": mode,
        "include_series": False,
    }
    if mode == "setpoint_control":
        payload["t_heat_set_c"] = 20.0
        payload["t_cool_set_c"] = 26.0
        payload["max_heat_w"] = 8000.0
        payload["max_cool_w"] = 6000.0
    elif mode == "explicit_dispatch":
        payload["phi_hc_w"] = [
            1500.0 if t < 12.0 else -500.0 if t > 22.0 else 0.0 for t in t_out
        ]

    res = simulate_thermal_envelope(payload)
    assert res["steps"] == 8760
    assert res["total_hours"] == pytest.approx(8760.0, rel=1e-12)
    assert "series" not in res
    assert res["energy_balance_reconciled"] is True

    # Independent verification of exact discrete energy balance
    expected_delta_mass = math.fsum(
        [
            res["effective_gains_kwh_th"],
            res["net_hvac_kwh_th"],
            -res["envelope_loss_kwh_th"],
        ]
    )
    assert res["delta_mass_energy_kwh_th"] == pytest.approx(
        expected_delta_mass, rel=1e-9, abs=1e-9
    )
    # Raw gains == effective gains + window gain loss
    assert res["raw_gains_kwh_th"] == pytest.approx(
        res["effective_gains_kwh_th"] + res["window_gain_loss_kwh_th"],
        rel=1e-12,
    )


def test_simulate_24h_setpoint_control_unconstrained_holds_band_strictly() -> None:
    """Unconstrained setpoint control holds operative or air temperature inside band."""
    params = build_5r1c_parameters(_sample_building("medium"))
    t_out = [-4.0] * 12 + [34.0] * 12
    phi_sol = [0.0] * 12 + [3500.0] * 12

    for control_node in ("operative", "air"):
        res = simulate_thermal_envelope(
            {
                "params": params,
                "t_m_init_c": 21.0,
                "t_out_c": t_out,
                "phi_sol_w": phi_sol,
                "mode": "setpoint_control",
                "control_node": control_node,
                "t_heat_set_c": 20.0,
                "t_cool_set_c": 25.0,
            }
        )
        key = "t_op_c" if control_node == "operative" else "t_air_c"
        temps = res["series"][key]
        assert min(temps) >= 20.0 - 1e-12
        assert max(temps) <= 25.0 + 1e-12
        assert res["heating_kwh_th"] > 0.0
        assert res["cooling_kwh_th"] > 0.0
        assert res["energy_balance_reconciled"] is True
        if control_node == "operative":
            assert res["underheat_kh"] == 0.0
            assert res["overheat_kh"] == 0.0
            assert res["comfort_compliance_pct"] == pytest.approx(100.0, rel=1e-12)


def test_simulate_setpoint_control_respects_capacity_limits_and_tracks_discomfort() -> (
    None
):
    """Capacity-limited HVAC respects max_heat_w / max_cool_w and records discomfort K*h."""
    params = build_5r1c_parameters(_sample_building("very_light"))
    t_out = [-15.0] * 12 + [40.0] * 12
    phi_sol = [0.0] * 12 + [4500.0] * 12

    res = simulate_thermal_envelope(
        {
            "params": params,
            "t_m_init_c": 20.0,
            "t_out_c": t_out,
            "phi_sol_w": phi_sol,
            "mode": "setpoint_control",
            "t_heat_set_c": 21.0,
            "t_cool_set_c": 24.0,
            "max_heat_w": 1000.0,  # severely undersized for -15 C
            "max_cool_w": 500.0,  # severely undersized for +40 C + solar
        }
    )
    phi_series = res["series"]["phi_hc_w"]
    assert max(phi_series) <= 1000.0 + 1e-12
    assert min(phi_series) >= -500.0 - 1e-12
    assert res["peak_heating_w"] == pytest.approx(1000.0, rel=1e-12)
    assert res["peak_cooling_w"] == pytest.approx(500.0, rel=1e-12)
    assert res["underheat_kh"] > 0.0
    assert res["overheat_kh"] > 0.0
    assert res["total_discomfort_kh"] == pytest.approx(
        res["underheat_kh"] + res["overheat_kh"], rel=1e-12
    )
    assert res["comfort_violation_hours"] > 0.0
    assert res["comfort_compliance_pct"] < 100.0
    assert res["energy_balance_reconciled"] is True


def test_simulate_time_varying_setpoint_schedule_and_comfort_category() -> None:
    """Supports sequence setpoints (night setback) and EN 16798-1 category bounds."""
    params = build_5r1c_parameters(_sample_building("medium"))
    t_heat = [18.0] * 6 + [21.0] * 18
    t_cool = [25.0] * 24

    res = simulate_thermal_envelope(
        {
            "params": params,
            "t_m_init_c": 20.0,
            "t_out_c": [3.0] * 24,
            "mode": "setpoint_control",
            "t_heat_set_c": t_heat,
            "t_cool_set_c": t_cool,
            "comfort_category": "III",
        }
    )
    assert res["comfort_min_c"] == 18.0
    assert res["comfort_max_c"] == 27.0
    assert res["comfort_compliance_pct"] == pytest.approx(100.0, rel=1e-12)
    assert res["energy_balance_reconciled"] is True


def test_simulate_mixed_scalar_and_sequence_setpoints_fallback_comfort_bounds() -> None:
    """Derives fallback comfort bounds from both scalar and sequence setpoints."""
    params = build_5r1c_parameters(_sample_building("medium"))

    # Sequence heating setpoint + scalar cooling setpoint below default 20 C
    low_band = simulate_thermal_envelope(
        {
            "params": params,
            "t_m_init_c": 17.0,
            "t_out_c": [10.0] * 24,
            "mode": "setpoint_control",
            "t_heat_set_c": [15.0] * 24,
            "t_cool_set_c": 19.0,
        }
    )
    assert low_band["comfort_min_c"] == 15.0
    assert low_band["comfort_max_c"] == 19.0
    assert low_band["comfort_compliance_pct"] == pytest.approx(100.0, rel=1e-12)
    assert low_band["energy_balance_reconciled"] is True

    # Scalar heating setpoint + sequence cooling setpoint above default 26 C
    high_band = simulate_thermal_envelope(
        {
            "params": params,
            "t_m_init_c": 27.5,
            "t_out_c": [30.0] * 24,
            "mode": "setpoint_control",
            "t_heat_set_c": 27.0,
            "t_cool_set_c": [28.0] * 24,
        }
    )
    assert high_band["comfort_min_c"] == 27.0
    assert high_band["comfort_max_c"] == 28.0
    assert high_band["comfort_compliance_pct"] == pytest.approx(100.0, rel=1e-12)
    assert high_band["energy_balance_reconciled"] is True

    # Varying sequences use min(t_heat_set_c) and max(t_cool_set_c) as fallback envelope
    varying_band = simulate_thermal_envelope(
        {
            "params": params,
            "t_m_init_c": 22.0,
            "t_out_c": [15.0] * 24,
            "mode": "setpoint_control",
            "t_heat_set_c": [16.0] * 6 + [18.5] * 18,
            "t_cool_set_c": [27.5] * 12 + [29.0] * 12,
        }
    )
    assert varying_band["comfort_min_c"] == 16.0
    assert varying_band["comfort_max_c"] == 29.0
    assert varying_band["comfort_compliance_pct"] == pytest.approx(100.0, rel=1e-12)
    assert varying_band["energy_balance_reconciled"] is True


# ---------------------------------------------------------------------------
# 5. EN 16798-1 Thermal Flexibility Quantification tests
# ---------------------------------------------------------------------------
def test_heavy_mass_outperforms_light_mass_on_preheat_and_coasting() -> None:
    """very_heavy exhibits strictly longer coasting & larger preheat than very_light."""
    common_flex = {
        "t_m_init_c": 22.0,
        "t_out_c": 2.0,
        "phi_int_w": 250.0,
        "phi_sol_w": 0.0,
        "horizon_steps": 48,
        "t_min_c": 19.5,
        "t_max_c": 25.0,
        "max_heat_w": 6000.0,
    }

    classes = ("very_light", "light", "medium", "heavy", "very_heavy")
    results: dict[str, dict[str, Any]] = {}
    for cls_name in classes:
        params = build_5r1c_parameters(_sample_building(cls_name))
        results[cls_name] = quantify_thermal_flexibility(
            {"params": params, **common_flex}
        )

    # Strict monotonic increase in thermal flexibility across construction mass classes
    for lighter, heavier in zip(classes, classes[1:], strict=False):
        assert results[heavier]["coasting_hours"] > results[lighter]["coasting_hours"]
        assert results[heavier]["shed_kwh_th"] > results[lighter]["shed_kwh_th"]
        assert results[heavier]["preheat_kwh_th"] > results[lighter]["preheat_kwh_th"]
        assert (
            results[heavier]["preheat_stored_mass_kwh_th"]
            > results[lighter]["preheat_stored_mass_kwh_th"]
        )
        assert results[heavier]["preheat_hours"] > results[lighter]["preheat_hours"]

    vh = results["very_heavy"]
    vl = results["very_light"]
    assert vh["coasting_hours"] > 2.0 * vl["coasting_hours"]
    assert vh["preheat_kwh_th"] == vh["max_preheat_kwh_th"]
    assert vh["preheat_kwh_th"] > 2.0 * vl["preheat_kwh_th"]
    assert vh["preheat_peak_t_op_c"] <= 25.0 + 1e-9
    assert vh["coasting_horizon_capped"] is False
    assert vh["preheat_horizon_capped"] is False


def test_flexibility_edge_cases_saturated_and_horizon_capped() -> None:
    """Covers already-hot, already-cold, mild horizon-capped, and time-series weather."""
    params = build_5r1c_parameters(_sample_building("medium"))

    # Already above t_max_c -> zero upward pre-heating
    hot = quantify_thermal_flexibility(
        {
            "params": params,
            "t_m_init_c": 27.5,
            "t_out_c": 28.0,
            "horizon_steps": 12,
            "t_min_c": 20.0,
            "t_max_c": 25.0,
            "max_heat_w": 5000.0,
        }
    )
    assert hot["preheat_kwh_th"] == 0.0
    assert hot["preheat_hours"] == 0.0
    assert hot["preheat_horizon_capped"] is False
    assert hot["coasting_horizon_capped"] is True
    assert hot["coasting_hours"] == pytest.approx(12.0, rel=1e-12)

    # Already below t_min_c -> zero downward coasting
    cold = quantify_thermal_flexibility(
        {
            "params": params,
            "t_m_init_c": 16.0,
            "t_out_c": -5.0,
            "horizon_steps": 12,
            "t_min_c": 20.0,
            "t_max_c": 25.0,
            "max_heat_w": 8000.0,
        }
    )
    assert cold["coasting_hours"] == 0.0
    assert cold["shed_kwh_th"] == 0.0
    assert cold["coasting_horizon_capped"] is False
    assert cold["preheat_kwh_th"] > 0.0

    # Time-series weather with small heater (preheat horizon-capped)
    seq_flex = quantify_thermal_flexibility(
        {
            "params": params,
            "t_m_init_c": 21.0,
            "t_out_c": [5.0, 4.0, 3.0, 2.0, 2.0, 3.0],
            "t_sup_c": [12.0] * 6,
            "phi_int_w": [300.0] * 6,
            "phi_sol_w": [0.0, 0.0, 200.0, 400.0, 200.0, 0.0],
            "comfort_category": "II",
            "max_heat_w": 2500.0,
            "max_cool_w": 2500.0,
        }
    )
    assert seq_flex["horizon_steps"] == 6
    assert seq_flex["preheat_horizon_capped"] is True
    assert seq_flex["preheat_kwh_th"] > 0.0


# ---------------------------------------------------------------------------
# 6. Unified orchestrator test
# ---------------------------------------------------------------------------
def test_evaluate_building_thermal_flex_orchestrator() -> None:
    """Unified orchestrator builds params, runs baseline, and quantifies flexibility."""
    t_out, phi_sol, phi_int = _synthetic_annual_weather(48)
    receipt = evaluate_building_thermal_flex(
        {
            "building": _sample_building("heavy"),
            "simulation": {
                "t_m_init_c": 21.5,
                "t_out_c": t_out,
                "phi_sol_w": phi_sol,
                "phi_int_w": phi_int,
                "mode": "setpoint_control",
                "t_heat_set_c": 21.0,
                "t_cool_set_c": 25.0,
                "max_heat_w": 7000.0,
                "max_cool_w": 5000.0,
            },
            "flexibility": {
                "t_min_c": 19.5,
                "t_max_c": 25.5,
                "horizon_steps": 24,
                "t_out_c": 3.0,
            },
        }
    )

    assert receipt["parameters"]["construction_class"] == "heavy"
    assert receipt["baseline_simulation"]["energy_balance_reconciled"] is True
    assert receipt["thermal_flexibility"]["preheat_kwh_th"] > 0.0
    assert receipt["thermal_flexibility"]["coasting_hours"] > 0.0
    summary = receipt["summary"]
    assert summary["energy_balance_reconciled"] is True
    assert summary["preheat_kwh_th"] == receipt["thermal_flexibility"]["preheat_kwh_th"]
    assert summary["coasting_hours"] == receipt["thermal_flexibility"]["coasting_hours"]
    assert (
        summary["baseline_heating_kwh_th"]
        == receipt["baseline_simulation"]["heating_kwh_th"]
    )

    # Also works when flexibility block is omitted entirely (inherits simulation weather/limits)
    receipt_default = evaluate_building_thermal_flex(
        {
            "building": _sample_building("medium"),
            "simulation": {
                "t_m_init_c": 21.5,
                "t_out_c": [5.0] * 12,
                "t_sup_c": [12.0] * 12,
                "phi_int_w": 250.0,
                "mode": "setpoint_control",
                "t_heat_set_c": 21.0,
                "t_cool_set_c": 25.0,
                "max_heat_w": 6000.0,
            },
        }
    )
    assert receipt_default["thermal_flexibility"]["horizon_steps"] == 12
    assert receipt_default["summary"]["energy_balance_reconciled"] is True


def test_evaluate_building_thermal_flex_respects_flexibility_comfort_category() -> None:
    """flexibility.comfort_category takes precedence over baseline simulation bounds."""
    # Case 1: Baseline uses [20.0, 26.0] while flexibility requests EN 16798-1 Category I
    receipt_from_default_band = evaluate_building_thermal_flex(
        {
            "building": _sample_building("medium"),
            "simulation": {
                "t_m_init_c": 22.0,
                "t_out_c": [4.0] * 12,
                "mode": "setpoint_control",
                "t_heat_set_c": 20.0,
                "t_cool_set_c": 26.0,
                "max_heat_w": 6000.0,
            },
            "flexibility": {
                "comfort_category": "I",
                "horizon_steps": 12,
                "t_out_c": 4.0,
            },
        }
    )
    assert receipt_from_default_band["baseline_simulation"]["comfort_min_c"] == 20.0
    assert receipt_from_default_band["baseline_simulation"]["comfort_max_c"] == 26.0
    assert receipt_from_default_band["thermal_flexibility"]["t_min_c"] == 21.0
    assert receipt_from_default_band["thermal_flexibility"]["t_max_c"] == 25.5

    # Case 2: Baseline uses Category III [18.0, 27.0] while flexibility requests Category I
    receipt_from_cat3 = evaluate_building_thermal_flex(
        {
            "building": _sample_building("medium"),
            "simulation": {
                "t_m_init_c": 22.0,
                "t_out_c": [4.0] * 12,
                "mode": "setpoint_control",
                "comfort_category": "III",
                "t_heat_set_c": 18.0,
                "t_cool_set_c": 27.0,
                "max_heat_w": 6000.0,
            },
            "flexibility": {
                "comfort_category": "I",
                "horizon_steps": 12,
                "t_out_c": 4.0,
            },
        }
    )
    assert receipt_from_cat3["baseline_simulation"]["comfort_min_c"] == 18.0
    assert receipt_from_cat3["baseline_simulation"]["comfort_max_c"] == 27.0
    assert receipt_from_cat3["thermal_flexibility"]["t_min_c"] == 21.0
    assert receipt_from_cat3["thermal_flexibility"]["t_max_c"] == 25.5

    # Case 3: Explicit t_max_c still overrides comfort_category upper bound cleanly
    receipt_partial_override = evaluate_building_thermal_flex(
        {
            "building": _sample_building("medium"),
            "simulation": {
                "t_m_init_c": 22.0,
                "t_out_c": [4.0] * 12,
                "mode": "setpoint_control",
                "t_heat_set_c": 20.0,
                "t_cool_set_c": 26.0,
                "max_heat_w": 6000.0,
            },
            "flexibility": {
                "comfort_category": "I",
                "t_max_c": 24.5,
                "horizon_steps": 12,
                "t_out_c": 4.0,
            },
        }
    )
    assert receipt_partial_override["thermal_flexibility"]["t_min_c"] == 21.0
    assert receipt_partial_override["thermal_flexibility"]["t_max_c"] == 24.5


# ---------------------------------------------------------------------------
# 7. Validation & error-handling edge cases
# ---------------------------------------------------------------------------
def test_validation_rejects_inverted_bounds_and_malformed_inputs() -> None:
    """Strict validation across simulate_thermal_envelope & quantify_thermal_flexibility."""
    params = build_5r1c_parameters(_sample_building("medium"))

    # Inverted comfort bounds
    with pytest.raises(ValueError, match="Inverted comfort bounds"):
        simulate_thermal_envelope(
            {
                "params": params,
                "t_m_init_c": 20.0,
                "t_out_c": [5.0, 5.0],
                "mode": "free_float",
                "comfort_min_c": 25.0,
                "comfort_max_c": 20.0,
            }
        )

    with pytest.raises(ValueError, match="Inverted comfort bounds"):
        quantify_thermal_flexibility(
            {
                "params": params,
                "t_m_init_c": 21.0,
                "t_out_c": 5.0,
                "t_min_c": 24.0,
                "t_max_c": 20.0,
                "max_heat_w": 5000.0,
            }
        )

    # Inverted setpoint bounds
    with pytest.raises(ValueError, match="Inverted setpoint bounds"):
        simulate_thermal_envelope(
            {
                "params": params,
                "t_m_init_c": 20.0,
                "t_out_c": [5.0, 5.0],
                "mode": "setpoint_control",
                "t_heat_set_c": 24.0,
                "t_cool_set_c": 21.0,
            }
        )

    # Inverted baseline setpoints in quantify_thermal_flexibility
    with pytest.raises(ValueError, match="Inverted baseline setpoints"):
        quantify_thermal_flexibility(
            {
                "params": params,
                "t_m_init_c": 21.0,
                "t_out_c": 5.0,
                "t_heat_set_c": 24.0,
                "t_cool_set_c": 21.0,
                "max_heat_w": 5000.0,
            }
        )

    # Invalid mode / control_node / comfort_category / include_series
    with pytest.raises(ValueError, match="mode"):
        simulate_thermal_envelope(
            {"params": params, "t_m_init_c": 20.0, "t_out_c": [5.0], "mode": "bad"}
        )
    with pytest.raises(ValueError, match="control_node"):
        simulate_thermal_envelope(
            {
                "params": params,
                "t_m_init_c": 20.0,
                "t_out_c": [5.0],
                "control_node": "mass",
            }
        )
    with pytest.raises(ValueError, match="comfort_category"):
        simulate_thermal_envelope(
            {
                "params": params,
                "t_m_init_c": 20.0,
                "t_out_c": [5.0],
                "comfort_category": "V",
            }
        )
    with pytest.raises(ValueError, match="include_series"):
        simulate_thermal_envelope(
            {
                "params": params,
                "t_m_init_c": 20.0,
                "t_out_c": [5.0],
                "include_series": 1,
            }
        )

    # Empty sequence, string sequence, mismatched lengths, NaN, bool
    with pytest.raises(ValueError, match="must not be empty"):
        simulate_thermal_envelope({"params": params, "t_m_init_c": 20.0, "t_out_c": []})
    with pytest.raises(ValueError, match="non-empty sequence"):
        simulate_thermal_envelope(
            {"params": params, "t_m_init_c": 20.0, "t_out_c": "123"}
        )
    with pytest.raises(ValueError, match="length"):
        simulate_thermal_envelope(
            {
                "params": params,
                "t_m_init_c": 20.0,
                "t_out_c": [5.0, 6.0],
                "phi_sol_w": [100.0],
            }
        )
    with pytest.raises(ValueError, match="finite"):
        simulate_thermal_envelope(
            {
                "params": params,
                "t_m_init_c": 20.0,
                "t_out_c": [5.0, float("nan")],
            }
        )
    with pytest.raises(ValueError, match="bools rejected"):
        step_5r1c_network(
            {
                "params": params,
                "t_m_prev_c": True,
                "t_out_c": 5.0,
            }
        )
    with pytest.raises(ValueError, match="phi_hc_w"):
        simulate_thermal_envelope(
            {
                "params": params,
                "t_m_init_c": 20.0,
                "t_out_c": [5.0],
                "mode": "explicit_dispatch",
            }
        )

    # Flexibility: missing t_out_c, mismatched horizon_steps, bad horizon_steps, non-positive max_heat_w
    with pytest.raises(ValueError, match="t_out_c"):
        quantify_thermal_flexibility(
            {"params": params, "t_m_init_c": 21.0, "max_heat_w": 5000.0}
        )
    with pytest.raises(ValueError, match="horizon_steps"):
        quantify_thermal_flexibility(
            {
                "params": params,
                "t_m_init_c": 21.0,
                "t_out_c": [5.0, 5.0],
                "horizon_steps": 5,
                "max_heat_w": 5000.0,
            }
        )
    with pytest.raises(ValueError, match="horizon_steps"):
        quantify_thermal_flexibility(
            {
                "params": params,
                "t_m_init_c": 21.0,
                "t_out_c": 5.0,
                "horizon_steps": 0,
                "max_heat_w": 5000.0,
            }
        )
    with pytest.raises(ValueError, match="horizon_steps"):
        quantify_thermal_flexibility(
            {
                "params": params,
                "t_m_init_c": 21.0,
                "t_out_c": 5.0,
                "horizon_steps": True,
                "max_heat_w": 5000.0,
            }
        )
    with pytest.raises(ValueError, match="max_heat_w"):
        quantify_thermal_flexibility(
            {
                "params": params,
                "t_m_init_c": 21.0,
                "t_out_c": 5.0,
                "max_heat_w": 0.0,
            }
        )
