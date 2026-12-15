"""Unit tests for pure LinDistFlow ADMM LEC coordination and TSO-DSO P-Q FOR."""

from __future__ import annotations

import math
from typing import Any

import pytest

from app.services.calculations.network_aware_admm_for import (
    compute_pq_feasible_operating_region,
    solve_network_aware_admm,
)


def _dutch_lv_feeder(
    *,
    pcc_s_max_kva: float = 65.0,
    branch_s_max: tuple[float, float, float] = (46.0, 32.0, 20.0),
) -> dict[str, Any]:
    """4-bus Dutch 400 V radial LV feeder (slack + 3 downstream LEC buses)."""
    return {
        "v_nom_kv": 0.4,
        "v_slack_pu": 1.0,
        "v_min_pu": 0.90,
        "v_max_pu": 1.10,
        "pcc_s_max_kva": pcc_s_max_kva,
        "buses": [
            {"bus_id": "B0_PCC", "is_slack": True},
            {"bus_id": "B1_NORTH", "is_slack": False},
            {"bus_id": "B2_MID", "is_slack": False},
            {"bus_id": "B3_END", "is_slack": False},
        ],
        "branches": [
            {
                "branch_id": "L1_PCC_B1",
                "from_bus": "B0_PCC",
                "to_bus": "B1_NORTH",
                "r_ohm": 0.14,
                "x_ohm": 0.06,
                "s_max_kva": branch_s_max[0],
            },
            {
                "branch_id": "L2_B1_B2",
                "from_bus": "B1_NORTH",
                "to_bus": "B2_MID",
                "r_ohm": 0.18,
                "x_ohm": 0.08,
                "s_max_kva": branch_s_max[1],
            },
            {
                "branch_id": "L3_B2_B3",
                "from_bus": "B2_MID",
                "to_bus": "B3_END",
                "r_ohm": 0.24,
                "x_ohm": 0.10,
                "s_max_kva": branch_s_max[2],
            },
        ],
    }


def _dutch_lv_admm_payload() -> dict[str, Any]:
    """24-hour Dutch LV LEC payload where copper-plate causes voltage & thermal breaches."""
    horizon = 24
    pv_shape = [
        max(0.0, math.sin(math.pi * (h - 6) / 12.0)) if 6 <= h <= 18 else 0.0
        for h in range(horizon)
    ]
    dem_shape = [
        0.45
        + 0.35 * math.exp(-0.5 * ((h - 19.0) / 2.5) ** 2)
        + 0.20 * math.exp(-0.5 * ((h - 8.0) / 2.0) ** 2)
        for h in range(horizon)
    ]
    import_price = [
        round(
            0.22 + 0.14 * math.exp(-0.5 * ((h - 19.0) / 2.5) ** 2) - 0.06 * pv_shape[h],
            4,
        )
        for h in range(horizon)
    ]
    export_price = [0.09] * horizon

    return {
        "feeder": _dutch_lv_feeder(),
        "buildings": [
            {
                "building_id": "lec_b1",
                "bus_id": "B1_NORTH",
                "demand_kw": [round(12.0 * d, 3) for d in dem_shape],
                "pv_kw": [round(18.0 * p, 3) for p in pv_shape],
                "q_base_kvar": [round(2.0 * d, 3) for d in dem_shape],
                "bess": {
                    "capacity_kwh": 25.0,
                    "max_charge_kw": 10.0,
                    "max_discharge_kw": 10.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "degradation_eur_per_kwh": 0.01,
                },
                "inverter_s_max_kva": 24.0,
                "allow_pv_curtailment": True,
                "pv_curtailment_cost_eur_per_kwh": 0.02,
            },
            {
                "building_id": "lec_b2",
                "bus_id": "B2_MID",
                "demand_kw": [round(10.0 * d, 3) for d in dem_shape],
                "pv_kw": [round(24.0 * p, 3) for p in pv_shape],
                "q_base_kvar": [round(1.5 * d, 3) for d in dem_shape],
                "bess": {
                    "capacity_kwh": 30.0,
                    "max_charge_kw": 12.0,
                    "max_discharge_kw": 12.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "degradation_eur_per_kwh": 0.01,
                },
                "inverter_s_max_kva": 30.0,
                "allow_pv_curtailment": True,
                "pv_curtailment_cost_eur_per_kwh": 0.02,
            },
            {
                "building_id": "lec_b3",
                "bus_id": "B3_END",
                "demand_kw": [round(8.0 * d, 3) for d in dem_shape],
                "pv_kw": [round(32.0 * p, 3) for p in pv_shape],
                "q_base_kvar": [round(1.0 * d, 3) for d in dem_shape],
                "bess": {
                    "capacity_kwh": 35.0,
                    "max_charge_kw": 14.0,
                    "max_discharge_kw": 14.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "degradation_eur_per_kwh": 0.01,
                },
                "inverter_s_max_kva": 36.0,
                "allow_pv_curtailment": True,
                "pv_curtailment_cost_eur_per_kwh": 0.02,
            },
        ],
        "import_price_eur_per_kwh": import_price,
        "export_price_eur_per_kwh": export_price,
        "dt_hours": 1.0,
        "max_iter": 300,
    }


def _dutch_lv_pq_for_payload() -> dict[str, Any]:
    return {
        "feeder": _dutch_lv_feeder(
            pcc_s_max_kva=75.0,
            branch_s_max=(52.0, 36.0, 24.0),
        ),
        "ders": [
            {
                "der_id": "der_b1",
                "bus_id": "B1_NORTH",
                "p_min_kw": -18.0,
                "p_max_kw": 12.0,
                "s_rated_kva": 22.0,
                "p_base_kw": 5.0,
                "q_base_kvar": 1.0,
            },
            {
                "der_id": "der_b2",
                "bus_id": "B2_MID",
                "p_min_kw": -22.0,
                "p_max_kw": 14.0,
                "s_rated_kva": 26.0,
                "p_base_kw": 4.0,
                "q_base_kvar": 0.8,
            },
            {
                "der_id": "der_b3",
                "bus_id": "B3_END",
                "p_min_kw": -24.0,
                "p_max_kw": 16.0,
                "s_rated_kva": 28.0,
                "p_base_kw": 3.0,
                "q_base_kvar": 0.5,
            },
        ],
        "n_directions": 36,
    }


def test_lindistflow_exact_three_phase_voltage_scaling() -> None:
    """Verify exact 2 / (1000 * V_LL^2) scaling on a 2-bus 400 V radial feeder."""
    # 20 kW load, 10 kvar inductive load on 0.4 kV feeder with R=0.20 Ohm, X=0.10 Ohm:
    # kappa = 2 / (1000 * 0.4^2) = 0.0125
    # v_sq = 1.0 - 0.0125 * (0.20 * 20 + 0.10 * 10) = 1.0 - 0.0125 * 5.0 = 0.9375
    # v_pu = sqrt(0.9375)
    payload: dict[str, Any] = {
        "feeder": {
            "v_nom_kv": 0.4,
            "v_slack_pu": 1.0,
            "v_min_pu": 0.90,
            "v_max_pu": 1.10,
            "pcc_s_max_kva": 100.0,
            "buses": [
                {"bus_id": "S", "is_slack": True},
                {"bus_id": "B1", "is_slack": False},
            ],
            "branches": [
                {
                    "branch_id": "BR1",
                    "from_bus": "S",
                    "to_bus": "B1",
                    "r_ohm": 0.20,
                    "x_ohm": 0.10,
                    "s_max_kva": 100.0,
                }
            ],
        },
        "buildings": [
            {
                "building_id": "b1",
                "bus_id": "B1",
                "demand_kw": [20.0],
                "pv_kw": [0.0],
                "q_base_kvar": [10.0],
            }
        ],
        "import_price_eur_per_kwh": 0.25,
        "export_price_eur_per_kwh": 0.08,
    }
    out = solve_network_aware_admm(payload)
    expected_v_pu = math.sqrt(1.0 - 0.0125 * (0.20 * 20.0 + 0.10 * 10.0))
    actual_v_pu = out["network_aware"]["bus_voltages_pu"]["B1"][0]
    assert actual_v_pu == pytest.approx(expected_v_pu, rel=1e-9, abs=1e-9)
    assert out["network_aware"]["bus_voltages_pu"]["S"][0] == pytest.approx(1.0)
    assert out["converged"] is True
    assert out["centralized_reference"]["admm_vs_centralized_rel_gap"] < 1e-6


def test_dutch_lv_feeder_admm_eliminates_violations_and_matches_centralized_opf() -> (
    None
):
    """Network-aware ADMM eliminates copper-plate breaches and hits <1e-4 OPF gap."""
    out = solve_network_aware_admm(_dutch_lv_admm_payload())

    assert out["converged"] is True
    assert out["iterations"] <= 300
    assert len(out["primal_residual_history"]) == out["iterations"]
    assert len(out["dual_residual_history"]) == out["iterations"]
    assert len(out["rho_history"]) == out["iterations"]

    # Centralized OPF parity strictly < 1e-4
    assert out["centralized_reference"]["admm_vs_centralized_rel_gap"] < 1e-4

    # Copper-plate baseline must suffer real internal feeder violations
    cp = out["copper_plate_baseline"]
    assert cp["voltage_violations"] > 0
    assert cp["thermal_violations"] > 0
    assert cp["max_voltage_excursion_pu"] > 0.01

    # Network-aware ADMM strictly respects EN 50160 voltage, branch, PCC, and inverter limits
    net = out["network_aware"]
    assert net["voltage_violations"] == 0
    assert net["thermal_violations"] == 0
    assert net["pcc_violations"] == 0
    assert net["all_inverters_feasible"] is True
    assert net["v_min_pu"] >= 0.90 - 1e-4
    assert net["v_max_pu"] <= 1.10 + 1e-4
    assert net["max_branch_loading_pct"] <= 100.0 + 1e-2
    assert net["max_pcc_loading_pct"] <= 100.0 + 1e-2
    assert net["max_congestion_shadow_price_eur_per_kwh"] > 0.0

    # Baseline delta captures improvements cleanly
    delta = out["baseline_delta"]
    assert delta["voltage_violations_eliminated"] == cp["voltage_violations"]
    assert delta["thermal_violations_eliminated"] == cp["thermal_violations"]
    assert delta["max_voltage_excursion_reduction_pu"] > 0.01

    # Privacy audit confirms only (P, Q) leave private building subproblems
    privacy = out["privacy_audit"]
    assert privacy["shared_fields"] == ["p_net_kw", "q_net_kvar"]
    assert set(privacy["private_fields_retained_locally"]) == {
        "demand_kw",
        "pv_kw",
        "bess_soc",
        "curtailment_kw",
    }
    assert privacy["coordinator_accesses_private_profiles"] is False


def test_unconstrained_feeder_matches_copper_plate_and_centralized() -> None:
    """When feeder limits do not bind, ADMM, copper-plate, and centralized agree."""
    payload = _dutch_lv_admm_payload()
    payload["feeder"] = _dutch_lv_feeder(
        pcc_s_max_kva=500.0,
        branch_s_max=(500.0, 500.0, 500.0),
    )
    for br in payload["feeder"]["branches"]:
        br["r_ohm"] = 0.005
        br["x_ohm"] = 0.002

    out = solve_network_aware_admm(payload)
    assert out["converged"] is True
    assert out["copper_plate_baseline"]["voltage_violations"] == 0
    assert out["copper_plate_baseline"]["thermal_violations"] == 0
    assert out["network_aware"]["voltage_violations"] == 0
    assert out["centralized_reference"]["admm_vs_centralized_rel_gap"] < 1e-4
    assert abs(out["baseline_delta"]["network_feasibility_cost_delta_eur"]) < 1e-2


def test_y_branching_radial_tree_and_terminal_soc_enforcement() -> None:
    """Verify Y-shaped radial tree shared-path impedance coupling and terminal SoC."""
    payload: dict[str, Any] = {
        "feeder": {
            "v_nom_kv": 0.4,
            "v_slack_pu": 1.0,
            "v_min_pu": 0.92,
            "v_max_pu": 1.08,
            "pcc_s_max_kva": 60.0,
            "buses": [
                {"bus_id": "B0", "is_slack": True},
                {"bus_id": "B1", "is_slack": False},
                {"bus_id": "B2A", "is_slack": False},
                {"bus_id": "B2B", "is_slack": False},
            ],
            "branches": [
                {
                    "branch_id": "TRUNK",
                    "from_bus": "B0",
                    "to_bus": "B1",
                    "r_ohm": 0.15,
                    "x_ohm": 0.07,
                    "s_max_kva": 40.0,
                },
                {
                    "branch_id": "LAT_A",
                    "from_bus": "B1",
                    "to_bus": "B2A",
                    "r_ohm": 0.20,
                    "x_ohm": 0.08,
                    "s_max_kva": 25.0,
                },
                {
                    "branch_id": "LAT_B",
                    "from_bus": "B1",
                    "to_bus": "B2B",
                    "r_ohm": 0.22,
                    "x_ohm": 0.09,
                    "s_max_kva": 25.0,
                },
            ],
        },
        "buildings": [
            {
                "building_id": "lat_a_bldg",
                "bus_id": "B2A",
                "demand_kw": [6.0, 5.0, 4.0, 10.0, 12.0, 8.0],
                "pv_kw": [0.0, 14.0, 26.0, 18.0, 2.0, 0.0],
                "bess": {
                    "capacity_kwh": 20.0,
                    "max_charge_kw": 8.0,
                    "max_discharge_kw": 8.0,
                    "soc_min": 0.15,
                    "soc_max": 0.85,
                    "soc_init": 0.50,
                    "soc_terminal": 0.50,
                    "enforce_terminal_soc": True,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "degradation_eur_per_kwh": 0.01,
                },
                "inverter_s_max_kva": 28.0,
                "allow_pv_curtailment": True,
                "pv_curtailment_cost_eur_per_kwh": 0.02,
            },
            {
                "building_id": "lat_b_bldg",
                "bus_id": "B2B",
                "demand_kw": [7.0, 6.0, 4.0, 9.0, 14.0, 9.0],
                "pv_kw": [0.0, 12.0, 24.0, 15.0, 1.0, 0.0],
                "inverter_s_max_kva": 26.0,
                "allow_pv_curtailment": True,
                "pv_curtailment_cost_eur_per_kwh": 0.02,
            },
        ],
        "import_price_eur_per_kwh": [0.20, 0.18, 0.15, 0.22, 0.35, 0.28],
        "export_price_eur_per_kwh": 0.08,
        "dt_hours": 1.0,
        "max_iter": 300,
    }
    out = solve_network_aware_admm(payload)
    assert out["converged"] is True
    assert out["network_aware"]["voltage_violations"] == 0
    assert out["network_aware"]["thermal_violations"] == 0
    assert out["centralized_reference"]["admm_vs_centralized_rel_gap"] < 1e-4


def test_pq_feasible_operating_region_network_shrinks_and_is_strictly_feasible() -> (
    None
):
    """Network-aware P-Q FOR is a strictly feasible convex subset of copper-plate FOR."""
    out = compute_pq_feasible_operating_region(_dutch_lv_pq_for_payload())

    cp = out["copper_plate_for"]
    net = out["network_aware_for"]
    delta = out["baseline_delta"]

    assert cp["all_vertices_feasible"] is True
    assert net["all_vertices_feasible"] is True
    assert cp["vertex_count"] >= 4
    assert net["vertex_count"] >= 4
    assert cp["area_kva2"] > 0.0
    assert net["area_kva2"] > 0.0
    assert net["area_kva2"] < cp["area_kva2"]
    assert delta["for_area_shrink_pct"] > 5.0
    assert delta["active_import_headroom_delta_kw"] <= 1e-6
    assert delta["active_export_headroom_delta_kw"] <= 1e-6
    assert delta["reactive_inductive_delta_kvar"] <= 1e-6
    assert delta["reactive_capacitive_delta_kvar"] <= 1e-6
    assert len(delta["binding_buses"]) >= 1
    assert len(delta["binding_branches"]) >= 1

    # Verify strict CCW orientation of convex hull vertices (signed shoelace area > 0)
    verts = [(v["p_kw"], v["q_kvar"]) for v in net["vertices"]]
    signed_area = 0.5 * math.fsum(
        verts[i][0] * verts[(i + 1) % len(verts)][1]
        - verts[(i + 1) % len(verts)][0] * verts[i][1]
        for i in range(len(verts))
    )
    assert signed_area == pytest.approx(net["area_kva2"], rel=1e-9)

    # Every vertex satisfies Euclidean PCC apparent-power circle strictly
    for v in net["vertices"]:
        assert math.hypot(v["p_kw"], v["q_kvar"]) <= 75.0 + 1e-6


def test_pq_for_non_divisible_directions_and_unconstrained_parity() -> None:
    """Non-multiple-of-4 directions still capture exact extrema; slack-only has 0 shrink."""
    payload: dict[str, Any] = {
        "feeder": {
            "v_nom_kv": 0.4,
            "v_slack_pu": 1.0,
            "v_min_pu": 0.90,
            "v_max_pu": 1.10,
            "pcc_s_max_kva": 50.0,
            "buses": [{"bus_id": "PCC", "is_slack": True}],
            "branches": [],
        },
        "ders": [
            {
                "der_id": "d1",
                "bus_id": "PCC",
                "p_min_kw": -30.0,
                "p_max_kw": 30.0,
                "s_rated_kva": 35.0,
            }
        ],
        "n_directions": 10,
    }
    out = compute_pq_feasible_operating_region(payload)
    assert out["network_aware_for"]["all_vertices_feasible"] is True
    assert out["baseline_delta"]["for_area_shrink_pct"] == pytest.approx(0.0, abs=1e-6)
    assert out["network_aware_for"]["p_max_kw"] == pytest.approx(30.0, abs=1e-4)
    assert out["network_aware_for"]["p_min_kw"] == pytest.approx(-30.0, abs=1e-4)


def test_validation_rejects_invalid_topologies_and_parameters() -> None:
    """Invalid radial trees, slack counts, prices, and direction counts raise ValueError."""
    # Cycle in radial feeder
    cyclic = _dutch_lv_pq_for_payload()
    cyclic["feeder"]["branches"].append(
        {
            "branch_id": "L_LOOP",
            "from_bus": "B3_END",
            "to_bus": "B1_NORTH",
            "r_ohm": 0.1,
            "x_ohm": 0.05,
            "s_max_kva": 30.0,
        }
    )
    with pytest.raises(ValueError, match="branches"):
        compute_pq_feasible_operating_region(cyclic)

    # Zero slack buses
    no_slack = _dutch_lv_pq_for_payload()
    no_slack["feeder"]["buses"][0]["is_slack"] = False
    with pytest.raises(ValueError, match="exactly one slack bus"):
        compute_pq_feasible_operating_region(no_slack)

    # Disconnected feeder (same edge count N-1, but cycle + isolated node)
    disconnected = _dutch_lv_pq_for_payload()
    disconnected["feeder"]["branches"][2]["from_bus"] = "B1_NORTH"
    disconnected["feeder"]["branches"][2]["to_bus"] = "B0_PCC"
    with pytest.raises(ValueError, match="cycle"):
        compute_pq_feasible_operating_region(disconnected)

    # Export price > import price (non-convex)
    bad_price = _dutch_lv_admm_payload()
    bad_price["export_price_eur_per_kwh"] = 0.99
    with pytest.raises(ValueError, match="convexity"):
        solve_network_aware_admm(bad_price)

    # Out-of-range n_directions
    bad_dirs = _dutch_lv_pq_for_payload()
    bad_dirs["n_directions"] = 4
    with pytest.raises(ValueError, match="n_directions"):
        compute_pq_feasible_operating_region(bad_dirs)
