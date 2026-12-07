"""Comprehensive tests for radial LV/MV feeder AC power flow, LinDistFlow & hosting capacity."""

from __future__ import annotations

import ast
import cmath
import math
import time
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.feeder_power_flow import (
    compute_hosting_capacity,
    compute_lindistflow_sensitivities,
    evaluate_feeder_study,
    solve_radial_power_flow,
)


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------
def _make_2bus_feeder(
    *,
    v_nom_kv: float = 0.4,
    v_slack_pu: float = 1.0,
    r_ohm: float = 0.2,
    x_ohm: float = 0.1,
    p_load_kw: float = 30.0,
    q_load_kvar: float = 10.0,
    i_max_a: float | None = 200.0,
    s_rated_kva: float | None = None,
    v_min_pu: float = 0.90,
    v_max_pu: float = 1.10,
) -> dict[str, Any]:
    branch: dict[str, Any] = {
        "id": "L01",
        "from_bus": "B0",
        "to_bus": "B1",
        "r_ohm": r_ohm,
        "x_ohm": x_ohm,
    }
    if i_max_a is not None:
        branch["i_max_a"] = i_max_a
    feeder: dict[str, Any] = {
        "v_nom_kv": v_nom_kv,
        "v_slack_pu": v_slack_pu,
        "v_min_pu": v_min_pu,
        "v_max_pu": v_max_pu,
        "buses": [
            {"id": "B0", "is_slack": True},
            {"id": "B1", "p_load_kw": p_load_kw, "q_load_kvar": q_load_kvar},
        ],
        "branches": [branch],
    }
    if s_rated_kva is not None:
        feeder["s_rated_kva"] = s_rated_kva
    return feeder


def _make_branched_5bus_feeder(
    *,
    v_nom_kv: float = 0.4,
    v_slack_pu: float = 1.0,
    s_rated_kva: float | None = 250.0,
) -> dict[str, Any]:
    """5-bus branched LV feeder:
    B0 --(L1)-- B1 --(L2)-- B2 --(L3)-- B3
                 |
                (L4)
                 |
                 B4
    """
    return {
        "v_nom_kv": v_nom_kv,
        "v_slack_pu": v_slack_pu,
        "s_rated_kva": s_rated_kva,
        "buses": [
            {"id": "B0", "is_slack": True, "p_load_kw": 0.0, "q_load_kvar": 0.0},
            {"id": "B1", "p_load_kw": 15.0, "q_load_kvar": 4.0},
            {"id": "B2", "p_load_kw": 20.0, "q_load_kvar": 6.0},
            {"id": "B3", "p_load_kw": 12.0, "q_load_kvar": 3.0},
            {"id": "B4", "p_load_kw": 18.0, "q_load_kvar": 5.0},
        ],
        "branches": [
            {
                "id": "L1",
                "from_bus": "B0",
                "to_bus": "B1",
                "r_ohm_per_km": 0.25,
                "x_ohm_per_km": 0.08,
                "length_km": 0.20,
                "i_max_a": 240.0,
            },
            {
                "id": "L2",
                "from_bus": "B1",
                "to_bus": "B2",
                "r_ohm": 0.08,
                "x_ohm": 0.03,
                "i_max_a": 180.0,
            },
            {
                "id": "L3",
                "from_bus": "B2",
                "to_bus": "B3",
                "r_ohm": 0.12,
                "x_ohm": 0.04,
                "i_max_a": 140.0,
            },
            {
                "id": "L4",
                "from_bus": "B1",
                "to_bus": "B4",
                "r_ohm": 0.10,
                "x_ohm": 0.05,
                "i_max_a": 150.0,
            },
        ],
    }


def _make_10bus_feeder() -> dict[str, Any]:
    """10-bus radial LV feeder with main spine (B0..B6) and lateral (B2->B7->B8->B9)."""
    buses: list[dict[str, Any]] = [{"id": "B0", "is_slack": True}]
    for i in range(1, 10):
        buses.append(
            {
                "id": f"B{i}",
                "p_load_kw": 4.0 + 0.5 * i,
                "q_load_kvar": 1.0 + 0.1 * i,
            }
        )
    edges = [
        ("B0", "B1", 0.04, 0.02, 260.0),
        ("B1", "B2", 0.05, 0.02, 220.0),
        ("B2", "B3", 0.06, 0.025, 180.0),
        ("B3", "B4", 0.06, 0.025, 160.0),
        ("B4", "B5", 0.07, 0.03, 140.0),
        ("B5", "B6", 0.08, 0.03, 120.0),
        ("B2", "B7", 0.06, 0.03, 160.0),
        ("B7", "B8", 0.07, 0.03, 140.0),
        ("B8", "B9", 0.08, 0.035, 120.0),
    ]
    branches = [
        {
            "id": f"L_{u}_{v}",
            "from_bus": u,
            "to_bus": v,
            "r_ohm": r,
            "x_ohm": x,
            "i_max_a": imax,
        }
        for u, v, r, x, imax in edges
    ]
    return {
        "v_nom_kv": 0.4,
        "v_slack_pu": 1.0,
        "s_rated_kva": 250.0,
        "buses": buses,
        "branches": branches,
    }


def _analytical_2bus_solution(
    v_nom_kv: float,
    v_slack_pu: float,
    r_ohm: float,
    x_ohm: float,
    p_kw: float,
    q_kvar: float,
) -> tuple[float, float, float, float, float]:
    """Closed-form exact 2-bus balanced 3-phase AC solution.

    Returns (v1_pu, angle1_deg, i_mag_a, p_loss_kw, q_loss_kvar).
    """
    v_ll_nom = v_nom_kv * 1000.0
    v0_ll = v_slack_pu * v_ll_nom
    p_w = p_kw * 1000.0
    q_var = q_kvar * 1000.0

    # Quadratic in u = |V1_ll|^2:
    # u^2 + (2*(R*P + X*Q) - V0_ll^2)*u + (R^2 + X^2)*(P^2 + Q^2) = 0
    b = 2.0 * (r_ohm * p_w + x_ohm * q_var) - v0_ll * v0_ll
    c = (r_ohm * r_ohm + x_ohm * x_ohm) * (p_w * p_w + q_var * q_var)
    disc = b * b - 4.0 * c
    assert disc >= 0.0
    v1_ll_sq = 0.5 * (-b + math.sqrt(disc))
    v1_ll = math.sqrt(v1_ll_sq)
    v1_pu = v1_ll / v_ll_nom

    # Exact complex phase voltage: V0*V1r = |V1|^2 + (R*p + X*q), V0*V1x = -(X*p - R*q)
    v0_ph = v0_ll / math.sqrt(3.0)
    v1_ph_sq = v1_ll_sq / 3.0
    p_ph = p_w / 3.0
    q_ph = q_var / 3.0
    v1_r = (v1_ph_sq + r_ohm * p_ph + x_ohm * q_ph) / v0_ph
    v1_x = -(x_ohm * p_ph - r_ohm * q_ph) / v0_ph
    angle1_deg = math.degrees(cmath.phase(complex(v1_r, v1_x)))

    i_mag_a = math.hypot(p_w, q_var) / (math.sqrt(3.0) * v1_ll)
    p_loss_kw = (3.0 * i_mag_a * i_mag_a * r_ohm) / 1000.0
    q_loss_kvar = (3.0 * i_mag_a * i_mag_a * x_ohm) / 1000.0
    return v1_pu, angle1_deg, i_mag_a, p_loss_kw, q_loss_kvar


# ---------------------------------------------------------------------------
# 1. Static / Contract Checks (stdlib-only, zero bare sum())
# ---------------------------------------------------------------------------
def test_module_uses_allowed_stdlib_imports_and_no_bare_sum() -> None:
    module_path = (
        Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "feeder_power_flow.py"
    )
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    allowed = {"__future__", "math", "cmath", "typing", "collections"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in allowed
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            assert node.module.split(".")[0] in allowed
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "sum", "Bare sum() is forbidden; use math.fsum()"


# ---------------------------------------------------------------------------
# 2. Exact 2-Bus Analytical AC Power Flow & Power Conservation
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("v_nom_kv", "v_slack_pu", "r_ohm", "x_ohm", "p_kw", "q_kvar"),
    [
        (0.4, 1.0, 0.2, 0.1, 30.0, 10.0),  # LV load
        (0.4, 1.02, 0.18, 0.06, -45.0, 5.0),  # LV PV reverse export + inductive Q
        (10.0, 1.01, 1.2, 2.4, 2500.0, 800.0),  # MV heavily inductive feeder
        (10.0, 1.0, 0.8, 1.6, -3200.0, -400.0),  # MV large PV export
    ],
)
def test_2bus_exact_analytical_ac_solution(
    v_nom_kv: float,
    v_slack_pu: float,
    r_ohm: float,
    x_ohm: float,
    p_kw: float,
    q_kvar: float,
) -> None:
    feeder = _make_2bus_feeder(
        v_nom_kv=v_nom_kv,
        v_slack_pu=v_slack_pu,
        r_ohm=r_ohm,
        x_ohm=x_ohm,
        p_load_kw=p_kw,
        q_load_kvar=q_kvar,
        i_max_a=None,
    )
    res = solve_radial_power_flow(feeder, tol_pu=1e-12)
    assert res["converged"] is True
    assert res["voltage_collapse"] is False
    assert res["power_reconciled"] is True

    exp_v1_pu, exp_ang, exp_i, exp_ploss, exp_qloss = _analytical_2bus_solution(
        v_nom_kv, v_slack_pu, r_ohm, x_ohm, p_kw, q_kvar
    )

    b1 = res["buses"]["B1"]
    br = res["branches"][0]
    assert math.isclose(b1["v_pu"], exp_v1_pu, rel_tol=1e-10, abs_tol=1e-11)
    assert math.isclose(b1["v_kv"], exp_v1_pu * v_nom_kv, rel_tol=1e-10, abs_tol=1e-11)
    assert math.isclose(b1["angle_deg"], exp_ang, rel_tol=1e-9, abs_tol=1e-9)
    assert math.isclose(br["i_mag_a"], exp_i, rel_tol=1e-10, abs_tol=1e-10)
    assert math.isclose(br["p_loss_kw"], exp_ploss, rel_tol=1e-10, abs_tol=1e-10)
    assert math.isclose(br["q_loss_kvar"], exp_qloss, rel_tol=1e-10, abs_tol=1e-10)
    assert math.isclose(
        res["p_slack_kw"], p_kw + exp_ploss, rel_tol=1e-10, abs_tol=1e-10
    )
    assert math.isclose(
        res["q_slack_kvar"], q_kvar + exp_qloss, rel_tol=1e-10, abs_tol=1e-10
    )
    assert abs(res["p_balance_error_kw"]) < 1e-10
    assert abs(res["q_balance_error_kvar"]) < 1e-10
    assert math.isclose(
        br["p_from_kw"] - br["p_to_kw"], br["p_loss_kw"], rel_tol=1e-10, abs_tol=1e-11
    )


def test_zero_load_and_single_bus_feeders() -> None:
    zero_feeder = _make_2bus_feeder(p_load_kw=0.0, q_load_kvar=0.0)
    res = solve_radial_power_flow(zero_feeder)
    assert res["converged"] is True
    assert res["power_reconciled"] is True
    assert res["buses"]["B1"]["v_pu"] == pytest.approx(1.0, abs=1e-12)
    assert res["buses"]["B1"]["angle_deg"] == 0.0
    assert res["p_total_loss_kw"] == 0.0
    assert res["loss_pct"] == 0.0

    # Single-bus slack-only feeder
    one_bus: dict[str, Any] = {
        "v_nom_kv": 0.4,
        "slack_bus_id": "S0",
        "buses": [{"id": "S0", "p_load_kw": 12.0, "q_load_kvar": 3.0}],
        "branches": [],
    }
    res1 = solve_radial_power_flow(one_bus)
    assert res1["converged"] is True
    assert res1["p_slack_kw"] == 12.0
    assert res1["q_slack_kvar"] == 3.0
    assert res1["power_reconciled"] is True


def test_branched_5bus_and_10bus_power_flow_and_reversed_branch_orientation() -> None:
    feeder5 = _make_branched_5bus_feeder()
    res5 = solve_radial_power_flow(feeder5)
    assert res5["converged"] is True
    assert res5["power_reconciled"] is True
    assert res5["compliant"] is True
    assert abs(res5["p_balance_error_kw"]) < 1e-10
    assert abs(res5["q_balance_error_kvar"]) < 1e-10

    # Voltage must decrease monotonically along each loaded path
    assert res5["buses"]["B0"]["v_pu"] > res5["buses"]["B1"]["v_pu"]
    assert res5["buses"]["B1"]["v_pu"] > res5["buses"]["B2"]["v_pu"]
    assert res5["buses"]["B2"]["v_pu"] > res5["buses"]["B3"]["v_pu"]
    assert res5["buses"]["B1"]["v_pu"] > res5["buses"]["B4"]["v_pu"]

    # Reverse L3 branch orientation (from_bus="B3", to_bus="B2") -> identical voltages & losses
    feeder5_rev = _make_branched_5bus_feeder()
    feeder5_rev["branches"][2]["from_bus"] = "B3"
    feeder5_rev["branches"][2]["to_bus"] = "B2"
    feeder5_rev["branches"][2]["s_max_kva"] = (
        100.0  # test s_max_kva combined with i_max_a
    )
    res5_rev = solve_radial_power_flow(feeder5_rev)
    assert res5_rev["converged"] is True
    assert res5_rev["power_reconciled"] is True
    for bid in ("B0", "B1", "B2", "B3", "B4"):
        assert res5_rev["buses"][bid]["v_pu"] == pytest.approx(
            res5["buses"][bid]["v_pu"], abs=1e-12
        )
    br_l3 = next(b for b in res5_rev["branches"] if b["id"] == "L3")
    assert br_l3["p_from_kw"] < 0.0  # power enters B3 from B2
    assert math.isclose(
        br_l3["p_from_kw"] - br_l3["p_to_kw"], br_l3["p_loss_kw"], abs_tol=1e-11
    )

    # 10-bus feeder check
    feeder10 = _make_10bus_feeder()
    res10 = solve_radial_power_flow(feeder10)
    assert res10["converged"] is True
    assert res10["power_reconciled"] is True
    assert abs(res10["p_balance_error_kw"]) < 1e-10
    assert abs(res10["q_balance_error_kvar"]) < 1e-10


def test_en50160_thermal_and_transformer_violations() -> None:
    # Undervoltage + branch thermal + transformer overload
    heavy = _make_2bus_feeder(
        r_ohm=0.35,
        x_ohm=0.12,
        p_load_kw=55.0,
        q_load_kvar=15.0,
        i_max_a=70.0,
        s_rated_kva=50.0,
    )
    res_heavy = solve_radial_power_flow(heavy)
    assert res_heavy["converged"] is True
    assert res_heavy["en50160_compliant"] is False
    assert res_heavy["thermal_compliant"] is False
    assert res_heavy["transformer_compliant"] is False
    assert res_heavy["compliant"] is False
    v_types = {v["type"] for v in res_heavy["violations"]}
    assert v_types == {"voltage_lower", "thermal_branch", "transformer_rating"}

    # Overvoltage under strong PV injection
    pv_over = _make_2bus_feeder(
        r_ohm=0.35,
        x_ohm=0.10,
        p_load_kw=-65.0,
        q_load_kvar=0.0,
        i_max_a=500.0,
    )
    res_pv = solve_radial_power_flow(pv_over)
    assert res_pv["converged"] is True
    assert res_pv["en50160_compliant"] is False
    assert any(v["type"] == "voltage_upper" for v in res_pv["violations"])


def test_voltage_collapse_detection_and_raise_option() -> None:
    # Beyond nose point of 2-bus PV curve (P_max ~ 66 kW for R=0.5, X=0.5 at 0.4 kV)
    collapsed = _make_2bus_feeder(
        r_ohm=0.5,
        x_ohm=0.5,
        p_load_kw=120.0,
        q_load_kvar=40.0,
    )
    res = solve_radial_power_flow(collapsed)
    assert res["converged"] is False
    assert res["voltage_collapse"] is True
    assert res["power_reconciled"] is False
    assert res["compliant"] is False
    assert res["violations"][0]["type"] == "voltage_collapse"

    with pytest.raises(ValueError, match="voltage collapse"):
        solve_radial_power_flow(collapsed, raise_on_non_convergence=True)

    # Max iterations cap reached before convergence (bounded finite voltages != collapse)
    tight_iter = _make_2bus_feeder(
        r_ohm=0.35, x_ohm=0.2, p_load_kw=50.0, q_load_kvar=15.0
    )
    res_nc = solve_radial_power_flow(tight_iter, max_iterations=1, tol_pu=1e-12)
    assert res_nc["converged"] is False
    assert res_nc["voltage_collapse"] is False
    assert res_nc["collapse_bus_id"] is None
    assert res_nc["power_reconciled"] is False
    assert res_nc["violations"][0]["type"] == "max_iterations_exceeded"
    assert res_nc["violations"][0]["element_id"] is None

    with pytest.raises(ValueError, match="within 1 iterations"):
        solve_radial_power_flow(
            tight_iter, max_iterations=1, tol_pu=1e-12, raise_on_non_convergence=True
        )


# ---------------------------------------------------------------------------
# 3. LinDistFlow Voltage Sensitivity Jacobian
# ---------------------------------------------------------------------------
def test_lindistflow_sensitivities_match_finite_difference_bfs() -> None:
    # Lightly loaded 5-bus branched feeder near nominal voltage
    feeder = _make_branched_5bus_feeder()
    for bus in feeder["buses"]:
        if not bus.get("is_slack"):
            bus["p_load_kw"] = 1.0
            bus["q_load_kvar"] = 0.2

    sens = compute_lindistflow_sensitivities(feeder)
    assert sens["bfs_converged"] is True
    assert sens["lindistflow_valid"] is True
    assert sens["bus_ids"] == ["B1", "B2", "B3", "B4"]

    # Exact common-path resistance check:
    # Path(B3) = L1(0.05) + L2(0.08) + L3(0.12) = 0.25
    # Path(B4) = L1(0.05) + L4(0.10) = 0.15
    # Common(B3, B4) = L1 = 0.05
    assert sens["r_common_ohm"]["B3"]["B3"] == pytest.approx(0.25, abs=1e-12)
    assert sens["r_common_ohm"]["B4"]["B4"] == pytest.approx(0.15, abs=1e-12)
    assert sens["r_common_ohm"]["B3"]["B4"] == pytest.approx(0.05, abs=1e-12)
    assert sens["r_common_ohm"]["B4"]["B3"] == pytest.approx(0.05, abs=1e-12)

    # LinDistFlow predicted voltage should be very close to exact BFS near nominal
    assert sens["max_voltage_error_pu"] is not None
    assert sens["max_voltage_error_pu"] < 1e-4

    # Cross-check every entry of dV/dP and dV/dQ against central finite-difference BFS
    eps_kw = 0.05
    eps_kvar = 0.05
    for k_id in sens["bus_ids"]:
        f_plus = _make_branched_5bus_feeder()
        f_minus = _make_branched_5bus_feeder()
        for f_mod, delta in ((f_plus, eps_kw), (f_minus, -eps_kw)):
            for b in f_mod["buses"]:
                if not b.get("is_slack"):
                    b["p_load_kw"] = 1.0 + (delta if b["id"] == k_id else 0.0)
                    b["q_load_kvar"] = 0.2
        r_plus = solve_radial_power_flow(f_plus)
        r_minus = solve_radial_power_flow(f_minus)

        fq_plus = _make_branched_5bus_feeder()
        fq_minus = _make_branched_5bus_feeder()
        for f_mod, delta in ((fq_plus, eps_kvar), (fq_minus, -eps_kvar)):
            for b in f_mod["buses"]:
                if not b.get("is_slack"):
                    b["p_load_kw"] = 1.0
                    b["q_load_kvar"] = 0.2 + (delta if b["id"] == k_id else 0.0)
        rq_plus = solve_radial_power_flow(fq_plus)
        rq_minus = solve_radial_power_flow(fq_minus)

        for j_id in sens["bus_ids"]:
            fd_dp = (r_plus["buses"][j_id]["v_pu"] - r_minus["buses"][j_id]["v_pu"]) / (
                2.0 * eps_kw
            )
            fd_dq = (
                rq_plus["buses"][j_id]["v_pu"] - rq_minus["buses"][j_id]["v_pu"]
            ) / (2.0 * eps_kvar)
            assert math.isclose(
                sens["dv_dp_pu_per_kw"][j_id][k_id], fd_dp, rel_tol=0.015
            )
            assert math.isclose(
                sens["dv_dq_pu_per_kvar"][j_id][k_id], fd_dq, rel_tol=0.015
            )


def test_lindistflow_compare_bfs_false_and_invalid_v_sq() -> None:
    feeder = _make_2bus_feeder(r_ohm=1.0, x_ohm=0.5, p_load_kw=200.0, q_load_kvar=50.0)
    sens = compute_lindistflow_sensitivities(feeder, compare_bfs=False)
    assert sens["bfs_converged"] is None
    assert sens["v_bfs_pu"] == {}
    assert sens["lindistflow_valid"] is False
    assert sens["v_lindistflow_pu"]["B1"] == 0.0


# ---------------------------------------------------------------------------
# 4. Nodal PV/EV Hosting Capacity & Binding Constraints
# ---------------------------------------------------------------------------
def _assert_hc_exactness(
    feeder: dict[str, Any],
    bus_id: str,
    hc_kw: float,
    binding_constraint: str,
    binding_element_id: str | None,
    *,
    mode: str,
    tol_kw: float,
    ev_pf: float = 1.0,
    volt_var_enabled: bool = False,
) -> None:
    """Verify HC is feasible and HC + 2*tol_kw violates the exact reported binding constraint."""

    def _run_at(delta: float) -> dict[str, Any]:
        f_copy: dict[str, Any] = {
            **feeder,
            "buses": [dict(b) for b in feeder["buses"]],
            "branches": [dict(br) for br in feeder["branches"]],
        }
        pv_caps: dict[str, float] | None = None
        for b in f_copy["buses"]:
            if b["id"] == bus_id:
                if mode == "pv":
                    b["p_load_kw"] = float(b.get("p_load_kw", 0.0)) - delta
                    if volt_var_enabled:
                        pv_caps = {bus_id: delta}
                else:
                    b["p_load_kw"] = float(b.get("p_load_kw", 0.0)) + delta
                    if ev_pf < 1.0:
                        tan_phi = math.sqrt(1.0 - ev_pf * ev_pf) / ev_pf
                        b["q_load_kvar"] = (
                            float(b.get("q_load_kvar", 0.0)) + delta * tan_phi
                        )
        return solve_radial_power_flow(
            f_copy,
            volt_var_enabled=volt_var_enabled,
            pv_capacities_kw=pv_caps,
        )

    res_ok = _run_at(hc_kw)
    assert res_ok["converged"] is True
    assert res_ok["compliant"] is True

    res_viol = _run_at(hc_kw + 2.0 * tol_kw)
    if binding_constraint == "voltage_collapse":
        assert res_viol["converged"] is False
    else:
        assert res_viol["compliant"] is False
        matched = [
            v
            for v in res_viol["violations"]
            if v["type"] == binding_constraint and v["element_id"] == binding_element_id
        ]
        assert len(matched) == 1


def test_hosting_capacity_voltage_thermal_transformer_and_collapse_limits() -> None:
    tol_kw = 1e-2

    # 1) Voltage-limited branched 5-bus feeder (large thermal/transformer limits)
    f_volt = _make_branched_5bus_feeder(s_rated_kva=1000.0)
    for br in f_volt["branches"]:
        br["i_max_a"] = 2000.0
    hc_v = compute_hosting_capacity(f_volt, tol_kw=tol_kw, ev_power_factor=0.95)
    assert hc_v["base_case_compliant"] is True
    assert hc_v["bottleneck_pv_bus_id"] == "B3"  # electrically farthest bus
    assert hc_v["bottleneck_ev_bus_id"] == "B3"
    for bid in ("B1", "B2", "B3", "B4"):
        rec = hc_v["buses"][bid]
        assert rec["pv_binding_constraint"] == "voltage_upper"
        assert rec["ev_binding_constraint"] == "voltage_lower"
        _assert_hc_exactness(
            f_volt,
            bid,
            rec["pv_hosting_capacity_kw"],
            rec["pv_binding_constraint"],
            rec["pv_binding_element_id"],
            mode="pv",
            tol_kw=tol_kw,
        )
        _assert_hc_exactness(
            f_volt,
            bid,
            rec["ev_hosting_capacity_kw"],
            rec["ev_binding_constraint"],
            rec["ev_binding_element_id"],
            mode="ev",
            tol_kw=tol_kw,
            ev_pf=0.95,
        )

    # 2) Thermal-branch limited feeder (short low-impedance cable with tight ampacity)
    f_therm = _make_2bus_feeder(
        r_ohm=0.01, x_ohm=0.005, p_load_kw=5.0, q_load_kvar=0.0, i_max_a=60.0
    )
    hc_t = compute_hosting_capacity(f_therm, tol_kw=tol_kw)
    rec_t = hc_t["buses"]["B1"]
    assert rec_t["pv_binding_constraint"] == "thermal_branch"
    assert rec_t["pv_binding_element_id"] == "L01"
    assert rec_t["ev_binding_constraint"] == "thermal_branch"
    assert rec_t["ev_binding_element_id"] == "L01"
    _assert_hc_exactness(
        f_therm,
        "B1",
        rec_t["pv_hosting_capacity_kw"],
        "thermal_branch",
        "L01",
        mode="pv",
        tol_kw=tol_kw,
    )
    _assert_hc_exactness(
        f_therm,
        "B1",
        rec_t["ev_hosting_capacity_kw"],
        "thermal_branch",
        "L01",
        mode="ev",
        tol_kw=tol_kw,
    )

    # 3) Transformer-rating limited feeder
    f_tx = _make_2bus_feeder(
        r_ohm=0.01,
        x_ohm=0.005,
        p_load_kw=5.0,
        q_load_kvar=0.0,
        i_max_a=500.0,
        s_rated_kva=35.0,
    )
    hc_tx = compute_hosting_capacity(f_tx, tol_kw=tol_kw)
    rec_tx = hc_tx["buses"]["B1"]
    assert rec_tx["pv_binding_constraint"] == "transformer_rating"
    assert rec_tx["pv_binding_element_id"] == "B0"
    assert rec_tx["ev_binding_constraint"] == "transformer_rating"
    _assert_hc_exactness(
        f_tx,
        "B1",
        rec_tx["ev_hosting_capacity_kw"],
        "transformer_rating",
        "B0",
        mode="ev",
        tol_kw=tol_kw,
    )

    # 4) Voltage-collapse limited feeder (very wide voltage bounds, no thermal cap)
    f_col = _make_2bus_feeder(
        r_ohm=0.5,
        x_ohm=0.5,
        p_load_kw=10.0,
        q_load_kvar=0.0,
        i_max_a=None,
        v_min_pu=0.10,
        v_max_pu=2.50,
    )
    hc_col = compute_hosting_capacity(f_col, tol_kw=0.05)
    rec_col = hc_col["buses"]["B1"]
    assert rec_col["ev_binding_constraint"] == "voltage_collapse"
    assert rec_col["ev_hosting_capacity_kw"] > 0.0
    _assert_hc_exactness(
        f_col,
        "B1",
        rec_col["ev_hosting_capacity_kw"],
        "voltage_collapse",
        rec_col["ev_binding_element_id"],
        mode="ev",
        tol_kw=0.05,
    )


def test_hosting_capacity_base_violation_search_limit_and_target_buses() -> None:
    # Base violation -> 0.0 kW with base_violation
    f_bad = _make_2bus_feeder(v_slack_pu=1.12, p_load_kw=0.0, q_load_kvar=0.0)
    hc_bad = compute_hosting_capacity(f_bad)
    assert hc_bad["base_case_compliant"] is False
    assert hc_bad["buses"]["B1"]["pv_hosting_capacity_kw"] == 0.0
    assert hc_bad["buses"]["B1"]["pv_binding_constraint"] == "base_violation"
    assert hc_bad["buses"]["B1"]["ev_hosting_capacity_kw"] == 0.0
    assert hc_bad["buses"]["B1"]["ev_binding_constraint"] == "base_violation"

    # Base collapse -> 0.0 kW with voltage_collapse
    f_base_col = _make_2bus_feeder(
        r_ohm=0.5, x_ohm=0.5, p_load_kw=120.0, q_load_kvar=40.0
    )
    hc_bc = compute_hosting_capacity(f_base_col)
    assert hc_bc["base_case_converged"] is False
    assert hc_bc["buses"]["B1"]["pv_binding_constraint"] == "voltage_collapse"

    # Search limit reached on MV feeder with tiny max_search_kw
    f_mv = _make_2bus_feeder(
        v_nom_kv=10.0,
        r_ohm=0.1,
        x_ohm=0.1,
        p_load_kw=10.0,
        q_load_kvar=0.0,
        i_max_a=None,
    )
    hc_lim = compute_hosting_capacity(f_mv, max_search_kw=50.0, tol_kw=0.1)
    assert hc_lim["buses"]["B1"]["pv_hosting_capacity_kw"] == 50.0
    assert hc_lim["buses"]["B1"]["pv_binding_constraint"] == "search_limit"

    # Target buses subset
    f5 = _make_branched_5bus_feeder()
    hc_sub = compute_hosting_capacity(f5, target_buses=["B3", "B4"], tol_kw=0.05)
    assert list(hc_sub["buses"].keys()) == ["B3", "B4"]

    # Base violation with Volt-Var enabled -> 0.0 uplift & 0.0%
    hc_bad_vv = compute_hosting_capacity(f_bad, volt_var_enabled=True)
    assert hc_bad_vv["buses"]["B1"]["volt_var_uplift_kw"] == 0.0
    assert hc_bad_vv["buses"]["B1"]["volt_var_uplift_pct"] == 0.0


def test_hosting_capacity_simultaneous_multi_constraint_tie_breaking() -> None:
    # Construct a feeder where voltage, branch ampacity, and transformer rating
    # all cross within a coarse bisection bracket so tie-breaking selects the earliest.
    f_pv = _make_2bus_feeder(
        v_nom_kv=0.4,
        v_slack_pu=1.0,
        r_ohm=0.25,
        x_ohm=0.05,
        p_load_kw=0.0,
        q_load_kvar=0.0,
        i_max_a=90.0,
        s_rated_kva=65.0,
        v_min_pu=0.90,
        v_max_pu=1.10,
    )
    hc_pv = compute_hosting_capacity(f_pv, tol_kw=20.0)
    assert hc_pv["buses"]["B1"]["pv_binding_constraint"] in {
        "voltage_upper",
        "thermal_branch",
        "transformer_rating",
    }

    f_ev = _make_2bus_feeder(
        v_nom_kv=0.4,
        v_slack_pu=1.0,
        r_ohm=0.25,
        x_ohm=0.05,
        p_load_kw=0.0,
        q_load_kvar=0.0,
        i_max_a=85.0,
        s_rated_kva=60.0,
        v_min_pu=0.90,
        v_max_pu=1.10,
    )
    hc_ev = compute_hosting_capacity(f_ev, tol_kw=20.0)
    assert hc_ev["buses"]["B1"]["ev_binding_constraint"] in {
        "voltage_lower",
        "thermal_branch",
        "transformer_rating",
    }


# ---------------------------------------------------------------------------
# 5. Volt-Var Control Curve & Hosting Capacity Uplift
# ---------------------------------------------------------------------------
def test_volt_var_regions_and_pv_hosting_capacity_uplift() -> None:
    # Feeder with moderate X/R so Volt-Var reactive absorption strongly mitigates overvoltage
    feeder = _make_2bus_feeder(
        v_nom_kv=0.4,
        v_slack_pu=1.0,
        r_ohm=0.18,
        x_ohm=0.18,
        p_load_kw=0.0,
        q_load_kvar=0.0,
        i_max_a=500.0,
        v_min_pu=0.90,
        v_max_pu=1.08,
    )

    # Check all Volt-Var curve regions directly in solve_radial_power_flow
    # Deadband (V ~ 1.0) -> Q_vv == 0
    r_dead = solve_radial_power_flow(
        feeder, volt_var_enabled=True, pv_capacities_kw={"B1": 20.0}
    )
    assert r_dead["buses"]["B1"]["q_volt_var_kvar"] == 0.0

    # Undervoltage (V < v1=0.92) -> capacitive injection (Q_vv < 0)
    f_low = _make_2bus_feeder(
        v_nom_kv=0.4,
        v_slack_pu=0.90,
        r_ohm=0.18,
        x_ohm=0.18,
        p_load_kw=25.0,
        q_load_kvar=5.0,
    )
    r_low = solve_radial_power_flow(
        f_low, volt_var_enabled=True, pv_capacities_kw={"B1": 30.0}
    )
    assert r_low["converged"] is True
    assert r_low["power_reconciled"] is True
    assert r_low["buses"]["B1"]["q_volt_var_kvar"] < 0.0

    # Partial undervoltage ramp (v1 < V < v2)
    f_low_ramp = _make_2bus_feeder(
        v_nom_kv=0.4,
        v_slack_pu=0.96,
        r_ohm=0.10,
        x_ohm=0.10,
        p_load_kw=10.0,
        q_load_kvar=0.0,
    )
    r_low_ramp = solve_radial_power_flow(
        f_low_ramp, volt_var_enabled=True, pv_capacities_kw={"B1": 20.0}
    )
    assert r_low_ramp["converged"] is True
    assert -0.44 * 20.0 < r_low_ramp["buses"]["B1"]["q_volt_var_kvar"] < 0.0

    # Overvoltage with inferred PV capacity from negative p_load_kw
    f_high = _make_2bus_feeder(
        v_nom_kv=0.4,
        v_slack_pu=1.0,
        r_ohm=0.18,
        x_ohm=0.18,
        p_load_kw=-60.0,
        q_load_kvar=0.0,
    )
    r_unity = solve_radial_power_flow(f_high, volt_var_enabled=False)
    r_vv = solve_radial_power_flow(f_high, volt_var_enabled=True)
    assert r_vv["converged"] is True
    assert r_vv["power_reconciled"] is True
    assert r_vv["buses"]["B1"]["q_volt_var_kvar"] > 0.0  # inductive absorption
    assert r_vv["buses"]["B1"]["v_pu"] < r_unity["buses"]["B1"]["v_pu"]

    # Hosting capacity Volt-Var uplift check
    tol_kw = 1e-2
    hc_vv = compute_hosting_capacity(feeder, volt_var_enabled=True, tol_kw=tol_kw)
    rec = hc_vv["buses"]["B1"]
    assert rec["pv_hosting_capacity_volt_var_kw"] is not None
    assert rec["volt_var_uplift_kw"] is not None
    assert rec["volt_var_uplift_pct"] is not None
    assert (
        rec["pv_hosting_capacity_volt_var_kw"] > rec["pv_hosting_capacity_unity_pf_kw"]
    )
    assert rec["volt_var_uplift_kw"] > 10.0
    assert rec["volt_var_uplift_pct"] > 15.0

    _assert_hc_exactness(
        feeder,
        "B1",
        rec["pv_hosting_capacity_kw"],
        rec["pv_binding_constraint"],
        rec["pv_binding_element_id"],
        mode="pv",
        tol_kw=tol_kw,
        volt_var_enabled=True,
    )


def _expected_default_volt_var_q_kvar(v_pu: float, p_pv_kw: float) -> float:
    q_max = 0.44 * p_pv_kw
    if v_pu <= 0.92:
        return -q_max
    if v_pu < 0.98:
        return -q_max * ((0.98 - v_pu) / (0.98 - 0.92))
    if v_pu <= 1.02:
        return 0.0
    if v_pu < 1.08:
        return q_max * ((v_pu - 1.02) / (1.08 - 1.02))
    return q_max


def _make_mv_multi_pv_chain(
    n_pv_buses: int, r_ohm: float, x_ohm: float, pv_kw_per_bus: float
) -> dict[str, Any]:
    buses: list[dict[str, Any]] = [{"id": "B0", "is_slack": True}]
    branches: list[dict[str, Any]] = []
    for i in range(1, n_pv_buses + 1):
        buses.append({"id": f"B{i}", "p_load_kw": -pv_kw_per_bus, "q_load_kvar": 0.0})
        branches.append(
            {
                "id": f"L{i}",
                "from_bus": f"B{i - 1}",
                "to_bus": f"B{i}",
                "r_ohm": r_ohm,
                "x_ohm": x_ohm,
            }
        )
    return {
        "v_nom_kv": 10.0,
        "v_slack_pu": 1.02,
        "buses": buses,
        "branches": branches,
    }


def test_multi_pv_mv_feeder_volt_var_coupled_convergence() -> None:
    # 15-bus 10 kV feeder, 600 kW PV/bus (9 MW total): coupled reactive feedback
    # must converge within default max_iterations=100 without 2-cycle oscillation.
    feeder_15 = _make_mv_multi_pv_chain(15, r_ohm=0.20, x_ohm=0.35, pv_kw_per_bus=600.0)
    res_15 = solve_radial_power_flow(feeder_15, volt_var_enabled=True)
    assert res_15["converged"] is True
    assert res_15["voltage_collapse"] is False
    assert res_15["en50160_compliant"] is True
    assert res_15["power_reconciled"] is True
    assert res_15["v_max_observed_pu"] == pytest.approx(1.065907, abs=1e-5)
    for i in range(1, 16):
        bus_rec = res_15["buses"][f"B{i}"]
        expected_q = _expected_default_volt_var_q_kvar(bus_rec["v_pu"], 600.0)
        assert abs(bus_rec["q_volt_var_kvar"] - expected_q) < 1e-8

    # 20-bus 10 kV feeder, 400 kW PV/bus (8 MW total)
    feeder_20 = _make_mv_multi_pv_chain(20, r_ohm=0.15, x_ohm=0.25, pv_kw_per_bus=400.0)
    res_20 = solve_radial_power_flow(feeder_20, volt_var_enabled=True)
    assert res_20["converged"] is True
    assert res_20["voltage_collapse"] is False
    assert res_20["en50160_compliant"] is True
    assert res_20["power_reconciled"] is True
    for i in range(1, 21):
        bus_rec = res_20["buses"][f"B{i}"]
        expected_q = _expected_default_volt_var_q_kvar(bus_rec["v_pu"], 400.0)
        assert abs(bus_rec["q_volt_var_kvar"] - expected_q) < 1e-8

    # Multi-step study on the 15-bus MV multi-PV feeder with Volt-Var enabled
    n_steps = 24
    bus_loads_kw: dict[str, list[float]] = {}
    bus_pv_kw: dict[str, list[float]] = {}
    for i in range(1, 16):
        bus_loads_kw[f"B{i}"] = [
            120.0 + 40.0 * math.sin((2.0 * math.pi * h) / 24.0) for h in range(n_steps)
        ]
        bus_pv_kw[f"B{i}"] = [
            600.0 * max(0.0, math.sin((math.pi * (h - 6)) / 12.0))
            if 6 <= h <= 18
            else 0.0
            for h in range(n_steps)
        ]
    profiles = {"bus_loads_kw": bus_loads_kw, "bus_pv_kw": bus_pv_kw}
    study_unity = evaluate_feeder_study(feeder_15, profiles, volt_var_enabled=False)
    study_vv = evaluate_feeder_study(feeder_15, profiles, volt_var_enabled=True)
    assert study_vv["all_converged"] is True
    assert study_vv["energy_reconciled"] is True
    assert study_vv["v_max_pu"] < study_unity["v_max_pu"]


def test_volt_var_10bus_lv_and_2bus_rural_hosting_capacity_no_oscillation() -> None:
    # 10-bus LV feeder (r=0.02, x=0.04 Ohm/segment) with high multi-bus PV penetration:
    # must converge cleanly well inside max_iterations=100 without 2-cycle oscillation.
    for pv_kw in (50.0, 70.0, 80.0):
        buses: list[dict[str, Any]] = [{"id": "B0", "is_slack": True}] + [
            {"id": f"B{i}", "p_load_kw": -pv_kw, "q_load_kvar": 0.0}
            for i in range(1, 10)
        ]
        branches = [
            {
                "id": f"L{i}",
                "from_bus": f"B{i - 1}",
                "to_bus": f"B{i}",
                "r_ohm": 0.02,
                "x_ohm": 0.04,
            }
            for i in range(1, 10)
        ]
        feeder_10 = {
            "v_nom_kv": 0.4,
            "v_slack_pu": 1.0,
            "buses": buses,
            "branches": branches,
        }
        res_u = solve_radial_power_flow(feeder_10, volt_var_enabled=False)
        res_vv = solve_radial_power_flow(feeder_10, volt_var_enabled=True)
        assert res_vv["converged"] is True
        assert res_vv["voltage_collapse"] is False
        assert res_vv["power_reconciled"] is True
        assert res_vv["iterations"] <= 50
        assert res_u["converged"] is True
        assert res_vv["v_max_observed_pu"] < res_u["v_max_observed_pu"]
        for i in range(1, 10):
            bus_rec = res_vv["buses"][f"B{i}"]
            expected_q = _expected_default_volt_var_q_kvar(bus_rec["v_pu"], pv_kw)
            assert abs(bus_rec["q_volt_var_kvar"] - expected_q) < 1e-8

    # 2-bus high-X/R rural feeder (r=0.05, x=0.35 Ohm): Volt-Var reactive support must
    # increase (never spuriously reduce) PV hosting capacity across slack setpoints.
    for v_slack in (1.0, 1.02, 1.05):
        rural = _make_2bus_feeder(
            v_nom_kv=0.4,
            v_slack_pu=v_slack,
            r_ohm=0.05,
            x_ohm=0.35,
            p_load_kw=0.0,
            q_load_kvar=0.0,
            i_max_a=None,
        )
        hc = compute_hosting_capacity(rural, volt_var_enabled=True, tol_kw=1e-2)
        rec = hc["buses"]["B1"]
        assert rec["pv_hosting_capacity_volt_var_kw"] is not None
        assert rec["volt_var_uplift_kw"] is not None
        assert rec["volt_var_uplift_pct"] is not None
        assert (
            rec["pv_hosting_capacity_volt_var_kw"]
            >= rec["pv_hosting_capacity_unity_pf_kw"]
        )
        assert rec["volt_var_uplift_pct"] > 20.0
        # Operating point at reported Volt-Var hosting capacity must converge & reconcile
        rural_at_hc = _make_2bus_feeder(
            v_nom_kv=0.4,
            v_slack_pu=v_slack,
            r_ohm=0.05,
            x_ohm=0.35,
            p_load_kw=-rec["pv_hosting_capacity_volt_var_kw"],
            q_load_kvar=0.0,
            i_max_a=None,
        )
        res_hc = solve_radial_power_flow(rural_at_hc, volt_var_enabled=True)
        assert res_hc["converged"] is True
        assert res_hc["compliant"] is True
        assert res_hc["power_reconciled"] is True


def test_volt_var_deadband_and_saturated_local_slope_convergence() -> None:
    # Repro 1: Rural 2-bus (v_slack=1.05, r=0.05, x=0.35) swept across 0..360 kW,
    # including every 5 kW step in the [200, 240] kW deadband where a global max-slope
    # preconditioner suffered 0.81^k geometric creep and hit max_iterations=100.
    sweep_kw = sorted(set(list(range(0, 365, 50)) + list(range(200, 245, 5)) + [360]))
    for p_pv in sweep_kw:
        feeder = _make_2bus_feeder(
            v_nom_kv=0.4,
            v_slack_pu=1.05,
            r_ohm=0.05,
            x_ohm=0.35,
            p_load_kw=-float(p_pv),
            q_load_kvar=0.0,
            i_max_a=None,
        )
        res = solve_radial_power_flow(feeder, volt_var_enabled=True)
        assert res["converged"] is True, f"Non-convergence at p_pv={p_pv} kW"
        assert res["voltage_collapse"] is False
        assert res["power_reconciled"] is True
        b1 = res["buses"]["B1"]
        expected_q = _expected_default_volt_var_q_kvar(b1["v_pu"], float(p_pv))
        assert abs(b1["q_volt_var_kvar"] - expected_q) < 1e-8
        if 200 <= p_pv <= 235:
            assert res["iterations"] <= 15
            assert b1["q_volt_var_kvar"] == 0.0
        elif p_pv <= 250:
            assert res["iterations"] <= 25

    # Repro 2: compute_hosting_capacity on the rural 2-bus feeder must stay consistent
    # across tol_kw in (1.0, 0.1, 0.01, 0.001) and v_slack_pu in (1.0, 1.02, 1.05),
    # never falsely reporting negative uplift or collapse in the deadband.
    for v_slack in (1.0, 1.02, 1.05):
        rural_base = _make_2bus_feeder(
            v_nom_kv=0.4,
            v_slack_pu=v_slack,
            r_ohm=0.05,
            x_ohm=0.35,
            p_load_kw=0.0,
            q_load_kvar=0.0,
            i_max_a=None,
        )
        hc_vals: list[float] = []
        for tol_kw in (1.0, 0.1, 0.01, 0.001):
            hc = compute_hosting_capacity(
                rural_base, volt_var_enabled=True, tol_kw=tol_kw
            )
            rec = hc["buses"]["B1"]
            assert rec["pv_hosting_capacity_volt_var_kw"] is not None
            assert rec["volt_var_uplift_pct"] is not None
            assert rec["volt_var_uplift_pct"] > 25.0
            hc_vals.append(rec["pv_hosting_capacity_volt_var_kw"])
        assert max(hc_vals) - min(hc_vals) <= 2.0

    # Repro 3: Saturated upper region (v_slack=1.12, r=0.25, x=0.35, p_load=-200 kW)
    # must jump directly to q_max = 88.0 kVAr in <= 15 iterations (down from 95).
    sat_feeder = _make_2bus_feeder(
        v_nom_kv=0.4,
        v_slack_pu=1.12,
        r_ohm=0.25,
        x_ohm=0.35,
        p_load_kw=-200.0,
        q_load_kvar=0.0,
        i_max_a=None,
    )
    res_sat = solve_radial_power_flow(sat_feeder, volt_var_enabled=True)
    assert res_sat["converged"] is True
    assert res_sat["power_reconciled"] is True
    assert res_sat["iterations"] <= 15
    assert res_sat["buses"]["B1"]["q_volt_var_kvar"] == pytest.approx(88.0, abs=1e-9)


def test_volt_var_breakpoint_straddling_and_mixed_region_tree() -> None:
    # Extreme high-X/R 2-bus cases where a naive zero-slope flat-region step would
    # jump across an entire droop ramp (upper sat <-> lower sat or deadband) and
    # 2-cycle oscillate without the semismooth Newton 1D convex line search.
    straddle_cases = [
        (1.10, 0.01, 0.40, -150.0, 150.0),  # upper sat -> lower sat overshoot risk
        (1.09, 0.02, 0.30, -100.0, 100.0),  # upper sat -> deadband overshoot risk
        (0.90, 0.02, 0.35, 10.0, 150.0),  # lower sat -> ramp
        (1.02, 0.05, 0.35, -198.0, 198.0),  # near v3=1.02 kink
        (1.05, 0.05, 0.35, -239.0, 239.0),  # near v2=0.98 kink
        (1.08, 0.01, 0.50, -180.0, 180.0),  # ultra-steep X/R=50
        (1.05, 0.15, 0.0, -80.0, 80.0),  # purely resistive x_ohm=0
    ]
    for v_slack, r_ohm, x_ohm, p_load, pv_cap in straddle_cases:
        feeder = _make_2bus_feeder(
            v_nom_kv=0.4,
            v_slack_pu=v_slack,
            r_ohm=r_ohm,
            x_ohm=x_ohm,
            p_load_kw=p_load,
            q_load_kvar=0.0,
            i_max_a=None,
        )
        res = solve_radial_power_flow(
            feeder, volt_var_enabled=True, pv_capacities_kw={"B1": pv_cap}
        )
        assert res["converged"] is True
        assert res["power_reconciled"] is True
        assert res["iterations"] <= 30
        b1 = res["buses"]["B1"]
        expected_q = _expected_default_volt_var_q_kvar(b1["v_pu"], pv_cap)
        assert abs(b1["q_volt_var_kvar"] - expected_q) < 1e-8

    # Asymmetric zero-deadband curve (v2_pu == v3_pu == 1.0)
    zero_db_cfg = {
        "v1_pu": 0.94,
        "v2_pu": 1.00,
        "v3_pu": 1.00,
        "v4_pu": 1.08,
        "q_max_ratio": 0.44,
    }
    res_zdb = solve_radial_power_flow(
        _make_2bus_feeder(
            v_nom_kv=0.4,
            v_slack_pu=1.04,
            r_ohm=0.02,
            x_ohm=0.30,
            p_load_kw=-120.0,
            q_load_kvar=0.0,
            i_max_a=None,
        ),
        volt_var_enabled=True,
        volt_var_config=zero_db_cfg,
    )
    assert res_zdb["converged"] is True
    assert res_zdb["power_reconciled"] is True
    assert res_zdb["iterations"] <= 25

    # Multi-bus branched tree simultaneously exercising lower saturation, lower ramp,
    # deadband, and upper ramp across different buses in a single solve.
    feeder_mix = {
        "v_nom_kv": 0.4,
        "v_slack_pu": 1.01,
        "buses": [
            {"id": "B0", "is_slack": True},
            {"id": "B1", "p_load_kw": -30.0, "q_load_kvar": 0.0},
            {"id": "B2", "p_load_kw": -60.0, "q_load_kvar": 0.0},
            {"id": "B3", "p_load_kw": -80.0, "q_load_kvar": 0.0},
            {"id": "B4", "p_load_kw": -100.0, "q_load_kvar": 0.0},
            {"id": "B5", "p_load_kw": -120.0, "q_load_kvar": 0.0},
            {"id": "B6", "p_load_kw": 80.0, "q_load_kvar": 30.0},
            {"id": "B7", "p_load_kw": 80.0, "q_load_kvar": 30.0},
        ],
        "branches": [
            {
                "id": "L1",
                "from_bus": "B0",
                "to_bus": "B1",
                "r_ohm": 0.03,
                "x_ohm": 0.05,
            },
            {
                "id": "L2",
                "from_bus": "B1",
                "to_bus": "B2",
                "r_ohm": 0.04,
                "x_ohm": 0.06,
            },
            {
                "id": "L3",
                "from_bus": "B2",
                "to_bus": "B3",
                "r_ohm": 0.05,
                "x_ohm": 0.07,
            },
            {
                "id": "L4",
                "from_bus": "B3",
                "to_bus": "B4",
                "r_ohm": 0.06,
                "x_ohm": 0.08,
            },
            {
                "id": "L5",
                "from_bus": "B4",
                "to_bus": "B5",
                "r_ohm": 0.07,
                "x_ohm": 0.09,
            },
            {
                "id": "L6",
                "from_bus": "B1",
                "to_bus": "B6",
                "r_ohm": 0.08,
                "x_ohm": 0.09,
            },
            {
                "id": "L7",
                "from_bus": "B6",
                "to_bus": "B7",
                "r_ohm": 0.08,
                "x_ohm": 0.09,
            },
        ],
    }
    pv_caps = {
        "B1": 30.0,
        "B2": 60.0,
        "B3": 80.0,
        "B4": 100.0,
        "B5": 120.0,
        "B6": 50.0,
        "B7": 50.0,
    }
    res_mix = solve_radial_power_flow(
        feeder_mix, volt_var_enabled=True, pv_capacities_kw=pv_caps
    )
    assert res_mix["converged"] is True
    assert res_mix["power_reconciled"] is True
    assert res_mix["iterations"] <= 30
    assert res_mix["buses"]["B3"]["q_volt_var_kvar"] == 0.0  # deadband
    assert res_mix["buses"]["B5"]["q_volt_var_kvar"] > 0.0  # upper ramp
    assert res_mix["buses"]["B7"]["q_volt_var_kvar"] == pytest.approx(-22.0, abs=1e-9)
    for bid, cap in pv_caps.items():
        b_rec = res_mix["buses"][bid]
        expected_q = _expected_default_volt_var_q_kvar(b_rec["v_pu"], cap)
        assert abs(b_rec["q_volt_var_kvar"] - expected_q) < 1e-8


@pytest.mark.parametrize("tol_pu", [1e-10, 1e-6, 1e-4])
def test_relaxed_tol_pu_power_and_energy_reconciliation(tol_pu: float) -> None:
    feeder = _make_2bus_feeder(
        v_nom_kv=0.4,
        r_ohm=0.2,
        x_ohm=0.1,
        p_load_kw=30.0,
        q_load_kvar=10.0,
    )
    res = solve_radial_power_flow(feeder, tol_pu=tol_pu)
    assert res["converged"] is True
    assert res["power_reconciled"] is True

    pv_feeder = _make_2bus_feeder(
        v_nom_kv=0.4,
        r_ohm=0.18,
        x_ohm=0.18,
        p_load_kw=-50.0,
        q_load_kvar=0.0,
    )
    res_vv = solve_radial_power_flow(pv_feeder, tol_pu=tol_pu, volt_var_enabled=True)
    assert res_vv["converged"] is True
    assert res_vv["power_reconciled"] is True

    study = evaluate_feeder_study(
        feeder,
        {
            "bus_loads_kw": {"B1": [15.0, 30.0, 10.0, 40.0]},
            "bus_q_kvar": {"B1": [3.0, 8.0, 2.0, 10.0]},
            "bus_pv_kw": {"B1": [0.0, 35.0, 50.0, 0.0]},
        },
        dt_hours=0.25,
        volt_var_enabled=True,
        tol_pu=tol_pu,
    )
    assert study["all_converged"] is True
    assert study["energy_reconciled"] is True


def test_evaluate_feeder_study_iteration_cap_raise_message() -> None:
    feeder = _make_2bus_feeder(r_ohm=0.35, x_ohm=0.2, p_load_kw=50.0, q_load_kvar=15.0)
    profiles = {"bus_loads_kw": {"B1": [50.0, 55.0]}}
    with pytest.raises(ValueError, match="within 1 iterations"):
        evaluate_feeder_study(
            feeder,
            profiles,
            max_iterations=1,
            tol_pu=1e-12,
            raise_on_non_convergence=True,
        )


# ---------------------------------------------------------------------------
# 6. Multi-Timestep Feeder Study (8,760h Annual + 15-min + Volt-Var)
# ---------------------------------------------------------------------------
def test_evaluate_feeder_study_8760h_energy_reconciliation_and_speed() -> None:
    feeder = _make_branched_5bus_feeder(s_rated_kva=250.0)
    n_hours = 8760

    # Synthetic realistic diurnal load + solar PV profiles over 1 full year
    loads_b1: list[float] = []
    loads_b2: list[float] = []
    loads_b3: list[float] = []
    loads_b4: list[float] = []
    pv_b3: list[float] = []
    pv_b4: list[float] = []

    for h in range(n_hours):
        hour_of_day = h % 24
        day_of_year = h // 24
        seasonal = 0.65 + 0.35 * math.sin((2.0 * math.pi * (day_of_year - 80)) / 365.0)
        diurnal = 0.55 + 0.45 * math.sin((2.0 * math.pi * (hour_of_day - 7)) / 24.0)
        loads_b1.append(10.0 * diurnal)
        loads_b2.append(14.0 * diurnal)
        loads_b3.append(8.0 * diurnal)
        loads_b4.append(12.0 * diurnal)
        sun = (
            max(0.0, math.sin((math.pi * (hour_of_day - 6)) / 12.0))
            if 6 <= hour_of_day <= 18
            else 0.0
        )
        pv_b3.append(35.0 * seasonal * sun)
        pv_b4.append(25.0 * seasonal * sun)

    profiles = {
        "bus_loads_kw": {
            "B1": loads_b1,
            "B2": loads_b2,
            "B3": loads_b3,
            "B4": loads_b4,
        },
        "bus_pv_kw": {"B3": pv_b3, "B4": pv_b4},
    }

    t0 = time.perf_counter()
    study = evaluate_feeder_study(feeder, profiles, dt_hours=1.0)
    elapsed = time.perf_counter() - t0

    assert elapsed < 30.0, f"8,760h study exceeded CI sanity ceiling: {elapsed:.2f}s"
    assert study["n_steps"] == n_hours
    assert study["horizon_hours"] == 8760.0
    assert study["all_converged"] is True
    assert study["non_converged_steps"] == 0
    assert study["max_iterations_used"] <= 10
    assert study["mean_iterations"] <= 8.0
    assert study["energy_reconciled"] is True
    assert abs(study["energy_balance_error_kwh"]) < 1e-4
    assert abs(study["q_energy_balance_error_kvarh"]) < 1e-4

    # Exact gross - PV == net load
    assert math.isclose(
        study["net_load_energy_kwh"],
        study["gross_load_energy_kwh"] - study["pv_generation_kwh"],
        rel_tol=1e-12,
        abs_tol=1e-9,
    )
    # Sum of per-branch losses == total feeder losses
    branch_loss_sum = math.fsum(b["loss_kwh"] for b in study["per_branch_summary"])
    assert math.isclose(branch_loss_sum, study["loss_kwh"], rel_tol=1e-12, abs_tol=1e-9)
    assert study["loss_kwh"] > 0.0
    assert 0.0 < study["loss_pct"] < 15.0
    assert study["peak_branch_loading_pct"] is not None
    assert study["peak_transformer_loading_pct"] is not None
    assert "timeseries" not in study


def test_evaluate_feeder_study_violations_volt_var_and_non_convergence() -> None:
    feeder = _make_2bus_feeder(
        v_nom_kv=0.4,
        r_ohm=0.22,
        x_ohm=0.20,
        i_max_a=80.0,
        s_rated_kva=55.0,
        v_min_pu=0.95,
        v_max_pu=1.05,
    )
    # 4 quarter-hour steps: normal, high PV overvoltage, heavy load undervoltage+thermal+tx, normal
    profiles = {
        "bus_loads_kw": {"B1": [10.0, 2.0, 62.0, 10.0]},
        "bus_q_kvar": {"B1": [2.0, 0.0, 15.0, 2.0]},
        "bus_pv_kw": {"B1": [0.0, 50.0, 0.0, 0.0]},
    }
    res_unity = evaluate_feeder_study(
        feeder, profiles, dt_hours=0.25, include_timeseries=True
    )
    assert res_unity["all_converged"] is True
    assert res_unity["energy_reconciled"] is True
    assert res_unity["voltage_over_steps"] == 1
    assert res_unity["voltage_under_steps"] == 1
    assert res_unity["en50160_violation_steps"] == 2
    assert res_unity["thermal_violation_steps"] >= 1
    assert res_unity["transformer_violation_steps"] >= 1
    assert len(res_unity["timeseries"]) == 4

    # Volt-Var reduces peak voltage during the PV step
    res_vv = evaluate_feeder_study(
        feeder, profiles, dt_hours=0.25, volt_var_enabled=True
    )
    assert res_vv["all_converged"] is True
    assert res_vv["energy_reconciled"] is True
    assert res_vv["v_max_pu"] < res_unity["v_max_pu"]

    # Non-convergent step inside study
    f_col = _make_2bus_feeder(r_ohm=0.5, x_ohm=0.5, i_max_a=None)
    bad_profiles = {"bus_loads_kw": {"B1": [10.0, 150.0, 10.0]}}
    res_col = evaluate_feeder_study(f_col, bad_profiles, include_timeseries=True)
    assert res_col["all_converged"] is False
    assert res_col["non_converged_steps"] == 1
    assert res_col["energy_reconciled"] is False
    assert res_col["timeseries"][1]["converged"] is False

    with pytest.raises(ValueError, match="failed to converge at step 1"):
        evaluate_feeder_study(f_col, bad_profiles, raise_on_non_convergence=True)


# ---------------------------------------------------------------------------
# 7. Adversarial Input & Topology Validation
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_val",
    [math.nan, math.inf, -math.inf, True, False, "10.0", None],
)
def test_rejects_nan_inf_bool_and_non_numeric(bad_val: Any) -> None:
    f = _make_2bus_feeder()
    f["v_nom_kv"] = bad_val
    with pytest.raises(ValueError):
        solve_radial_power_flow(f)

    f2 = _make_2bus_feeder()
    f2["buses"][1]["p_load_kw"] = bad_val
    with pytest.raises(ValueError):
        solve_radial_power_flow(f2)


def test_topology_and_parameter_validation_errors() -> None:
    # Non-dict feeder / empty buses
    with pytest.raises(ValueError):
        solve_radial_power_flow("not a dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="non-empty list"):
        solve_radial_power_flow({"v_nom_kv": 0.4, "buses": [], "branches": []})

    # Invalid voltage bounds
    with pytest.raises(ValueError, match="strictly less"):
        solve_radial_power_flow(_make_2bus_feeder(v_min_pu=1.05, v_max_pu=1.05))

    # Missing slack, duplicate slack, conflicting slack_bus_id
    with pytest.raises(ValueError, match="exactly one slack bus"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0"}, {"id": "B1"}],
                "branches": [
                    {"from_bus": "B0", "to_bus": "B1", "r_ohm": 0.1, "x_ohm": 0.1}
                ],
            }
        )
    with pytest.raises(ValueError, match="exactly one slack bus"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [
                    {"id": "B0", "is_slack": True},
                    {"id": "B1", "is_slack": True},
                ],
                "branches": [
                    {"from_bus": "B0", "to_bus": "B1", "r_ohm": 0.1, "x_ohm": 0.1}
                ],
            }
        )
    f_conflict = _make_2bus_feeder()
    f_conflict["slack_bus_id"] = "B1"
    with pytest.raises(ValueError, match="Conflicting"):
        solve_radial_power_flow(f_conflict)

    # Self-loop
    with pytest.raises(ValueError, match="self-loop"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B1"}],
                "branches": [
                    {"from_bus": "B0", "to_bus": "B0", "r_ohm": 0.1, "x_ohm": 0.1}
                ],
            }
        )

    # Parallel branch (2-cycle)
    with pytest.raises(ValueError, match="Parallel branch"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B1"}],
                "branches": [
                    {
                        "id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "r_ohm": 0.1,
                        "x_ohm": 0.1,
                    },
                    {
                        "id": "L2",
                        "from_bus": "B1",
                        "to_bus": "B0",
                        "r_ohm": 0.1,
                        "x_ohm": 0.1,
                    },
                ],
            }
        )

    # 3-bus cycle (meshed network)
    with pytest.raises(ValueError, match="cycle"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B1"}, {"id": "B2"}],
                "branches": [
                    {"from_bus": "B0", "to_bus": "B1", "r_ohm": 0.1, "x_ohm": 0.1},
                    {"from_bus": "B1", "to_bus": "B2", "r_ohm": 0.1, "x_ohm": 0.1},
                    {"from_bus": "B2", "to_bus": "B0", "r_ohm": 0.1, "x_ohm": 0.1},
                ],
            }
        )

    # Disconnected feeder
    with pytest.raises(ValueError, match="disconnected"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B1"}, {"id": "B2"}],
                "branches": [
                    {"from_bus": "B0", "to_bus": "B1", "r_ohm": 0.1, "x_ohm": 0.1},
                ],
            }
        )

    # Zero impedance (r + x == 0), negative impedance, mixed direct+per_km
    with pytest.raises(ValueError, match="r_ohm \\+ x_ohm > 0"):
        solve_radial_power_flow(_make_2bus_feeder(r_ohm=0.0, x_ohm=0.0))
    with pytest.raises(ValueError, match="non-negative"):
        solve_radial_power_flow(_make_2bus_feeder(r_ohm=-0.1, x_ohm=0.1))
    with pytest.raises(ValueError, match="cannot specify both"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B1"}],
                "branches": [
                    {
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "r_ohm": 0.1,
                        "x_ohm": 0.1,
                        "r_ohm_per_km": 0.2,
                        "x_ohm_per_km": 0.1,
                        "length_km": 0.5,
                    }
                ],
            }
        )

    # Hosting capacity parameter validation
    f_ok = _make_2bus_feeder()
    with pytest.raises(ValueError, match="slack bus"):
        compute_hosting_capacity(f_ok, target_buses=["B0"])
    with pytest.raises(ValueError, match="Unknown target bus"):
        compute_hosting_capacity(f_ok, target_buses=["B99"])
    with pytest.raises(ValueError, match="ev_power_factor"):
        compute_hosting_capacity(f_ok, ev_power_factor=1.05)
    with pytest.raises(ValueError, match="voltage breakpoints"):
        solve_radial_power_flow(
            f_ok,
            volt_var_enabled=True,
            volt_var_config={
                "v1_pu": 0.99,
                "v2_pu": 0.95,
                "v3_pu": 1.02,
                "v4_pu": 1.08,
            },
        )

    # Study profile validation (length mismatch, negative PV, unknown bus, empty)
    with pytest.raises(ValueError, match="same length"):
        evaluate_feeder_study(
            f_ok, {"bus_loads_kw": {"B1": [10.0, 20.0]}, "bus_pv_kw": {"B1": [5.0]}}
        )
    with pytest.raises(ValueError, match="non-negative"):
        evaluate_feeder_study(f_ok, {"bus_pv_kw": {"B1": [-1.0]}})
    with pytest.raises(ValueError, match="Unknown bus"):
        evaluate_feeder_study(f_ok, {"bus_loads_kw": {"B99": [10.0]}})
    with pytest.raises(ValueError, match="at least one non-empty series"):
        evaluate_feeder_study(f_ok, {})
    with pytest.raises(ValueError, match="profiles must be a dict"):
        evaluate_feeder_study(f_ok, "invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="must be a dict"):
        evaluate_feeder_study(f_ok, {"bus_loads_kw": [1.0]})
    with pytest.raises(ValueError, match="non-empty list"):
        evaluate_feeder_study(f_ok, {"bus_loads_kw": {"B1": []}})


def test_additional_input_edge_validations_and_s_max_kva_only() -> None:
    # Branch with s_max_kva only (no i_max_a)
    f_smax: dict[str, Any] = {
        "v_nom_kv": 0.4,
        "buses": [
            {"id": "B0", "is_slack": True},
            {"id": "B1", "p_load_kw": 20.0, "q_load_kvar": 0.0},
        ],
        "branches": [
            {
                "id": "L1",
                "from_bus": "B0",
                "to_bus": "B1",
                "r_ohm": 0.05,
                "x_ohm": 0.02,
                "s_max_kva": 40.0,
            }
        ],
    }
    res_s = solve_radial_power_flow(f_smax)
    assert res_s["converged"] is True
    assert res_s["branches"][0]["loading_pct"] == pytest.approx(50.0, rel=0.05)

    # Volt-Var q_max_ratio == 0.0 produces zero Q_vv
    res_vv0 = solve_radial_power_flow(
        f_smax,
        volt_var_enabled=True,
        volt_var_config={"q_max_ratio": 0.0},
        pv_capacities_kw={"B1": 20.0},
    )
    assert res_vv0["buses"]["B1"]["q_volt_var_kvar"] == 0.0

    # Validation edge cases across helpers
    f_ok = _make_2bus_feeder()
    with pytest.raises(ValueError, match="boolean"):
        solve_radial_power_flow(f_ok, volt_var_enabled="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="non-empty string"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "  ", "is_slack": True}],
                "branches": [],
            }
        )
    with pytest.raises(ValueError, match="strictly positive"):
        solve_radial_power_flow(_make_2bus_feeder(v_nom_kv=0.0))
    with pytest.raises(ValueError, match="positive integer"):
        solve_radial_power_flow(f_ok, max_iterations=0)
    with pytest.raises(ValueError, match="volt_var_config must be a dict"):
        solve_radial_power_flow(
            f_ok,
            volt_var_enabled=True,
            volt_var_config="bad",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="q_max_ratio must be <= 1.0"):
        solve_radial_power_flow(
            f_ok, volt_var_enabled=True, volt_var_config={"q_max_ratio": 1.2}
        )
    with pytest.raises(ValueError, match="pv_capacities_kw must be a dict"):
        solve_radial_power_flow(
            f_ok,
            volt_var_enabled=True,
            pv_capacities_kw=[],  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="Unknown bus id in pv_capacities_kw"):
        solve_radial_power_flow(
            f_ok, volt_var_enabled=True, pv_capacities_kw={"B99": 10.0}
        )
    with pytest.raises(ValueError, match="feeder.branches must be a list"):
        solve_radial_power_flow(
            {"v_nom_kv": 0.4, "buses": [{"id": "B0", "is_slack": True}], "branches": {}}
        )
    with pytest.raises(ValueError, match="must be a dict"):
        solve_radial_power_flow({"v_nom_kv": 0.4, "buses": ["B0"], "branches": []})
    with pytest.raises(ValueError, match="Duplicate bus id"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B0"}],
                "branches": [],
            }
        )
    with pytest.raises(ValueError, match="not found in buses"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "slack_bus_id": "NOPE",
                "buses": [{"id": "B0"}],
                "branches": [],
            }
        )
    with pytest.raises(ValueError, match="branches\\[0\\] must be a dict"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B1"}],
                "branches": ["bad"],
            }
        )
    with pytest.raises(ValueError, match="from_bus"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B1"}],
                "branches": [
                    {"from_bus": "X", "to_bus": "B1", "r_ohm": 0.1, "x_ohm": 0.1}
                ],
            }
        )
    with pytest.raises(ValueError, match="to_bus"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B1"}],
                "branches": [
                    {"from_bus": "B0", "to_bus": "Y", "r_ohm": 0.1, "x_ohm": 0.1}
                ],
            }
        )
    with pytest.raises(ValueError, match="Duplicate branch id"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B1"}, {"id": "B2"}],
                "branches": [
                    {
                        "id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "r_ohm": 0.1,
                        "x_ohm": 0.1,
                    },
                    {
                        "id": "L1",
                        "from_bus": "B1",
                        "to_bus": "B2",
                        "r_ohm": 0.1,
                        "x_ohm": 0.1,
                    },
                ],
            }
        )
    with pytest.raises(ValueError, match="both r_ohm and x_ohm"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B1"}],
                "branches": [{"from_bus": "B0", "to_bus": "B1", "r_ohm": 0.1}],
            }
        )
    with pytest.raises(ValueError, match="r_ohm_per_km, x_ohm_per_km, and length_km"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B1"}],
                "branches": [{"from_bus": "B0", "to_bus": "B1", "r_ohm_per_km": 0.1}],
            }
        )
    with pytest.raises(ValueError, match="must specify impedance"):
        solve_radial_power_flow(
            {
                "v_nom_kv": 0.4,
                "buses": [{"id": "B0", "is_slack": True}, {"id": "B1"}],
                "branches": [{"from_bus": "B0", "to_bus": "B1"}],
            }
        )
    with pytest.raises(ValueError, match="strictly greater than tol_kw"):
        compute_hosting_capacity(f_ok, tol_kw=10.0, max_search_kw=10.0)
    with pytest.raises(ValueError, match="non-empty list"):
        compute_hosting_capacity(f_ok, target_buses=[])
    with pytest.raises(ValueError, match="Duplicate target bus"):
        compute_hosting_capacity(f_ok, target_buses=["B1", "B1"])
