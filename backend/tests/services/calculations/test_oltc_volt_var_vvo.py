"""Comprehensive verification suite for the OLTC Volt-Var & CVR VVO engine.

Covers:
- Strict radial tree topology, ZIP CVR, and IEEE 1547-2018 validation
- >= 100 randomized radial feeder LinDistFlow matrix-algebra & Volt-Var/Volt-Watt
  fixed-point equilibrium cross-checks (residual < 1e-10 pu)
- >= 50 randomized multi-step discrete OLTC DP cross-checks against independent
  ``scipy.optimize.milp`` (< 1e-9 EUR across wear cost, horizon/daily budgets,
  and per-interval step limits)
- >= 200 baseline-dominance & edge-case fuzz trials
- 8,760-hour annual stability run (no wall-clock timing assertions)
- AST stdlib-only & zero bare ``sum()`` audit, plus caller immutability checks
"""

from __future__ import annotations

import ast
import copy
import math
import pathlib
import random
import sys
from typing import Any

import numpy as np
import pytest
from scipy.optimize import Bounds, LinearConstraint, milp  # type: ignore[import-untyped]

from app.services.calculations import oltc_volt_var_vvo as vvo

MODULE_PATH = (
    pathlib.Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "oltc_volt_var_vvo.py"
)


# ---------------------------------------------------------------------------
# Test helpers: random feeder generator & independent matrix / MILP oracles
# ---------------------------------------------------------------------------
def _make_random_radial_feeder(
    rng: random.Random,
    n_buses: int,
    *,
    r_range: tuple[float, float] = (0.005, 0.03),
    x_range: tuple[float, float] = (0.004, 0.025),
    use_ohm: bool = False,
) -> dict[str, Any]:
    """Generate a random connected acyclic radial network with ``n_buses`` buses."""
    base_kva = rng.choice([500.0, 1000.0, 2000.0])
    base_kv = rng.choice([0.4, 10.0, 20.0])
    z_base = (base_kv * base_kv * 1000.0) / base_kva

    buses: list[dict[str, Any]] = []
    for i in range(n_buses):
        z_p = rng.uniform(0.0, 0.6)
        i_p = rng.uniform(0.0, 1.0 - z_p)
        p_p = 1.0 - z_p - i_p
        z_q = rng.uniform(0.0, 0.5)
        i_q = rng.uniform(0.0, 1.0 - z_q)
        p_q = 1.0 - z_q - i_q
        buses.append(
            {
                "id": f"B{i}",
                "is_slack": i == 0,
                "v0_pu": 1.0,
                "zip_p": {"z": z_p, "i": i_p, "p": p_p},
                "zip_q": {"z": z_q, "i": i_q, "p": p_q},
            }
        )

    branches: list[dict[str, Any]] = []
    for child in range(1, n_buses):
        parent = rng.randint(0, child - 1)
        r_pu = rng.uniform(*r_range)
        x_pu = rng.uniform(*x_range)
        # Randomly flip from_bus/to_bus to test orientation normalization
        if rng.random() < 0.35:
            u_bus, v_bus = f"B{child}", f"B{parent}"
        else:
            u_bus, v_bus = f"B{parent}", f"B{child}"
        br: dict[str, Any] = {
            "id": f"L{child}",
            "from_bus": u_bus,
            "to_bus": v_bus,
            "s_max_kva": rng.choice([0.0, base_kva * 0.8, base_kva * 1.5]),
        }
        if use_ohm:
            br["r_ohm"] = r_pu * z_base
            br["x_ohm"] = x_pu * z_base
        else:
            br["r_pu"] = r_pu
            br["x_pu"] = x_pu
        branches.append(br)

    return {
        "base_kva": base_kva,
        "base_kv": base_kv,
        "buses": buses,
        "branches": branches,
    }


def _solve_oltc_milp_oracle(
    stage_costs: list[list[float]],
    tap_grid: list[int],
    tap_init: int,
    wear_cost: float,
    max_tap_ops: int | None,
    max_tap_ops_per_day: int | None,
    steps_per_day: int | None,
    max_step_per_interval: int | None,
) -> float:
    """Independent ``scipy.optimize.milp`` oracle for discrete OLTC scheduling.

    Variables:
    - ``x[t, j] in {0, 1}`` for ``t in 0..T-1``, ``j in 0..K-1`` (tap selection)
    - ``d[t] >= 0`` for ``t in 0..T-1`` (``|k_t - k_{t-1}|``)
    """
    n_steps = len(stage_costs)
    n_taps = len(tap_grid)
    n_x = n_steps * n_taps
    n_vars = n_x + n_steps

    c = np.zeros(n_vars, dtype=float)
    for t in range(n_steps):
        for j in range(n_taps):
            c[t * n_taps + j] = stage_costs[t][j]
        c[n_x + t] = wear_cost

    integrality = np.zeros(n_vars, dtype=int)
    integrality[:n_x] = 1

    lb = np.zeros(n_vars, dtype=float)
    ub = np.ones(n_vars, dtype=float)
    max_span = float(tap_grid[-1] - tap_grid[0])
    step_ub = (
        max_span
        if max_step_per_interval is None
        else float(min(max_span, max_step_per_interval))
    )
    ub[n_x:] = step_ub

    rows: list[np.ndarray] = []
    c_lb: list[float] = []
    c_ub: list[float] = []

    # 1. One-hot tap selection per step: sum_j x[t, j] == 1
    for t in range(n_steps):
        row = np.zeros(n_vars, dtype=float)
        row[t * n_taps : (t + 1) * n_taps] = 1.0
        rows.append(row)
        c_lb.append(1.0)
        c_ub.append(1.0)

    # 2. Linearized absolute tap change: d[t] >= +(k_t - k_{t-1}) and d[t] >= -(k_t - k_{t-1})
    for t in range(n_steps):
        row_pos = np.zeros(n_vars, dtype=float)
        row_neg = np.zeros(n_vars, dtype=float)
        for j, tap_val in enumerate(tap_grid):
            row_pos[t * n_taps + j] = -float(tap_val)
            row_neg[t * n_taps + j] = float(tap_val)
        row_pos[n_x + t] = 1.0
        row_neg[n_x + t] = 1.0
        if t == 0:
            # d[0] - k_0 >= -k_init  and  d[0] + k_0 >= k_init
            rows.append(row_pos)
            c_lb.append(-float(tap_init))
            c_ub.append(np.inf)
            rows.append(row_neg)
            c_lb.append(float(tap_init))
            c_ub.append(np.inf)
        else:
            for j, tap_val in enumerate(tap_grid):
                row_pos[(t - 1) * n_taps + j] = float(tap_val)
                row_neg[(t - 1) * n_taps + j] = -float(tap_val)
            rows.append(row_pos)
            c_lb.append(0.0)
            c_ub.append(np.inf)
            rows.append(row_neg)
            c_lb.append(0.0)
            c_ub.append(np.inf)

    # 3. Horizon switching budget: sum_t d[t] <= max_tap_ops
    if max_tap_ops is not None:
        row = np.zeros(n_vars, dtype=float)
        row[n_x:] = 1.0
        rows.append(row)
        c_lb.append(-np.inf)
        c_ub.append(float(max_tap_ops))

    # 4. Daily switching budget: sum_{t in day} d[t] <= max_tap_ops_per_day
    if max_tap_ops_per_day is not None and steps_per_day is not None:
        for start in range(0, n_steps, steps_per_day):
            end = min(n_steps, start + steps_per_day)
            row = np.zeros(n_vars, dtype=float)
            row[n_x + start : n_x + end] = 1.0
            rows.append(row)
            c_lb.append(-np.inf)
            c_ub.append(float(max_tap_ops_per_day))

    a_mat = np.vstack(rows)
    res = milp(
        c=c,
        integrality=integrality,
        bounds=Bounds(lb, ub),
        constraints=LinearConstraint(a_mat, c_lb, c_ub),
        options={"mip_rel_gap": 0.0},
    )
    assert res.success, f"SciPy MILP failed: {res.message}"
    return float(res.fun)


# ---------------------------------------------------------------------------
# 1. Static purity (AST stdlib-only & zero bare sum()) and caller immutability
# ---------------------------------------------------------------------------
def test_ast_stdlib_only_and_zero_bare_sum() -> None:
    """Enforce stdlib-only imports and zero bare built-in ``sum()`` calls."""
    source = MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top in sys.stdlib_module_names, (
                    f"Non-stdlib import forbidden: {alias.name}"
                )
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports forbidden in stdlib-only module"
            assert node.module is not None
            top = node.module.split(".")[0]
            assert top in sys.stdlib_module_names, (
                f"Non-stdlib from-import forbidden: {node.module}"
            )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                raise AssertionError(
                    f"Bare sum() call forbidden at line {node.lineno}; use math.fsum()"
                )


def test_caller_immutability_across_all_public_apis() -> None:
    """Ensure no public API mutates caller-owned dicts or nested lists."""
    network: dict[str, Any] = {
        "base_kva": 1000.0,
        "base_kv": 0.4,
        "slack_bus": "S",
        "buses": [
            {"id": "S"},
            {"id": "A", "zip_p": {"z": 0.4, "i": 0.3, "p": 0.3}},
            {"id": "B", "zip_p": {"z": 0.2, "i": 0.4, "p": 0.4}},
        ],
        "branches": [
            {"id": "L1", "from_bus": "S", "to_bus": "A", "r_pu": 0.02, "x_pu": 0.015},
            {"id": "L2", "from_bus": "B", "to_bus": "A", "r_pu": 0.015, "x_pu": 0.01},
        ],
    }
    load_spec: dict[str, Any] = {
        "p0_kw": 100.0,
        "q0_kvar": 30.0,
        "v_pu": 0.96,
        "zip_p": {"z": 0.5, "i": 0.3, "p": 0.2},
    }
    inv_spec: dict[str, Any] = {
        "v_pu": 1.07,
        "s_rated_kva": 150.0,
        "p_avail_kw": 130.0,
        "volt_var_enabled": True,
        "volt_watt_enabled": True,
    }
    eq_payload: dict[str, Any] = {
        "network": network,
        "v_slack_pu": 1.01,
        "loads": {"A": {"p0_kw": 120.0, "q0_kvar": 40.0}, "B": {"p0_kw": 90.0}},
        "inverters": {"B": {"s_rated_kva": 200.0, "p_avail_kw": 180.0}},
    }
    opt_payload: dict[str, Any] = {
        "network": network,
        "inverters": {"B": {"s_rated_kva": 200.0, "volt_var_enabled": True}},
        "timesteps": [
            {
                "loads": {"A": {"p0_kw": 80.0}, "B": {"p0_kw": 60.0}},
                "inverters": {"B": {"p_avail_kw": 180.0}},
            },
            {
                "loads": {
                    "A": {"p0_kw": 250.0, "q0_kvar": 80.0},
                    "B": {"p0_kw": 200.0},
                },
                "inverters": {"B": {"p_avail_kw": 0.0}},
            },
        ],
        "oltc": {"tap_min": -4, "tap_max": 4, "max_tap_ops": 6},
    }

    snap_net = copy.deepcopy(network)
    snap_load = copy.deepcopy(load_spec)
    snap_inv = copy.deepcopy(inv_spec)
    snap_eq = copy.deepcopy(eq_payload)
    snap_opt = copy.deepcopy(opt_payload)

    vvo.validate_radial_network(network)
    vvo.evaluate_zip_load(load_spec)
    vvo.evaluate_ieee1547_inverter(inv_spec)
    vvo.solve_radial_lindistflow_equilibrium(eq_payload)
    vvo.optimize_oltc_volt_var_vvo(opt_payload)

    assert network == snap_net
    assert load_spec == snap_load
    assert inv_spec == snap_inv
    assert eq_payload == snap_eq
    assert opt_payload == snap_opt


# ---------------------------------------------------------------------------
# 2. Strict radial topology validation tests
# ---------------------------------------------------------------------------
def test_validate_radial_network_valid_variants() -> None:
    """Validate string buses, base_mva, ohm impedances, and reversed branches."""
    net = {
        "base_mva": 1.0,
        "base_kv": 10.0,
        "slack_bus": "SUB",
        "buses": ["SUB", "N1", "N2", "N3"],
        "branches": [
            {
                "from_bus": "N1",
                "to_bus": "SUB",
                "r_ohm": 1.0,
                "x_ohm": 0.5,
                "s_max_kva": 500.0,
            },
            {"from_bus": "N1", "to_bus": "N2", "r_ohm": 0.8, "x_ohm": 0.4},
            {"from_bus": "N3", "to_bus": "N1", "r_ohm": 1.2, "x_ohm": 0.6},
        ],
    }
    res = vvo.validate_radial_network(net)
    assert res["valid"] is True
    assert res["slack_bus"] == "SUB"
    assert res["bus_count"] == 4
    assert res["branch_count"] == 3
    assert res["base_kva"] == pytest.approx(1000.0)
    assert res["parent_map"] == {"SUB": None, "N1": "SUB", "N2": "N1", "N3": "N1"}
    assert res["depth_map"] == {"SUB": 0, "N1": 1, "N2": 2, "N3": 2}
    assert res["max_depth"] == 2
    # Z_base = 10^2 * 1000 / 1000 = 100 Ohm -> 1.0 Ohm = 0.01 pu
    br_n1 = next(b for b in res["branches_oriented"] if b["to_bus"] == "N1")
    assert br_n1["from_bus"] == "SUB"
    assert br_n1["r_pu"] == pytest.approx(0.01)
    assert br_n1["x_pu"] == pytest.approx(0.005)

    # Trivial single-bus slack network
    single = vvo.validate_radial_network(
        {"buses": [{"id": "ROOT", "is_slack": True}], "branches": []}
    )
    assert single["bus_count"] == 1
    assert single["branch_count"] == 0


@pytest.mark.parametrize(
    "bad_net",
    [
        "not_a_dict",
        {"buses": [], "branches": []},
        {"buses": [{"id": ""}], "branches": []},
        {"buses": [123], "branches": []},
        {"buses": [{"id": "A", "is_slack": True}, {"id": "A"}], "branches": []},
        # Zero slack buses
        {
            "buses": [{"id": "A"}, {"id": "B"}],
            "branches": [{"from_bus": "A", "to_bus": "B", "r_pu": 0.01, "x_pu": 0.01}],
        },
        # Two slack buses
        {
            "buses": [{"id": "A", "is_slack": True}, {"id": "B", "is_slack": True}],
            "branches": [{"from_bus": "A", "to_bus": "B", "r_pu": 0.01, "x_pu": 0.01}],
        },
        # Conflicting slack_bus
        {
            "slack_bus": "A",
            "buses": [{"id": "A"}, {"id": "B", "is_slack": True}],
            "branches": [{"from_bus": "A", "to_bus": "B", "r_pu": 0.01, "x_pu": 0.01}],
        },
        # Unknown slack_bus
        {"slack_bus": "Z", "buses": [{"id": "A"}], "branches": []},
        # Conflicting base_kva and base_mva
        {
            "base_kva": 1000.0,
            "base_mva": 2.0,
            "slack_bus": "A",
            "buses": ["A"],
            "branches": [],
        },
        # Self-loop
        {
            "slack_bus": "A",
            "buses": ["A"],
            "branches": [{"from_bus": "A", "to_bus": "A", "r_pu": 0.01, "x_pu": 0.01}],
        },
        # Parallel branch / cycle
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [
                {
                    "id": "L1",
                    "from_bus": "A",
                    "to_bus": "B",
                    "r_pu": 0.01,
                    "x_pu": 0.01,
                },
                {
                    "id": "L2",
                    "from_bus": "B",
                    "to_bus": "A",
                    "r_pu": 0.01,
                    "x_pu": 0.01,
                },
            ],
        },
        # Triangle cycle (3 edges, 3 buses)
        {
            "slack_bus": "A",
            "buses": ["A", "B", "C"],
            "branches": [
                {"from_bus": "A", "to_bus": "B", "r_pu": 0.01, "x_pu": 0.01},
                {"from_bus": "B", "to_bus": "C", "r_pu": 0.01, "x_pu": 0.01},
                {"from_bus": "C", "to_bus": "A", "r_pu": 0.01, "x_pu": 0.01},
            ],
        },
        # Disconnected component (with cycle on disconnected island, same edge count N-1)
        {
            "slack_bus": "A",
            "buses": ["A", "B", "C", "D"],
            "branches": [
                {"from_bus": "B", "to_bus": "C", "r_pu": 0.01, "x_pu": 0.01},
                {"from_bus": "C", "to_bus": "D", "r_pu": 0.01, "x_pu": 0.01},
                {"from_bus": "D", "to_bus": "B", "r_pu": 0.01, "x_pu": 0.01},
            ],
        },
        # Disconnected (too few edges)
        {"slack_bus": "A", "buses": ["A", "B"], "branches": []},
        # Zero / negative R or X
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [{"from_bus": "A", "to_bus": "B", "r_pu": 0.0, "x_pu": 0.01}],
        },
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [{"from_bus": "A", "to_bus": "B", "r_pu": 0.01, "x_pu": -0.01}],
        },
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [
                {"from_bus": "A", "to_bus": "B", "r_pu": float("nan"), "x_pu": 0.01}
            ],
        },
        # Mixed pu and ohm
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [{"from_bus": "A", "to_bus": "B", "r_pu": 0.01, "x_ohm": 0.1}],
        },
        # Missing x_pu or x_ohm or both missing
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [{"from_bus": "A", "to_bus": "B", "r_pu": 0.01}],
        },
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [{"from_bus": "A", "to_bus": "B", "r_ohm": 0.5}],
        },
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [{"from_bus": "A", "to_bus": "B"}],
        },
        # Negative rating
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [
                {
                    "from_bus": "A",
                    "to_bus": "B",
                    "r_pu": 0.01,
                    "x_pu": 0.01,
                    "s_max_kva": -10.0,
                }
            ],
        },
        # Duplicate branch id
        {
            "slack_bus": "A",
            "buses": ["A", "B", "C"],
            "branches": [
                {
                    "id": "DUP",
                    "from_bus": "A",
                    "to_bus": "B",
                    "r_pu": 0.01,
                    "x_pu": 0.01,
                },
                {
                    "id": "DUP",
                    "from_bus": "B",
                    "to_bus": "C",
                    "r_pu": 0.01,
                    "x_pu": 0.01,
                },
            ],
        },
        # Invalid bus ZIP or voltage limits or bool values
        {
            "slack_bus": "A",
            "buses": [{"id": "A", "zip_p": {"z": 0.5, "i": 0.5, "p": 0.5}}],
            "branches": [],
        },
        {
            "slack_bus": "A",
            "buses": [{"id": "A", "v_min_pu": 1.05, "v_max_pu": 0.95}],
            "branches": [],
        },
        {"slack_bus": "A", "buses": [{"id": "A", "is_slack": "yes"}], "branches": []},
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [{"from_bus": "A", "to_bus": "B", "r_pu": True, "x_pu": 0.01}],
        },
        {"slack_bus": "A", "buses": ["A", "B"], "branches": "not_a_list"},
        {"slack_bus": "A", "buses": ["A", "B"], "branches": ["not_a_dict"]},
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [{"from_bus": "X", "to_bus": "B", "r_pu": 0.01, "x_pu": 0.01}],
        },
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [{"from_bus": "A", "to_bus": "X", "r_pu": 0.01, "x_pu": 0.01}],
        },
        {
            "slack_bus": "A",
            "buses": ["A", "B"],
            "branches": [
                {"id": "", "from_bus": "A", "to_bus": "B", "r_pu": 0.01, "x_pu": 0.01}
            ],
        },
    ],
)
def test_validate_radial_network_rejects_invalid_inputs(bad_net: Any) -> None:
    """Strictly reject invalid topologies, impedances, ratings, and types."""
    with pytest.raises(ValueError):
        vvo.validate_radial_network(bad_net)


# ---------------------------------------------------------------------------
# 3. ZIP load model & IEEE 1547 Volt-Var / Volt-Watt unit tests
# ---------------------------------------------------------------------------
def test_evaluate_zip_load_exact_physics_and_cvr_factors() -> None:
    """Verify exact ZIP quadratic formula and analytical/finite-diff CVR factors."""
    # Pure constant impedance (Z=1) at 0.95 pu: P = P0 * 0.9025, CVR_f = (0.9025-1)/(-0.05) = 1.95
    res_z = vvo.evaluate_zip_load(
        {
            "p0_kw": 200.0,
            "q0_kvar": 50.0,
            "v_pu": 0.95,
            "zip_p": {"z": 1.0, "i": 0.0, "p": 0.0},
        }
    )
    assert res_z["p_kw"] == pytest.approx(200.0 * 0.95 * 0.95, rel=1e-12)
    assert res_z["cvr_savings_kw"] == pytest.approx(200.0 * (1.0 - 0.9025), rel=1e-12)
    assert res_z["cvr_factor_p"] == pytest.approx(1.95, rel=1e-12)
    assert res_z["theoretical_cvr_factor_p"] == pytest.approx(2.0)

    # At nominal V == V0: CVR factor returns exact analytical limit 2*Z + I
    res_nom = vvo.evaluate_zip_load(
        {
            "p0_kw": 100.0,
            "q0_kvar": 40.0,
            "v_pu": 1.0,
            "zip_p": {"z": 0.4, "i": 0.3, "p": 0.3},
            "zip_q": {"z": 0.6, "i": 0.2, "p": 0.2},
        }
    )
    assert res_nom["p_kw"] == pytest.approx(100.0)
    assert res_nom["cvr_factor_p"] == pytest.approx(1.1)
    assert res_nom["cvr_factor_q"] == pytest.approx(1.4)

    # Zero load returns 0.0 CVR factor without division by zero
    res_zero = vvo.evaluate_zip_load({"p0_kw": 0.0, "q0_kvar": 0.0, "v_pu": 0.95})
    assert res_zero["cvr_factor_p"] == 0.0
    assert res_zero["cvr_factor_q"] == 0.0

    with pytest.raises(ValueError):
        vvo.evaluate_zip_load("bad")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        vvo.evaluate_zip_load({"p0_kw": 10.0, "v_pu": 1.0, "zip_p": "bad"})


def test_evaluate_ieee1547_inverter_regions_and_circle_limit() -> None:
    """Test all IEEE 1547 Category B Volt-Var/Volt-Watt regions and S-circle cap."""
    base = {
        "s_rated_kva": 100.0,
        "p_avail_kw": 60.0,
        "v1_pu": 0.92,
        "v2_pu": 0.98,
        "v3_pu": 1.02,
        "v4_pu": 1.08,
        "q_max_pu": 0.44,
        "volt_var_enabled": True,
        "volt_watt_enabled": True,
        "v_vw1_pu": 1.06,
        "v_vw2_pu": 1.10,
        "p_min_pu": 0.0,
    }
    # Full injection (V <= V1)
    r_fi = vvo.evaluate_ieee1547_inverter({**base, "v_pu": 0.90})
    assert r_fi["volt_var_region"] == "full_inject"
    assert r_fi["q_kvar"] == pytest.approx(44.0)

    # Droop injection midpoint (0.95)
    r_di = vvo.evaluate_ieee1547_inverter({**base, "v_pu": 0.95})
    assert r_di["volt_var_region"] == "droop_inject"
    assert r_di["q_kvar"] == pytest.approx(22.0)

    # Deadband (1.00)
    r_db = vvo.evaluate_ieee1547_inverter({**base, "v_pu": 1.00})
    assert r_db["volt_var_region"] == "deadband"
    assert r_db["q_kvar"] == pytest.approx(0.0)

    # Droop absorption + Volt-Watt curtailment active (1.075)
    r_da = vvo.evaluate_ieee1547_inverter({**base, "v_pu": 1.075, "p_avail_kw": 95.0})
    assert r_da["volt_var_region"] == "droop_absorb"
    assert r_da["volt_watt_active"] is True
    # f_vw = 1 - (1.075 - 1.06)/0.04 = 0.625 -> P = 62.5 kW, curtailed = 32.5 kW
    assert r_da["p_kw"] == pytest.approx(62.5)
    assert r_da["p_curtailed_kw"] == pytest.approx(32.5)
    assert r_da["s_apparent_kva"] <= 100.0 + 1e-12

    # Full absorption + full Volt-Watt curtailment (1.12)
    r_fa = vvo.evaluate_ieee1547_inverter({**base, "v_pu": 1.12, "p_avail_kw": 95.0})
    assert r_fa["volt_var_region"] == "full_absorb"
    assert r_fa["p_kw"] == pytest.approx(0.0)
    assert r_fa["q_kvar"] == pytest.approx(-44.0)

    # Apparent-power circle limit binding (P = 96 kW -> Q_circle = sqrt(100^2 - 96^2) = 28 kvar < 44)
    r_circ_pos = vvo.evaluate_ieee1547_inverter(
        {**base, "v_pu": 0.90, "p_avail_kw": 96.0, "volt_watt_enabled": False}
    )
    assert r_circ_pos["q_circle_limit_kvar"] == pytest.approx(28.0)
    assert r_circ_pos["q_kvar"] == pytest.approx(28.0)
    assert r_circ_pos["s_apparent_kva"] == pytest.approx(100.0)

    r_circ_neg = vvo.evaluate_ieee1547_inverter(
        {**base, "v_pu": 1.09, "p_avail_kw": 96.0, "volt_watt_enabled": False}
    )
    assert r_circ_neg["q_kvar"] == pytest.approx(-28.0)

    # Disabled / zero rating / explicit q_max_kvar
    r_zero = vvo.evaluate_ieee1547_inverter({"v_pu": 1.0, "s_rated_kva": 0.0})
    assert r_zero["volt_var_region"] == "disabled"
    assert r_zero["power_factor"] == 1.0

    r_qcap = vvo.evaluate_ieee1547_inverter(
        {"v_pu": 0.90, "s_rated_kva": 100.0, "q_max_kvar": 25.0}
    )
    assert r_qcap["q_kvar"] == pytest.approx(25.0)

    # Invalid inverter specs
    for bad in [
        "not_a_dict",
        {"v_pu": 1.0, "s_rated_kva": 100.0, "p_rated_kw": 120.0},
        {"v_pu": 1.0, "s_rated_kva": 100.0, "v1_pu": 0.98, "v2_pu": 0.95},
        {"v_pu": 1.0, "s_rated_kva": 100.0, "q_max_pu": 1.2},
        {"v_pu": 1.0, "s_rated_kva": 100.0, "v_vw1_pu": 1.10, "v_vw2_pu": 1.06},
        {"v_pu": 1.0, "s_rated_kva": 100.0, "p_min_pu": 1.5},
    ]:
        with pytest.raises(ValueError):
            vvo.evaluate_ieee1547_inverter(bad)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 4. >= 100 Randomized Radial Feeder LinDistFlow + IEEE 1547 Matrix Cross-Checks
# ---------------------------------------------------------------------------
def test_120_randomized_radial_feeders_lindistflow_matrix_and_fixed_point() -> None:
    """Verify exact matrix-algebra KVL/KCL, losses, and < 1e-10 pu residual across 120 random feeders."""
    rng = random.Random(342_001)

    for trial in range(120):
        n_buses = rng.randint(3, 16)
        # Include 25 intentionally stiff / steep-droop trials to stress Newton-Picard fallback
        stiff = trial >= 95
        r_range = (0.02, 0.06) if stiff else (0.004, 0.025)
        x_range = (0.02, 0.06) if stiff else (0.003, 0.020)
        net = _make_random_radial_feeder(
            rng, n_buses, r_range=r_range, x_range=x_range, use_ohm=(trial % 4 == 0)
        )
        base_kva = net["base_kva"]
        v_slack = rng.uniform(0.96, 1.05)

        loads: dict[str, dict[str, Any]] = {}
        inverters: dict[str, dict[str, Any]] = {}
        for i in range(1, n_buses):
            bid = f"B{i}"
            scale = base_kva / (n_buses * (1.8 if stiff else 3.0))
            loads[bid] = {
                "p0_kw": rng.uniform(0.0, scale),
                "q0_kvar": rng.uniform(-0.1 * scale, 0.4 * scale),
            }
            if rng.random() < (0.75 if stiff else 0.6):
                s_rat = rng.uniform(0.5 * scale, (3.0 if stiff else 1.8) * scale)
                v1 = rng.uniform(0.90, 0.94)
                v2 = v1 + (
                    rng.uniform(0.008, 0.02) if stiff else rng.uniform(0.03, 0.05)
                )
                v3 = v2 + rng.uniform(0.0, 0.03)
                v4 = v3 + (
                    rng.uniform(0.008, 0.02) if stiff else rng.uniform(0.03, 0.05)
                )
                inverters[bid] = {
                    "s_rated_kva": s_rat,
                    "p_avail_kw": rng.uniform(0.0, 1.05 * s_rat),
                    "volt_var_enabled": True,
                    "v1_pu": v1,
                    "v2_pu": v2,
                    "v3_pu": v3,
                    "v4_pu": v4,
                    "q_max_pu": rng.uniform(0.44, 1.0) if stiff else 0.44,
                    "volt_watt_enabled": rng.random() < 0.5,
                    "v_vw1_pu": rng.uniform(1.03, 1.06),
                    "v_vw2_pu": rng.uniform(1.08, 1.12),
                    "p_min_pu": rng.uniform(0.0, 0.2),
                }

        res = vvo.solve_radial_lindistflow_equilibrium(
            {
                "network": net,
                "v_slack_pu": v_slack,
                "loads": loads,
                "inverters": inverters,
            }
        )

        # 1. Fixed-point convergence & verified residual < 1e-10 pu
        assert res["converged"] is True, (
            f"Trial {trial} did not converge: {res['max_residual_pu']}"
        )
        assert res["max_residual_pu"] < 1e-10, (
            f"Trial {trial} residual {res['max_residual_pu']} >= 1e-10"
        )
        assert 0.0 < res["damping_alpha"] <= 1.0
        assert res["lipschitz_bound"] >= 0.0

        # 2. Independent matrix-algebra KCL / KVL verification
        topo = vvo.validate_radial_network(net)
        order = topo["topological_order"]  # index 0 is slack
        non_slack = order[1:]
        m = len(non_slack)
        idx_map = {bid: k for k, bid in enumerate(non_slack)}
        parent_map = topo["parent_map"]
        br_by_child = {b["to_bus"]: b for b in topo["branches_oriented"]}

        # Build path-incidence matrix A[i, e] = 1 iff branch e on path from slack to bus i
        a_mat = np.zeros((m, m), dtype=float)
        r_vec = np.zeros(m, dtype=float)
        x_vec = np.zeros(m, dtype=float)
        for j, bid in enumerate(non_slack):
            r_vec[j] = br_by_child[bid]["r_pu"]
            x_vec[j] = br_by_child[bid]["x_pu"]
            cur: str | None = bid
            while cur is not None and cur != topo["slack_bus"]:
                a_mat[j, idx_map[cur]] = 1.0
                cur = parent_map[cur]

        # Re-evaluate bus loads & inverters independently from converged voltages
        p_net = np.zeros(m, dtype=float)
        q_net = np.zeros(m, dtype=float)
        for j, bid in enumerate(non_slack):
            vj = res["bus_voltages_pu"][bid]
            bus_cfg = next(b for b in net["buses"] if b["id"] == bid)
            ld_cfg = loads.get(bid, {})
            ld_eval = vvo.evaluate_zip_load(
                {
                    "p0_kw": ld_cfg.get("p0_kw", 0.0),
                    "q0_kvar": ld_cfg.get("q0_kvar", 0.0),
                    "v_pu": vj,
                    "zip_p": bus_cfg["zip_p"],
                    "zip_q": bus_cfg["zip_q"],
                }
            )
            assert res["bus_loads_kw"][bid] == pytest.approx(ld_eval["p_kw"], abs=1e-10)
            assert res["bus_loads_kvar"][bid] == pytest.approx(
                ld_eval["q_kvar"], abs=1e-10
            )

            if bid in inverters:
                inv_eval = vvo.evaluate_ieee1547_inverter(
                    {**inverters[bid], "v_pu": vj}
                )
                assert res["bus_der_kw"][bid] == pytest.approx(
                    inv_eval["p_kw"], abs=1e-12
                )
                assert res["bus_der_kvar"][bid] == pytest.approx(
                    inv_eval["q_kvar"], abs=1e-12
                )
                # Circle limit strictly obeyed
                assert math.hypot(inv_eval["p_kw"], inv_eval["q_kvar"]) <= (
                    inverters[bid]["s_rated_kva"] + 1e-10
                )
                pd, qd = inv_eval["p_kw"], inv_eval["q_kvar"]
            else:
                pd, qd = 0.0, 0.0

            p_net[j] = (ld_eval["p_kw"] - pd) / base_kva
            q_net[j] = (ld_eval["q_kvar"] - qd) / base_kva

        # Exact KCL branch flows: P_br = A^T p_net, Q_br = A^T q_net
        p_br_expected = a_mat.T @ p_net
        q_br_expected = a_mat.T @ q_net

        # Exact KVL squared voltages: U = V_slack^2 * 1 - 2 R_mat p_net - 2 X_mat q_net
        r_mat = a_mat @ np.diag(r_vec) @ a_mat.T
        x_mat = a_mat @ np.diag(x_vec) @ a_mat.T
        u_expected = (v_slack * v_slack) - 2.0 * (r_mat @ p_net) - 2.0 * (x_mat @ q_net)

        u_actual = np.array([res["bus_voltages_sq_pu"][bid] for bid in non_slack])
        assert np.max(np.abs(u_actual - u_expected)) < 1e-10
        v_actual = np.array([res["bus_voltages_pu"][bid] for bid in non_slack])
        v_t_expected = np.sqrt(np.maximum(u_expected, 1e-12))
        indep_residual = float(np.max(np.abs(v_t_expected - v_actual)))
        assert indep_residual < 1e-10
        assert abs(indep_residual - res["max_residual_pu"]) < 1e-13

        # Exact branch flows and I^2 R / I^2 X sending-end losses
        flow_by_child = {bf["to_bus"]: bf for bf in res["branch_flows"]}
        loss_p_total = 0.0
        loss_q_total = 0.0
        for j, bid in enumerate(non_slack):
            bf = flow_by_child[bid]
            assert bf["p_kw"] == pytest.approx(p_br_expected[j] * base_kva, abs=1e-9)
            assert bf["q_kvar"] == pytest.approx(q_br_expected[j] * base_kva, abs=1e-9)
            p_bus = parent_map[bid]
            assert p_bus is not None
            u_send = max(res["bus_voltages_sq_pu"][p_bus], 1e-12)
            i_sq_exp = (p_br_expected[j] ** 2 + q_br_expected[j] ** 2) / u_send
            assert bf["i_sq_pu"] == pytest.approx(i_sq_exp, rel=1e-10, abs=1e-12)
            assert bf["p_loss_kw"] == pytest.approx(
                r_vec[j] * i_sq_exp * base_kva, abs=1e-9
            )
            assert bf["q_loss_kvar"] == pytest.approx(
                x_vec[j] * i_sq_exp * base_kva, abs=1e-9
            )
            loss_p_total += bf["p_loss_kw"]
            loss_q_total += bf["q_loss_kvar"]

        # Exact substation power balance
        assert res["total_loss_kw"] == pytest.approx(loss_p_total, abs=1e-9)
        assert res["total_loss_kvar"] == pytest.approx(loss_q_total, abs=1e-9)
        assert res["substation_p_kw"] == pytest.approx(
            res["total_load_kw"] - res["total_der_kw"] + res["total_loss_kw"], abs=1e-9
        )
        assert res["substation_q_kvar"] == pytest.approx(
            res["total_load_kvar"] - res["total_der_kvar"] + res["total_loss_kvar"],
            abs=1e-9,
        )


def test_equilibrium_single_bus_tap_formula_and_error_paths() -> None:
    """Cover single-bus equilibrium, tap-position v_slack derivation, and validation errors."""
    single_net = {"buses": [{"id": "S", "is_slack": True}], "branches": []}
    res = vvo.solve_radial_lindistflow_equilibrium(
        {
            "network": single_net,
            "v_primary_pu": 1.0,
            "tap_position": 2,
            "tap_step_pu": 0.01,
            "loads": {"S": {"p0_kw": 50.0, "q0_kvar": 10.0}},
            "inverters": {"S": {"s_rated_kva": 30.0, "p_avail_kw": 20.0}},
        }
    )
    assert res["converged"] is True
    assert res["v_slack_pu"] == pytest.approx(1.02)
    assert res["total_loss_kw"] == 0.0
    assert res["total_load_kw"] == pytest.approx(50.0)
    assert res["total_der_kw"] == pytest.approx(20.0)

    # Error paths
    two_bus = {
        "slack_bus": "S",
        "buses": ["S", "B1"],
        "branches": [{"from_bus": "S", "to_bus": "B1", "r_pu": 0.01, "x_pu": 0.01}],
    }
    for bad_payload in [
        "not_a_dict",
        {
            "network": two_bus,
            "v_primary_pu": 1.0,
            "tap_position": -200,
            "tap_step_pu": 0.01,
        },
        {"network": two_bus, "v_min_pu": 1.05, "v_max_pu": 0.95},
        {"network": two_bus, "en50160_v_min_pu": 1.10, "en50160_v_max_pu": 0.90},
        {"network": two_bus, "max_iterations": 0},
        {"network": two_bus, "loads": "bad"},
        {"network": two_bus, "loads": {"UNKNOWN": {"p0_kw": 10.0}}},
        {"network": two_bus, "loads": {"B1": "bad"}},
        {"network": two_bus, "inverters": "bad"},
        {"network": two_bus, "inverters": {"UNKNOWN": {"s_rated_kva": 10.0}}},
        {"network": two_bus, "inverters": {"B1": "bad"}},
    ]:
        with pytest.raises(ValueError):
            vvo.solve_radial_lindistflow_equilibrium(bad_payload)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 5. >= 50 Randomized Multi-Step Discrete OLTC DP vs SciPy MILP Cross-Checks
# ---------------------------------------------------------------------------
def test_60_randomized_oltc_dp_matches_scipy_milp_exact() -> None:
    """Cross-check exact DP optimum against independent ``scipy.optimize.milp`` (< 1e-9 EUR)."""
    rng = random.Random(342_002)

    for trial in range(60):
        n_buses = rng.randint(3, 6)
        net = _make_random_radial_feeder(
            rng, n_buses, r_range=(0.01, 0.03), x_range=(0.008, 0.025)
        )
        base_kva = net["base_kva"]

        # Cycle across all 4 DP budget regimes
        regime = trial % 4
        if regime == 0:
            # Unlimited budget
            horizon = rng.randint(6, 12)
            dt_hours = 1.0
            max_ops: int | None = None
            max_ops_day: int | None = None
            max_step = rng.choice([None, 1, 2, 3])
        elif regime == 1:
            # Horizon switching budget
            horizon = rng.randint(6, 12)
            dt_hours = 1.0
            max_ops = rng.choice([0, 2, 4, 6, 10])
            max_ops_day = None
            max_step = rng.choice([None, 1, 2, 4])
        elif regime == 2:
            # Multi-day daily switching budget (steps_per_day = 4 via dt_hours = 6.0)
            horizon = rng.choice([8, 12])
            dt_hours = 6.0
            max_ops = None
            max_ops_day = rng.choice([0, 2, 4, 6])
            max_step = rng.choice([None, 1, 2, 3])
        else:
            # Simultaneous horizon AND daily switching budgets
            horizon = 8
            dt_hours = 6.0  # 4 steps/day -> 2 full days
            max_ops_day = rng.choice([2, 3, 4])
            max_ops = rng.choice([2, 4, 5, 6])
            max_step = rng.choice([None, 1, 2])

        tap_min = -rng.randint(2, 4)
        tap_max = rng.randint(2, 4)
        tap_init = rng.randint(tap_min, tap_max)
        tap_step = rng.choice([0.00625, 0.0125])
        wear_cost = rng.choice([0.0, 0.15, 0.50, 2.0])
        v_pen = rng.choice([500.0, 5000.0, 20000.0])
        t_pen = rng.choice([0.0, 25.0])

        base_invs: dict[str, dict[str, Any]] = {}
        for i in range(1, n_buses):
            if rng.random() < 0.6:
                base_invs[f"B{i}"] = {
                    "s_rated_kva": base_kva * rng.uniform(0.15, 0.35),
                    "volt_var_enabled": True,
                    "volt_watt_enabled": rng.random() < 0.5,
                }

        timesteps: list[dict[str, Any]] = []
        for t in range(horizon):
            pv_wave = max(0.0, math.sin(math.pi * ((t % 6) / 5.0)))
            load_wave = 0.35 + 0.65 * (1.0 - pv_wave)
            step_loads: dict[str, dict[str, float]] = {}
            step_invs: dict[str, dict[str, float]] = {}
            for i in range(1, n_buses):
                bid = f"B{i}"
                step_loads[bid] = {
                    "p0_kw": base_kva * 0.12 * load_wave * rng.uniform(0.6, 1.4),
                    "q0_kvar": base_kva * 0.04 * load_wave * rng.uniform(0.5, 1.3),
                }
                if bid in base_invs:
                    step_invs[bid] = {
                        "p_avail_kw": base_invs[bid]["s_rated_kva"]
                        * pv_wave
                        * rng.uniform(0.5, 1.0)
                    }
            timesteps.append(
                {
                    "loads": step_loads,
                    "inverters": step_invs,
                    "v_primary_pu": rng.uniform(0.985, 1.015),
                    "energy_price_eur_per_kwh": rng.uniform(0.10, 0.40),
                }
            )

        res = vvo.optimize_oltc_volt_var_vvo(
            {
                "network": net,
                "inverters": base_invs,
                "timesteps": timesteps,
                "oltc": {
                    "tap_min": tap_min,
                    "tap_max": tap_max,
                    "tap_init": tap_init,
                    "tap_step_pu": tap_step,
                    "wear_cost_eur_per_step": wear_cost,
                    "max_tap_ops": max_ops,
                    "max_tap_ops_per_day": max_ops_day,
                    "max_step_per_interval": max_step,
                },
                "economics": {
                    "dt_hours": dt_hours,
                    "voltage_penalty_eur_per_pu_h": v_pen,
                    "thermal_penalty_eur_per_kva_h": t_pen,
                },
                "solver": {"include_stage_costs": True},
            }
        )

        # Verify exact DP cost against independent SciPy MILP oracle (< 1e-9 EUR)
        steps_per_day = int(round(24.0 / dt_hours))
        milp_opt = _solve_oltc_milp_oracle(
            stage_costs=res["stage_costs_eur"],
            tap_grid=res["tap_grid"],
            tap_init=tap_init,
            wear_cost=wear_cost,
            max_tap_ops=max_ops,
            max_tap_ops_per_day=max_ops_day,
            steps_per_day=steps_per_day,
            max_step_per_interval=max_step,
        )
        dp_opt = res["optimized"]["total_cost_eur"]
        assert abs(dp_opt - milp_opt) < 1e-9, (
            f"Trial {trial} (regime={regime}): DP={dp_opt:.12f} vs MILP={milp_opt:.12f}"
        )

        # Verify all discrete constraints strictly respected
        if max_ops is not None:
            assert res["total_tap_operations"] <= max_ops
        if max_ops_day is not None:
            assert res["max_daily_tap_operations"] <= max_ops_day
        if max_step is not None:
            assert all(ch <= max_step for ch in res["tap_changes"])
        assert (
            res["optimized"]["total_cost_eur"]
            <= res["baseline"]["total_cost_eur"] + 1e-12
        )
        assert res["optimized"]["all_converged"] is True
        assert res["optimized"]["max_fixed_point_residual_pu"] < 1e-10


# ---------------------------------------------------------------------------
# 6. >= 200 Baseline-Dominance & Edge-Case Fuzz Trials + Physical Scenarios
# ---------------------------------------------------------------------------
def test_220_baseline_dominance_and_edge_case_fuzz_trials() -> None:
    """Fuzz 220 randomized VVO problems verifying unconditional baseline dominance."""
    rng = random.Random(342_003)

    for trial in range(220):
        n_buses = rng.randint(2, 7)
        net = _make_random_radial_feeder(
            rng, n_buses, r_range=(0.005, 0.03), x_range=(0.004, 0.02)
        )
        base_kva = net["base_kva"]
        horizon = rng.randint(1, 8)
        tap_min = -rng.randint(0, 6)
        tap_max = rng.randint(0, 6)
        tap_init = rng.randint(tap_min, tap_max)
        max_ops = rng.choice([None, 0, 1, 3, 8])
        max_step = rng.choice([None, 0, 1, 2])
        wear = rng.choice([0.0, 0.05, 0.5, 5.0])

        timesteps: list[dict[str, Any]] = []
        for _ in range(horizon):
            step_loads: dict[str, dict[str, float]] = {}
            step_invs: dict[str, dict[str, Any]] = {}
            for i in range(1, n_buses):
                bid = f"B{i}"
                # Edge cases: zero load, heavy load, zero PV, high PV
                if trial % 15 == 0:
                    p0, q0 = 0.0, 0.0
                else:
                    p0 = base_kva * rng.uniform(0.0, 0.12)
                    q0 = base_kva * rng.uniform(-0.02, 0.05)
                step_loads[bid] = {"p0_kw": p0, "q0_kvar": q0}
                if rng.random() < 0.5:
                    s_r = base_kva * rng.uniform(0.0, 0.25)
                    step_invs[bid] = {
                        "s_rated_kva": s_r,
                        "p_avail_kw": s_r * rng.uniform(0.0, 1.0),
                        "volt_var_enabled": rng.random() < 0.8,
                        "volt_watt_enabled": rng.random() < 0.4,
                    }
            timesteps.append(
                {
                    "loads": step_loads,
                    "inverters": step_invs,
                    "v_primary_pu": rng.uniform(0.97, 1.03),
                }
            )

        res = vvo.optimize_oltc_volt_var_vvo(
            {
                "network": net,
                "timesteps": timesteps,
                "oltc": {
                    "tap_min": tap_min,
                    "tap_max": tap_max,
                    "tap_init": tap_init,
                    "tap_step_pu": 0.00625,
                    "wear_cost_eur_per_step": wear,
                    "max_tap_ops": max_ops,
                    "max_step_per_interval": max_step,
                },
                "economics": {
                    "energy_price_eur_per_kwh": rng.choice([0.0, 0.15, 0.35]),
                    "voltage_penalty_eur_per_pu_h": rng.choice([0.0, 1000.0, 10000.0]),
                },
                "solver": {"include_timeseries": (trial % 10 == 0)},
            }
        )

        assert res["optimized"]["all_converged"] is True
        assert res["optimized"]["max_fixed_point_residual_pu"] < 1e-10
        assert (
            res["optimized"]["total_cost_eur"]
            <= res["baseline"]["total_cost_eur"] + 1e-12
        )
        assert res["comparison"]["cost_savings_eur"] >= -1e-12
        if max_ops == 0 or max_step == 0 or tap_min == tap_max:
            assert res["total_tap_operations"] == 0
            assert all(k == tap_init for k in res["tap_positions"])


def test_active_feeder_midday_pv_evening_ev_mitigation_and_cvr() -> None:
    """Realistic 24h LV feeder: OLTC + IEEE 1547 eliminates EN 50160 violations & cuts losses."""
    network = {
        "base_kva": 400.0,
        "base_kv": 0.4,
        "slack_bus": "SUB",
        "default_zip_p": {"z": 0.45, "i": 0.30, "p": 0.25},
        "default_zip_q": {"z": 0.30, "i": 0.30, "p": 0.40},
        "buses": ["SUB", "N1", "N2", "N3", "N4"],
        "branches": [
            {
                "id": "B1",
                "from_bus": "SUB",
                "to_bus": "N1",
                "r_pu": 0.055,
                "x_pu": 0.030,
            },
            {
                "id": "B2",
                "from_bus": "N1",
                "to_bus": "N2",
                "r_pu": 0.055,
                "x_pu": 0.030,
            },
            {
                "id": "B3",
                "from_bus": "N2",
                "to_bus": "N3",
                "r_pu": 0.060,
                "x_pu": 0.035,
            },
            {
                "id": "B4",
                "from_bus": "N2",
                "to_bus": "N4",
                "r_pu": 0.060,
                "x_pu": 0.035,
            },
        ],
    }
    inverters = {
        "N3": {
            "s_rated_kva": 180.0,
            "volt_var_enabled": True,
            "volt_watt_enabled": True,
            "v1_pu": 0.92,
            "v2_pu": 0.98,
            "v3_pu": 1.02,
            "v4_pu": 1.08,
            "q_max_pu": 0.44,
        },
        "N4": {
            "s_rated_kva": 180.0,
            "volt_var_enabled": True,
            "volt_watt_enabled": True,
            "v1_pu": 0.92,
            "v2_pu": 0.98,
            "v3_pu": 1.02,
            "v4_pu": 1.08,
            "q_max_pu": 0.44,
        },
    }

    timesteps: list[dict[str, Any]] = []
    for h in range(24):
        # Strong midday PV peak (hours 10..15) and heavy evening EV charging (hours 18..22)
        pv_pu = max(0.0, math.sin(math.pi * (h - 6) / 12.0)) if 6 <= h <= 18 else 0.0
        ev_boost = 1.0 if 18 <= h <= 22 else 0.20
        base_p = 25.0 + 75.0 * ev_boost
        timesteps.append(
            {
                "loads": {
                    "N1": {"p0_kw": 0.6 * base_p, "q0_kvar": 0.15 * base_p},
                    "N2": {"p0_kw": 0.7 * base_p, "q0_kvar": 0.20 * base_p},
                    "N3": {"p0_kw": 1.0 * base_p, "q0_kvar": 0.25 * base_p},
                    "N4": {"p0_kw": 1.0 * base_p, "q0_kvar": 0.25 * base_p},
                },
                "inverters": {
                    "N3": {"p_avail_kw": 165.0 * pv_pu},
                    "N4": {"p_avail_kw": 165.0 * pv_pu},
                },
            }
        )

    res = vvo.optimize_oltc_volt_var_vvo(
        {
            "network": network,
            "inverters": inverters,
            "timesteps": timesteps,
            "oltc": {
                "tap_min": -8,
                "tap_max": 8,
                "tap_init": 0,
                "tap_step_pu": 0.0125,
                "wear_cost_eur_per_step": 0.25,
                "max_tap_ops_per_day": 16,
            },
            "economics": {
                "dt_hours": 1.0,
                "energy_price_eur_per_kwh": 0.22,
                "voltage_penalty_eur_per_pu_h": 8000.0,
            },
            "limits": {
                "v_min_pu": 0.95,
                "v_max_pu": 1.05,
                "en50160_v_min_pu": 0.90,
                "en50160_v_max_pu": 1.10,
            },
        }
    )

    assert res["optimized"]["all_converged"] is True
    assert res["optimized"]["max_fixed_point_residual_pu"] < 1e-10
    # Passive baseline experiences severe EN 50160 & ±5% voltage violations
    assert res["passive_baseline"]["total_voltage_violation_pu_h"] > 0.0
    assert res["passive_baseline"]["en50160_violation_steps"] > 0
    # Optimized VVO drastically reduces violations and total cost vs both baselines
    assert res["optimized"]["total_cost_eur"] < res["baseline"]["total_cost_eur"]
    assert (
        res["optimized"]["total_cost_eur"] < res["passive_baseline"]["total_cost_eur"]
    )
    assert res["optimized"]["en50160_violation_steps"] == 0
    assert (
        res["optimized"]["total_voltage_violation_pu_h"]
        < res["passive_baseline"]["total_voltage_violation_pu_h"]
    )
    # OLTC taps down at midday PV peak (h=12) and taps up at evening EV peak (h=20)
    assert res["tap_positions"][12] < 0
    assert res["tap_positions"][20] > 0
    assert res["total_tap_operations"] <= 16
    assert len(res["timeseries"]) == 24


def test_cvr_conservation_voltage_reduction_energy_savings() -> None:
    """Verify OLTC lowers voltage inside ±5% band to harvest ZIP CVR energy savings."""
    network = {
        "base_kva": 1000.0,
        "slack_bus": "S",
        "default_zip_p": {"z": 0.6, "i": 0.3, "p": 0.1},  # high CVR_f ~ 1.5
        "buses": ["S", "B1", "B2"],
        "branches": [
            {"from_bus": "S", "to_bus": "B1", "r_pu": 0.008, "x_pu": 0.005},
            {"from_bus": "B1", "to_bus": "B2", "r_pu": 0.008, "x_pu": 0.005},
        ],
    }
    timesteps = [
        {
            "loads": {
                "B1": {"p0_kw": 120.0, "q0_kvar": 20.0},
                "B2": {"p0_kw": 120.0, "q0_kvar": 20.0},
            }
        }
        for _ in range(6)
    ]
    res = vvo.optimize_oltc_volt_var_vvo(
        {
            "network": network,
            "timesteps": timesteps,
            "oltc": {
                "tap_min": -8,
                "tap_max": 8,
                "tap_init": 0,
                "tap_step_pu": 0.00625,
                "wear_cost_eur_per_step": 0.05,
            },
            "economics": {
                "energy_price_eur_per_kwh": 0.25,
                "voltage_penalty_eur_per_pu_h": 10000.0,
            },
            "limits": {"v_min_pu": 0.95, "v_max_pu": 1.05},
        }
    )
    assert all(k < 0 for k in res["tap_positions"])
    assert res["comparison"]["cvr_savings_vs_baseline_kwh"] > 0.0
    assert res["comparison"]["cvr_peak_shaving_kw"] > 0.0
    assert res["comparison"]["cvr_factor_vs_baseline"] == pytest.approx(1.47, abs=0.05)
    assert res["optimized"]["total_voltage_violation_pu_h"] == pytest.approx(0.0)


def test_optimize_vvo_input_validation_errors() -> None:
    """Exercise all input validation branches of ``optimize_oltc_volt_var_vvo``."""
    net = {
        "slack_bus": "S",
        "buses": ["S", "B1"],
        "branches": [{"from_bus": "S", "to_bus": "B1", "r_pu": 0.01, "x_pu": 0.01}],
    }
    step = [{"loads": {"B1": {"p0_kw": 50.0}}}]

    bad_payloads: list[Any] = [
        "not_a_dict",
        {"network": net, "timesteps": []},
        {"network": net, "timesteps": ["bad_step"]},
        {"network": net, "timesteps": step, "oltc": "bad"},
        {"network": net, "timesteps": step, "oltc": {"tap_min": 4, "tap_max": -4}},
        {
            "network": net,
            "timesteps": step,
            "oltc": {"tap_min": -2, "tap_max": 2, "tap_init": 5},
        },
        {
            "network": net,
            "timesteps": step,
            "oltc": {"tap_min": -200, "tap_max": 0, "tap_step_pu": 0.01},
        },
        {"network": net, "timesteps": step, "oltc": {"max_tap_ops": -1}},
        {
            "network": net,
            "timesteps": step,
            "oltc": {"max_tap_ops_per_day": 5},
            "economics": {"dt_hours": 7.0},
        },
        {"network": net, "timesteps": step, "economics": "bad"},
        {"network": net, "timesteps": step, "limits": "bad"},
        {
            "network": net,
            "timesteps": step,
            "limits": {"v_min_pu": 1.05, "v_max_pu": 0.95},
        },
        {
            "network": net,
            "timesteps": step,
            "limits": {"en50160_v_min_pu": 1.1, "en50160_v_max_pu": 0.9},
        },
        {"network": net, "timesteps": step, "solver": "bad"},
        {"network": net, "timesteps": step, "solver": {"max_iterations": 0}},
        {"network": net, "timesteps": step, "inverters": "bad"},
        {
            "network": net,
            "timesteps": step,
            "inverters": {"UNKNOWN": {"s_rated_kva": 10.0}},
        },
        {"network": net, "timesteps": step, "inverters": {"B1": "bad"}},
    ]
    for bad in bad_payloads:
        with pytest.raises(ValueError):
            vvo.optimize_oltc_volt_var_vvo(bad)


# ---------------------------------------------------------------------------
# 7. 8,760-hour Annual Stability Run (zero wall-clock timing assertions)
# ---------------------------------------------------------------------------
def test_8760h_annual_stability_run() -> None:
    """Run a full 8,760-hour annual active feeder VVO with daily OLTC switching budget."""
    network = {
        "base_kva": 630.0,
        "base_kv": 0.4,
        "slack_bus": "SUB",
        "default_zip_p": {"z": 0.40, "i": 0.30, "p": 0.30},
        "default_zip_q": {"z": 0.25, "i": 0.25, "p": 0.50},
        "buses": ["SUB", "B1", "B2", "B3", "B4", "B5"],
        "branches": [
            {
                "id": "L1",
                "from_bus": "SUB",
                "to_bus": "B1",
                "r_pu": 0.018,
                "x_pu": 0.010,
                "s_max_kva": 630.0,
            },
            {
                "id": "L2",
                "from_bus": "B1",
                "to_bus": "B2",
                "r_pu": 0.020,
                "x_pu": 0.012,
                "s_max_kva": 400.0,
            },
            {
                "id": "L3",
                "from_bus": "B2",
                "to_bus": "B3",
                "r_pu": 0.022,
                "x_pu": 0.014,
                "s_max_kva": 250.0,
            },
            {
                "id": "L4",
                "from_bus": "B1",
                "to_bus": "B4",
                "r_pu": 0.020,
                "x_pu": 0.012,
                "s_max_kva": 350.0,
            },
            {
                "id": "L5",
                "from_bus": "B4",
                "to_bus": "B5",
                "r_pu": 0.024,
                "x_pu": 0.014,
                "s_max_kva": 250.0,
            },
        ],
    }
    base_inverters = {
        "B3": {
            "s_rated_kva": 180.0,
            "volt_var_enabled": True,
            "volt_watt_enabled": True,
        },
        "B5": {
            "s_rated_kva": 180.0,
            "volt_var_enabled": True,
            "volt_watt_enabled": True,
        },
    }

    timesteps: list[dict[str, Any]] = []
    for h in range(8760):
        day = h // 24
        hour = h % 24
        # Seasonal solar envelope (summer peak around day 172) and winter load envelope
        season = 0.5 * (1.0 - math.cos(2.0 * math.pi * day / 365.0))
        solar_day = (
            max(0.0, math.sin(math.pi * (hour - 6) / 12.0)) if 6 <= hour <= 18 else 0.0
        )
        pv_kw = 175.0 * solar_day * (0.25 + 0.75 * season)
        evening_ev = 1.0 if 18 <= hour <= 22 else 0.25
        load_kw = (25.0 + 60.0 * evening_ev) * (1.15 - 0.30 * season)
        price = 0.14 if 11 <= hour <= 15 else (0.30 if 18 <= hour <= 21 else 0.20)
        timesteps.append(
            {
                "loads": {
                    "B1": {"p0_kw": 0.5 * load_kw, "q0_kvar": 0.12 * load_kw},
                    "B2": {"p0_kw": 0.7 * load_kw, "q0_kvar": 0.16 * load_kw},
                    "B3": {"p0_kw": 0.9 * load_kw, "q0_kvar": 0.22 * load_kw},
                    "B4": {"p0_kw": 0.7 * load_kw, "q0_kvar": 0.16 * load_kw},
                    "B5": {"p0_kw": 0.9 * load_kw, "q0_kvar": 0.22 * load_kw},
                },
                "inverters": {
                    "B3": {"p_avail_kw": pv_kw},
                    "B5": {"p_avail_kw": pv_kw},
                },
                "energy_price_eur_per_kwh": price,
            }
        )

    res = vvo.optimize_oltc_volt_var_vvo(
        {
            "network": network,
            "inverters": base_inverters,
            "timesteps": timesteps,
            "oltc": {
                "tap_min": -6,
                "tap_max": 6,
                "tap_init": 0,
                "tap_step_pu": 0.0125,
                "wear_cost_eur_per_step": 0.25,
                "max_tap_ops_per_day": 12,
                "max_step_per_interval": 3,
            },
            "economics": {
                "dt_hours": 1.0,
                "voltage_penalty_eur_per_pu_h": 5000.0,
            },
            "solver": {"include_timeseries": False},
        }
    )

    assert res["horizon_steps"] == 8760
    assert len(res["tap_positions"]) == 8760
    assert res["optimized"]["all_converged"] is True
    assert res["optimized"]["max_fixed_point_residual_pu"] < 1e-10
    assert res["max_daily_tap_operations"] <= 12
    assert all(ch <= 3 for ch in res["tap_changes"])
    assert math.isfinite(res["optimized"]["total_cost_eur"])
    assert (
        res["optimized"]["total_cost_eur"] <= res["baseline"]["total_cost_eur"] + 1e-9
    )
    assert (
        res["optimized"]["total_cost_eur"] < res["passive_baseline"]["total_cost_eur"]
    )
    assert (
        res["optimized"]["en50160_violation_steps"]
        <= res["passive_baseline"]["en50160_violation_steps"]
    )
    assert res["timeseries"] == []


# ---------------------------------------------------------------------------
# 8. Regression tests: negative spot prices & stiff-feeder self-consistency
# ---------------------------------------------------------------------------
def test_negative_spot_prices_dp_milp_parity_and_dominance() -> None:
    """Support negative EU spot prices across defaults/steps with exact DP-MILP parity."""
    network = {
        "base_kva": 1000.0,
        "slack_bus": "S",
        "default_zip_p": {"z": 0.5, "i": 0.3, "p": 0.2},
        "default_zip_q": {"z": 0.3, "i": 0.3, "p": 0.4},
        "buses": ["S", "B1", "B2"],
        "branches": [
            {"id": "L1", "from_bus": "S", "to_bus": "B1", "r_pu": 0.012, "x_pu": 0.008},
            {
                "id": "L2",
                "from_bus": "B1",
                "to_bus": "B2",
                "r_pu": 0.012,
                "x_pu": 0.008,
            },
        ],
    }

    # Explicit negative spot price (-0.10 EUR/kWh) as economics default & per-step overrides
    timesteps_neg = [
        {
            "loads": {
                "B1": {"p0_kw": 120.0, "q0_kvar": 25.0},
                "B2": {"p0_kw": 120.0, "q0_kvar": 25.0},
            },
            "energy_price_eur_per_kwh": -0.10,
        },
        {
            "loads": {
                "B1": {"p0_kw": 110.0, "q0_kvar": 20.0},
                "B2": {"p0_kw": 110.0, "q0_kvar": 20.0},
            },
            "loss_price_eur_per_kwh": -0.08,
            "cvr_price_eur_per_kwh": -0.12,
            "curtailment_price_eur_per_kwh": -0.05,
        },
        {
            "loads": {
                "B1": {"p0_kw": 100.0, "q0_kvar": 20.0},
                "B2": {"p0_kw": 100.0, "q0_kvar": 20.0},
            },
        },
    ]
    res = vvo.optimize_oltc_volt_var_vvo(
        {
            "network": network,
            "timesteps": timesteps_neg,
            "oltc": {
                "tap_min": -6,
                "tap_max": 6,
                "tap_init": 0,
                "tap_step_pu": 0.00625,
                "wear_cost_eur_per_step": 0.05,
                "max_tap_ops": 10,
            },
            "economics": {
                "energy_price_eur_per_kwh": -0.10,
                "loss_price_eur_per_kwh": -0.10,
                "cvr_price_eur_per_kwh": -0.10,
                "curtailment_price_eur_per_kwh": -0.05,
                "voltage_penalty_eur_per_pu_h": 5000.0,
            },
            "solver": {"include_stage_costs": True},
        }
    )
    assert res["baseline"]["total_cost_eur"] < 0.0
    assert (
        res["optimized"]["total_cost_eur"] <= res["baseline"]["total_cost_eur"] + 1e-12
    )
    assert res["comparison"]["cost_savings_eur"] >= -1e-12
    assert math.isfinite(res["comparison"]["cost_savings_pct"])
    assert res["comparison"]["cost_savings_pct"] >= 0.0
    # Under negative spot prices with ZIP loads, OLTC taps UP within limits to absorb surplus
    assert all(k > 0 for k in res["tap_positions"])

    milp_exact = _solve_oltc_milp_oracle(
        stage_costs=res["stage_costs_eur"],
        tap_grid=res["tap_grid"],
        tap_init=0,
        wear_cost=0.05,
        max_tap_ops=10,
        max_tap_ops_per_day=None,
        steps_per_day=24,
        max_step_per_interval=None,
    )
    assert abs(res["optimized"]["total_cost_eur"] - milp_exact) < 1e-9

    # Wear cost and voltage violation penalty remain strictly non-negative
    with pytest.raises(ValueError):
        vvo.optimize_oltc_volt_var_vvo(
            {
                "network": network,
                "timesteps": timesteps_neg[:1],
                "oltc": {"wear_cost_eur_per_step": -0.1},
            }
        )
    with pytest.raises(ValueError):
        vvo.optimize_oltc_volt_var_vvo(
            {
                "network": network,
                "timesteps": timesteps_neg[:1],
                "economics": {"voltage_penalty_eur_per_pu_h": -1.0},
            }
        )

    # 10 randomized negative & mixed-sign spot price DP vs SciPy MILP cross-checks
    rng = random.Random(342_999)
    for _ in range(10):
        n_buses = rng.randint(3, 5)
        net = _make_random_radial_feeder(rng, n_buses)
        base_kva = net["base_kva"]
        horizon = rng.randint(6, 10)
        tap_min, tap_max = -4, 4
        tap_init = rng.randint(tap_min, tap_max)
        wear = rng.choice([0.0, 0.2, 1.0])
        max_ops = rng.choice([None, 4, 8])
        max_step = rng.choice([None, 2])
        steps = [
            {
                "loads": {
                    f"B{i}": {
                        "p0_kw": base_kva * rng.uniform(0.05, 0.15),
                        "q0_kvar": base_kva * rng.uniform(0.01, 0.04),
                    }
                    for i in range(1, n_buses)
                },
                "energy_price_eur_per_kwh": rng.uniform(-0.25, 0.25),
            }
            for _ in range(horizon)
        ]
        r_neg = vvo.optimize_oltc_volt_var_vvo(
            {
                "network": net,
                "timesteps": steps,
                "oltc": {
                    "tap_min": tap_min,
                    "tap_max": tap_max,
                    "tap_init": tap_init,
                    "wear_cost_eur_per_step": wear,
                    "max_tap_ops": max_ops,
                    "max_step_per_interval": max_step,
                },
                "solver": {"include_stage_costs": True},
            }
        )
        m_val = _solve_oltc_milp_oracle(
            stage_costs=r_neg["stage_costs_eur"],
            tap_grid=r_neg["tap_grid"],
            tap_init=tap_init,
            wear_cost=wear,
            max_tap_ops=max_ops,
            max_tap_ops_per_day=None,
            steps_per_day=24,
            max_step_per_interval=max_step,
        )
        assert abs(r_neg["optimized"]["total_cost_eur"] - m_val) < 1e-9
        assert (
            r_neg["optimized"]["total_cost_eur"]
            <= r_neg["baseline"]["total_cost_eur"] + 1e-12
        )
        assert math.isfinite(r_neg["comparison"]["cost_savings_pct"])


def test_stiff_feeder_fixed_point_self_consistency_reproducers() -> None:
    """Verify exact ||T(v_ret) - v_ret||_inf == max_residual_pu < tol_pu on stiff feeders."""

    def _assert_independent_fixed_point(
        network: dict[str, Any],
        v_slack_pu: float,
        loads: dict[str, dict[str, Any]],
        inverters: dict[str, dict[str, Any]],
        tol_pu: float,
    ) -> None:
        res = vvo.solve_radial_lindistflow_equilibrium(
            {
                "network": network,
                "v_slack_pu": v_slack_pu,
                "loads": loads,
                "inverters": inverters,
                "tol_pu": tol_pu,
            }
        )
        assert res["converged"] is True
        assert res["lipschitz_bound"] > 1.0
        assert res["max_residual_pu"] < tol_pu
        assert res["max_residual_pu"] < 1e-10

        topo = vvo.validate_radial_network(network)
        base_kva = topo["base_kva"]
        non_slack = topo["topological_order"][1:]
        m = len(non_slack)
        idx_map = {bid: k for k, bid in enumerate(non_slack)}
        parent_map = topo["parent_map"]
        br_by_child = {b["to_bus"]: b for b in topo["branches_oriented"]}

        a_mat = np.zeros((m, m), dtype=float)
        r_vec = np.zeros(m, dtype=float)
        x_vec = np.zeros(m, dtype=float)
        for j, bid in enumerate(non_slack):
            r_vec[j] = br_by_child[bid]["r_pu"]
            x_vec[j] = br_by_child[bid]["x_pu"]
            cur: str | None = bid
            while cur is not None and cur != topo["slack_bus"]:
                a_mat[j, idx_map[cur]] = 1.0
                cur = parent_map[cur]

        v_ret = np.array([res["bus_voltages_pu"][bid] for bid in non_slack])
        p_net = np.zeros(m, dtype=float)
        q_net = np.zeros(m, dtype=float)
        for j, bid in enumerate(non_slack):
            vj = float(v_ret[j])
            ld_cfg = loads.get(bid, {})
            ld_eval = vvo.evaluate_zip_load(
                {
                    "p0_kw": ld_cfg.get("p0_kw", 0.0),
                    "q0_kvar": ld_cfg.get("q0_kvar", 0.0),
                    "v_pu": vj,
                }
            )
            assert abs(ld_eval["p_kw"] - res["bus_loads_kw"][bid]) < 1e-12
            if bid in inverters:
                inv_eval = vvo.evaluate_ieee1547_inverter(
                    {**inverters[bid], "v_pu": vj}
                )
                assert abs(inv_eval["q_kvar"] - res["bus_der_kvar"][bid]) < 1e-12
                assert abs(inv_eval["p_kw"] - res["bus_der_kw"][bid]) < 1e-12
                pd, qd = inv_eval["p_kw"], inv_eval["q_kvar"]
            else:
                pd, qd = 0.0, 0.0
            p_net[j] = (ld_eval["p_kw"] - pd) / base_kva
            q_net[j] = (ld_eval["q_kvar"] - qd) / base_kva

        r_mat = a_mat @ np.diag(r_vec) @ a_mat.T
        x_mat = a_mat @ np.diag(x_vec) @ a_mat.T
        u_eval = (
            (v_slack_pu * v_slack_pu) - 2.0 * (r_mat @ p_net) - 2.0 * (x_mat @ q_net)
        )
        v_t_ret = np.sqrt(np.maximum(u_eval, 1e-12))
        indep_residual = float(np.max(np.abs(v_t_ret - v_ret)))

        assert indep_residual < tol_pu
        assert indep_residual < 1e-10
        assert abs(indep_residual - res["max_residual_pu"]) < 1e-14

    # Reproducer A: 2-bus stiff feeder (tol=1e-10)
    net_2 = {
        "base_kva": 1000.0,
        "slack_bus": "B0",
        "buses": ["B0", "B1"],
        "branches": [
            {"id": "L1", "from_bus": "B0", "to_bus": "B1", "r_pu": 0.05, "x_pu": 0.20}
        ],
    }
    inv_2 = {
        "B1": {
            "s_rated_kva": 2000.0,
            "p_avail_kw": 500.0,
            "volt_var_enabled": True,
            "v1_pu": 0.97,
            "v2_pu": 0.98,
            "v3_pu": 1.02,
            "v4_pu": 1.03,
            "q_max_pu": 0.8,
        }
    }
    _assert_independent_fixed_point(net_2, 1.04, {}, inv_2, tol_pu=1e-10)

    # Reproducer B: 10-bus stiff chain feeder (default tol=1e-12)
    net_10 = {
        "base_kva": 1000.0,
        "slack_bus": "B0",
        "buses": [f"B{i}" for i in range(10)],
        "branches": [
            {
                "id": f"L{i}",
                "from_bus": f"B{i - 1}",
                "to_bus": f"B{i}",
                "r_pu": 0.015,
                "x_pu": 0.030,
            }
            for i in range(1, 10)
        ],
    }
    loads_10 = {f"B{i}": {"p0_kw": 20.0, "q0_kvar": 5.0} for i in range(1, 10)}
    invs_10 = {
        f"B{i}": {
            "s_rated_kva": 300.0,
            "p_avail_kw": 200.0,
            "volt_var_enabled": True,
            "v1_pu": 0.96,
            "v2_pu": 0.98,
            "v3_pu": 1.02,
            "v4_pu": 1.04,
            "q_max_pu": 0.6,
            "volt_watt_enabled": True,
            "v_vw1_pu": 1.05,
            "v_vw2_pu": 1.08,
        }
        for i in range(1, 10)
    }
    _assert_independent_fixed_point(net_10, 1.03, loads_10, invs_10, tol_pu=1e-12)
