"""Comprehensive tests for three-phase unbalanced four-wire LV radial power flow
and active phase-balancing DER / BESS dispatch (Issue #257).
"""

from __future__ import annotations

import ast
import copy
import json
import math
import random
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations import three_phase_unbalanced_pf as pf_mod
from app.services.calculations.three_phase_unbalanced_pf import (
    build_phase_impedance_matrix,
    calculate_three_phase_unbalanced_pf,
    compute_symmetrical_components,
    kron_reduce_4x4,
    optimize_phase_balancing_dispatch,
    reconstruct_phase_from_symmetrical,
    sequence_to_phase_impedance,
    solve_three_phase_power_flow,
)

_ALLOWED_STDLIB_IMPORTS = {
    "__future__",
    "math",
    "cmath",
    "dataclasses",
    "collections",
    "collections.abc",
    "typing",
}


# ---------------------------------------------------------------------------
# Helpers to construct realistic European 400/230 V four-wire LV feeders
# ---------------------------------------------------------------------------
def _make_lv_feeder_5bus(
    bus_loads: dict[int, dict[str, float]] | None = None,
    phase_ampacity_a: float | None = 160.0,
    neutral_ampacity_a: float | None = 160.0,
) -> dict[str, Any]:
    """Build a 5-bus branching European 400/230 V LV radial feeder.

    Topology:
        0 (slack) --[L0-1: 150m NAYY 4x150]--> 1 --[L1-2: 120m]--> 2 --[L2-3: 100m]--> 3
                                                \\--[L1-4: 110m]--> 4
    """
    loads = bus_loads or {}
    buses: list[dict[str, Any]] = []
    for bid in range(5):
        b: dict[str, Any] = {"bus_id": bid}
        b.update(loads.get(bid, {}))
        buses.append(b)

    # Typical European NAYY 4x150 / 4x95 LV cable sequence parameters (Ohm/km)
    branches = [
        {
            "branch_id": "L0-1",
            "from_bus": 0,
            "to_bus": 1,
            "r1_ohm_per_km": 0.206,
            "x1_ohm_per_km": 0.075,
            "r0_ohm_per_km": 0.824,
            "x0_ohm_per_km": 0.225,
            "length_km": 0.15,
            "phase_ampacity_a": phase_ampacity_a,
            "neutral_ampacity_a": neutral_ampacity_a,
        },
        {
            "branch_id": "L1-2",
            "from_bus": 1,
            "to_bus": 2,
            "r1_ohm_per_km": 0.320,
            "x1_ohm_per_km": 0.080,
            "r0_ohm_per_km": 1.150,
            "x0_ohm_per_km": 0.240,
            "length_km": 0.12,
            "phase_ampacity_a": phase_ampacity_a,
            "neutral_ampacity_a": neutral_ampacity_a,
        },
        {
            "branch_id": "L2-3",
            "from_bus": 2,
            "to_bus": 3,
            "r1_ohm_per_km": 0.320,
            "x1_ohm_per_km": 0.080,
            "r0_ohm_per_km": 1.150,
            "x0_ohm_per_km": 0.240,
            "length_km": 0.10,
            "phase_ampacity_a": phase_ampacity_a,
            "neutral_ampacity_a": neutral_ampacity_a,
        },
        {
            "branch_id": "L1-4",
            "from_bus": 1,
            "to_bus": 4,
            "r1_ohm_per_km": 0.320,
            "x1_ohm_per_km": 0.080,
            "r0_ohm_per_km": 1.150,
            "x0_ohm_per_km": 0.240,
            "length_km": 0.11,
            "phase_ampacity_a": phase_ampacity_a,
            "neutral_ampacity_a": neutral_ampacity_a,
        },
    ]
    return {
        "base_kv_ll": 0.4,
        "slack_bus_id": 0,
        "slack_voltage_pu": 1.0,
        "buses": buses,
        "branches": branches,
    }


# ---------------------------------------------------------------------------
# 1. Purity & Static AST Audit
# ---------------------------------------------------------------------------
def test_module_purity_stdlib_only_and_zero_bare_sum() -> None:
    """Verify pure stdlib-only imports and zero bare sum() calls in module."""
    src_path = Path(pf_mod.__file__)
    tree = ast.parse(src_path.read_text(encoding="utf-8"))

    imported_modules: set[str] = set()
    bare_sum_lines: list[int] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            imported_modules.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                bare_sum_lines.append(node.lineno)

    assert imported_modules.issubset(_ALLOWED_STDLIB_IMPORTS), (
        f"Unexpected non-stdlib imports: {imported_modules - _ALLOWED_STDLIB_IMPORTS}"
    )
    assert bare_sum_lines == [], f"Found bare sum() calls on lines: {bare_sum_lines}"


# ---------------------------------------------------------------------------
# 2. Fortescue Symmetrical Components & Impedance Matrix Builders
# ---------------------------------------------------------------------------
def test_symmetrical_components_balanced_and_round_trip() -> None:
    v_nom = 400.0 / math.sqrt(3.0)
    a = complex(-0.5, math.sqrt(3.0) / 2.0)
    a2 = complex(-0.5, -math.sqrt(3.0) / 2.0)

    # Balanced positive-sequence set
    va = complex(v_nom, 0.0)
    vb = v_nom * a2
    vc = v_nom * a
    sym = compute_symmetrical_components(va, vb, vc)
    assert sym["v0_mag"] == pytest.approx(0.0, abs=1e-12)
    assert sym["v1_mag"] == pytest.approx(v_nom, rel=1e-12)
    assert sym["v2_mag"] == pytest.approx(0.0, abs=1e-12)
    assert sym["vuf_pct"] == pytest.approx(0.0, abs=1e-12)
    assert sym["vuf0_pct"] == pytest.approx(0.0, abs=1e-12)
    assert sym["iec_61000_2_27_compliant"] is True
    assert sym["en_50160_vuf_compliant"] is True

    # Arbitrary unbalanced complex phasors -> exact Fortescue round-trip
    rng = random.Random(25701)
    for _ in range(30):
        v_a = complex(rng.uniform(180, 260), rng.uniform(-40, 40))
        v_b = complex(rng.uniform(-160, -80), rng.uniform(-240, -150))
        v_c = complex(rng.uniform(-160, -80), rng.uniform(150, 240))
        res = compute_symmetrical_components(v_a, v_b, v_c)
        v0 = complex(res["v0_real"], res["v0_imag"])
        v1 = complex(res["v1_real"], res["v1_imag"])
        v2 = complex(res["v2_real"], res["v2_imag"])
        ra, rb, rc = reconstruct_phase_from_symmetrical(v0, v1, v2)
        assert abs(ra - v_a) < 1e-11
        assert abs(rb - v_b) < 1e-11
        assert abs(rc - v_c) < 1e-11
        assert res["vuf_pct"] == pytest.approx(abs(v2) / abs(v1) * 100.0, rel=1e-12)
        assert res["vuf0_pct"] == pytest.approx(abs(v0) / abs(v1) * 100.0, rel=1e-12)


def test_symmetrical_components_iec_61000_2_27_boundary() -> None:
    v1 = 230.0 + 0.0j
    for v2_pct, expected_ok in [(0.0, True), (1.99, True), (2.0, True), (2.01, False)]:
        v2 = complex(v1.real * (v2_pct / 100.0), 0.0)
        va, vb, vc = reconstruct_phase_from_symmetrical(0.0j, v1, v2)
        sym = compute_symmetrical_components(va, vb, vc)
        assert sym["vuf_pct"] == pytest.approx(v2_pct, abs=1e-10)
        assert sym["iec_61000_2_27_compliant"] is expected_ok
        assert sym["en_50160_vuf_compliant"] is expected_ok

    # All-zero phasors returns 0% VUF cleanly
    sym_zero = compute_symmetrical_components(0.0, 0.0, 0.0)
    assert sym_zero["vuf_pct"] == 0.0
    assert sym_zero["vuf0_pct"] == 0.0

    # Zero V_1 with non-zero V_2 raises ValueError
    va_n, vb_n, vc_n = reconstruct_phase_from_symmetrical(0.0j, 0.0j, 10.0 + 0.0j)
    with pytest.raises(ValueError, match="V_1 is zero"):
        compute_symmetrical_components(va_n, vb_n, vc_n)


def test_sequence_to_phase_and_kron_reduction_identities() -> None:
    z1 = complex(0.206, 0.075)
    z0 = complex(0.824, 0.225)
    z_abc = sequence_to_phase_impedance(z1, z0)
    zs_expected = (z0 + 2.0 * z1) / 3.0
    zm_expected = (z0 - z1) / 3.0
    for i in range(3):
        for j in range(3):
            expected = zs_expected if i == j else zm_expected
            assert abs(z_abc[i][j] - expected) < 1e-12

    # Asymmetric Z_2 != Z_1 exact Fortescue transform: A^-1 @ Z_abc @ A == diag(Z0, Z1, Z2)
    z2 = complex(0.25, 0.09)
    z_asym = sequence_to_phase_impedance(z1, z0, z2)
    a = complex(-0.5, math.sqrt(3.0) / 2.0)
    a2 = complex(-0.5, -math.sqrt(3.0) / 2.0)
    a_mat = ((1 + 0j, 1 + 0j, 1 + 0j), (1 + 0j, a2, a), (1 + 0j, a, a2))
    a_inv = (
        (1 / 3 + 0j, 1 / 3 + 0j, 1 / 3 + 0j),
        (1 / 3 + 0j, a / 3, a2 / 3),
        (1 / 3 + 0j, a2 / 3, a / 3),
    )
    # Check A^-1 @ Z_asym @ A
    tmp = [
        [
            math.fsum((z_asym[i][k] * a_mat[k][j]).real for k in range(3))
            + 1j * math.fsum((z_asym[i][k] * a_mat[k][j]).imag for k in range(3))
            for j in range(3)
        ]
        for i in range(3)
    ]
    diag_check = [
        [
            math.fsum((a_inv[i][k] * tmp[k][j]).real for k in range(3))
            + 1j * math.fsum((a_inv[i][k] * tmp[k][j]).imag for k in range(3))
            for j in range(3)
        ]
        for i in range(3)
    ]
    targets = (z0, z1, z2)
    for i in range(3):
        for j in range(3):
            want = targets[i] if i == j else 0.0j
            assert abs(diag_check[i][j] - want) < 1e-12

    # Kron reduction 4x4 -> 3x3 exact formula
    z4 = [
        [0.45 + 0.30j, 0.05 + 0.12j, 0.05 + 0.10j, 0.05 + 0.11j],
        [0.05 + 0.12j, 0.45 + 0.30j, 0.05 + 0.12j, 0.05 + 0.11j],
        [0.05 + 0.10j, 0.05 + 0.12j, 0.45 + 0.30j, 0.05 + 0.11j],
        [0.05 + 0.11j, 0.05 + 0.11j, 0.05 + 0.11j, 0.60 + 0.35j],
    ]
    zk = kron_reduce_4x4(z4)
    for i in range(3):
        for j in range(3):
            manual = z4[i][j] - (z4[i][3] * z4[3][j]) / z4[3][3]
            assert abs(zk[i][j] - manual) < 1e-14


def test_all_branch_impedance_spec_formats_agree() -> None:
    length_km = 0.25
    r1, x1 = 0.206, 0.075
    r0, x0 = 0.824, 0.225
    r_s = (r0 + 2.0 * r1) / 3.0
    x_s = (x0 + 2.0 * x1) / 3.0
    r_m = (r0 - r1) / 3.0
    x_m = (x0 - x1) / 3.0

    z_seq = build_phase_impedance_matrix(
        {
            "r1_ohm_per_km": r1,
            "x1_ohm_per_km": x1,
            "r0_ohm_per_km": r0,
            "x0_ohm_per_km": x0,
            "length_km": length_km,
        }
    )
    z_sym = build_phase_impedance_matrix(
        {
            "r_self_ohm_per_km": r_s,
            "x_self_ohm_per_km": x_s,
            "r_mutual_ohm_per_km": r_m,
            "x_mutual_ohm_per_km": x_m,
            "length_km": length_km,
        }
    )
    z_explicit_list = [
        [{"r": z_seq[i][j].real, "x": z_seq[i][j].imag} for j in range(3)]
        for i in range(3)
    ]
    z_exp = build_phase_impedance_matrix({"z_abc_ohm": z_explicit_list})

    z_per_km_pairs = [
        [[z_seq[i][j].real / length_km, z_seq[i][j].imag / length_km] for j in range(3)]
        for i in range(3)
    ]
    z_exp_km = build_phase_impedance_matrix(
        {"z_abc_ohm_per_km": z_per_km_pairs, "length_km": length_km}
    )

    for mat in (z_sym, z_exp, z_exp_km):
        for i in range(3):
            for j in range(3):
                assert abs(mat[i][j] - z_seq[i][j]) < 1e-13

    # Also test z_4x4_ohm and z_4x4_ohm_per_km branch specs
    z4_per_km = [
        [0.4 + 0.25j, 0.05 + 0.1j, 0.05 + 0.1j, 0.05 + 0.1j],
        [0.05 + 0.1j, 0.4 + 0.25j, 0.05 + 0.1j, 0.05 + 0.1j],
        [0.05 + 0.1j, 0.05 + 0.1j, 0.4 + 0.25j, 0.05 + 0.1j],
        [0.05 + 0.1j, 0.05 + 0.1j, 0.05 + 0.1j, 0.55 + 0.3j],
    ]
    zk1 = build_phase_impedance_matrix(
        {"z_4x4_ohm_per_km": z4_per_km, "length_km": 0.2}
    )
    z4_tot = [[v * 0.2 for v in row] for row in z4_per_km]
    zk2 = build_phase_impedance_matrix({"z_4x4_ohm": z4_tot})
    for i in range(3):
        for j in range(3):
            assert abs(zk1[i][j] - zk2[i][j]) < 1e-14


# ---------------------------------------------------------------------------
# 3. Exact 3-Phase Radial BFS Power Flow Physics
# ---------------------------------------------------------------------------
def test_balanced_3phase_reduces_exactly_to_analytical_single_phase() -> None:
    """A balanced 2-bus 3-phase feeder must match the exact closed-form single-phase solution."""
    v0 = 400.0 / math.sqrt(3.0)
    r1 = 0.08
    x1 = 0.03
    r0 = 0.30
    x0 = 0.10
    p_phase_kw = 12.0
    q_phase_kvar = 4.0

    net = {
        "base_kv_ll": 0.4,
        "buses": [
            {"bus_id": 0},
            {
                "bus_id": 1,
                "p_a_kw": p_phase_kw,
                "q_a_kvar": q_phase_kvar,
                "p_b_kw": p_phase_kw,
                "q_b_kvar": q_phase_kvar,
                "p_c_kw": p_phase_kw,
                "q_c_kvar": q_phase_kvar,
            },
        ],
        "branches": [
            {
                "branch_id": "L0-1",
                "from_bus": 0,
                "to_bus": 1,
                "r1_ohm_per_km": r1,
                "x1_ohm_per_km": x1,
                "r0_ohm_per_km": r0,
                "x0_ohm_per_km": x0,
                "length_km": 1.0,
            }
        ],
    }
    res = solve_three_phase_power_flow(net)
    assert res["converged"] is True
    assert res["residuals"]["max_kcl_err_a"] < 1e-12
    assert res["residuals"]["max_kvl_err_pu"] < 1e-10
    assert res["residuals"]["power_balance_error_kw"] < 1e-11
    assert res["residuals"]["power_balance_error_kvar"] < 1e-11

    # Exact closed-form receiving voltage magnitude for single-phase line:
    # |V_1|^4 + (2*(R*P + X*Q) - V_0^2)*|V_1|^2 + (R^2 + X^2)*(P^2 + Q^2) = 0
    p_w = p_phase_kw * 1000.0
    q_var = q_phase_kvar * 1000.0
    b_coef = 2.0 * (r1 * p_w + x1 * q_var) - v0 * v0
    c_coef = (r1 * r1 + x1 * x1) * (p_w * p_w + q_var * q_var)
    v1_sq = (-b_coef + math.sqrt(b_coef * b_coef - 4.0 * c_coef)) / 2.0
    v1_exact = math.sqrt(v1_sq)
    i_mag_exact = math.hypot(p_w, q_var) / v1_exact
    p_loss_exact_kw = 3.0 * r1 * (i_mag_exact**2) / 1000.0
    q_loss_exact_kvar = 3.0 * x1 * (i_mag_exact**2) / 1000.0

    b1 = res["buses"][1]
    assert b1["v_a_mag_v"] == pytest.approx(v1_exact, rel=1e-10)
    assert b1["v_b_mag_v"] == pytest.approx(v1_exact, rel=1e-10)
    assert b1["v_c_mag_v"] == pytest.approx(v1_exact, rel=1e-10)
    assert b1["vuf_pct"] == pytest.approx(0.0, abs=1e-11)
    assert b1["vuf0_pct"] == pytest.approx(0.0, abs=1e-11)

    br = res["branches"][0]
    assert br["i_a_mag_a"] == pytest.approx(i_mag_exact, rel=1e-10)
    assert br["i_b_mag_a"] == pytest.approx(i_mag_exact, rel=1e-10)
    assert br["i_c_mag_a"] == pytest.approx(i_mag_exact, rel=1e-10)
    assert br["i_n_mag_a"] == pytest.approx(0.0, abs=1e-12)
    assert res["summary"]["total_loss_p_kw"] == pytest.approx(
        p_loss_exact_kw, rel=1e-10
    )
    assert res["summary"]["total_loss_q_kvar"] == pytest.approx(
        q_loss_exact_kvar, rel=1e-10
    )
    assert res["summary"]["feeder_phase_load_imbalance_index"] == pytest.approx(
        0.0, abs=1e-10
    )


def test_single_bus_trivial_network() -> None:
    res = solve_three_phase_power_flow(
        {
            "buses": [{"bus_id": 0, "p_a_kw": 5.0, "p_b_kw": 2.0, "p_c_kw": 3.0}],
            "branches": [],
        }
    )
    assert res["converged"] is True
    assert res["summary"]["total_loss_p_kw"] == 0.0
    assert res["summary"]["slack_p_kw"] == pytest.approx(10.0, abs=1e-12)
    assert res["summary"]["max_vuf_pct"] == pytest.approx(0.0, abs=1e-12)
    assert res["summary"]["max_neutral_current_a"] == 0.0
    assert res["summary"]["max_neutral_current_branch_id"] is None


def test_multibus_branching_feeder_zip_shunt_and_reversed_branch_orientation() -> None:
    """Verify branching radial tree with reversed branch direction, ZIP loads, shunts, and slack load."""
    net: dict[str, Any] = {
        "base_kv_ll": 0.4,
        "slack_bus_id": 0,
        "default_phase_ampacity_a": 120.0,
        "buses": [
            {"bus_id": 0, "p_a_kw": 2.0, "p_b_kw": 2.0, "p_c_kw": 2.0},
            {
                "bus_id": 1,
                "p_a_kw": 14.0,
                "q_a_kvar": 3.0,
                "p_b_kw": 4.0,
                "q_b_kvar": 1.0,
                "p_c_kw": 6.0,
                "q_c_kvar": 1.5,
                "zip_z": 0.4,
                "zip_i": 0.3,
                "zip_p": 0.3,
            },
            {
                "bus_id": 2,
                "p_a_kw": -8.0,  # single-phase PV injection on phase A
                "q_a_kvar": 0.0,
                "p_b_kw": 11.0,  # EV charger on phase B
                "q_b_kvar": 2.0,
                "p_c_kw": 3.0,
                "q_c_kvar": 0.5,
                "g_shunt_a_s": 0.002,
                "b_shunt_b_s": -0.005,
            },
            {
                "bus_id": 3,
                "p_a_kw": 5.0,
                "p_b_kw": 5.0,
                "p_c_kw": 16.0,
                "zip_z": 1.0,
                "zip_i": 0.0,
                "zip_p": 0.0,
            },
        ],
        "branches": [
            # Intentionally reversed from_bus/to_bus (1 -> 0) to test auto-orientation
            {
                "branch_id": "L1-0-rev",
                "from_bus": 1,
                "to_bus": 0,
                "r1_ohm_per_km": 0.206,
                "x1_ohm_per_km": 0.075,
                "r0_ohm_per_km": 0.824,
                "x0_ohm_per_km": 0.225,
                "length_km": 0.18,
            },
            {
                "branch_id": "L1-2",
                "from_bus": 1,
                "to_bus": 2,
                "r_self_ohm_per_km": 0.55,
                "x_self_ohm_per_km": 0.13,
                "r_mutual_ohm_per_km": 0.20,
                "x_mutual_ohm_per_km": 0.05,
                "length_km": 0.15,
                "neutral_ampacity_a": 40.0,  # reduced neutral conductor
            },
            {
                "branch_id": "L1-3",
                "from_bus": 1,
                "to_bus": 3,
                "r1_ohm_per_km": 0.32,
                "x1_ohm_per_km": 0.08,
                "r0_ohm_per_km": 1.15,
                "x0_ohm_per_km": 0.24,
                "length_km": 0.12,
            },
        ],
    }

    res = solve_three_phase_power_flow(net)
    assert res["converged"] is True
    assert res["residuals"]["max_kcl_err_a"] < 1e-11
    assert res["residuals"]["max_kvl_err_pu"] < 1e-10
    assert res["residuals"]["power_balance_error_kw"] < 1e-10
    assert res["residuals"]["power_balance_error_kvar"] < 1e-10

    # Check exact ZIP scaling on bus 3 (pure constant impedance: P_eff = P_nom * v_pu^2)
    b3 = res["buses"][3]
    assert b3["p_eff_c_kw"] == pytest.approx(16.0 * (b3["v_c_pu"] ** 2), rel=1e-10)
    assert b3["p_eff_a_kw"] == pytest.approx(5.0 * (b3["v_a_pu"] ** 2), rel=1e-10)

    # Check explicit neutral current identity I_n = -(I_a + I_b + I_c) on every branch
    for br in res["branches"]:
        ia = complex(br["i_a_real_a"], br["i_a_imag_a"])
        ib = complex(br["i_b_real_a"], br["i_b_imag_a"])
        ic = complex(br["i_c_real_a"], br["i_c_imag_a"])
        in_rep = complex(br["i_n_real_a"], br["i_n_imag_a"])
        assert abs(in_rep + ia + ib + ic) < 1e-12
        assert br["i_n_mag_a"] == pytest.approx(abs(in_rep), rel=1e-12)

    # Check reversed branch L1-0-rev satisfies V_from - V_to == Z_abc @ I_from_to
    br0 = res["branches"][0]
    assert br0["from_bus"] == 1 and br0["to_bus"] == 0
    z0 = build_phase_impedance_matrix(net["branches"][0])
    v_from = [
        complex(res["buses"][1][f"v_{p}_real_v"], res["buses"][1][f"v_{p}_imag_v"])
        for p in ("a", "b", "c")
    ]
    v_to = [
        complex(res["buses"][0][f"v_{p}_real_v"], res["buses"][0][f"v_{p}_imag_v"])
        for p in ("a", "b", "c")
    ]
    i_decl = [
        complex(br0[f"i_{p}_real_a"], br0[f"i_{p}_imag_a"]) for p in ("a", "b", "c")
    ]
    for row_i in range(3):
        dv_calc = sum(z0[row_i][j] * i_decl[j] for j in range(3))
        assert abs((v_from[row_i] - v_to[row_i]) - dv_calc) < 1e-9

    # Reduced neutral conductor on L1-2 must flag neutral overload
    br12 = res["branches"][1]
    assert br12["i_n_mag_a"] > 40.0
    assert br12["neutral_overloaded"] is True
    assert "L1-2" in res["summary"]["neutral_overload_branch_ids"]


def test_voltage_collapse_returns_non_converged_cleanly() -> None:
    """Extreme load past the P-V nose point must return converged=False without raising."""
    net = {
        "buses": [
            {"bus_id": 0},
            {"bus_id": 1, "p_a_kw": 2500.0, "p_b_kw": 2500.0, "p_c_kw": 2500.0},
        ],
        "branches": [
            {
                "from_bus": 0,
                "to_bus": 1,
                "r1_ohm_per_km": 0.5,
                "x1_ohm_per_km": 0.2,
                "r0_ohm_per_km": 1.5,
                "x0_ohm_per_km": 0.6,
                "length_km": 0.5,
            }
        ],
        "max_iterations": 25,
    }
    res = solve_three_phase_power_flow(net)
    assert res["converged"] is False
    assert res["summary"]["en_50160_compliant"] is False
    assert res["residuals"]["max_kcl_err_a"] is None
    assert res["residuals"]["max_kvl_err_pu"] is None
    assert res["residuals"]["power_balance_error_kw"] is None
    assert res["residuals"]["power_balance_error_kvar"] is None
    json.dumps(res, allow_nan=False)


# ---------------------------------------------------------------------------
# 4. Active Phase-Balancing 3-Phase Inverter & BESS Dispatch
# ---------------------------------------------------------------------------
def test_phase_balancing_rescues_en_50160_pv_ev_imbalance() -> None:
    """Single-phase PV + EV imbalance triggering VUF > 2% & neutral overload rescued by phase shifter."""
    net = _make_lv_feeder_5bus(
        bus_loads={
            1: {"p_a_kw": 3.0, "p_b_kw": 3.0, "p_c_kw": 3.0},
            2: {"p_a_kw": 18.0, "q_a_kvar": 4.0, "p_b_kw": -10.0, "p_c_kw": 2.0},
            3: {"p_a_kw": 16.0, "q_a_kvar": 3.0, "p_b_kw": -8.0, "p_c_kw": 1.0},
            4: {"p_a_kw": 4.0, "p_b_kw": 4.0, "p_c_kw": 4.0},
        },
        phase_ampacity_a=200.0,
        neutral_ampacity_a=120.0,
    )
    inverters = [
        {
            "inverter_id": "STATCOM-B3",
            "bus_id": 3,
            "mode": "phase_shifter",
            "s_max_phase_kva": 25.0,
            "s_max_total_kva": 60.0,
            "zero_net_active_power": True,
        }
    ]
    out = optimize_phase_balancing_dispatch(net, inverters=inverters)

    base = out["baseline"]
    bal = out["balanced"]
    comp = out["comparison"]
    disp = out["dispatches"][0]

    assert base["converged"] is True
    assert bal["converged"] is True
    assert bal["residuals"]["max_kcl_err_a"] < 1e-11
    assert bal["residuals"]["max_kvl_err_pu"] < 1e-10
    assert bal["residuals"]["power_balance_error_kw"] < 1e-10

    # Baseline violates EN 50160 (VUF > 2% and neutral overload)
    assert base["summary"]["max_vuf_pct"] > 2.0
    assert base["summary"]["en_50160_compliant"] is False
    assert base["summary"]["max_neutral_current_a"] > 120.0

    # Phase shifter enforces zero net active power and stays inside rating circles
    assert abs(disp["p_net_kw"]) < 1e-12
    assert disp["s_a_kva"] <= disp["s_max_phase_kva"] + 1e-9
    assert disp["s_b_kva"] <= disp["s_max_phase_kva"] + 1e-9
    assert disp["s_c_kva"] <= disp["s_max_phase_kva"] + 1e-9
    assert disp["s_total_kva"] <= disp["s_max_total_kva"] + 1e-9

    # Strict reductions and EN 50160 rescue
    assert comp["max_vuf_reduction_pct"] > 1.5
    assert bal["summary"]["max_vuf_pct"] < 2.0
    assert comp["max_neutral_current_reduction_a"] > 80.0
    assert comp["feeder_loss_reduction_kw"] > 0.5
    assert comp["vuf_violation_buses_eliminated"] >= 1
    assert comp["balanced_en_50160_compliant"] is True
    assert comp["en_50160_compliance_rescued"] is True


def test_phase_balancing_saturated_inverter_and_multi_inverter_coordination() -> None:
    """Verify rating-limited single inverter and multi-inverter coordination on branching tree."""
    net = _make_lv_feeder_5bus(
        bus_loads={
            2: {"p_a_kw": 20.0, "q_a_kvar": 4.0, "p_b_kw": 2.0, "p_c_kw": 2.0},
            3: {"p_a_kw": 12.0, "q_a_kvar": 2.0, "p_b_kw": 1.0, "p_c_kw": 1.0},
            4: {"p_a_kw": 1.0, "p_b_kw": 15.0, "q_b_kvar": 3.0, "p_c_kw": 1.0},
        }
    )

    # Tightly rated single inverter at bus 3 (must saturate cleanly)
    sat_out = optimize_phase_balancing_dispatch(
        net,
        inverters=[
            {
                "inverter_id": "SMALL-3",
                "bus_id": 3,
                "s_max_phase_kva": 6.0,
                "s_max_total_kva": 12.0,
            }
        ],
    )
    d_sat = sat_out["dispatches"][0]
    assert abs(d_sat["p_net_kw"]) < 1e-12
    assert max(d_sat["s_a_kva"], d_sat["s_b_kva"], d_sat["s_c_kva"]) <= 6.0 + 1e-9
    assert d_sat["s_total_kva"] <= 12.0 + 1e-9
    assert sat_out["comparison"]["feeder_loss_reduction_kw"] > 0.0
    assert sat_out["comparison"]["max_vuf_reduction_pct"] > 0.0
    assert sat_out["comparison"]["max_neutral_current_reduction_a"] > 0.0

    # Two inverters on separate branches (bus 3 + bus 4) must reduce losses even further
    multi_out = optimize_phase_balancing_dispatch(
        net,
        inverters=[
            {"inverter_id": "INV-3", "bus_id": 3, "s_max_phase_kva": 20.0},
            {"inverter_id": "INV-4", "bus_id": 4, "s_max_phase_kva": 20.0},
        ],
    )
    assert multi_out["balanced"]["converged"] is True
    assert (
        multi_out["balanced"]["summary"]["total_loss_p_kw"]
        < sat_out["balanced"]["summary"]["total_loss_p_kw"]
    )
    assert multi_out["balanced"]["summary"]["max_vuf_pct"] < 0.5
    for d in multi_out["dispatches"]:
        assert abs(d["p_net_kw"]) < 1e-12


def test_phase_balancing_already_balanced_and_reactive_toggle() -> None:
    net_bal = _make_lv_feeder_5bus(
        bus_loads={
            2: {
                "p_a_kw": 8.0,
                "q_a_kvar": 2.0,
                "p_b_kw": 8.0,
                "q_b_kvar": 2.0,
                "p_c_kw": 8.0,
                "q_c_kvar": 2.0,
            }
        }
    )
    out_bal = optimize_phase_balancing_dispatch(
        net_bal,
        inverters=[{"bus_id": 2, "s_max_phase_kva": 10.0}],
    )
    d = out_bal["dispatches"][0]
    assert d["s_total_kva"] < 1e-8
    assert abs(out_bal["comparison"]["feeder_loss_reduction_kw"]) < 1e-10

    # Reactive balancing disabled: Q must stay identically zero while P balances
    net_unbal = _make_lv_feeder_5bus(
        bus_loads={
            3: {
                "p_a_kw": 18.0,
                "q_a_kvar": 6.0,
                "p_b_kw": 0.0,
                "q_b_kvar": 0.0,
                "p_c_kw": 0.0,
                "q_c_kvar": 0.0,
            }
        }
    )
    out_no_q = optimize_phase_balancing_dispatch(
        net_unbal,
        inverters=[{"bus_id": 3, "s_max_phase_kva": 20.0, "balance_reactive": False}],
    )
    dnq = out_no_q["dispatches"][0]
    assert dnq["q_a_kvar"] == 0.0
    assert dnq["q_b_kvar"] == 0.0
    assert dnq["q_c_kvar"] == 0.0
    assert out_no_q["comparison"]["feeder_loss_reduction_kw"] > 0.0
    assert out_no_q["comparison"]["max_vuf_reduction_pct"] > 0.0


def test_bess_mode_soc_clamping_and_zip_load_separation() -> None:
    """BESS constant-power injection must not be distorted by bus ZIP load scaling and must respect SoC."""
    net = _make_lv_feeder_5bus(
        bus_loads={
            3: {
                "p_a_kw": 18.0,
                "q_a_kvar": 3.0,
                "p_b_kw": 3.0,
                "q_b_kvar": 0.5,
                "p_c_kw": 3.0,
                "q_c_kvar": 0.5,
                "zip_z": 0.5,
                "zip_i": 0.3,
                "zip_p": 0.2,
            }
        }
    )
    # Ask for 20 kW discharge over 1h, but SoC only allows (15 - 10) * 0.95 / 1 = 4.75 kW
    out = optimize_phase_balancing_dispatch(
        net,
        inverters=[
            {
                "inverter_id": "BESS-3",
                "bus_id": 3,
                "mode": "bess",
                "s_max_phase_kva": 15.0,
                "p_net_target_kw": 20.0,
                "energy_capacity_kwh": 50.0,
                "soc_init_kwh": 15.0,
                "soc_min_kwh": 10.0,
                "soc_max_kwh": 45.0,
                "eta_charge": 0.95,
                "eta_discharge": 0.95,
                "dt_hours": 1.0,
            }
        ],
    )
    d = out["dispatches"][0]
    assert d["p_net_kw"] == pytest.approx(4.75, rel=1e-10)
    assert d["soc_before_kwh"] == pytest.approx(15.0, abs=1e-12)
    assert d["soc_after_kwh"] == pytest.approx(10.0, abs=1e-10)
    assert d["bess_loss_kwh"] == pytest.approx(5.0 - 4.75, abs=1e-10)

    # Verify exact bus 3 effective power = ZIP_load(V) - P_inv (no ZIP scaling on inverter!)
    b3 = out["balanced"]["buses"][3]
    for ph in ("a", "b", "c"):
        v_pu = b3[f"v_{ph}_pu"]
        p_nom = net["buses"][3][f"p_{ph}_kw"]
        p_zip_expected = p_nom * (0.5 * v_pu * v_pu + 0.3 * v_pu + 0.2)
        p_inv = d[f"p_{ph}_kw"]
        assert b3[f"p_eff_{ph}_kw"] == pytest.approx(p_zip_expected - p_inv, abs=1e-10)


# ---------------------------------------------------------------------------
# 5. 180 Randomized Unbalanced Radial Feeder Fuzz Trials
# ---------------------------------------------------------------------------
def test_180_randomized_unbalanced_radial_feeder_fuzz_trials() -> None:
    """Fuzz 180 random multi-bus unbalanced radial LV feeders for KCL/KVL, Fortescue, and balancing invariants."""
    rng = random.Random(257)
    n_trials = 180

    for trial in range(n_trials):
        n_buses = rng.randint(3, 12)
        buses: list[dict[str, Any]] = [{"bus_id": 0}]
        for bid in range(1, n_buses):
            # Mix unbalanced residential loads + single-phase PV injections
            p_a = rng.uniform(-6.0, 12.0)
            p_b = rng.uniform(-6.0, 12.0)
            p_c = rng.uniform(-6.0, 12.0)
            q_a = rng.uniform(-1.5, 3.0)
            q_b = rng.uniform(-1.5, 3.0)
            q_c = rng.uniform(-1.5, 3.0)
            bus_dict: dict[str, Any] = {
                "bus_id": bid,
                "p_a_kw": p_a,
                "q_a_kvar": q_a,
                "p_b_kw": p_b,
                "q_b_kvar": q_b,
                "p_c_kw": p_c,
                "q_c_kvar": q_c,
            }
            if trial % 4 == 0:
                zz = rng.uniform(0.0, 0.5)
                zi = rng.uniform(0.0, 0.5)
                zp = 1.0 - zz - zi
                bus_dict.update({"zip_z": zz, "zip_i": zi, "zip_p": zp})
            buses.append(bus_dict)

        # Build random radial tree rooted at 0
        branches: list[dict[str, Any]] = []
        for child in range(1, n_buses):
            parent = rng.randint(0, child - 1)
            r1 = rng.uniform(0.15, 0.45)
            x1 = rng.uniform(0.05, 0.12)
            r0 = r1 * rng.uniform(2.0, 4.0)
            x0 = x1 * rng.uniform(2.0, 3.5)
            length_km = rng.uniform(0.03, 0.14)
            # Randomly reverse from/to order on some edges
            from_b, to_b = (child, parent) if rng.random() < 0.25 else (parent, child)
            branches.append(
                {
                    "branch_id": f"B{parent}-{child}",
                    "from_bus": from_b,
                    "to_bus": to_b,
                    "r1_ohm_per_km": r1,
                    "x1_ohm_per_km": x1,
                    "r0_ohm_per_km": r0,
                    "x0_ohm_per_km": x0,
                    "length_km": length_km,
                }
            )

        net = {
            "base_kv_ll": 0.4,
            "slack_bus_id": 0,
            "slack_voltage_pu": rng.uniform(0.98, 1.03),
            "buses": buses,
            "branches": branches,
        }

        # Place 1 or 2 zero-net phase-balancing inverters on random non-slack buses
        inv_bus_ids = rng.sample(range(1, n_buses), k=min(2, n_buses - 1))
        inverters = [
            {
                "inverter_id": f"INV-{b}",
                "bus_id": b,
                "s_max_phase_kva": rng.uniform(5.0, 20.0),
                "zero_net_active_power": True,
            }
            for b in inv_bus_ids
        ]

        out = optimize_phase_balancing_dispatch(net, inverters=inverters)
        base = out["baseline"]
        bal = out["balanced"]

        assert base["converged"] is True, f"Trial {trial} baseline failed to converge"
        assert bal["converged"] is True, f"Trial {trial} balanced failed to converge"

        # Strict KCL, KVL, and power conservation checks on BOTH baseline and balanced
        for tag, pf in (("base", base), ("bal", bal)):
            assert pf["residuals"]["max_kcl_err_a"] < 1e-9, f"Trial {trial} {tag} KCL"
            assert pf["residuals"]["max_kvl_err_pu"] < 1e-9, f"Trial {trial} {tag} KVL"
            assert pf["residuals"]["power_balance_error_kw"] < 1e-9, (
                f"Trial {trial} {tag} P-bal"
            )
            assert pf["residuals"]["power_balance_error_kvar"] < 1e-9, (
                f"Trial {trial} {tag} Q-bal"
            )

            # Verify explicit neutral return current on every branch
            for br in pf["branches"]:
                ia = complex(br["i_a_real_a"], br["i_a_imag_a"])
                ib = complex(br["i_b_real_a"], br["i_b_imag_a"])
                ic = complex(br["i_c_real_a"], br["i_c_imag_a"])
                in_c = complex(br["i_n_real_a"], br["i_n_imag_a"])
                assert abs(in_c + ia + ib + ic) < 1e-10

        # Verify inverter feasibility and zero-net-active-power
        for d in out["dispatches"]:
            assert abs(d["p_net_kw"]) < 1e-10
            assert d["s_a_kva"] <= d["s_max_phase_kva"] + 1e-9
            assert d["s_b_kva"] <= d["s_max_phase_kva"] + 1e-9
            assert d["s_c_kva"] <= d["s_max_phase_kva"] + 1e-9
            assert d["s_total_kva"] <= d["s_max_total_kva"] + 1e-9

        # Non-degradation on feeder active losses (with small tolerance for ZIP interaction)
        if trial % 4 != 0:
            assert (
                bal["summary"]["total_loss_p_kw"]
                <= base["summary"]["total_loss_p_kw"] + 1e-7
            )


# ---------------------------------------------------------------------------
# 6. Full-Year 8,760h Annual Multi-Bus Simulation & BESS SoC Conservation
# ---------------------------------------------------------------------------
def test_8760h_annual_multibus_feeder_with_bess_and_energy_conservation() -> None:
    """Full 8,760h annual unbalanced LV feeder simulation with BESS SoC & energy conservation."""
    n_hours = 8760
    net = _make_lv_feeder_5bus(phase_ampacity_a=200.0, neutral_ampacity_a=150.0)

    # Generate realistic diurnal + seasonal unbalanced profiles (pure math, deterministic)
    p2_a: list[float] = []
    p2_b: list[float] = []
    p2_c: list[float] = []
    pv2_b: list[float] = []
    p3_a: list[float] = []
    p3_b: list[float] = []
    p3_c: list[float] = []
    bess_target: list[float] = []

    for h in range(n_hours):
        hour_of_day = h % 24
        day_of_year = h // 24
        season = 0.5 + 0.5 * math.sin(2.0 * math.pi * (day_of_year - 80) / 365.0)
        # Evening EV charging peak on phase A
        ev_a = 11.0 if 18 <= hour_of_day <= 21 else 1.5
        base_load = 2.0 + 1.0 * math.sin(2.0 * math.pi * (hour_of_day - 7) / 24.0)
        # Midday rooftop single-phase PV on phase B
        if 8 <= hour_of_day <= 16:
            solar_shape = math.sin(math.pi * (hour_of_day - 7) / 10.0)
            pv_b = 12.0 * (0.35 + 0.65 * season) * solar_shape
        else:
            pv_b = 0.0

        p2_a.append(base_load + ev_a)
        p2_b.append(base_load)
        p2_c.append(base_load * 0.8)
        pv2_b.append(pv_b)

        p3_a.append(base_load + (7.5 if 17 <= hour_of_day <= 21 else 0.8))
        p3_b.append(base_load * 0.7)
        p3_c.append(base_load * 0.9)

        # Charge BESS at midday during PV surplus, discharge during evening peak
        if 10 <= hour_of_day <= 14:
            bess_target.append(-6.0)
        elif 18 <= hour_of_day <= 21:
            bess_target.append(6.0)
        else:
            bess_target.append(0.0)

    payload = {
        "network": net,
        "dt_hours": 1.0,
        "profiles": {
            2: {
                "p_a_kw": p2_a,
                "p_b_kw": p2_b,
                "p_c_kw": p2_c,
                "pv_b_kw": pv2_b,
            },
            3: {
                "p_a_kw": p3_a,
                "p_b_kw": p3_b,
                "p_c_kw": p3_c,
            },
        },
        "inverters": [
            {
                "inverter_id": "BESS-TAIL-3",
                "bus_id": 3,
                "mode": "bess",
                "s_max_phase_kva": 18.0,
                "s_max_total_kva": 45.0,
                "p_net_target_kw": bess_target,
                "energy_capacity_kwh": 60.0,
                "soc_init_kwh": 30.0,
                "soc_min_kwh": 6.0,
                "soc_max_kwh": 54.0,
                "eta_charge": 0.95,
                "eta_discharge": 0.95,
            }
        ],
    }

    res = calculate_three_phase_unbalanced_pf(payload)
    assert res["mode"] == "timeseries"
    assert res["n_steps"] == n_hours
    assert res["all_converged"] is True
    assert res["max_kcl_err_a"] < 1e-9
    assert res["max_kvl_err_pu"] < 1e-9
    assert res["max_power_balance_error_kw"] < 1e-9

    # Exact annual energy balance conservation on baseline & balanced
    bs = res["baseline_summary"]
    os_ = res["balanced_summary"]
    assert bs["energy_balance_error_kwh"] < 1e-7
    assert os_["energy_balance_error_kwh"] < 1e-7

    # Exact BESS SoC energy conservation & bounds across all 8,760h
    bess = res["bess_summary"][0]
    assert len(bess["soc_kwh_series"]) == n_hours
    assert bess["soc_min_observed_kwh"] >= 6.0 - 1e-9
    assert bess["soc_max_observed_kwh"] <= 54.0 + 1e-9
    assert bess["total_charged_ac_kwh"] > 1000.0
    assert bess["total_discharged_ac_kwh"] > 1000.0
    assert bess["total_bess_loss_kwh"] > 0.0
    assert bess["soc_energy_balance_error_kwh"] < 1e-8

    # Significant annual loss, VUF, and neutral current reduction
    comp = res["comparison"]
    assert comp["energy_loss_reduction_kwh"] > 0.0
    assert comp["peak_vuf_reduction_pct"] > 0.5
    assert comp["peak_neutral_current_reduction_a"] > 20.0
    assert comp["vuf_violation_steps_eliminated"] >= 0


def test_calculate_entry_point_snapshot_and_15min_mtu_with_details() -> None:
    net = _make_lv_feeder_5bus(
        bus_loads={3: {"p_a_kw": 12.0, "p_b_kw": 2.0, "p_c_kw": 2.0}}
    )
    # Snapshot without inverters
    snap_only = calculate_three_phase_unbalanced_pf({"network": net})
    assert snap_only["mode"] == "snapshot"
    assert snap_only["power_flow"]["converged"] is True

    # Snapshot with inverters
    snap_inv = calculate_three_phase_unbalanced_pf(
        {"network": net, "inverters": [{"bus_id": 3, "s_max_phase_kva": 10.0}]}
    )
    assert snap_inv["mode"] == "snapshot"
    assert snap_inv["comparison"]["feeder_loss_reduction_kw"] > 0.0

    # Short 15-min MTU time-series with step details (without inverters and with inverters)
    ts_no_inv = calculate_three_phase_unbalanced_pf(
        {
            "network": net,
            "dt_hours": 0.25,
            "include_step_details": True,
            "profiles": {"3": {"p_a_kw": [10.0, 14.0], "q_a_kvar": [2.0, 3.0]}},
        }
    )
    assert ts_no_inv["n_steps"] == 2
    assert len(ts_no_inv["step_details"]) == 2
    assert "baseline" in ts_no_inv["step_details"][0]

    ts_with_inv = calculate_three_phase_unbalanced_pf(
        {
            "network": net,
            "dt_hours": 0.25,
            "include_step_details": True,
            "profiles": {3: {"p_a_kw": [12.0, 15.0]}},
            "inverters": [{"bus_id": 3, "s_max_phase_kva": 12.0}],
        }
    )
    assert len(ts_with_inv["step_details"]) == 2
    assert "balanced" in ts_with_inv["step_details"][0]
    assert "dispatches" in ts_with_inv["step_details"][0]


# ---------------------------------------------------------------------------
# 7. Caller Immutability & Exhaustive Input Validation
# ---------------------------------------------------------------------------
def test_caller_immutability() -> None:
    net = _make_lv_feeder_5bus(
        bus_loads={2: {"p_a_kw": 12.0, "p_b_kw": 2.0, "p_c_kw": 4.0}}
    )
    invs = [{"bus_id": 2, "s_max_phase_kva": 10.0}]
    payload = {
        "network": net,
        "inverters": invs,
        "profiles": {2: {"p_a_kw": [10.0, 12.0]}},
    }
    net_snap = copy.deepcopy(net)
    invs_snap = copy.deepcopy(invs)
    payload_snap = copy.deepcopy(payload)

    solve_three_phase_power_flow(net)
    optimize_phase_balancing_dispatch(net, inverters=invs)
    calculate_three_phase_unbalanced_pf(payload)

    assert net == net_snap
    assert invs == invs_snap
    assert payload == payload_snap


@pytest.mark.parametrize(
    "bad_val",
    [math.nan, math.inf, -math.inf, True, False, "10.0"],
)
def test_rejects_nan_inf_bool_and_non_numeric(bad_val: Any) -> None:
    with pytest.raises(ValueError):
        compute_symmetrical_components(bad_val, 0.0, 0.0)

    net = _make_lv_feeder_5bus()
    net["buses"][1]["p_a_kw"] = bad_val
    with pytest.raises(ValueError):
        solve_three_phase_power_flow(net)

    net2 = _make_lv_feeder_5bus()
    net2["base_kv_ll"] = bad_val
    with pytest.raises(ValueError):
        solve_three_phase_power_flow(net2)


def test_topology_and_parameter_validation_errors() -> None:
    # Cycle (3-node ring)
    ring_net = {
        "buses": [{"bus_id": 0}, {"bus_id": 1}, {"bus_id": 2}],
        "branches": [
            {
                "from_bus": 0,
                "to_bus": 1,
                "r1_ohm_per_km": 0.2,
                "x1_ohm_per_km": 0.1,
                "r0_ohm_per_km": 0.6,
                "x0_ohm_per_km": 0.3,
                "length_km": 0.1,
            },
            {
                "from_bus": 1,
                "to_bus": 2,
                "r1_ohm_per_km": 0.2,
                "x1_ohm_per_km": 0.1,
                "r0_ohm_per_km": 0.6,
                "x0_ohm_per_km": 0.3,
                "length_km": 0.1,
            },
            {
                "from_bus": 2,
                "to_bus": 0,
                "r1_ohm_per_km": 0.2,
                "x1_ohm_per_km": 0.1,
                "r0_ohm_per_km": 0.6,
                "x0_ohm_per_km": 0.3,
                "length_km": 0.1,
            },
        ],
    }
    with pytest.raises(ValueError, match="Cycle"):
        solve_three_phase_power_flow(ring_net)

    # Disconnected graph
    disc_net = {
        "buses": [{"bus_id": 0}, {"bus_id": 1}, {"bus_id": 2}],
        "branches": [
            {
                "from_bus": 0,
                "to_bus": 1,
                "r1_ohm_per_km": 0.2,
                "x1_ohm_per_km": 0.1,
                "r0_ohm_per_km": 0.6,
                "x0_ohm_per_km": 0.3,
                "length_km": 0.1,
            },
        ],
    }
    with pytest.raises(ValueError, match="Disconnected"):
        solve_three_phase_power_flow(disc_net)

    # Self-loop
    self_loop = {
        "buses": [{"bus_id": 0}],
        "branches": [
            {
                "from_bus": 0,
                "to_bus": 0,
                "r1_ohm_per_km": 0.2,
                "x1_ohm_per_km": 0.1,
                "r0_ohm_per_km": 0.6,
                "x0_ohm_per_km": 0.3,
                "length_km": 0.1,
            },
        ],
    }
    with pytest.raises(ValueError, match="self-loop"):
        solve_three_phase_power_flow(self_loop)

    # Parallel duplicate branch
    dup_br = {
        "buses": [{"bus_id": 0}, {"bus_id": 1}],
        "branches": [
            {
                "branch_id": "A",
                "from_bus": 0,
                "to_bus": 1,
                "r1_ohm_per_km": 0.2,
                "x1_ohm_per_km": 0.1,
                "r0_ohm_per_km": 0.6,
                "x0_ohm_per_km": 0.3,
                "length_km": 0.1,
            },
            {
                "branch_id": "B",
                "from_bus": 1,
                "to_bus": 0,
                "r1_ohm_per_km": 0.2,
                "x1_ohm_per_km": 0.1,
                "r0_ohm_per_km": 0.6,
                "x0_ohm_per_km": 0.3,
                "length_km": 0.1,
            },
        ],
    }
    with pytest.raises(ValueError, match="Duplicate/parallel"):
        solve_three_phase_power_flow(dup_br)

    # Invalid ZIP sum
    bad_zip = _make_lv_feeder_5bus(
        bus_loads={1: {"zip_z": 0.5, "zip_i": 0.5, "zip_p": 0.5}}
    )
    with pytest.raises(ValueError, match="ZIP"):
        solve_three_phase_power_flow(bad_zip)

    # Invalid v_min >= v_max
    bad_vlim = _make_lv_feeder_5bus()
    bad_vlim["v_min_pu"] = 1.05
    bad_vlim["v_max_pu"] = 0.95
    with pytest.raises(ValueError, match="v_min_pu"):
        solve_three_phase_power_flow(bad_vlim)

    # Missing slack bus
    no_slack = _make_lv_feeder_5bus()
    no_slack["slack_bus_id"] = 99
    with pytest.raises(ValueError, match="slack_bus_id"):
        solve_three_phase_power_flow(no_slack)

    # Conflicting impedance specs
    with pytest.raises(ValueError, match="exactly one impedance"):
        build_phase_impedance_matrix(
            {
                "r1_ohm_per_km": 0.2,
                "x1_ohm_per_km": 0.1,
                "r0_ohm_per_km": 0.6,
                "x0_ohm_per_km": 0.3,
                "r_self_ohm_per_km": 0.3,
                "x_self_ohm_per_km": 0.1,
                "length_km": 0.1,
            }
        )

    # Negative resistance in sequence_to_phase_impedance
    with pytest.raises(ValueError, match=">= 0"):
        sequence_to_phase_impedance(-0.1 + 0.1j, 0.5 + 0.2j)

    # Zero Z_nn in Kron reduction
    with pytest.raises(ValueError, match="non-zero"):
        kron_reduce_4x4([[0.1] * 4, [0.1] * 4, [0.1] * 4, [0.1, 0.1, 0.1, 0.0]])

    # Inverter on slack bus
    net = _make_lv_feeder_5bus()
    with pytest.raises(ValueError, match="slack bus"):
        optimize_phase_balancing_dispatch(
            net, inverters=[{"bus_id": 0, "s_max_phase_kva": 10.0}]
        )

    # Phase shifter with non-zero p_net_target_kw
    with pytest.raises(ValueError, match="zero_net_active_power"):
        optimize_phase_balancing_dispatch(
            net,
            inverters=[
                {
                    "bus_id": 2,
                    "s_max_phase_kva": 10.0,
                    "zero_net_active_power": True,
                    "p_net_target_kw": 5.0,
                }
            ],
        )

    # Invalid BESS SoC bounds
    with pytest.raises(ValueError, match="soc_init_kwh"):
        optimize_phase_balancing_dispatch(
            net,
            inverters=[
                {
                    "bus_id": 2,
                    "mode": "bess",
                    "s_max_phase_kva": 10.0,
                    "energy_capacity_kwh": 20.0,
                    "soc_init_kwh": 19.5,
                    "soc_min_kwh": 2.0,
                    "soc_max_kwh": 18.0,
                }
            ],
        )

    # Mismatched profile lengths & unknown bus in profiles
    with pytest.raises(ValueError, match="length"):
        calculate_three_phase_unbalanced_pf(
            {
                "network": net,
                "profiles": {
                    1: {"p_a_kw": [1.0, 2.0]},
                    2: {"p_a_kw": [1.0, 2.0, 3.0]},
                },
            }
        )
    with pytest.raises(ValueError, match="unknown bus_id"):
        calculate_three_phase_unbalanced_pf(
            {
                "network": net,
                "profiles": {99: {"p_a_kw": [1.0, 2.0]}},
            }
        )


def test_exhaustive_edge_validation_and_error_paths() -> None:
    """Exercise all remaining parser, impedance, network, inverter, and time-series guards."""
    # Complex parser variants & errors
    sym_ri = compute_symmetrical_components(
        {"real": 230.0, "imag": 0.0},
        {"real": -115.0, "imag": -199.1858428704209},
        {"real": -115.0, "imag": 199.1858428704209},
    )
    assert sym_ri["vuf_pct"] < 1e-8
    with pytest.raises(ValueError, match="finite"):
        compute_symmetrical_components(complex(math.nan, 0.0), 0.0, 0.0)
    with pytest.raises(ValueError, match="keys"):
        compute_symmetrical_components({"foo": 1.0}, 0.0, 0.0)
    with pytest.raises(ValueError, match="length 2"):
        compute_symmetrical_components([1.0, 2.0, 3.0], 0.0, 0.0)
    with pytest.raises(ValueError, match="valid complex"):
        compute_symmetrical_components(object(), 0.0, 0.0)  # type: ignore[arg-type]

    # Impedance matrix edge validation
    with pytest.raises(ValueError, match="4 rows"):
        kron_reduce_4x4([[0.1] * 4] * 3)
    with pytest.raises(ValueError, match="4 columns"):
        kron_reduce_4x4([[0.1] * 3] * 4)
    with pytest.raises(ValueError, match="not positive semidefinite"):
        kron_reduce_4x4(
            [
                [-1.0, 0.0, 0.0, 0.0],
                [0.0, 1.0, 0.0, 0.0],
                [0.0, 0.0, 1.0, 0.0],
                [0.0, 0.0, 0.0, 1.0],
            ]
        )
    with pytest.raises(ValueError, match="3 rows"):
        build_phase_impedance_matrix({"z_abc_ohm": [[0.1] * 3] * 2})
    with pytest.raises(ValueError, match="3 columns"):
        build_phase_impedance_matrix({"z_abc_ohm": [[0.1] * 2] * 3})
    with pytest.raises(ValueError, match="diagonal resistance"):
        build_phase_impedance_matrix(
            {
                "z_abc_ohm": [
                    [-0.1, 0.0, 0.0],
                    [0.0, 0.1, 0.0],
                    [0.0, 0.0, 0.1],
                ]
            }
        )
    with pytest.raises(ValueError, match="not both"):
        build_phase_impedance_matrix(
            {
                "z_abc_ohm": [[0.1, 0, 0], [0, 0.1, 0], [0, 0, 0.1]],
                "z_abc_ohm_per_km": [[0.1, 0, 0], [0, 0.1, 0], [0, 0, 0.1]],
                "length_km": 0.1,
            }
        )
    with pytest.raises(ValueError, match="r_self >= r_mutual"):
        build_phase_impedance_matrix(
            {
                "r_self_ohm_per_km": 0.1,
                "x_self_ohm_per_km": 0.1,
                "r_mutual_ohm_per_km": 0.5,
                "x_mutual_ohm_per_km": 0.1,
                "length_km": 0.1,
            }
        )
    # Sequence spec with explicit r2/x2
    z_seq_r2 = build_phase_impedance_matrix(
        {
            "r1_ohm_per_km": 0.2,
            "x1_ohm_per_km": 0.08,
            "r0_ohm_per_km": 0.6,
            "x0_ohm_per_km": 0.24,
            "r2_ohm_per_km": 0.22,
            "x2_ohm_per_km": 0.09,
            "length_km": 0.1,
        }
    )
    assert z_seq_r2[0][0].real > 0.0
    with pytest.raises(ValueError, match="not both"):
        build_phase_impedance_matrix(
            {
                "z_4x4_ohm": [[0.1] * 4] * 4,
                "z_4x4_ohm_per_km": [[0.1] * 4] * 4,
                "length_km": 0.1,
            }
        )

    # Network validation errors
    with pytest.raises(ValueError, match="mapping"):
        solve_three_phase_power_flow("not-a-dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="sequence"):
        solve_three_phase_power_flow({"buses": "not-a-seq"})
    with pytest.raises(ValueError, match="max_iterations"):
        solve_three_phase_power_flow({"buses": [{"bus_id": 0}], "max_iterations": 0})
    with pytest.raises(ValueError, match="non-empty"):
        solve_three_phase_power_flow({"buses": []})
    with pytest.raises(ValueError, match="missing required 'bus_id'"):
        solve_three_phase_power_flow({"buses": [{}]})
    with pytest.raises(ValueError, match="Duplicate bus_id"):
        solve_three_phase_power_flow({"buses": [{"bus_id": 0}, {"bus_id": 0}]})
    with pytest.raises(ValueError, match="from_bus"):
        solve_three_phase_power_flow(
            {"buses": [{"bus_id": 0}, {"bus_id": 1}], "branches": [{}]}
        )
    with pytest.raises(ValueError, match="not found"):
        solve_three_phase_power_flow(
            {
                "buses": [{"bus_id": 0}, {"bus_id": 1}],
                "branches": [
                    {
                        "from_bus": 9,
                        "to_bus": 1,
                        "r1_ohm_per_km": 0.2,
                        "x1_ohm_per_km": 0.1,
                        "r0_ohm_per_km": 0.6,
                        "x0_ohm_per_km": 0.3,
                        "length_km": 0.1,
                    }
                ],
            }
        )
    with pytest.raises(ValueError, match="not found"):
        solve_three_phase_power_flow(
            {
                "buses": [{"bus_id": 0}, {"bus_id": 1}],
                "branches": [
                    {
                        "from_bus": 0,
                        "to_bus": 9,
                        "r1_ohm_per_km": 0.2,
                        "x1_ohm_per_km": 0.1,
                        "r0_ohm_per_km": 0.6,
                        "x0_ohm_per_km": 0.3,
                        "length_km": 0.1,
                    }
                ],
            }
        )
    with pytest.raises(ValueError, match="non-empty"):
        solve_three_phase_power_flow(
            {
                "buses": [{"bus_id": 0}, {"bus_id": 1}],
                "branches": [
                    {
                        "branch_id": "",
                        "from_bus": 0,
                        "to_bus": 1,
                        "r1_ohm_per_km": 0.2,
                        "x1_ohm_per_km": 0.1,
                        "r0_ohm_per_km": 0.6,
                        "x0_ohm_per_km": 0.3,
                        "length_km": 0.1,
                    }
                ],
            }
        )
    with pytest.raises(ValueError, match="Duplicate branch_id"):
        solve_three_phase_power_flow(
            {
                "buses": [{"bus_id": 0}, {"bus_id": 1}, {"bus_id": 2}],
                "branches": [
                    {
                        "branch_id": "SAME",
                        "from_bus": 0,
                        "to_bus": 1,
                        "r1_ohm_per_km": 0.2,
                        "x1_ohm_per_km": 0.1,
                        "r0_ohm_per_km": 0.6,
                        "x0_ohm_per_km": 0.3,
                        "length_km": 0.1,
                    },
                    {
                        "branch_id": "SAME",
                        "from_bus": 1,
                        "to_bus": 2,
                        "r1_ohm_per_km": 0.2,
                        "x1_ohm_per_km": 0.1,
                        "r0_ohm_per_km": 0.6,
                        "x0_ohm_per_km": 0.3,
                        "length_km": 0.1,
                    },
                ],
            }
        )

    # default_neutral_ampacity_a path
    net_amp = _make_lv_feeder_5bus(phase_ampacity_a=None, neutral_ampacity_a=None)
    net_amp["default_neutral_ampacity_a"] = 50.0
    res_amp = solve_three_phase_power_flow(net_amp)
    assert res_amp["branches"][0]["neutral_ampacity_a"] == 50.0

    # Inverter validation errors
    net = _make_lv_feeder_5bus()
    with pytest.raises(ValueError, match="missing required 'bus_id'"):
        optimize_phase_balancing_dispatch(net, inverters=[{"s_max_phase_kva": 10.0}])
    with pytest.raises(ValueError, match="not found"):
        optimize_phase_balancing_dispatch(
            net, inverters=[{"bus_id": 77, "s_max_phase_kva": 10.0}]
        )
    with pytest.raises(ValueError, match="non-empty"):
        optimize_phase_balancing_dispatch(
            net, inverters=[{"inverter_id": "", "bus_id": 1, "s_max_phase_kva": 10.0}]
        )
    with pytest.raises(ValueError, match="Duplicate inverter_id"):
        optimize_phase_balancing_dispatch(
            net,
            inverters=[
                {"inverter_id": "X", "bus_id": 1, "s_max_phase_kva": 10.0},
                {"inverter_id": "X", "bus_id": 2, "s_max_phase_kva": 10.0},
            ],
        )
    with pytest.raises(ValueError, match="mode"):
        optimize_phase_balancing_dispatch(
            net, inverters=[{"bus_id": 1, "s_max_phase_kva": 10.0, "mode": "unknown"}]
        )
    with pytest.raises(ValueError, match="bool"):
        optimize_phase_balancing_dispatch(
            net,
            inverters=[{"bus_id": 1, "s_max_phase_kva": 10.0, "balance_reactive": 1}],
        )
    with pytest.raises(ValueError, match="p_net_min_kw"):
        optimize_phase_balancing_dispatch(
            net,
            inverters=[
                {
                    "bus_id": 1,
                    "mode": "bess",
                    "s_max_phase_kva": 10.0,
                    "p_net_min_kw": 5.0,
                    "p_net_max_kw": 2.0,
                }
            ],
        )
    with pytest.raises(ValueError, match="efficiencies"):
        optimize_phase_balancing_dispatch(
            net,
            inverters=[
                {
                    "bus_id": 1,
                    "mode": "bess",
                    "s_max_phase_kva": 10.0,
                    "eta_charge": 1.2,
                }
            ],
        )
    with pytest.raises(ValueError, match="SoC bounds"):
        optimize_phase_balancing_dispatch(
            net,
            inverters=[
                {
                    "bus_id": 1,
                    "mode": "bess",
                    "s_max_phase_kva": 10.0,
                    "energy_capacity_kwh": 20.0,
                    "soc_min_kwh": 15.0,
                    "soc_max_kwh": 10.0,
                }
            ],
        )
    with pytest.raises(ValueError, match="max_opt_iterations"):
        optimize_phase_balancing_dispatch(
            net,
            inverters=[{"bus_id": 1, "s_max_phase_kva": 10.0}],
            options={"max_opt_iterations": 0},
        )

    # s_max_total_kva > 3 * s_max_phase_kva gets capped gracefully
    cap_out = optimize_phase_balancing_dispatch(
        net,
        inverters=[{"bus_id": 2, "s_max_phase_kva": 5.0, "s_max_total_kva": 50.0}],
    )
    assert cap_out["dispatches"][0]["s_max_total_kva"] == pytest.approx(15.0)

    # Time-series profile validation errors
    with pytest.raises(ValueError, match="non-empty"):
        calculate_three_phase_unbalanced_pf({"network": net, "profiles": {}})
    with pytest.raises(ValueError, match="no non-empty"):
        calculate_three_phase_unbalanced_pf({"network": net, "profiles": {1: {}}})
    with pytest.raises(ValueError, match="non-empty"):
        calculate_three_phase_unbalanced_pf(
            {"network": net, "profiles": {1: {"p_a_kw": []}}}
        )
    with pytest.raises(ValueError, match="cannot be bool"):
        calculate_three_phase_unbalanced_pf(
            {"network": net, "profiles": {True: {"p_a_kw": [1.0]}}}
        )
    with pytest.raises(ValueError, match="Invalid bus_id key"):
        calculate_three_phase_unbalanced_pf(
            {"network": net, "profiles": {"bad": {"p_a_kw": [1.0]}}}
        )
    with pytest.raises(ValueError, match="Invalid bus_id key type"):
        calculate_three_phase_unbalanced_pf(
            {"network": net, "profiles": {1.5: {"p_a_kw": [1.0]}}}
        )
    with pytest.raises(ValueError, match="max_opt_iterations"):
        calculate_three_phase_unbalanced_pf(
            {
                "network": net,
                "profiles": {1: {"p_a_kw": [1.0]}},
                "options": {"max_opt_iterations": 0},
            }
        )
    with pytest.raises(ValueError, match="zero_net_active_power"):
        calculate_three_phase_unbalanced_pf(
            {
                "network": net,
                "profiles": {1: {"p_a_kw": [1.0, 2.0]}},
                "inverters": [
                    {
                        "bus_id": 2,
                        "s_max_phase_kva": 10.0,
                        "zero_net_active_power": True,
                        "p_net_target_kw": [0.0, 3.0],
                    }
                ],
            }
        )


def test_timeseries_non_convergence_and_violation_counters() -> None:
    """Verify time-series gracefully records non-converged steps and thermal/voltage violations."""
    net = _make_lv_feeder_5bus(phase_ampacity_a=30.0, neutral_ampacity_a=20.0)
    # Step 0: extreme load causing voltage collapse; Step 1: heavy unbalanced load causing
    # voltage, VUF, phase, and neutral violations (rescued partially by small inverter).
    res = calculate_three_phase_unbalanced_pf(
        {
            "network": net,
            "profiles": {
                3: {
                    "p_a_kw": [3000.0, 28.0],
                    "p_b_kw": [3000.0, 1.0],
                    "p_c_kw": [3000.0, 1.0],
                }
            },
            "inverters": [
                {
                    "bus_id": 3,
                    "mode": "bess",
                    "s_max_phase_kva": 5.0,
                    "energy_capacity_kwh": 20.0,
                    "soc_init_kwh": 10.0,
                }
            ],
        }
    )
    assert res["all_converged"] is False
    assert res["converged_steps"] == 1
    assert res["baseline_summary"]["converged_steps"] == 1
    assert res["balanced_summary"]["converged_steps"] == 1
    assert res["baseline_series"]["slack_p_kw"][0] is None
    assert res["balanced_series"]["slack_p_kw"][0] is None
    assert res["baseline_series"]["slack_p_kw"][1] is not None
    assert math.isfinite(res["baseline_series"]["slack_p_kw"][1])
    assert res["baseline_summary"]["voltage_violation_steps"] >= 1
    assert res["baseline_summary"]["phase_overload_steps"] >= 1
    assert res["baseline_summary"]["neutral_overload_steps"] >= 1
    assert res["balanced_summary"]["phase_overload_steps"] >= 1
    assert res["balanced_summary"]["neutral_overload_steps"] >= 1
    json.dumps(res, allow_nan=False)

    # Also test optimize_phase_balancing_dispatch on a non-converged snapshot
    collapse_net = _make_lv_feeder_5bus(
        bus_loads={3: {"p_a_kw": 3000.0, "p_b_kw": 3000.0, "p_c_kw": 3000.0}}
    )
    opt_fail = optimize_phase_balancing_dispatch(
        collapse_net, inverters=[{"bus_id": 3, "s_max_phase_kva": 10.0}]
    )
    assert opt_fail["baseline"]["converged"] is False
    assert opt_fail["comparison"]["en_50160_compliance_rescued"] is False
    json.dumps(opt_fail, allow_nan=False)


def test_indefinite_impedance_matrices_rejected() -> None:
    """Reject non-PSD explicit 3x3 z_abc_ohm, 4x4 z_4x4_ohm, and negative z_nn.real."""
    # Indefinite 3x3 (positive diagonals, negative 2x2 principal minor -> negative line losses)
    indef_2x2 = [
        [0.1 + 0.1j, 0.5, 0.5],
        [0.5, 0.1 + 0.1j, 0.5],
        [0.5, 0.5, 0.1 + 0.1j],
    ]
    with pytest.raises(ValueError, match="not positive semidefinite"):
        build_phase_impedance_matrix({"z_abc_ohm": indef_2x2})
    with pytest.raises(ValueError, match="not positive semidefinite"):
        solve_three_phase_power_flow(
            {
                "buses": [{"bus_id": 0}, {"bus_id": 1, "p_a_kw": 10.0}],
                "branches": [{"from_bus": 0, "to_bus": 1, "z_abc_ohm": indef_2x2}],
            }
        )

    # Indefinite 3x3 with positive 1x1 & 2x2 minors but negative 3x3 determinant
    indef_3x3 = [
        [1.0 + 0.1j, 0.8, 0.8],
        [0.8, 1.0 + 0.1j, -0.8],
        [0.8, -0.8, 1.0 + 0.1j],
    ]
    with pytest.raises(ValueError, match="3x3 principal minor"):
        build_phase_impedance_matrix({"z_abc_ohm": indef_3x3})

    # Indefinite 4x4 matrix (negative 2x2 minor)
    indef_4x4 = [
        [0.1 + 0.1j, 0.5, 0.5, 0.0],
        [0.5, 0.1 + 0.1j, 0.5, 0.0],
        [0.5, 0.5, 0.1 + 0.1j, 0.0],
        [0.0, 0.0, 0.0, 0.5 + 0.2j],
    ]
    with pytest.raises(ValueError, match="not positive semidefinite"):
        kron_reduce_4x4(indef_4x4)

    # Indefinite 4x4 with ALL 1x1, 2x2, 3x3 principal minors > 0 but 4x4 det < 0:
    # H = I - 0.4*(J - I): 2x2 = 0.84 > 0, 3x3 = 0.392 > 0, 4x4 = -0.5488 < 0
    indef_4x4_det = [
        [1.0 + 0.1j, -0.4, -0.4, -0.4],
        [-0.4, 1.0 + 0.1j, -0.4, -0.4],
        [-0.4, -0.4, 1.0 + 0.1j, -0.4],
        [-0.4, -0.4, -0.4, 1.0 + 0.2j],
    ]
    with pytest.raises(ValueError, match="4x4 determinant"):
        kron_reduce_4x4(indef_4x4_det)

    # Negative neutral self-resistance z_nn.real < 0 (even when |z_nn| > 0)
    neg_znn = [
        [0.4 + 0.2j, 0.05 + 0.1j, 0.05 + 0.1j, 0.05 + 0.1j],
        [0.05 + 0.1j, 0.4 + 0.2j, 0.05 + 0.1j, 0.05 + 0.1j],
        [0.05 + 0.1j, 0.05 + 0.1j, 0.4 + 0.2j, 0.05 + 0.1j],
        [0.05 + 0.1j, 0.05 + 0.1j, 0.05 + 0.1j, -0.2 + 0.3j],
    ]
    with pytest.raises(ValueError, match="neutral self-resistance"):
        kron_reduce_4x4(neg_znn)


def test_bess_per_inverter_dt_hours_mismatch_respects_soc_bounds() -> None:
    """When per-inverter dt_hours differs from options.dt_hours, SoC clamping must use inv.dt_hours."""
    net = _make_lv_feeder_5bus(
        bus_loads={3: {"p_a_kw": 15.0, "p_b_kw": 3.0, "p_c_kw": 3.0}}
    )
    # Discharge case: options.dt_hours=1.0, inv.dt_hours=4.0
    # Available discharge energy = (15 - 10) * 0.95 = 4.75 kWh -> max power over 4h = 1.1875 kW
    out_dis = optimize_phase_balancing_dispatch(
        net,
        inverters=[
            {
                "inverter_id": "BESS-DIS",
                "bus_id": 3,
                "mode": "bess",
                "s_max_phase_kva": 15.0,
                "p_net_target_kw": 10.0,
                "energy_capacity_kwh": 50.0,
                "soc_init_kwh": 15.0,
                "soc_min_kwh": 10.0,
                "soc_max_kwh": 45.0,
                "eta_charge": 0.95,
                "eta_discharge": 0.95,
                "dt_hours": 4.0,
            }
        ],
        options={"dt_hours": 1.0},
    )
    d_dis = out_dis["dispatches"][0]
    assert d_dis["p_net_kw"] == pytest.approx(5.0 * 0.95 / 4.0, rel=1e-10)
    assert d_dis["soc_after_kwh"] >= 10.0 - 1e-12
    assert d_dis["soc_after_kwh"] == pytest.approx(10.0, abs=1e-10)

    # Charge case: options.dt_hours=1.0, inv.dt_hours=4.0
    # Available headroom = (45 - 40) / 0.95 = 5.263157... kWh -> max charge power over 4h = 1.315789... kW
    out_chg = optimize_phase_balancing_dispatch(
        net,
        inverters=[
            {
                "inverter_id": "BESS-CHG",
                "bus_id": 3,
                "mode": "bess",
                "s_max_phase_kva": 15.0,
                "p_net_target_kw": -10.0,
                "energy_capacity_kwh": 50.0,
                "soc_init_kwh": 40.0,
                "soc_min_kwh": 10.0,
                "soc_max_kwh": 45.0,
                "eta_charge": 0.95,
                "eta_discharge": 0.95,
                "dt_hours": 4.0,
            }
        ],
        options={"dt_hours": 1.0},
    )
    d_chg = out_chg["dispatches"][0]
    assert d_chg["p_net_kw"] == pytest.approx(-(5.0 / (0.95 * 4.0)), rel=1e-10)
    assert d_chg["soc_after_kwh"] <= 45.0 + 1e-12
    assert d_chg["soc_after_kwh"] == pytest.approx(45.0, abs=1e-10)


def test_timeseries_pv_constant_power_unaffected_by_bus_zip_factors() -> None:
    """PV generation in time-series mode must be constant-power and not scaled by bus ZIP factors."""
    # Pure constant-impedance (zip_z=1.0) bus with zero gross load and 10 kW PV on phase A
    net_pure_pv = {
        "buses": [
            {"bus_id": 0},
            {"bus_id": 1, "zip_z": 1.0, "zip_i": 0.0, "zip_p": 0.0},
        ],
        "branches": [
            {
                "from_bus": 0,
                "to_bus": 1,
                "r1_ohm_per_km": 0.6,
                "x1_ohm_per_km": 0.08,
                "r0_ohm_per_km": 1.8,
                "x0_ohm_per_km": 0.24,
                "length_km": 0.5,
            }
        ],
    }
    res_pv = calculate_three_phase_unbalanced_pf(
        {
            "network": net_pure_pv,
            "profiles": {1: {"p_a_kw": [0.0], "pv_a_kw": [10.0]}},
            "include_step_details": True,
        }
    )
    assert res_pv["all_converged"] is True
    bus1_base = res_pv["step_details"][0]["baseline"]["buses"][1]
    assert bus1_base["v_a_pu"] > 1.01
    assert bus1_base["p_eff_a_kw"] == pytest.approx(-10.0, abs=1e-6)

    # Combined gross ZIP load + PV + controllable phase-balancing inverter on same bus
    res_combo = calculate_three_phase_unbalanced_pf(
        {
            "network": net_pure_pv,
            "profiles": {
                1: {
                    "p_a_kw": [5.0],
                    "p_b_kw": [2.0],
                    "p_c_kw": [2.0],
                    "pv_a_kw": [10.0],
                }
            },
            "inverters": [
                {
                    "inverter_id": "INV-ZIP-PV",
                    "bus_id": 1,
                    "s_max_phase_kva": 6.0,
                    "zero_net_active_power": True,
                }
            ],
            "include_step_details": True,
        }
    )
    assert res_combo["all_converged"] is True
    step0 = res_combo["step_details"][0]
    b1_base = step0["baseline"]["buses"][1]
    b1_bal = step0["balanced"]["buses"][1]
    disp0 = step0["dispatches"][0]

    # Baseline: only gross load (5 kW) is scaled by V_pu^2; PV (-10 kW) stays constant-power
    expected_base_pa = 5.0 * (b1_base["v_a_pu"] ** 2) - 10.0
    assert b1_base["p_eff_a_kw"] == pytest.approx(expected_base_pa, abs=1e-9)

    # Balanced: only gross load (5 kW) is scaled by V_pu^2; both PV and inverter are constant-power
    expected_bal_pa = 5.0 * (b1_bal["v_a_pu"] ** 2) - 10.0 - disp0["p_a_kw"]
    assert b1_bal["p_eff_a_kw"] == pytest.approx(expected_bal_pa, abs=1e-9)
    assert res_combo["max_kcl_err_a"] < 1e-9
    assert res_combo["max_power_balance_error_kw"] < 1e-9


def test_timeseries_non_converged_order_independence_json_safety_and_step_details() -> (
    None
):
    """Non-converged steps must emit JSON-safe None, order-independent summaries, and full step_details."""
    net = _make_lv_feeder_5bus()

    # 1. Without inverters: [5000, 10] vs [10, 5000]
    res_fail_first = calculate_three_phase_unbalanced_pf(
        {
            "network": net,
            "profiles": {
                3: {
                    "p_a_kw": [5000.0, 10.0],
                    "p_b_kw": [5000.0, 2.0],
                    "p_c_kw": [5000.0, 2.0],
                }
            },
            "include_step_details": True,
        }
    )
    res_ok_first = calculate_three_phase_unbalanced_pf(
        {
            "network": net,
            "profiles": {
                3: {
                    "p_a_kw": [10.0, 5000.0],
                    "p_b_kw": [2.0, 5000.0],
                    "p_c_kw": [2.0, 5000.0],
                }
            },
            "include_step_details": True,
        }
    )
    json.dumps(res_fail_first, allow_nan=False)
    json.dumps(res_ok_first, allow_nan=False)

    assert res_fail_first["all_converged"] is False
    assert res_ok_first["all_converged"] is False
    assert res_fail_first["converged_steps"] == 1
    assert res_ok_first["converged_steps"] == 1
    assert len(res_fail_first["step_details"]) == 2
    assert len(res_ok_first["step_details"]) == 2
    assert res_fail_first["step_details"][0]["step"] == 0
    assert res_fail_first["step_details"][0]["baseline"]["converged"] is False
    assert res_fail_first["step_details"][1]["step"] == 1
    assert res_fail_first["step_details"][1]["baseline"]["converged"] is True
    assert res_ok_first["step_details"][0]["baseline"]["converged"] is True
    assert res_ok_first["step_details"][1]["baseline"]["converged"] is False
    assert res_fail_first["baseline_series"]["slack_p_kw"][0] is None
    assert res_ok_first["baseline_series"]["slack_p_kw"][1] is None
    assert res_fail_first["baseline_summary"] == res_ok_first["baseline_summary"]

    # 2. With phase-balancing inverter: [5000, 10] vs [10, 5000]
    invs = [{"bus_id": 3, "s_max_phase_kva": 8.0, "zero_net_active_power": True}]
    res_inv_a = calculate_three_phase_unbalanced_pf(
        {
            "network": net,
            "profiles": {
                3: {
                    "p_a_kw": [5000.0, 10.0],
                    "p_b_kw": [5000.0, 2.0],
                    "p_c_kw": [5000.0, 2.0],
                }
            },
            "inverters": invs,
            "include_step_details": True,
        }
    )
    res_inv_b = calculate_three_phase_unbalanced_pf(
        {
            "network": net,
            "profiles": {
                3: {
                    "p_a_kw": [10.0, 5000.0],
                    "p_b_kw": [2.0, 5000.0],
                    "p_c_kw": [2.0, 5000.0],
                }
            },
            "inverters": invs,
            "include_step_details": True,
        }
    )
    json.dumps(res_inv_a, allow_nan=False)
    json.dumps(res_inv_b, allow_nan=False)

    assert len(res_inv_a["step_details"]) == 2
    assert len(res_inv_b["step_details"]) == 2
    assert res_inv_a["baseline_summary"] == res_inv_b["baseline_summary"]
    assert res_inv_a["balanced_summary"] == res_inv_b["balanced_summary"]
    assert res_inv_a["comparison"] == res_inv_b["comparison"]

    # 3. Zero converged steps: all summary aggregates return None and JSON-safe
    res_all_fail = calculate_three_phase_unbalanced_pf(
        {
            "network": net,
            "profiles": {
                3: {
                    "p_a_kw": [5000.0, 5000.0],
                    "p_b_kw": [5000.0, 5000.0],
                    "p_c_kw": [5000.0, 5000.0],
                }
            },
            "inverters": invs,
            "include_step_details": True,
        }
    )
    json.dumps(res_all_fail, allow_nan=False)

    assert res_all_fail["all_converged"] is False
    assert res_all_fail["converged_steps"] == 0
    assert res_all_fail["max_kcl_err_a"] is None
    assert res_all_fail["max_kvl_err_pu"] is None
    assert res_all_fail["max_power_balance_error_kw"] is None
    assert len(res_all_fail["step_details"]) == 2
    assert res_all_fail["step_details"][0]["baseline"]["converged"] is False
    assert res_all_fail["step_details"][1]["baseline"]["converged"] is False
    bs_fail = res_all_fail["baseline_summary"]
    os_fail = res_all_fail["balanced_summary"]
    comp_fail = res_all_fail["comparison"]
    assert bs_fail["converged_steps"] == 0
    assert bs_fail["total_slack_energy_kwh"] is None
    assert bs_fail["total_load_energy_kwh"] is None
    assert bs_fail["total_loss_energy_kwh"] is None
    assert bs_fail["energy_balance_error_kwh"] is None
    assert bs_fail["peak_vuf_pct"] is None
    assert bs_fail["peak_neutral_current_a"] is None
    assert bs_fail["min_voltage_pu"] is None
    assert bs_fail["max_voltage_pu"] is None
    assert os_fail["converged_steps"] == 0
    assert os_fail["total_loss_energy_kwh"] is None
    assert os_fail["peak_vuf_pct"] is None
    assert comp_fail["energy_loss_reduction_kwh"] is None
    assert comp_fail["energy_loss_relative_reduction_pct"] is None
    assert comp_fail["peak_vuf_reduction_pct"] is None
    assert comp_fail["peak_neutral_current_reduction_a"] is None
