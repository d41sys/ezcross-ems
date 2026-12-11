"""Comprehensive tests for IEEE Std 738-2012 / CIGRE TB 601 Dynamic Line Rating."""

from __future__ import annotations

import ast
import copy
import itertools
import math
import pathlib
import random
from collections.abc import Callable, Mapping
from typing import Any

import pytest
from scipy.integrate import solve_ivp  # type: ignore[import-untyped]

from app.services.calculations.dynamic_line_rating import (
    DEFAULT_CONDUCTOR_PRESET,
    calculate_dynamic_line_rating,
    calculate_emergency_rating,
    calculate_solar_heat_gain,
    calculate_steady_state_ampacity,
    calculate_steady_state_temperature,
    get_conductor_preset,
    list_conductor_presets,
    simulate_transient_conductor_temperature,
)

_MODULE_PATH = (
    pathlib.Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "dynamic_line_rating.py"
)


# ---------------------------------------------------------------------------
# 1. Purity & Preset Catalog Tests
# ---------------------------------------------------------------------------
def test_module_stdlib_purity_and_no_bare_sum() -> None:
    """Module must import only approved stdlib modules and never call bare sum()."""
    source = _MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)
    allowed_imports = {"__future__", "math", "dataclasses", "collections.abc", "typing"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in allowed_imports, f"Disallowed import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module in allowed_imports, f"Disallowed import: {node.module}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                pytest.fail("Bare sum() call found; use math.fsum() exclusively")


def test_conductor_presets_catalog_and_isolation() -> None:
    """Built-in presets list cleanly and return isolated mutable copies."""
    names = list_conductor_presets()
    assert DEFAULT_CONDUCTOR_PRESET in names
    assert {
        "drake_795_acsr",
        "drake_795_acsr_new",
        "cardinal_954_acsr",
        "hawk_477_acsr",
    }.issubset(set(names))

    p1 = get_conductor_preset("drake_795_acsr")
    p1["diameter_m"] = 999.0
    p2 = get_conductor_preset("drake_795_acsr")
    assert p2["diameter_m"] == pytest.approx(0.02814)

    with pytest.raises(ValueError, match="Unknown conductor preset"):
        get_conductor_preset("nonexistent_acsr")


# ---------------------------------------------------------------------------
# 2. Published IEEE Std 738-2012 Drake 795 kcmil 26/7 ACSR Benchmarks
# ---------------------------------------------------------------------------
def test_ieee_738_2012_drake_worked_example_direct_qs() -> None:
    """Verify IEEE Std 738-2012 §4.6 weathered Drake 795 kcmil ACSR benchmark."""
    res = calculate_steady_state_ampacity(
        {
            "conductor": "drake_795_acsr",  # D=0.02814, eps=alpha=0.8, R25/R75
            "ambient_temp_c": 40.0,
            "wind_speed_m_per_s": 0.61,
            "wind_angle_deg": 90.0,
            "q_s_w_per_m": 22.45,
            "t_max_c": 100.0,
            "elevation_m": 0.0,
            "voltage_ll_kv": 110.0,
        }
    )

    # Exact IEEE 738 §4.5 film properties at T_film = 70 °C, H_e = 0 m
    assert res["t_film_c"] == pytest.approx(70.0, abs=1e-12)
    assert res["mu_f_kg_per_m_s"] == pytest.approx(2.042759e-5, rel=1e-5)
    assert res["rho_f_kg_per_m3"] == pytest.approx(1.02872, rel=1e-5)
    assert res["k_f_w_per_m_c"] == pytest.approx(0.0294523, rel=1e-5)
    assert res["k_angle"] == pytest.approx(1.0, abs=1e-12)
    assert res["reynolds_number"] == pytest.approx(864.44, rel=1e-4)

    # Convective, radiative, resistance terms
    assert res["q_cn_w_per_m"] == pytest.approx(42.416, rel=1e-3)
    assert res["q_c1_w_per_m"] == pytest.approx(82.083, rel=1e-3)
    assert res["q_c2_w_per_m"] == pytest.approx(77.034, rel=1e-3)
    assert res["q_c_w_per_m"] == pytest.approx(82.083, rel=1e-3)
    assert res["convection_regime"] == "forced_low_re"
    assert res["q_r_w_per_m"] == pytest.approx(39.105, rel=1e-3)
    assert res["r_tc_ohm_per_m"] == pytest.approx(9.3905e-5, rel=1e-9)

    # Published IEEE Std 738-2012 Drake ampacity: 1025 A (~1025.4 A)
    assert 1025.0 <= res["i_max_a"] <= 1028.0
    assert res["i_max_a"] == pytest.approx(1025.41, abs=0.1)
    assert res["s_max_mva"] == pytest.approx(
        math.sqrt(3.0) * 110.0 * res["i_circuit_a"] / 1000.0, rel=1e-12
    )
    assert res["solar_exceeds_cooling"] is False
    assert res["terminal_limited"] is False


def test_ieee_738_2012_drake_worked_example_solar_geometry() -> None:
    """Verify IEEE 738 §4.4.5 solar geometry (June 10, 11:00 AM, 30°N, E-W line)."""
    res = calculate_steady_state_ampacity(
        {
            "conductor": "drake_795_acsr",
            "ambient_temp_c": 40.0,
            "wind_speed_m_per_s": 0.61,
            "wind_angle_deg": 90.0,
            "t_max_c": 100.0,
            "solar_geometry": {
                "latitude_deg": 30.0,
                "day_of_year": 161,  # June 10
                "local_solar_time_h": 11.0,
                "line_azimuth_deg": 90.0,
                "atmosphere": "clear",
            },
        }
    )
    sg = res["solar_geometry_result"]
    assert sg["solar_altitude_deg"] == pytest.approx(74.89, abs=0.05)
    assert sg["q_s_irradiance_w_per_m2"] == pytest.approx(1027.27, abs=1.0)
    assert sg["q_s_w_per_m"] == pytest.approx(22.46, abs=0.1)
    assert 1025.0 <= res["i_max_a"] <= 1028.0

    # Also verify IEEE 738-2006 bright/new Drake (epsilon=alpha=0.5)
    res_new = calculate_steady_state_ampacity(
        {
            "conductor": "drake_795_acsr_new",
            "ambient_temp_c": 40.0,
            "wind_speed_m_per_s": 0.61,
            "wind_angle_deg": 90.0,
            "t_max_c": 100.0,
            "solar_geometry": {
                "latitude_deg": 30.0,
                "day_of_year": 161,
                "local_solar_time_h": 11.0,
                "line_azimuth_deg": 90.0,
                "atmosphere": "clear",
            },
        }
    )
    assert res_new["q_r_w_per_m"] == pytest.approx(24.441, rel=1e-3)
    assert res_new["q_s_w_per_m"] == pytest.approx(14.038, rel=1e-2)
    assert res_new["i_max_a"] == pytest.approx(992.41, abs=0.2)

    # Also verify epsilon=0.5 with direct q_s=22.45 satisfies exact heat balance
    res_direct_05 = calculate_steady_state_ampacity(
        {
            "conductor": "drake_795_acsr_new",
            "ambient_temp_c": 40.0,
            "wind_speed_m_per_s": 0.61,
            "wind_angle_deg": 90.0,
            "q_s_w_per_m": 22.45,
        }
    )
    joule = res_direct_05["i_max_a"] ** 2 * res_direct_05["r_tc_ohm_per_m"]
    assert joule + 22.45 == pytest.approx(
        res_direct_05["q_c_w_per_m"] + res_direct_05["q_r_w_per_m"], abs=1e-10
    )


def test_solar_geometry_night_and_industrial_atmosphere() -> None:
    """Nighttime yields zero solar gain; industrial atmosphere < clear atmosphere."""
    night = calculate_solar_heat_gain(
        {
            "latitude_deg": 52.0,
            "day_of_year": 15,
            "local_solar_time_h": 2.0,
            "line_azimuth_deg": 0.0,
        }
    )
    assert night["solar_altitude_deg"] < 0.0
    assert night["q_s_w_per_m"] == 0.0
    assert night["q_se_w_per_m2"] == 0.0

    clear = calculate_solar_heat_gain(
        {
            "latitude_deg": 45.0,
            "day_of_year": 172,
            "local_solar_time_h": 12.0,
            "atmosphere": "clear",
            "elevation_m": 1000.0,
        }
    )
    industrial = calculate_solar_heat_gain(
        {
            "latitude_deg": 45.0,
            "day_of_year": 172,
            "local_solar_time_h": 12.0,
            "atmosphere": "industrial",
            "elevation_m": 1000.0,
        }
    )
    assert clear["k_solar"] > 1.0
    assert clear["q_s_w_per_m"] > industrial["q_s_w_per_m"] > 0.0


def test_convection_regimes_terminal_cap_bundle_and_zero_ampacity() -> None:
    """Verify natural, low-Re, high-Re, bundle scaling, terminal cap, and 0 A floor."""
    # Natural convection at zero wind (independent of wind angle)
    nat_0 = calculate_steady_state_ampacity(
        {"wind_speed_m_per_s": 0.0, "wind_angle_deg": 0.0, "q_solar_w_per_m2": 500.0}
    )
    nat_90 = calculate_steady_state_ampacity(
        {"wind_speed_m_per_s": 0.0, "wind_angle_deg": 90.0, "q_solar_w_per_m2": 500.0}
    )
    assert nat_0["convection_regime"] == "natural"
    assert nat_0["q_c1_w_per_m"] == 0.0
    assert nat_0["q_c2_w_per_m"] == 0.0
    assert nat_0["i_max_a"] == pytest.approx(nat_90["i_max_a"], abs=1e-12)

    # High-Re forced convection
    high_re = calculate_steady_state_ampacity(
        {"wind_speed_m_per_s": 12.0, "wind_angle_deg": 90.0, "q_solar_w_per_m2": 0.0}
    )
    assert high_re["convection_regime"] == "forced_high_re"
    assert high_re["q_c_w_per_m"] == pytest.approx(high_re["q_c2_w_per_m"])

    # Bundle scaling + terminal equipment cap
    twin = calculate_steady_state_ampacity(
        {
            "wind_speed_m_per_s": 6.0,
            "ambient_temp_c": 10.0,
            "q_solar_w_per_m2": 0.0,
            "n_conductors_per_phase": 2,
            "i_terminal_limit_a": 2500.0,
        }
    )
    assert twin["i_thermal_circuit_a"] == pytest.approx(2.0 * twin["i_max_a"])
    assert twin["i_thermal_circuit_a"] > 2500.0
    assert twin["i_circuit_a"] == pytest.approx(2500.0)
    assert twin["terminal_limited"] is True

    # Solar exceeds cooling at T_max -> cleanly returns 0.0 A
    hot_solar = calculate_steady_state_ampacity(
        {
            "ambient_temp_c": 45.0,
            "t_max_c": 46.0,
            "wind_speed_m_per_s": 0.0,
            "q_solar_w_per_m2": 1200.0,
        }
    )
    assert hot_solar["i_max_a"] == 0.0
    assert hot_solar["s_max_mva"] == 0.0
    assert hot_solar["solar_exceeds_cooling"] is True

    # T_max <= T_ambient -> q_cn == 0.0 and i_max_a == 0.0
    above_limit = calculate_steady_state_ampacity(
        {"ambient_temp_c": 60.0, "t_max_c": 55.0, "wind_speed_m_per_s": 5.0}
    )
    assert above_limit["q_cn_w_per_m"] == 0.0
    assert above_limit["q_c_w_per_m"] == 0.0
    assert above_limit["convection_regime"] == "none"
    assert above_limit["i_max_a"] == 0.0
    assert above_limit["solar_exceeds_cooling"] is True


def test_inverse_steady_state_temperature_round_trip() -> None:
    """Verify exact inverse T_c(I_max(T_max)) == T_max within < 1e-8 °C."""
    cases = [
        {
            "ambient_temp_c": 40.0,
            "wind_speed_m_per_s": 0.61,
            "wind_angle_deg": 90.0,
            "q_s_w_per_m": 22.45,
            "t_max_c": 100.0,
        },
        {
            "ambient_temp_c": 15.0,
            "wind_speed_m_per_s": 0.0,
            "wind_angle_deg": 45.0,
            "q_solar_w_per_m2": 400.0,
            "t_max_c": 80.0,
        },
        {
            "ambient_temp_c": -10.0,
            "wind_speed_m_per_s": 14.0,
            "wind_angle_deg": 30.0,
            "q_solar_w_per_m2": 0.0,
            "t_max_c": 120.0,
        },
        {
            "ambient_temp_c": 25.0,
            "wind_speed_m_per_s": 3.5,
            "wind_angle_deg": 60.0,
            "q_solar_w_per_m2": 850.0,
            "t_max_c": 90.0,
            "elevation_m": 1500.0,
        },
    ]
    for case in cases:
        amp = calculate_steady_state_ampacity(case)
        inv = calculate_steady_state_temperature({**case, "current_a": amp["i_max_a"]})
        assert inv["t_conductor_c"] == pytest.approx(case["t_max_c"], abs=1e-8)
        assert abs(inv["heat_balance_residual_w_per_m"]) < 1e-8

    # Zero current + zero solar => exact ambient temperature
    zero_res = calculate_steady_state_temperature(
        {
            "current_a": 0.0,
            "ambient_temp_c": 22.5,
            "wind_speed_m_per_s": 2.0,
            "q_solar_w_per_m2": 0.0,
        }
    )
    assert zero_res["t_conductor_c"] == pytest.approx(22.5, abs=1e-12)
    assert zero_res["exceeds_t_max"] is False

    # Zero current + solar => warmer than ambient
    sun_only = calculate_steady_state_temperature(
        {
            "current_a": 0.0,
            "ambient_temp_c": 25.0,
            "wind_speed_m_per_s": 0.61,
            "q_solar_w_per_m2": 1000.0,
        }
    )
    assert sun_only["t_conductor_c"] > 25.0

    # High current exceeds t_max_c
    overloaded = calculate_steady_state_temperature(
        {
            "current_a": 1500.0,
            "ambient_temp_c": 40.0,
            "wind_speed_m_per_s": 0.61,
            "q_solar_w_per_m2": 1000.0,
            "t_max_c": 100.0,
        }
    )
    assert overloaded["exceeds_t_max"] is True
    assert overloaded["margin_to_t_max_c"] < 0.0


def test_monotonicity_laws() -> None:
    """Verify physical monotonicity of ampacity wrt wind, angle, temp, solar, elev."""
    base: dict[str, Any] = {
        "ambient_temp_c": 25.0,
        "wind_speed_m_per_s": 2.0,
        "wind_angle_deg": 45.0,
        "q_solar_w_per_m2": 500.0,
        "elevation_m": 0.0,
        "t_max_c": 100.0,
    }

    # Increasing wind speed -> strictly higher ampacity
    winds = [0.0, 0.5, 1.0, 3.0, 8.0, 15.0]
    amp_winds = [
        calculate_steady_state_ampacity({**base, "wind_speed_m_per_s": w})["i_max_a"]
        for w in winds
    ]
    assert all(a < b for a, b in itertools.pairwise(amp_winds))

    # Increasing wind angle 0° -> 90° -> strictly higher ampacity
    angles = [0.0, 15.0, 30.0, 45.0, 60.0, 90.0]
    amp_angles = [
        calculate_steady_state_ampacity({**base, "wind_angle_deg": a})["i_max_a"]
        for a in angles
    ]
    assert all(a < b for a, b in itertools.pairwise(amp_angles))

    # Increasing ambient temp -> strictly lower ampacity
    temps = [-10.0, 0.0, 15.0, 30.0, 45.0]
    amp_temps = [
        calculate_steady_state_ampacity({**base, "ambient_temp_c": t})["i_max_a"]
        for t in temps
    ]
    assert all(a > b for a, b in itertools.pairwise(amp_temps))

    # Increasing solar irradiance -> strictly lower ampacity
    solars = [0.0, 250.0, 500.0, 1000.0, 1300.0]
    amp_solars = [
        calculate_steady_state_ampacity({**base, "q_solar_w_per_m2": s})["i_max_a"]
        for s in solars
    ]
    assert all(a > b for a, b in itertools.pairwise(amp_solars))

    # Increasing elevation -> thinner air -> strictly lower ampacity
    elevs = [0.0, 500.0, 1500.0, 3000.0]
    amp_elevs = [
        calculate_steady_state_ampacity({**base, "elevation_m": e})["i_max_a"]
        for e in elevs
    ]
    assert all(a > b for a, b in itertools.pairwise(amp_elevs))


# ---------------------------------------------------------------------------
# 3. Transient Thermal ODE (vs scipy.integrate.solve_ivp) & STER
# ---------------------------------------------------------------------------
def _scipy_ieee738_rhs(
    t_c: float,
    *,
    current_a: float,
    t_a: float,
    v_w: float,
    phi_deg: float,
    q_s: float,
    spec: dict[str, Any],
) -> float:
    """Independent reference RHS for scipy.integrate.solve_ivp verification."""
    d = spec["diameter_m"]
    t_film = 0.5 * (t_c + t_a)
    mu_f = 1.458e-6 * ((t_film + 273.0) ** 1.5) / (t_film + 383.4)
    he = spec["elevation_m"]
    rho_f = (1.293 - 1.525e-4 * he + 6.379e-9 * he * he) / (1.0 + 0.00367 * t_film)
    k_f = 2.424e-2 + 7.477e-5 * t_film - 4.407e-9 * t_film * t_film
    phi = math.radians(phi_deg)
    k_angle = (
        1.194 - math.cos(phi) + 0.194 * math.cos(2 * phi) + 0.368 * math.sin(2 * phi)
    )
    dt = t_c - t_a
    abs_dt = abs(dt)
    if abs_dt == 0.0:
        q_c = 0.0
    else:
        q_cn = 3.645 * math.sqrt(rho_f) * (d**0.75) * (abs_dt**1.25)
        if v_w == 0.0:
            q_c_mag = q_cn
        else:
            re = d * rho_f * v_w / mu_f
            q_c1 = k_angle * (1.01 + 1.35 * (re**0.52)) * k_f * abs_dt
            q_c2 = k_angle * 0.754 * (re**0.6) * k_f * abs_dt
            q_c_mag = max(q_cn, q_c1, q_c2)
        q_c = q_c_mag if dt > 0.0 else -q_c_mag
    q_r = (
        17.8
        * d
        * spec["emissivity"]
        * (((t_c + 273.0) / 100.0) ** 4 - ((t_a + 273.0) / 100.0) ** 4)
    )
    r_tc = spec["r_low_ohm_per_m"] + (
        (spec["r_high_ohm_per_m"] - spec["r_low_ohm_per_m"])
        / (spec["t_high_c"] - spec["t_low_c"])
    ) * (t_c - spec["t_low_c"])
    return float(
        (current_a * current_a * r_tc + q_s - q_c - q_r) / spec["m_cp_j_per_m_k"]
    )


@pytest.mark.parametrize(
    ("initial_temp_c", "current_a", "v_w", "duration_s"),
    [
        (65.0, 1400.0, 0.61, 900.0),  # Heating overload
        (95.0, 400.0, 3.0, 1200.0),  # Post-fault cooling
        (20.0, 600.0, 1.5, 600.0),  # Sub-ambient start warming through T_a=35
    ],
)
def test_transient_rk4_matches_scipy_solve_ivp(
    initial_temp_c: float,
    current_a: float,
    v_w: float,
    duration_s: float,
) -> None:
    """RK4 transient solver must match scipy DOP853 ODE solver to < 1e-6 °C."""
    spec = get_conductor_preset("drake_795_acsr")
    t_a = 35.0
    phi_deg = 75.0
    q_s = 20.0

    rk4 = simulate_transient_conductor_temperature(
        {
            "conductor": spec,
            "initial_temp_c": initial_temp_c,
            "current_a": current_a,
            "duration_s": duration_s,
            "dt_s": 1.0,
            "ambient_temp_c": t_a,
            "wind_speed_m_per_s": v_w,
            "wind_angle_deg": phi_deg,
            "q_s_w_per_m": q_s,
            "record_interval_s": 150.0,
        }
    )

    ref = solve_ivp(
        lambda _t, y: [
            _scipy_ieee738_rhs(
                float(y[0]),
                current_a=current_a,
                t_a=t_a,
                v_w=v_w,
                phi_deg=phi_deg,
                q_s=q_s,
                spec=spec,
            )
        ],
        (0.0, duration_s),
        [initial_temp_c],
        t_eval=rk4["time_s"],
        method="DOP853",
        rtol=1e-11,
        atol=1e-13,
    )
    assert ref.success
    for t_sim, t_ref in zip(rk4["temperature_c"], ref.y[0], strict=True):
        assert t_sim == pytest.approx(float(t_ref), abs=1e-6)


def test_transient_partial_step_pre_contingency_and_time_to_limit() -> None:
    """Verify partial final step, pre-contingency weather, and time_to_limit_s."""
    # Equilibrium invariance: starting at steady-state temp stays constant
    eq_temp = calculate_steady_state_temperature(
        {
            "current_a": 800.0,
            "ambient_temp_c": 30.0,
            "wind_speed_m_per_s": 1.0,
            "q_solar_w_per_m2": 600.0,
        }
    )["t_conductor_c"]
    eq_sim = simulate_transient_conductor_temperature(
        {
            "pre_contingency_current_a": 800.0,
            "current_a": 800.0,
            "duration_s": 300.35,  # non-integer multiple of dt_s=0.5
            "dt_s": 0.5,
            "ambient_temp_c": 30.0,
            "wind_speed_m_per_s": 1.0,
            "q_solar_w_per_m2": 600.0,
        }
    )
    assert eq_sim["initial_temp_c"] == pytest.approx(eq_temp, abs=1e-9)
    assert eq_sim["final_temp_c"] == pytest.approx(eq_temp, abs=1e-9)
    assert eq_sim["time_s"][-1] == pytest.approx(300.35, abs=1e-12)
    assert eq_sim["compliant"] is True
    assert eq_sim["time_to_limit_s"] is None

    # Heavy overload with custom pre_contingency_weather crosses t_limit_c
    ovl = simulate_transient_conductor_temperature(
        {
            "pre_contingency_current_a": 700.0,
            "pre_contingency_weather": {
                "ambient_temp_c": 25.0,
                "wind_speed_m_per_s": 2.0,
                "q_solar_w_per_m2": 500.0,
            },
            "current_a": 1600.0,
            "duration_s": 900.0,
            "dt_s": 1.0,
            "ambient_temp_c": 40.0,
            "wind_speed_m_per_s": 0.61,
            "q_solar_w_per_m2": 1000.0,
            "t_limit_c": 100.0,
        }
    )
    assert ovl["compliant"] is False
    assert ovl["time_to_limit_s"] is not None
    assert 0.0 < ovl["time_to_limit_s"] < 900.0

    # Already above limit at t=0 -> time_to_limit_s == 0.0
    hot_start = simulate_transient_conductor_temperature(
        {
            "initial_temp_c": 105.0,
            "current_a": 500.0,
            "duration_s": 60.0,
            "t_limit_c": 100.0,
            "ambient_temp_c": 30.0,
            "wind_speed_m_per_s": 1.0,
        }
    )
    assert hot_start["compliant"] is False
    assert hot_start["time_to_limit_s"] == 0.0


def test_short_term_emergency_rating_ster_accuracy_and_monotonicity() -> None:
    """Verify STER solves T_c(duration) == T_emerg_max within < 1e-6 °C."""
    common: dict[str, Any] = {
        "conductor": "drake_795_acsr",
        "pre_contingency_current_a": 750.0,
        "ambient_temp_c": 35.0,
        "wind_speed_m_per_s": 0.61,
        "wind_angle_deg": 90.0,
        "q_solar_w_per_m2": 900.0,
        "t_emerg_max_c": 115.0,
        "dt_s": 1.0,
    }
    ster_15 = calculate_emergency_rating({**common, "duration_s": 900.0})
    ster_30 = calculate_emergency_rating({**common, "duration_s": 1800.0})

    # Exact target compliance
    assert ster_15["temp_error_c"] < 1e-6
    assert ster_30["temp_error_c"] < 1e-6
    assert ster_15["final_temp_c"] == pytest.approx(115.0, abs=1e-6)
    assert ster_30["final_temp_c"] == pytest.approx(115.0, abs=1e-6)

    # Shorter emergency duration allows strictly higher overload current
    assert (
        ster_15["i_emerg_a"]
        > ster_30["i_emerg_a"]
        > ster_30["i_steady_state_at_emerg_temp_a"]
    )
    assert ster_15["emergency_uplift_ratio"] > 1.0

    # Independent re-simulation confirms compliance
    verify = simulate_transient_conductor_temperature(
        {
            **common,
            "current_a": ster_15["i_emerg_a"],
            "duration_s": 900.0,
            "t_limit_c": 115.0,
        }
    )
    assert verify["final_temp_c"] == pytest.approx(115.0, abs=1e-6)
    assert verify["peak_temp_c"] <= 115.0 + 1e-6
    assert verify["compliant"] is True

    # Lower pre-contingency loading gives strictly higher STER
    ster_cool_pre = calculate_emergency_rating(
        {**common, "pre_contingency_current_a": 300.0, "duration_s": 900.0}
    )
    assert ster_cool_pre["i_emerg_a"] > ster_15["i_emerg_a"]


def test_emergency_rating_edge_cases_and_terminal_limit() -> None:
    """Verify STER when already above/at ceiling, solar-limited, or terminal-capped."""
    # Already above t_emerg_max_c
    above = calculate_emergency_rating(
        {
            "initial_temp_c": 120.0,
            "t_emerg_max_c": 110.0,
            "duration_s": 900.0,
            "ambient_temp_c": 35.0,
            "wind_speed_m_per_s": 1.0,
        }
    )
    assert above["already_exceeds_limit"] is True
    assert above["i_emerg_a"] == 0.0

    # Starting exactly at t_emerg_max_c -> steady-state ampacity at t_emerg_max_c
    at_lim = calculate_emergency_rating(
        {
            "initial_temp_c": 110.0,
            "t_emerg_max_c": 110.0,
            "duration_s": 900.0,
            "ambient_temp_c": 35.0,
            "wind_speed_m_per_s": 1.0,
            "q_solar_w_per_m2": 800.0,
        }
    )
    assert at_lim["already_exceeds_limit"] is False
    assert at_lim["i_emerg_a"] == pytest.approx(
        at_lim["i_steady_state_at_emerg_temp_a"]
    )
    assert at_lim["temp_error_c"] < 1e-6

    # Extreme ambient + solar pushes T_c >= t_emerg_max even at I=0
    solar_lim = calculate_emergency_rating(
        {
            "initial_temp_c": 44.0,
            "t_emerg_max_c": 45.0,
            "duration_s": 900.0,
            "ambient_temp_c": 48.0,
            "wind_speed_m_per_s": 1.0,
            "q_solar_w_per_m2": 1000.0,
        }
    )
    assert solar_lim["solar_exceeds_limit"] is True
    assert solar_lim["i_emerg_a"] == 0.0

    # Terminal equipment cap binds emergency rating
    capped = calculate_emergency_rating(
        {
            "initial_temp_c": 50.0,
            "t_emerg_max_c": 120.0,
            "duration_s": 900.0,
            "ambient_temp_c": 20.0,
            "wind_speed_m_per_s": 3.0,
            "q_solar_w_per_m2": 200.0,
            "i_terminal_limit_a": 1200.0,
        }
    )
    assert capped["i_emerg_thermal_circuit_a"] > 1200.0
    assert capped["i_emerg_circuit_a"] == pytest.approx(1200.0)
    assert capped["terminal_limited"] is True


# ---------------------------------------------------------------------------
# 4. Probabilistic DLR, Safety Warnings, 8,760h & 35,040-Step Corridors
# ---------------------------------------------------------------------------
def _make_synthetic_corridor(
    n_steps: int,
    timestep_hours: float,
    *,
    include_hot_calm_spike: bool = True,
) -> dict[str, Any]:
    """Build deterministic European wind+PV corridor weather and generation series."""
    amb: list[float] = []
    wind: list[float] = []
    angle: list[float] = []
    solar: list[float] = []
    gen: list[float] = []
    price: list[float] = []
    co2: list[float] = []

    for i in range(n_steps):
        hour = i * timestep_hours
        day_phase = 2.0 * math.pi * (hour % 24.0) / 24.0
        year_phase = 2.0 * math.pi * hour / 8760.0

        t_a = 12.0 + 10.0 * math.sin(year_phase - 1.2) + 5.0 * math.sin(day_phase - 2.0)
        v_w = max(0.3, 4.5 + 3.0 * math.cos(year_phase) + 2.5 * math.sin(hour * 0.13))
        phi = 30.0 + 60.0 * abs(math.sin(hour * 0.07))
        q_sol = max(
            0.0,
            850.0
            * math.sin(day_phase - 1.5)
            * (0.7 + 0.3 * math.sin(year_phase - 1.0)),
        )

        # Wind+PV corridor generation peaks when wind is high (correlated cooling!)
        p_wind = 190.0 * min(1.0, (v_w / 7.5) ** 2)
        p_pv = 70.0 * (q_sol / 850.0)
        p_gen = p_wind + p_pv

        # Market price & marginal CO2 intensity
        p_eur = 65.0 + 25.0 * math.sin(day_phase) - 10.0 * (v_w / 10.0)
        c_kg = 320.0 + 80.0 * math.cos(year_phase)

        amb.append(t_a)
        wind.append(v_w)
        angle.append(phi)
        solar.append(q_sol)
        gen.append(p_gen)
        price.append(p_eur)
        co2.append(c_kg)

    if include_hot_calm_spike and n_steps >= 10:
        # Inject extreme summer heatwave calm steps where I_dlr < I_slr!
        for j in range(min(8, n_steps)):
            amb[j] = 44.0
            wind[j] = 0.2
            angle[j] = 15.0
            solar[j] = 1050.0
            gen[j] = 180.0

    return {
        "conductor": "drake_795_acsr",
        "voltage_ll_kv": 110.0,
        "timestep_hours": timestep_hours,
        "ambient_temp_c": amb,
        "wind_speed_m_per_s": wind,
        "wind_angle_deg": angle,
        "q_solar_w_per_m2": solar,
        "generation_mw": gen,
        "electricity_price_eur_per_mwh": price,
        "co2_intensity_kg_per_mwh": co2,
    }


def test_dlr_8760h_corridor_congestion_relief_and_conservation() -> None:
    """Verify 8,760h hourly corridor DLR vs SLR savings, safety warnings, and conservation."""
    payload = _make_synthetic_corridor(8760, 1.0, include_hot_calm_spike=True)
    payload.update(
        {
            "wind_speed_derate_factor": 0.85,
            "ambient_temp_margin_c": 2.0,
            "solar_margin_factor": 1.05,
            "rating_confidence_factor": 0.95,
            "i_terminal_limit_a": 1600.0,
        }
    )

    res = calculate_dynamic_line_rating(payload)
    assert res["n_steps"] == 8760
    assert res["total_hours"] == pytest.approx(8760.0)

    # Exact math.fsum energy conservation (< 1e-9 MWh)
    assert res["slr_conservation_error_mwh"] < 1e-9
    assert res["dlr_conservation_error_mwh"] < 1e-9

    # Substantial curtailment relief, cost savings, and CO2 avoided
    assert res["slr_curtailed_mwh"] > 0.0
    assert res["curtailment_avoided_mwh"] > 0.0
    assert res["curtailment_avoided_pct"] > 50.0
    assert res["redispatch_cost_saved_eur"] > 0.0
    assert res["co2_avoided_tco2"] > 0.0
    assert res["dlr_exported_mwh"] > res["slr_exported_mwh"]

    # Terminal equipment limit strictly respected at every hour
    ts = res["timeseries"]
    assert max(ts["i_dlr_circuit_a"]) <= 1600.0 + 1e-12
    assert res["steps_terminal_limited"] > 0

    # Critical safety warning triggered for hot/calm hours where I_dlr < I_slr
    assert res["steps_dlr_below_slr"] >= 8
    assert res["hours_dlr_below_slr"] == pytest.approx(res["steps_dlr_below_slr"] * 1.0)
    assert any("CRITICAL_SLR_THERMAL_RISK" in w for w in res["safety_warnings"])

    # Uplift ratio quantile ordering
    u = res["dlr_uplift_ratio"]
    assert u["min"] <= u["p10"] <= u["median"] <= u["p90"] <= u["max"]
    assert u["min"] < 1.0
    assert u["mean"] > 1.1


def test_dlr_35040_step_15min_mtu_zero_drift_conservation() -> None:
    """Verify 35,040-step (15-min MTU) corridor run with exact conservation (< 1e-9 MWh)."""
    payload = _make_synthetic_corridor(35040, 0.25, include_hot_calm_spike=False)
    payload["include_timeseries"] = False
    payload["wind_speed_derate_factor"] = 0.90
    payload["ambient_temp_margin_c"] = 1.5

    res = calculate_dynamic_line_rating(payload)
    assert res["n_steps"] == 35040
    assert res["total_hours"] == pytest.approx(8760.0)
    assert "timeseries" not in res
    assert res["slr_conservation_error_mwh"] < 1e-9
    assert res["dlr_conservation_error_mwh"] < 1e-9
    assert res["curtailment_avoided_mwh"] > 0.0
    assert res["co2_avoided_tco2"] > 0.0


def test_dlr_conservative_margins_and_slr_options() -> None:
    """Conservative margins monotonically tighten DLR; custom SLR options work."""
    base = _make_synthetic_corridor(48, 1.0, include_hot_calm_spike=False)
    r_unmargined = calculate_dynamic_line_rating(base)
    r_wind = calculate_dynamic_line_rating({**base, "wind_speed_derate_factor": 0.8})
    r_temp = calculate_dynamic_line_rating({**base, "ambient_temp_margin_c": 3.0})
    r_solar = calculate_dynamic_line_rating({**base, "solar_margin_factor": 1.2})
    r_conf = calculate_dynamic_line_rating({**base, "rating_confidence_factor": 0.9})

    for tighter in (r_wind, r_temp, r_solar, r_conf):
        assert (
            tighter["dlr_uplift_ratio"]["mean"]
            < r_unmargined["dlr_uplift_ratio"]["mean"]
        )

    # Explicit i_slr_a override & scalar weather/price/co2 + zero curtailment
    r_zero_curt = calculate_dynamic_line_rating(
        {
            "ambient_temp_c": [10.0, 12.0, 15.0],
            "wind_speed_m_per_s": [5.0, 6.0, 4.0],
            "wind_angle_deg": 90.0,
            "q_solar_w_per_m2": 100.0,
            "generation_mw": [10.0, 15.0, 20.0],
            "electricity_price_eur_per_mwh": -15.0,  # negative price allowed
            "co2_intensity_kg_per_mwh": 250.0,
            "i_slr_a": 950.0,
        }
    )
    assert r_zero_curt["slr_curtailed_mwh"] == 0.0
    assert r_zero_curt["curtailment_avoided_pct"] == 0.0
    assert r_zero_curt["safety_warnings"] == []

    # Custom slr_weather + extreme heat triggering ZERO_THERMAL_AMPACITY warning
    r_extreme = calculate_dynamic_line_rating(
        {
            "ambient_temp_c": [100.0],
            "wind_speed_m_per_s": [0.0],
            "generation_mw": [50.0],
            "slr_weather": {
                "ambient_temp_c": 35.0,
                "wind_speed_m_per_s": 0.61,
                "q_solar_w_per_m2": 900.0,
            },
            "t_max_c": 90.0,
        }
    )
    assert r_extreme["steps_solar_exceeds_cooling"] == 1
    assert any("ZERO_THERMAL_AMPACITY" in w for w in r_extreme["safety_warnings"])
    assert any("CRITICAL_SLR_THERMAL_RISK" in w for w in r_extreme["safety_warnings"])


# ---------------------------------------------------------------------------
# 5. 220+ Randomized Fuzz Trials
# ---------------------------------------------------------------------------
def test_randomized_fuzz_240_trials_invariants() -> None:
    """Run 240 seeded fuzz trials checking IEEE 738 heat balance & round-trip invariants."""
    rng = random.Random(266)
    for _ in range(240):
        diameter = rng.uniform(0.010, 0.045)
        r_low = rng.uniform(3.0e-5, 3.0e-4)
        r_high = r_low * rng.uniform(1.05, 1.35)
        t_low = rng.uniform(15.0, 30.0)
        t_high = t_low + rng.uniform(30.0, 60.0)
        eps = rng.uniform(0.2, 1.0)
        alpha = rng.uniform(0.2, 1.0)
        t_a = rng.uniform(-30.0, 45.0)
        t_max = rng.uniform(max(t_a + 5.0, 50.0), 150.0)
        v_w = 0.0 if rng.random() < 0.15 else rng.uniform(0.05, 25.0)
        phi = rng.uniform(0.0, 90.0)
        q_sol = rng.uniform(0.0, 1200.0)
        elev = rng.uniform(-100.0, 3500.0)
        v_kv = rng.choice([66.0, 110.0, 150.0, 220.0, 380.0])

        conductor = {
            "diameter_m": diameter,
            "r_low_ohm_per_m": r_low,
            "r_high_ohm_per_m": r_high,
            "t_low_c": t_low,
            "t_high_c": t_high,
            "emissivity": eps,
            "absorptivity": alpha,
            "m_cp_j_per_m_k": rng.uniform(400.0, 2500.0),
            "t_max_c": t_max,
            "elevation_m": elev,
            "voltage_ll_kv": v_kv,
        }
        req = {
            "conductor": conductor,
            "ambient_temp_c": t_a,
            "wind_speed_m_per_s": v_w,
            "wind_angle_deg": phi,
            "q_solar_w_per_m2": q_sol,
        }
        amp = calculate_steady_state_ampacity(req)
        assert math.isfinite(amp["i_max_a"]) and amp["i_max_a"] >= 0.0
        assert math.isfinite(amp["s_max_mva"]) and amp["s_max_mva"] >= 0.0
        assert amp["q_c_w_per_m"] >= amp["q_cn_w_per_m"] - 1e-12
        assert amp["q_c_w_per_m"] >= amp["q_c1_w_per_m"] - 1e-12
        assert amp["q_c_w_per_m"] >= amp["q_c2_w_per_m"] - 1e-12

        if amp["i_max_a"] > 0.0:
            # Heat balance identity
            joule = amp["i_max_a"] ** 2 * amp["r_tc_ohm_per_m"]
            assert joule + amp["q_s_w_per_m"] == pytest.approx(
                amp["q_c_w_per_m"] + amp["q_r_w_per_m"], abs=1e-8
            )
            # Exact inverse round-trip
            inv = calculate_steady_state_temperature(
                {**req, "current_a": amp["i_max_a"]}
            )
            assert inv["t_conductor_c"] == pytest.approx(t_max, abs=1e-7)
            assert abs(inv["heat_balance_residual_w_per_m"]) < 1e-7


# ---------------------------------------------------------------------------
# 6. Caller Immutability & Exhaustive Input Validation
# ---------------------------------------------------------------------------
def test_caller_immutability_across_all_public_apis() -> None:
    """No public API function may mutate caller-owned dicts or lists."""
    solar_in = {
        "latitude_deg": 30.0,
        "day_of_year": 161,
        "local_solar_time_h": 11.0,
        "line_azimuth_deg": 90.0,
    }
    amp_in = {
        "conductor": {"preset": "drake_795_acsr", "t_max_c": 100.0},
        "ambient_temp_c": 35.0,
        "wind_speed_m_per_s": 1.2,
        "solar_geometry": copy.deepcopy(solar_in),
    }
    temp_in = {**copy.deepcopy(amp_in), "current_a": 900.0}
    trans_in = {
        "conductor": {"preset": "drake_795_acsr"},
        "initial_temp_c": 60.0,
        "current_a": 1100.0,
        "duration_s": 120.0,
        "ambient_temp_c": 30.0,
        "wind_speed_m_per_s": 1.0,
    }
    ster_in = {
        "conductor": {"preset": "drake_795_acsr"},
        "pre_contingency_current_a": 700.0,
        "duration_s": 300.0,
        "t_emerg_max_c": 115.0,
        "ambient_temp_c": 30.0,
        "wind_speed_m_per_s": 1.0,
    }
    dlr_in = _make_synthetic_corridor(24, 1.0, include_hot_calm_spike=True)

    snapshots: list[
        tuple[Callable[[Mapping[str, Any]], dict[str, Any]], dict[str, Any]]
    ] = [
        (calculate_solar_heat_gain, solar_in),
        (calculate_steady_state_ampacity, amp_in),
        (calculate_steady_state_temperature, temp_in),
        (simulate_transient_conductor_temperature, trans_in),
        (calculate_emergency_rating, ster_in),
        (calculate_dynamic_line_rating, dlr_in),
    ]
    for fn, payload in snapshots:
        before = copy.deepcopy(payload)
        fn(payload)
        assert payload == before


@pytest.mark.parametrize(
    "bad_num", [math.nan, math.inf, -math.inf, True, False, "10.0"]
)
def test_validation_rejects_nan_inf_bool_and_non_numeric(bad_num: Any) -> None:
    """All numeric fields must reject NaN, ±Inf, bool, and non-numeric values."""
    with pytest.raises(ValueError):
        calculate_steady_state_ampacity({"ambient_temp_c": bad_num})
    with pytest.raises(ValueError):
        calculate_steady_state_ampacity({"wind_speed_m_per_s": bad_num})
    with pytest.raises(ValueError):
        calculate_steady_state_temperature({"current_a": bad_num})
    with pytest.raises(ValueError):
        calculate_dynamic_line_rating(
            {
                "ambient_temp_c": [bad_num],
                "wind_speed_m_per_s": [1.0],
                "generation_mw": [10.0],
            }
        )


def test_exhaustive_range_and_contract_validation() -> None:
    """Verify domain bounds and mutually exclusive contract guards."""
    invalid_amp_cases: list[dict[str, Any]] = [
        {"conductor": 123},
        {"conductor": {"preset": 42}},
        {"conductor": {"diameter_m": 0.0}},
        {"conductor": {"diameter_m": -0.02}},
        {"conductor": {"r_low_ohm_per_m": 0.0}},
        {"conductor": {"t_low_c": 75.0, "t_high_c": 25.0}},
        {"conductor": {"r_low_ohm_per_m": 9e-5, "r_high_ohm_per_m": 7e-5}},
        {"conductor": {"emissivity": -0.01}},
        {"conductor": {"emissivity": 1.01}},
        {"conductor": {"absorptivity": -0.1}},
        {"conductor": {"absorptivity": 1.2}},
        {"conductor": {"m_cp_j_per_m_k": 0.0}},
        {"conductor": {"elevation_m": -600.0}},
        {"conductor": {"elevation_m": 7000.0}},
        {"conductor": {"voltage_ll_kv": 0.0}},
        {"conductor": {"n_conductors_per_phase": True}},
        {"conductor": {"n_conductors_per_phase": 0}},
        {"wind_speed_m_per_s": -0.1},
        {"wind_angle_deg": -1.0},
        {"wind_angle_deg": 91.0},
        {"q_solar_w_per_m2": -5.0},
        {"q_s_w_per_m": -1.0},
        {"q_solar_w_per_m2": 500.0, "q_s_w_per_m": 10.0},
        {"i_terminal_limit_a": 0.0},
        # Resistance extrapolating <= 0 at extreme low temperature
        {
            "conductor": {
                "r_low_ohm_per_m": 1e-5,
                "r_high_ohm_per_m": 1e-4,
                "t_low_c": 25.0,
                "t_high_c": 75.0,
                "t_max_c": -50.0,
            }
        },
    ]
    for bad in invalid_amp_cases:
        with pytest.raises(ValueError):
            calculate_steady_state_ampacity(bad)

    # Non-mapping params
    with pytest.raises(ValueError):
        calculate_steady_state_ampacity("not-a-dict")  # type: ignore[arg-type]

    # Solar geometry validation
    with pytest.raises(ValueError):
        calculate_solar_heat_gain(
            {"latitude_deg": 95.0, "day_of_year": 100, "local_solar_time_h": 12.0}
        )
    with pytest.raises(ValueError):
        calculate_solar_heat_gain(
            {"latitude_deg": 30.0, "day_of_year": 0, "local_solar_time_h": 12.0}
        )
    with pytest.raises(ValueError):
        calculate_solar_heat_gain(
            {
                "latitude_deg": 30.0,
                "day_of_year": 100,
                "local_solar_time_h": 12.0,
                "atmosphere": "foggy",
            }
        )

    # Transient & STER validation
    with pytest.raises(ValueError):
        simulate_transient_conductor_temperature(
            {"current_a": 500.0, "duration_s": 60.0}
        )
    with pytest.raises(ValueError):
        simulate_transient_conductor_temperature(
            {
                "initial_temp_c": 50.0,
                "pre_contingency_current_a": 500.0,
                "current_a": 600.0,
                "duration_s": 60.0,
            }
        )
    with pytest.raises(ValueError):
        simulate_transient_conductor_temperature(
            {
                "initial_temp_c": 50.0,
                "current_a": 600.0,
                "duration_s": 60.0,
                "dt_s": 2.0,
            }
        )
    with pytest.raises(ValueError):
        simulate_transient_conductor_temperature(
            {
                "initial_temp_c": 50.0,
                "current_a": 600.0,
                "duration_s": 60.0,
                "dt_s": 1.0,
                "record_interval_s": 0.5,
            }
        )
    with pytest.raises(ValueError):
        calculate_steady_state_temperature(
            {"current_a": 1.0e7, "ambient_temp_c": 40.0, "wind_speed_m_per_s": 0.0}
        )

    # DLR series validation
    bad_dlr_cases: list[dict[str, Any]] = [
        {"ambient_temp_c": [], "wind_speed_m_per_s": [], "generation_mw": []},
        {"ambient_temp_c": "123", "wind_speed_m_per_s": [1.0], "generation_mw": [1.0]},
        {
            "ambient_temp_c": [20.0, 21.0],
            "wind_speed_m_per_s": [1.0],
            "generation_mw": [1.0, 2.0],
        },
        {
            "ambient_temp_c": [20.0],
            "wind_speed_m_per_s": [1.0],
            "generation_mw": [-5.0],
        },
        {
            "ambient_temp_c": [20.0],
            "wind_speed_m_per_s": [1.0],
            "generation_mw": [5.0],
            "wind_angle_deg": True,
        },
        {
            "ambient_temp_c": [20.0],
            "wind_speed_m_per_s": [1.0],
            "generation_mw": [5.0],
            "wind_speed_derate_factor": 0.0,
        },
        {
            "ambient_temp_c": [20.0],
            "wind_speed_m_per_s": [1.0],
            "generation_mw": [5.0],
            "ambient_temp_margin_c": -1.0,
        },
        {
            "ambient_temp_c": [20.0],
            "wind_speed_m_per_s": [1.0],
            "generation_mw": [5.0],
            "solar_margin_factor": 0.9,
        },
        {
            "ambient_temp_c": [20.0],
            "wind_speed_m_per_s": [1.0],
            "generation_mw": [5.0],
            "rating_confidence_factor": 1.1,
        },
        {
            "ambient_temp_c": [20.0],
            "wind_speed_m_per_s": [1.0],
            "generation_mw": [5.0],
            "power_factor": 0.0,
        },
        {
            "ambient_temp_c": [20.0],
            "wind_speed_m_per_s": [1.0],
            "generation_mw": [5.0],
            "include_timeseries": "yes",
        },
        {
            "ambient_temp_c": [20.0],
            "wind_speed_m_per_s": [1.0],
            "generation_mw": [5.0],
            "i_slr_a": 900.0,
            "slr_weather": {},
        },
    ]
    for bad_dlr in bad_dlr_cases:
        with pytest.raises(ValueError):
            calculate_dynamic_line_rating(bad_dlr)
