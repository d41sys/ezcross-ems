"""Tests for 4GDH/5GDHC district heating network hydraulics & EN 13941 thermal loss engine."""

from __future__ import annotations

import math
from typing import Any

import pytest

from app.services.calculations.district_heating_network import (
    compute_buried_pipe_heat_loss,
    compute_pipe_hydraulics,
    evaluate_district_heating_network,
    simulate_district_heating_network,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _sample_tree_network(
    *,
    trunk_inner_d: float = 0.15,
    branch_inner_d: float = 0.08,
    configuration: str = "single_pair",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    nodes: list[dict[str, Any]] = [
        {"id": "plant", "type": "source"},
        {"id": "j1", "type": "junction"},
        {"id": "sub_a", "type": "substation"},
        {"id": "sub_b", "type": "substation"},
        {"id": "sub_c", "type": "substation"},
    ]
    segments: list[dict[str, Any]] = [
        {
            "id": "trunk",
            "from_node": "plant",
            "to_node": "j1",
            "length_m": 400.0,
            "inner_diameter_m": trunk_inner_d,
            "outer_diameter_m": trunk_inner_d + 0.015,
            "jacket_diameter_m": trunk_inner_d + 0.115,
            "configuration": configuration,
        },
        {
            "id": "branch_a",
            "from_node": "j1",
            "to_node": "sub_a",
            "length_m": 250.0,
            "inner_diameter_m": branch_inner_d,
            "outer_diameter_m": branch_inner_d + 0.010,
            "jacket_diameter_m": branch_inner_d + 0.090,
            "configuration": configuration,
        },
        {
            "id": "branch_b",
            "from_node": "j1",
            "to_node": "sub_b",
            "length_m": 300.0,
            "inner_diameter_m": branch_inner_d,
            "outer_diameter_m": branch_inner_d + 0.010,
            "jacket_diameter_m": branch_inner_d + 0.090,
            "configuration": configuration,
        },
        {
            "id": "direct_c",
            "from_node": "plant",
            "to_node": "sub_c",
            "length_m": 150.0,
            "inner_diameter_m": branch_inner_d,
            "outer_diameter_m": branch_inner_d + 0.010,
            "jacket_diameter_m": branch_inner_d + 0.090,
            "configuration": configuration,
        },
    ]
    return nodes, segments


# ---------------------------------------------------------------------------
# 1. Pipe Hydraulics & Pumping
# ---------------------------------------------------------------------------
def test_pipe_hydraulics_zero_flow() -> None:
    res = compute_pipe_hydraulics(
        {
            "thermal_power_kw": 0.0,
            "supply_temp_c": 60.0,
            "return_temp_c": 35.0,
            "length_m": 200.0,
            "inner_diameter_m": 0.1,
        }
    )
    assert res["flow_regime"] == "zero"
    assert res["mass_flow_kg_s"] == 0.0
    assert res["volumetric_flow_m3_s"] == 0.0
    assert res["velocity_m_s"] == 0.0
    assert res["reynolds_number"] == 0.0
    assert res["friction_factor"] == 0.0
    assert res["dp_total_pa"] == 0.0
    assert res["pump_power_kw"] == 0.0
    assert res["pump_energy_kwh"] == 0.0
    assert res["velocity_violation"] is False
    assert res["pressure_gradient_violation"] is False


def test_pipe_hydraulics_analytical_laminar_darcy_weisbach() -> None:
    rho = 1000.0
    cp = 4184.0
    mu = 0.001
    length_m = 100.0
    diameter_m = 0.05
    mass_flow = 0.04  # Re ~ 1018.6 (laminar < 2300)
    zeta = 2.0
    eta = 0.8

    res = compute_pipe_hydraulics(
        {
            "mass_flow_kg_s": mass_flow,
            "supply_temp_c": 50.0,
            "return_temp_c": 30.0,
            "length_m": length_m,
            "inner_diameter_m": diameter_m,
            "minor_loss_zeta": zeta,
            "pump_efficiency": eta,
            "round_trip": True,
            "timestep_hours": 0.25,
            "water_density_kg_m3": rho,
            "water_cp_j_kg_k": cp,
            "water_viscosity_pa_s": mu,
        }
    )

    area = 0.25 * math.pi * diameter_m**2
    v_dot = mass_flow / rho
    vel = v_dot / area
    re = rho * vel * diameter_m / mu
    expected_f = 64.0 / re
    dyn_p = 0.5 * rho * vel**2
    expected_dp_fric = expected_f * (2.0 * length_m / diameter_m) * dyn_p
    expected_dp_minor = zeta * dyn_p
    expected_dp_total = expected_dp_fric + expected_dp_minor
    expected_pump_kw = (expected_dp_total * v_dot) / (eta * 1000.0)

    assert res["flow_regime"] == "laminar"
    assert math.isclose(res["reynolds_number"], re, rel_tol=1e-12)
    assert math.isclose(res["friction_factor"], expected_f, rel_tol=1e-12)
    assert math.isclose(res["dp_friction_pa"], expected_dp_fric, rel_tol=1e-12)
    assert math.isclose(res["dp_minor_pa"], expected_dp_minor, rel_tol=1e-12)
    assert math.isclose(res["dp_total_pa"], expected_dp_total, rel_tol=1e-12)
    assert math.isclose(
        res["dp_pa_per_m"], expected_dp_total / (2.0 * length_m), rel_tol=1e-12
    )
    assert math.isclose(res["pump_power_kw"], expected_pump_kw, rel_tol=1e-12)
    assert math.isclose(res["pump_energy_kwh"], expected_pump_kw * 0.25, rel_tol=1e-12)
    assert math.isclose(
        res["thermal_power_kw"], mass_flow * cp * 20.0 / 1000.0, rel_tol=1e-12
    )

    # Single-leg vs round-trip check
    res_one_way = compute_pipe_hydraulics(
        {
            "mass_flow_kg_s": mass_flow,
            "supply_temp_c": 50.0,
            "return_temp_c": 30.0,
            "length_m": length_m,
            "inner_diameter_m": diameter_m,
            "minor_loss_zeta": 0.0,
            "round_trip": False,
            "water_density_kg_m3": rho,
            "water_cp_j_kg_k": cp,
            "water_viscosity_pa_s": mu,
        }
    )
    assert math.isclose(
        res["dp_friction_pa"], 2.0 * res_one_way["dp_friction_pa"], rel_tol=1e-12
    )


def test_pipe_hydraulics_analytical_turbulent_swamee_jain() -> None:
    diameter_m = 0.1
    roughness_m = 0.000045
    res = compute_pipe_hydraulics(
        {
            "thermal_power_kw": 500.0,
            "supply_temp_c": 65.0,
            "return_temp_c": 35.0,
            "length_m": 300.0,
            "inner_diameter_m": diameter_m,
            "roughness_m": roughness_m,
            "minor_loss_zeta": 4.0,
            "pump_efficiency": 0.75,
        }
    )
    re = res["reynolds_number"]
    assert res["flow_regime"] == "turbulent"
    assert re >= 4000.0
    expected_f = 0.25 / (
        math.log10((roughness_m / (3.7 * diameter_m)) + (5.74 / (re**0.9))) ** 2
    )
    assert math.isclose(res["friction_factor"], expected_f, rel_tol=1e-12)

    # Passing the resulting mass_flow_kg_s reproduces the exact same result
    res_from_mass = compute_pipe_hydraulics(
        {
            "mass_flow_kg_s": res["mass_flow_kg_s"],
            "supply_temp_c": 65.0,
            "return_temp_c": 35.0,
            "length_m": 300.0,
            "inner_diameter_m": diameter_m,
            "roughness_m": roughness_m,
            "minor_loss_zeta": 4.0,
            "pump_efficiency": 0.75,
        }
    )
    assert math.isclose(res_from_mass["dp_total_pa"], res["dp_total_pa"], rel_tol=1e-12)
    assert math.isclose(res_from_mass["thermal_power_kw"], 500.0, rel_tol=1e-12)


def test_pipe_hydraulics_transitional_continuity() -> None:
    rho = 1000.0
    mu = 0.001
    d = 0.05
    roughness = 0.000045

    def _run_at_re(target_re: float) -> dict[str, Any]:
        vel = target_re * mu / (rho * d)
        m_dot = rho * vel * (0.25 * math.pi * d * d)
        return compute_pipe_hydraulics(
            {
                "mass_flow_kg_s": m_dot,
                "length_m": 50.0,
                "inner_diameter_m": d,
                "roughness_m": roughness,
                "water_density_kg_m3": rho,
                "water_viscosity_pa_s": mu,
            }
        )

    r_low = _run_at_re(2300.001)
    r_mid = _run_at_re(3150.0)
    r_high = _run_at_re(3999.999)
    r_turb = _run_at_re(4000.001)

    assert r_low["flow_regime"] == "transitional"
    assert r_mid["flow_regime"] == "transitional"
    assert r_high["flow_regime"] == "transitional"
    assert r_turb["flow_regime"] == "turbulent"
    assert math.isclose(r_low["friction_factor"], 64.0 / 2300.0, rel_tol=1e-6)
    assert math.isclose(
        r_high["friction_factor"], r_turb["friction_factor"], rel_tol=1e-5
    )


def test_pipe_hydraulics_pump_power_proportionality_and_violations() -> None:
    # In fully rough high-Re regime (roughness dominant), f is nearly constant so P ~ v^3.
    base_params: dict[str, Any] = {
        "mass_flow_kg_s": 10.0,
        "length_m": 200.0,
        "inner_diameter_m": 0.10,
        "roughness_m": 0.002,
        "minor_loss_zeta": 5.0,
        "water_density_kg_m3": 1000.0,
        "water_viscosity_pa_s": 1e-4,
        "max_velocity_m_s": 2.0,
        "max_dp_pa_per_m": 200.0,
    }
    res_1x = compute_pipe_hydraulics(base_params)
    res_2x = compute_pipe_hydraulics({**base_params, "mass_flow_kg_s": 20.0})

    # Doubling velocity multiplies turbulent rough-pipe pump power by ~2^3 = 8
    ratio = res_2x["pump_power_kw"] / res_1x["pump_power_kw"]
    assert math.isclose(ratio, 8.0, rel_tol=0.02)

    assert res_1x["velocity_violation"] is False
    assert res_2x["velocity_violation"] is True
    assert res_2x["pressure_gradient_violation"] is True


def test_water_properties_temperature_dependence() -> None:
    cold = compute_pipe_hydraulics(
        {
            "mass_flow_kg_s": 2.0,
            "supply_temp_c": 20.0,
            "return_temp_c": 10.0,
            "length_m": 100.0,
            "inner_diameter_m": 0.1,
        }
    )
    hot = compute_pipe_hydraulics(
        {
            "mass_flow_kg_s": 2.0,
            "supply_temp_c": 95.0,
            "return_temp_c": 65.0,
            "length_m": 100.0,
            "inner_diameter_m": 0.1,
        }
    )
    assert hot["water_density_kg_m3"] < cold["water_density_kg_m3"]
    assert hot["water_viscosity_pa_s"] < cold["water_viscosity_pa_s"]
    assert hot["reynolds_number"] > cold["reynolds_number"]


# ---------------------------------------------------------------------------
# 2. Buried Pre-Insulated Pipe Thermal Loss (EN 13941 / ISO 12241)
# ---------------------------------------------------------------------------
def test_buried_pipe_heat_loss_en13941_analytical_single_pair() -> None:
    d_o = 0.1143
    d_j = 0.225
    depth = 1.0
    lam_ins = 0.026
    lam_soil = 1.5
    t_s = 60.0
    t_r = 35.0
    t_g = 10.0
    length = 500.0
    m_dot = 4.0

    res = compute_buried_pipe_heat_loss(
        {
            "length_m": length,
            "supply_temp_c": t_s,
            "return_temp_c": t_r,
            "ground_temp_c": t_g,
            "inner_diameter_m": 0.100,
            "outer_diameter_m": d_o,
            "jacket_diameter_m": d_j,
            "insulation_conductivity_w_m_k": lam_ins,
            "soil_conductivity_w_m_k": lam_soil,
            "burial_depth_m": depth,
            "configuration": "single_pair",
            "mass_flow_kg_s": m_dot,
            "water_cp_j_kg_k": 4184.0,
        }
    )

    expected_r_ins = math.log(d_j / d_o) / (2.0 * math.pi * lam_ins)
    expected_r_soil = math.log((4.0 * depth) / d_j) / (2.0 * math.pi * lam_soil)
    expected_r_pipe = expected_r_ins + expected_r_soil
    expected_q_s = (t_s - t_g) / expected_r_pipe
    expected_q_r = (t_r - t_g) / expected_r_pipe
    expected_total_kw = (expected_q_s + expected_q_r) * length / 1000.0

    assert res["configuration"] == "single_pair"
    assert res["r_mutual_m_k_w"] == 0.0
    assert math.isclose(res["r_insulation_m_k_w"], expected_r_ins, rel_tol=1e-12)
    assert math.isclose(res["r_soil_m_k_w"], expected_r_soil, rel_tol=1e-12)
    assert math.isclose(res["linear_loss_supply_w_per_m"], expected_q_s, rel_tol=1e-12)
    assert math.isclose(res["linear_loss_return_w_per_m"], expected_q_r, rel_tol=1e-12)
    assert math.isclose(
        res["total_loss_w_per_m"], expected_q_s + expected_q_r, rel_tol=1e-12
    )
    assert math.isclose(res["total_loss_kw"], expected_total_kw, rel_tol=1e-12)
    assert res["outlet_clamped"] is False
    assert math.isclose(
        res["supply_temp_drop_c"],
        (expected_q_s * length) / (m_dot * 4184.0),
        rel_tol=1e-12,
    )
    assert math.isclose(
        res["return_temp_drop_c"],
        (expected_q_r * length) / (m_dot * 4184.0),
        rel_tol=1e-12,
    )


def test_buried_pipe_twin_vs_single_pair_and_temperature_monotonicity() -> None:
    common: dict[str, Any] = {
        "length_m": 1000.0,
        "supply_temp_c": 60.0,
        "return_temp_c": 35.0,
        "ground_temp_c": 10.0,
        "inner_diameter_m": 0.100,
        "outer_diameter_m": 0.1143,
        "jacket_diameter_m": 0.225,
        "thermal_power_kw": 250.0,
    }
    single_indep = compute_buried_pipe_heat_loss(
        {**common, "configuration": "single_pair"}
    )
    single_spaced = compute_buried_pipe_heat_loss(
        {**common, "configuration": "single_pair", "pipe_spacing_m": 0.40}
    )
    twin = compute_buried_pipe_heat_loss({**common, "configuration": "twin"})

    # Twin-pipe < spaced single-pair < independent single-pair
    assert (
        twin["total_loss_kw"]
        < single_spaced["total_loss_kw"]
        < single_indep["total_loss_kw"]
    )
    assert twin["r_mutual_m_k_w"] > single_spaced["r_mutual_m_k_w"] > 0.0

    # Temperature generation monotonicity: 3GDH > 4GDH > 5GDHC
    loss_3g = compute_buried_pipe_heat_loss(
        {**common, "supply_temp_c": 90.0, "return_temp_c": 50.0}
    )
    loss_4g = compute_buried_pipe_heat_loss(
        {**common, "supply_temp_c": 55.0, "return_temp_c": 30.0}
    )
    loss_5g = compute_buried_pipe_heat_loss(
        {**common, "supply_temp_c": 20.0, "return_temp_c": 12.0}
    )
    assert (
        loss_5g["total_loss_kw"] < loss_4g["total_loss_kw"] < loss_3g["total_loss_kw"]
    )
    # 5GDHC at 20/12 C vs 10 C ground saves > 80% heat loss compared to 3GDH 90/50 C
    assert loss_5g["total_loss_kw"] < 0.2 * loss_3g["total_loss_kw"]


def test_buried_pipe_stagnant_and_low_flow_clamping() -> None:
    geom: dict[str, Any] = {
        "length_m": 2000.0,
        "supply_temp_c": 60.0,
        "return_temp_c": 30.0,
        "ground_temp_c": 10.0,
        "inner_diameter_m": 0.08,
        "outer_diameter_m": 0.0889,
        "jacket_diameter_m": 0.180,
    }
    stagnant = compute_buried_pipe_heat_loss({**geom, "mass_flow_kg_s": 0.0})
    assert stagnant["outlet_clamped"] is True
    assert stagnant["supply_outlet_temp_c"] == 10.0
    assert stagnant["return_outlet_temp_c"] == 10.0
    assert stagnant["total_loss_kw"] > 0.0

    # Default omitted flow behaves identically to stagnant zero-flow without divide-by-zero
    omitted = compute_buried_pipe_heat_loss(geom)
    assert omitted["supply_outlet_temp_c"] == 10.0
    assert omitted["mass_flow_kg_s"] == 0.0

    # Extreme trickle flow clamps outlet temperatures to ground temperature
    trickle = compute_buried_pipe_heat_loss({**geom, "mass_flow_kg_s": 1e-4})
    assert trickle["outlet_clamped"] is True
    assert trickle["supply_outlet_temp_c"] == 10.0
    assert trickle["return_outlet_temp_c"] == 10.0

    # Cold ambient 5GDHC loop (fluid colder than ground): warms toward ground, never exceeds it
    cold_loop = compute_buried_pipe_heat_loss(
        {
            **geom,
            "supply_temp_c": 8.0,
            "return_temp_c": 4.0,
            "ground_temp_c": 12.0,
            "mass_flow_kg_s": 1e-4,
        }
    )
    assert cold_loop["total_loss_kw"] < 0.0
    assert cold_loop["outlet_clamped"] is True
    assert cold_loop["supply_outlet_temp_c"] <= 12.0
    assert cold_loop["return_outlet_temp_c"] <= 12.0

    # Twin pipe with return at ground temp and trickle flow: return is warmed by supply
    # but clamped <= supply_temp_c (never exceeds supply)
    twin_trickle = compute_buried_pipe_heat_loss(
        {
            **geom,
            "configuration": "twin",
            "supply_temp_c": 60.0,
            "return_temp_c": 10.0,
            "ground_temp_c": 10.0,
            "mass_flow_kg_s": 1e-4,
        }
    )
    assert twin_trickle["outlet_clamped"] is True
    assert 10.0 <= twin_trickle["return_outlet_temp_c"] <= 60.0


def test_buried_pipe_5gdhc_twin_mutual_cooling_and_envelope_bounds() -> None:
    """5GDHC twin pipe supply cooling toward colder return is not clipped at inlet temp."""
    cp = 4195.0
    common: dict[str, Any] = {
        "length_m": 500.0,
        "supply_temp_c": 10.0,
        "return_temp_c": 5.0,
        "ground_temp_c": 12.0,
        "inner_diameter_m": 0.10,
        "outer_diameter_m": 0.1143,
        "jacket_diameter_m": 0.225,
        "water_cp_j_kg_k": cp,
    }

    # Twin pipe: strong supply->return mutual coupling cools supply below 10 C despite 12 C ground
    twin = compute_buried_pipe_heat_loss(
        {**common, "configuration": "twin", "mass_flow_kg_s": 0.1}
    )
    expected_sup_out = 10.0 - (twin["linear_loss_supply_w_per_m"] * 500.0) / (0.1 * cp)
    assert twin["linear_loss_supply_w_per_m"] > 0.0
    assert twin["outlet_clamped"] is False
    assert 5.0 < twin["supply_outlet_temp_c"] < 10.0
    assert math.isclose(twin["supply_outlet_temp_c"], expected_sup_out, rel_tol=1e-12)
    assert 5.0 < twin["return_outlet_temp_c"] < 12.0

    # Twin pipe under extreme trickle flow clamps to the {supply, return, ground} envelope [5, 12]
    twin_trickle = compute_buried_pipe_heat_loss(
        {**common, "configuration": "twin", "mass_flow_kg_s": 1e-4}
    )
    assert twin_trickle["outlet_clamped"] is True
    assert twin_trickle["supply_outlet_temp_c"] == 5.0
    assert twin_trickle["return_outlet_temp_c"] == 12.0

    # Uncoupled single pair (r_mutual == 0) only exchanges heat with ground: bounds [inlet, ground]
    uncoupled = compute_buried_pipe_heat_loss(
        {**common, "configuration": "single_pair", "mass_flow_kg_s": 0.1}
    )
    assert uncoupled["r_mutual_m_k_w"] == 0.0
    assert uncoupled["outlet_clamped"] is False
    assert 10.0 < uncoupled["supply_outlet_temp_c"] < 12.0
    assert 5.0 < uncoupled["return_outlet_temp_c"] < 12.0

    uncoupled_trickle = compute_buried_pipe_heat_loss(
        {**common, "configuration": "single_pair", "mass_flow_kg_s": 1e-4}
    )
    assert uncoupled_trickle["outlet_clamped"] is True
    assert uncoupled_trickle["supply_outlet_temp_c"] == 12.0
    assert uncoupled_trickle["return_outlet_temp_c"] == 12.0


# ---------------------------------------------------------------------------
# 3. Multi-Segment Radial/Tree Network Simulation & Evaluation
# ---------------------------------------------------------------------------
def test_network_bottom_up_aggregation_and_conservation() -> None:
    nodes, segments = _sample_tree_network()
    sim = simulate_district_heating_network(
        {
            "nodes": nodes,
            "segments": segments,
            "substation_demands_kw": {
                "sub_a": [120.0, 80.0, 0.0],
                "sub_b": [150.0, 100.0, 0.0],
                "sub_c": [60.0, 40.0, 0.0],
            },
            "supply_temp_c": 55.0,
            "return_temp_c": 30.0,
            "ground_temp_c": 10.0,
            "timestep_hours": 1.0,
        }
    )

    assert sim["energy_reconciled"] is True
    assert sim["summary"]["energy_reconciled"] is True
    assert sim["energy_balance"]["reconciled"] is True
    assert math.isclose(
        sim["summary"]["energy_balance_residual_kwh"], 0.0, abs_tol=1e-9
    )

    seg_by_id = {seg["id"]: seg for seg in sim["segments"]}
    # Trunk must carry both branch_a and branch_b loads + downstream losses + its own loss
    assert seg_by_id["trunk"]["peak_thermal_flow_kw"] > (
        seg_by_id["branch_a"]["peak_thermal_flow_kw"]
        + seg_by_id["branch_b"]["peak_thermal_flow_kw"]
    )

    # Exact reconciliation between per-segment breakdown and network totals
    sum_seg_loss = math.fsum(seg["total_heat_loss_kwh"] for seg in sim["segments"])
    sum_seg_pump = math.fsum(seg["pump_energy_kwh"] for seg in sim["segments"])
    assert math.isclose(
        sum_seg_loss, sim["summary"]["total_heat_loss_kwh"], rel_tol=1e-12
    )
    assert math.isclose(
        sum_seg_pump, sim["summary"]["total_pump_electricity_kwh"], rel_tol=1e-12
    )

    # Central pump head * total flow >= sum of per-segment hydraulic dissipation
    assert sim["summary"]["central_pump_electricity_kwh"] >= (
        sim["summary"]["total_pump_electricity_kwh"] - 1e-12
    )
    assert 0.0 < sim["summary"]["network_thermal_efficiency"] < 1.0
    assert sim["summary"]["pump_to_heat_ratio"] > 0.0

    # include_timeseries=False yields identical summary metrics including peak_critical_path_dp_pa
    sim_no_ts = simulate_district_heating_network(
        {
            "nodes": nodes,
            "segments": segments,
            "substation_demands_kw": {
                "sub_a": [120.0, 80.0, 0.0],
                "sub_b": [150.0, 100.0, 0.0],
                "sub_c": [60.0, 40.0, 0.0],
            },
            "supply_temp_c": 55.0,
            "return_temp_c": 30.0,
            "ground_temp_c": 10.0,
            "include_timeseries": False,
        }
    )
    assert "timeseries" not in sim_no_ts
    assert math.isclose(
        sim_no_ts["summary"]["peak_critical_path_dp_pa"],
        sim["summary"]["peak_critical_path_dp_pa"],
        rel_tol=1e-12,
    )


def test_network_weather_compensated_curve_and_delta_t() -> None:
    nodes, segments = _sample_tree_network(configuration="twin")
    sim = simulate_district_heating_network(
        {
            "nodes": nodes,
            "segments": segments,
            "substation_demands_kw": {
                "sub_a": [100.0, 80.0, 50.0, 20.0],
                "sub_b": [100.0, 80.0, 50.0, 20.0],
            },
            "outdoor_temp_c": [-15.0, -10.0, 2.5, 20.0],
            "supply_curve": {
                "t_outdoor_design_c": -10.0,
                "t_outdoor_cutoff_c": 15.0,
                "t_supply_max_c": 70.0,
                "t_supply_min_c": 50.0,
            },
            "delta_t_c": 25.0,
        }
    )
    ts = sim["timeseries"]
    assert ts["supply_temp_c"] == pytest.approx([70.0, 70.0, 60.0, 50.0])
    assert ts["return_temp_c"] == pytest.approx([45.0, 45.0, 35.0, 25.0])
    assert sim["energy_reconciled"] is True
    # Coldest timestep has higher thermal loss than warmest timestep
    assert ts["heat_loss_kw"][0] > ts["heat_loss_kw"][-1]


def test_network_source_capacity_capping_reconciles() -> None:
    nodes, segments = _sample_tree_network()
    # Partial curtailment (cap > loss, cap < demand + loss) + extreme cap (cap < loss)
    partial = simulate_district_heating_network(
        {
            "nodes": nodes,
            "segments": segments,
            "substation_demands_kw": {
                "sub_a": [300.0, 50.0],
                "sub_b": [300.0, 50.0],
            },
            "supply_temp_c": 65.0,
            "return_temp_c": 35.0,
            "max_source_capacity_kw": 200.0,
        }
    )
    assert partial["energy_reconciled"] is True
    assert partial["summary"]["total_unserved_heat_kwh"] > 0.0
    assert partial["timeseries"]["source_heat_kw"][0] == pytest.approx(200.0)

    extreme = simulate_district_heating_network(
        {
            "nodes": nodes,
            "segments": segments,
            "substation_demands_kw": {
                "sub_a": [100.0],
                "sub_b": [100.0],
            },
            "supply_temp_c": 90.0,
            "return_temp_c": 50.0,
            "max_source_capacity_kw": 1.0,  # Below standing heat loss
        }
    )
    assert extreme["energy_reconciled"] is True
    assert extreme["summary"]["total_delivered_heat_kwh"] == 0.0
    assert extreme["energy_balance"]["unserved_loss_kwh"] > 0.0
    # Root-leaving segments' thermal flow matches capped source output and central pump >= sum(seg pump)
    extreme_seg_by_id = {seg["id"]: seg for seg in extreme["segments"]}
    root_flow_sum = (
        extreme_seg_by_id["trunk"]["peak_thermal_flow_kw"]
        + extreme_seg_by_id["direct_c"]["peak_thermal_flow_kw"]
    )
    assert math.isclose(root_flow_sum, 1.0, rel_tol=1e-12)
    assert extreme["summary"]["central_pump_electricity_kwh"] >= (
        extreme["summary"]["total_pump_electricity_kwh"] - 1e-12
    )
    assert math.isclose(
        math.fsum(seg["total_heat_loss_kwh"] for seg in extreme["segments"]),
        extreme["summary"]["total_heat_loss_kwh"],
        rel_tol=1e-12,
    )


def test_network_single_pipe_source_cap_below_loss_scales_hydraulics() -> None:
    """When max_source_capacity_kw < total_loss_t, 1-pipe flow and pump power match source cap."""
    cap_kw = 5.0
    sim = simulate_district_heating_network(
        {
            "nodes": [
                {"id": "plant", "type": "source"},
                {"id": "sub", "type": "substation"},
            ],
            "segments": [
                {
                    "id": "p1",
                    "from_node": "plant",
                    "to_node": "sub",
                    "length_m": 500.0,
                    "inner_diameter_m": 0.10,
                    "outer_diameter_m": 0.1143,
                    "jacket_diameter_m": 0.225,
                }
            ],
            "substation_demands_kw": {"sub": [100.0]},
            "supply_temp_c": 90.0,
            "return_temp_c": 50.0,
            "ground_temp_c": 10.0,
            "max_source_capacity_kw": cap_kw,
            "timestep_hours": 1.0,
        }
    )

    ts = sim["timeseries"]
    seg = sim["segments"][0]
    assert ts["heat_loss_kw"][0] > cap_kw
    assert sim["energy_reconciled"] is True
    assert sim["summary"]["total_delivered_heat_kwh"] == 0.0
    assert math.isclose(ts["source_heat_kw"][0], cap_kw, rel_tol=1e-12)
    assert math.isclose(
        ts["unserved_loss_kw"][0],
        ts["heat_loss_kw"][0] - cap_kw,
        rel_tol=1e-12,
    )
    assert math.isclose(
        seg["total_heat_loss_kwh"],
        sim["summary"]["total_heat_loss_kwh"],
        rel_tol=1e-12,
    )
    assert math.isclose(seg["peak_thermal_flow_kw"], cap_kw, rel_tol=1e-12)
    assert math.isclose(
        ts["pump_power_kw"][0], ts["central_pump_power_kw"][0], rel_tol=1e-12
    )
    assert math.isclose(
        sim["summary"]["total_pump_electricity_kwh"],
        sim["summary"]["central_pump_electricity_kwh"],
        rel_tol=1e-12,
    )


def test_evaluate_network_generations_and_bottlenecks() -> None:
    # Undersized trunk forces hydraulic violations
    nodes, segments = _sample_tree_network(trunk_inner_d=0.05, branch_inner_d=0.08)
    eval_4g = evaluate_district_heating_network(
        {
            "nodes": nodes,
            "segments": segments,
            "substation_demands_kw": {
                "sub_a": [400.0, 350.0],
                "sub_b": [400.0, 350.0],
            },
            "supply_temp_c": 55.0,
            "return_temp_c": 30.0,
        }
    )
    assert eval_4g["kpis"]["network_generation"] == "4GDH"
    assert eval_4g["hydraulic_compliant"] is False
    assert eval_4g["energy_reconciled"] is True
    assert "timeseries" not in eval_4g
    assert len(eval_4g["bottleneck_segments"]) >= 1
    assert eval_4g["bottleneck_segments"][0]["segment_id"] == "trunk"

    # Check 5GDHC, 3GDH, and 2GDH classifications + timeseries passthrough
    nodes_ok, segments_ok = _sample_tree_network(
        trunk_inner_d=0.20, branch_inner_d=0.12
    )
    for supply_c, return_c, expected_gen in [
        (20.0, 12.0, "5GDHC"),
        (85.0, 45.0, "3GDH"),
        (115.0, 65.0, "2GDH"),
    ]:
        ev = evaluate_district_heating_network(
            {
                "nodes": nodes_ok,
                "segments": segments_ok,
                "substation_demands_kw": {"sub_a": [100.0], "sub_b": [100.0]},
                "supply_temp_c": supply_c,
                "return_temp_c": return_c,
                "include_timeseries": True,
            }
        )
        assert ev["kpis"]["network_generation"] == expected_gen
        assert ev["hydraulic_compliant"] is True
        assert "timeseries" in ev


def test_network_8760h_exact_energy_conservation() -> None:
    nodes, segments = _sample_tree_network(configuration="twin")
    horizon = 8760
    outdoor = [
        10.0 - 12.0 * math.cos(2.0 * math.pi * h / horizon) for h in range(horizon)
    ]
    dem_a = [max(0.0, 120.0 * (15.0 - t) / 25.0) for t in outdoor]
    dem_b = [max(0.0, 90.0 * (15.0 - t) / 25.0) for t in outdoor]
    dem_c = [max(0.0, 60.0 * (15.0 - t) / 25.0) for t in outdoor]

    sim = simulate_district_heating_network(
        {
            "nodes": nodes,
            "segments": segments,
            "substation_demands_kw": {
                "sub_a": dem_a,
                "sub_b": dem_b,
                "sub_c": dem_c,
            },
            "outdoor_temp_c": outdoor,
            "supply_curve": {
                "t_outdoor_design_c": -10.0,
                "t_outdoor_cutoff_c": 15.0,
                "t_supply_max_c": 65.0,
                "t_supply_min_c": 48.0,
            },
            "delta_t_c": 22.0,
            "timestep_hours": 1.0,
            "include_timeseries": False,
        }
    )

    summary = sim["summary"]
    assert summary["timesteps"] == 8760
    assert summary["energy_reconciled"] is True
    scale = max(summary["total_source_heat_kwh"], 1.0)
    assert math.isclose(
        summary["total_source_heat_kwh"],
        summary["total_delivered_heat_kwh"] + summary["total_heat_loss_kwh"],
        rel_tol=1e-9,
        abs_tol=max(1e-12, 1e-9 * scale),
    )
    assert 0.70 < summary["network_thermal_efficiency"] < 0.99
    assert 0.0 < summary["pump_to_heat_ratio"] < 0.05


def test_network_35040_15min_mtu_exact_energy_conservation() -> None:
    nodes, segments = _sample_tree_network(configuration="single_pair")
    horizon = 35040
    outdoor = [
        8.0 - 11.0 * math.cos(2.0 * math.pi * step / horizon) for step in range(horizon)
    ]
    dem_a = [max(0.0, 140.0 * (16.0 - t) / 26.0) for t in outdoor]
    dem_b = [max(0.0, 110.0 * (16.0 - t) / 26.0) for t in outdoor]

    sim = simulate_district_heating_network(
        {
            "nodes": nodes,
            "segments": segments,
            "substation_demands_kw": {"sub_a": dem_a, "sub_b": dem_b},
            "outdoor_temp_c": outdoor,
            "delta_t_c": 25.0,
            "timestep_hours": 0.25,
            "include_timeseries": False,
        }
    )

    summary = sim["summary"]
    assert summary["timesteps"] == 35040
    assert summary["energy_reconciled"] is True
    scale = max(summary["total_source_heat_kwh"], 1.0)
    assert math.isclose(
        summary["total_source_heat_kwh"],
        summary["total_delivered_heat_kwh"] + summary["total_heat_loss_kwh"],
        rel_tol=1e-9,
        abs_tol=max(1e-12, 1e-9 * scale),
    )
    seg_loss_sum = math.fsum(seg["total_heat_loss_kwh"] for seg in sim["segments"])
    assert math.isclose(
        seg_loss_sum,
        summary["total_heat_loss_kwh"],
        rel_tol=1e-9,
        abs_tol=max(1e-12, 1e-9 * scale),
    )


def test_network_default_temperatures_and_ambient_5gdhc() -> None:
    nodes, segments = _sample_tree_network()
    # Default supply (55 C) / return (30 C) / ground (10 C) when omitted
    default_sim = simulate_district_heating_network(
        {
            "nodes": nodes,
            "segments": segments,
            "substation_demands_kw": {"sub_a": [50.0], "sub_b": [50.0]},
        }
    )
    assert default_sim["energy_reconciled"] is True
    assert default_sim["summary"]["mean_supply_temp_c"] == 55.0
    assert default_sim["summary"]["mean_return_temp_c"] == 30.0

    sim = simulate_district_heating_network(
        {
            "nodes": nodes,
            "segments": segments,
            "substation_demands_kw": {"sub_a": [0.0], "sub_b": [0.0]},
            "supply_temp_c": 8.0,
            "return_temp_c": 4.0,
            "ground_temp_c": 12.0,
        }
    )
    assert sim["energy_reconciled"] is True
    assert sim["summary"]["total_heat_loss_kwh"] < 0.0
    assert sim["summary"]["total_pump_electricity_kwh"] == 0.0
    assert sim["summary"]["network_thermal_efficiency"] == 0.0
    assert sim["summary"]["pump_to_heat_ratio"] == 0.0


# ---------------------------------------------------------------------------
# 4. Topology & Adversarial Boundary Validation Tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("bad_nodes", "bad_segments", "match"),
    [
        ([{"id": "plant", "type": "source"}], [{"id": "s1"}], "at least 2 nodes"),
        (
            [{"id": "plant", "type": "source"}, {"id": "a", "type": "substation"}],
            [],
            "non-empty list",
        ),
        (
            [{"id": "plant", "type": "source"}, {"id": "plant", "type": "substation"}],
            [{"id": "s1", "from_node": "plant", "to_node": "plant"}],
            "Duplicate node id",
        ),
        (
            [{"id": "plant", "type": "invalid"}, {"id": "a", "type": "substation"}],
            [{"id": "s1", "from_node": "plant", "to_node": "a"}],
            "nodes\\[0\\]\\.type",
        ),
        (
            [{"id": "j1", "type": "junction"}, {"id": "a", "type": "substation"}],
            [{"id": "s1", "from_node": "j1", "to_node": "a"}],
            "exactly 1 'source'",
        ),
        (
            [{"id": "s1", "type": "source"}, {"id": "s2", "type": "source"}],
            [{"id": "seg1", "from_node": "s1", "to_node": "s2"}],
            "exactly 1 'source'",
        ),
        (
            [
                {"id": "plant", "type": "source"},
                {"id": "a", "type": "substation"},
                {"id": "b", "type": "substation"},
            ],
            [
                {"id": "dup", "from_node": "plant", "to_node": "a"},
                {"id": "dup", "from_node": "plant", "to_node": "b"},
            ],
            "Duplicate segment id",
        ),
        (
            [{"id": "plant", "type": "source"}, {"id": "a", "type": "substation"}],
            [{"id": "s1", "from_node": "ghost", "to_node": "a"}],
            "not found in nodes",
        ),
        (
            [{"id": "plant", "type": "source"}, {"id": "a", "type": "substation"}],
            [{"id": "s1", "from_node": "plant", "to_node": "ghost"}],
            "not found in nodes",
        ),
        (
            [{"id": "plant", "type": "source"}, {"id": "a", "type": "substation"}],
            [{"id": "s1", "from_node": "plant", "to_node": "plant"}],
            "self-loop",
        ),
        (
            [{"id": "plant", "type": "source"}, {"id": "a", "type": "substation"}],
            [
                {"id": "s1", "from_node": "plant", "to_node": "a"},
                {"id": "s2", "from_node": "a", "to_node": "plant"},
            ],
            "enters source root",
        ),
        (
            [
                {"id": "plant", "type": "source"},
                {"id": "a", "type": "junction"},
                {"id": "b", "type": "substation"},
            ],
            [
                {"id": "s1", "from_node": "plant", "to_node": "a"},
                {"id": "s2", "from_node": "a", "to_node": "b"},
                {"id": "s3", "from_node": "b", "to_node": "a"},
            ],
            "multiple incoming segments",
        ),
        (
            [
                {"id": "plant", "type": "source"},
                {"id": "a", "type": "substation"},
                {"id": "orphan", "type": "substation"},
            ],
            [{"id": "s1", "from_node": "plant", "to_node": "a"}],
            "Disconnected network",
        ),
        (
            [
                {"id": "plant", "type": "source"},
                {"id": "a", "type": "substation"},
                {"id": "b", "type": "junction"},
                {"id": "c", "type": "substation"},
            ],
            [
                {"id": "s1", "from_node": "plant", "to_node": "a"},
                {"id": "s2", "from_node": "b", "to_node": "c"},
                {"id": "s3", "from_node": "c", "to_node": "b"},
            ],
            "Disconnected network",
        ),
    ],
)
def test_topology_validation_rejects_invalid_graphs(
    bad_nodes: list[dict[str, Any]],
    bad_segments: list[dict[str, Any]],
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        simulate_district_heating_network(
            {
                "nodes": bad_nodes,
                "segments": bad_segments,
                "substation_demands_kw": {"a": [10.0]},
            }
        )


def test_hydraulics_adversarial_inputs() -> None:
    valid: dict[str, Any] = {
        "thermal_power_kw": 100.0,
        "supply_temp_c": 60.0,
        "return_temp_c": 35.0,
        "length_m": 100.0,
        "inner_diameter_m": 0.1,
    }
    with pytest.raises(ValueError, match="must be a dict"):
        compute_pipe_hydraulics("not-a-dict")  # type: ignore[arg-type]

    # Neither or both flow drivers
    with pytest.raises(ValueError, match="exactly one"):
        compute_pipe_hydraulics({"length_m": 100.0, "inner_diameter_m": 0.1})
    with pytest.raises(ValueError, match="exactly one"):
        compute_pipe_hydraulics({**valid, "mass_flow_kg_s": 1.0})

    # NaN, Inf, -Inf, bool rejections
    for bad_val in [float("nan"), float("inf"), float("-inf"), True, False, "10"]:
        with pytest.raises(ValueError):
            compute_pipe_hydraulics({**valid, "thermal_power_kw": bad_val})

    # T_supply <= T_return
    with pytest.raises(ValueError, match="strictly greater"):
        compute_pipe_hydraulics({**valid, "supply_temp_c": 35.0, "return_temp_c": 35.0})
    with pytest.raises(ValueError, match="strictly greater"):
        compute_pipe_hydraulics({**valid, "supply_temp_c": 30.0, "return_temp_c": 40.0})

    # Non-positive efficiency, > 1 efficiency, negative roughness, invalid round_trip
    for eff in [0.0, -0.5, 1.05]:
        with pytest.raises(ValueError, match="pump_efficiency"):
            compute_pipe_hydraulics({**valid, "pump_efficiency": eff})
    with pytest.raises(ValueError, match="non-negative"):
        compute_pipe_hydraulics({**valid, "roughness_m": -1e-5})
    with pytest.raises(ValueError, match="must be a bool"):
        compute_pipe_hydraulics({**valid, "round_trip": 1})
    with pytest.raises(ValueError, match="strictly positive"):
        compute_pipe_hydraulics({**valid, "inner_diameter_m": 0.0})


def test_buried_pipe_adversarial_inputs() -> None:
    valid: dict[str, Any] = {
        "length_m": 100.0,
        "supply_temp_c": 60.0,
        "return_temp_c": 35.0,
        "inner_diameter_m": 0.10,
        "outer_diameter_m": 0.1143,
        "jacket_diameter_m": 0.225,
    }
    with pytest.raises(ValueError, match="strictly greater"):
        compute_buried_pipe_heat_loss(
            {**valid, "supply_temp_c": 30.0, "return_temp_c": 35.0}
        )
    with pytest.raises(ValueError, match="outer_diameter_m"):
        compute_buried_pipe_heat_loss({**valid, "outer_diameter_m": 0.10})
    with pytest.raises(ValueError, match="jacket_diameter_m"):
        compute_buried_pipe_heat_loss({**valid, "jacket_diameter_m": 0.1143})
    with pytest.raises(ValueError, match="burial_depth_m"):
        compute_buried_pipe_heat_loss({**valid, "burial_depth_m": 0.10})
    with pytest.raises(ValueError, match="pipe_spacing_m"):
        compute_buried_pipe_heat_loss({**valid, "pipe_spacing_m": 0.20})
    with pytest.raises(ValueError, match="configuration"):
        compute_buried_pipe_heat_loss({**valid, "configuration": "triple"})
    with pytest.raises(ValueError, match="twin_mutual_factor"):
        compute_buried_pipe_heat_loss({**valid, "twin_mutual_factor": 0.5})
    with pytest.raises(ValueError, match="at most one"):
        compute_buried_pipe_heat_loss(
            {**valid, "mass_flow_kg_s": 1.0, "thermal_power_kw": 50.0}
        )


def test_network_demand_and_temperature_validation() -> None:
    nodes, segments = _sample_tree_network()
    base: dict[str, Any] = {
        "nodes": nodes,
        "segments": segments,
        "substation_demands_kw": {"sub_a": [50.0, 60.0], "sub_b": [40.0, 50.0]},
    }
    with pytest.raises(ValueError, match="at least one substation"):
        simulate_district_heating_network({**base, "substation_demands_kw": {}})
    with pytest.raises(ValueError, match="Unknown substation"):
        simulate_district_heating_network(
            {**base, "substation_demands_kw": {"missing": [10.0]}}
        )
    with pytest.raises(ValueError, match="only be attached to 'substation'"):
        simulate_district_heating_network(
            {**base, "substation_demands_kw": {"plant": [10.0]}}
        )
    with pytest.raises(ValueError, match="has length 1, expected 2"):
        simulate_district_heating_network(
            {**base, "substation_demands_kw": {"sub_a": [50.0, 60.0], "sub_b": [40.0]}}
        )
    with pytest.raises(ValueError, match="non-empty list"):
        simulate_district_heating_network(
            {**base, "substation_demands_kw": {"sub_a": []}}
        )
    with pytest.raises(ValueError, match="non-negative"):
        simulate_district_heating_network(
            {**base, "substation_demands_kw": {"sub_a": [-1.0]}}
        )
    with pytest.raises(ValueError, match="must match horizon"):
        simulate_district_heating_network({**base, "supply_temp_c": [60.0]})
    with pytest.raises(ValueError, match="strictly greater"):
        simulate_district_heating_network(
            {**base, "supply_temp_c": 30.0, "return_temp_c": 30.0}
        )
    with pytest.raises(ValueError, match="at most one"):
        simulate_district_heating_network(
            {**base, "return_temp_c": 30.0, "delta_t_c": 20.0}
        )
    with pytest.raises(ValueError, match="t_outdoor_cutoff_c"):
        simulate_district_heating_network(
            {
                **base,
                "outdoor_temp_c": [0.0, 5.0],
                "supply_curve": {
                    "t_outdoor_design_c": 10.0,
                    "t_outdoor_cutoff_c": 10.0,
                },
            }
        )
    with pytest.raises(ValueError, match="t_supply_max_c"):
        simulate_district_heating_network(
            {
                **base,
                "outdoor_temp_c": [0.0, 5.0],
                "supply_curve": {"t_supply_max_c": 40.0, "t_supply_min_c": 50.0},
            }
        )
    with pytest.raises(ValueError, match="non-empty string"):
        simulate_district_heating_network(
            {
                **base,
                "nodes": [
                    {"id": "  ", "type": "source"},
                    {"id": "sub_a", "type": "substation"},
                ],
            }
        )
