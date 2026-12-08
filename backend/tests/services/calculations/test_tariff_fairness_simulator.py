"""Comprehensive unit, property, LP cross-check, and fuzz tests for tariff_fairness_simulator."""

from __future__ import annotations

import ast
import copy
import itertools
import math
import random
import sys
from pathlib import Path
from typing import Any

import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import tariff_fairness_simulator as tfs
from app.services.calculations.tariff_fairness_simulator import (
    _solve_lp_revised_simplex,
    compute_distributional_fairness,
    evaluate_core_stability,
    simulate_network_tariff,
    simulate_tariff_fairness_comparison,
    solve_cooperative_cost_allocation,
)


# ---------------------------------------------------------------------------
# Helpers for independent reference verification (brute force & SciPy HiGHS)
# ---------------------------------------------------------------------------
def _brute_force_shapley(n: int, costs: list[float]) -> list[float]:
    """Compute exact Shapley values by averaging marginal contributions over all N! permutations."""
    totals = [0.0] * n
    count = 0
    for perm in itertools.permutations(range(n)):
        mask = 0
        for player in perm:
            next_mask = mask | (1 << player)
            totals[player] += costs[next_mask] - costs[mask]
            mask = next_mask
        count += 1
    return [t / count for t in totals]


def _scipy_least_core(n: int, costs: list[float]) -> tuple[float, list[float]]:
    """Solve exact Least-Core LP using scipy.optimize.linprog(method='highs').

    Variables: [x_0, ..., x_{n-1}, epsilon], all unbounded (-inf, +inf).
    Minimize: epsilon
    s.t. sum_i x_i = c(N)
         sum_{i in S} x_i - epsilon <= c(S) for all proper non-empty S.
    """
    full_mask = (1 << n) - 1
    c_obj = [0.0] * n + [1.0]
    a_eq = [[1.0] * n + [0.0]]
    b_eq = [costs[full_mask]]

    a_ub: list[list[float]] = []
    b_ub: list[float] = []
    for mask in range(1, full_mask):
        row = [1.0 if (mask >> i) & 1 else 0.0 for i in range(n)] + [-1.0]
        a_ub.append(row)
        b_ub.append(costs[mask])

    bounds = [(None, None)] * (n + 1)
    res = linprog(
        c=c_obj,
        A_ub=a_ub,
        b_ub=b_ub,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
    )
    assert res.success, f"SciPy HiGHS failed: {res.message}"
    return float(res.x[n]), [float(v) for v in res.x[:n]]


def _sorted_excess_vector(
    n: int, costs: list[float], alloc: list[float]
) -> list[float]:
    """Return all proper non-empty coalition excesses sorted descending (for nucleolus check)."""
    full_mask = (1 << n) - 1
    excesses: list[float] = []
    for mask in range(1, full_mask):
        s_alloc = math.fsum(alloc[i] for i in range(n) if (mask >> i) & 1)
        excesses.append(s_alloc - costs[mask])
    excesses.sort(reverse=True)
    return excesses


def _make_sample_community() -> list[dict[str, Any]]:
    """Construct a realistic 4-customer EU energy community (2 prosumers, 2 non-prosumers)."""
    # 6 representative intervals: night, morning, solar noon x2, evening peak x2
    return [
        {
            "customer_id": "prosumer_pv_1",
            "is_prosumer": True,
            "load_kw": [1.0, 2.0, 2.5, 2.5, 5.0, 4.0],
            "pv_generation_kw": [0.0, 1.5, 6.0, 5.5, 0.2, 0.0],
            "bess_net_kw": [0.0, 0.0, 1.0, 0.5, -1.0, -0.5],
            "price_elasticity": 0.6,
            "marginal_cost_eur_per_kwh": 0.02,
            "annual_income_eur": 75000.0,
        },
        {
            "customer_id": "prosumer_pv_2",
            "is_prosumer": True,
            "load_kw": [0.8, 1.5, 2.0, 2.0, 4.5, 3.5],
            "pv_generation_kw": [0.0, 1.0, 5.0, 4.5, 0.0, 0.0],
            "price_elasticity": 0.5,
            "marginal_cost_eur_per_kwh": 0.02,
            "annual_income_eur": 62000.0,
        },
        {
            "customer_id": "non_prosumer_1",
            "is_prosumer": False,
            "load_kw": [1.2, 2.2, 2.0, 1.8, 3.5, 3.0],
            "price_elasticity": 0.25,
            "marginal_cost_eur_per_kwh": 0.02,
            "annual_income_eur": 32000.0,
        },
        {
            "customer_id": "non_prosumer_2",
            "is_prosumer": False,
            "load_kw": [1.5, 2.5, 2.5, 2.2, 4.0, 3.2],
            "price_elasticity": 0.2,
            "marginal_cost_eur_per_kwh": 0.02,
            "annual_income_eur": 24000.0,
        },
    ]


# ---------------------------------------------------------------------------
# 1. AST Purity, Stdlib-Only, Zero bare sum(), and Immutability Tests
# ---------------------------------------------------------------------------
def test_module_is_stdlib_only_and_uses_zero_bare_sum() -> None:
    """Verify tariff_fairness_simulator imports only stdlib and never calls bare sum()."""
    mod_path = Path(tfs.__file__)
    source = mod_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(mod_path))

    allowed_roots = set(sys.stdlib_module_names) | {"__future__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root in allowed_roots, f"Non-stdlib import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports not allowed in pure stdlib module"
            assert node.module is not None
            root = node.module.split(".")[0]
            assert root in allowed_roots, f"Non-stdlib import-from: {node.module}"
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "sum", (
                    f"Bare sum() call forbidden at line {node.lineno}; use math.fsum"
                )


def test_public_functions_never_mutate_caller_payloads() -> None:
    """Verify deep immutability of caller dicts/lists across every public API."""
    customers = _make_sample_community()
    tariff_payload: dict[str, Any] = {
        "customers": customers,
        "dso_revenue_requirement_eur": 2500.0,
        "tariff_type": "ramsey",
    }
    tariff_before = copy.deepcopy(tariff_payload)
    simulate_network_tariff(tariff_payload)
    assert tariff_payload == tariff_before

    comp_payload: dict[str, Any] = {
        "customers": customers,
        "dso_revenue_requirement_eur": 2500.0,
        "include_cooperative_allocation": True,
    }
    comp_before = copy.deepcopy(comp_payload)
    simulate_tariff_fairness_comparison(comp_payload)
    assert comp_payload == comp_before

    fair_payload: dict[str, Any] = {
        "bills_eur": [100.0, 200.0, 300.0],
        "incomes_eur": [20000.0, 40000.0, 60000.0],
        "benchmark_bills_eur": [150.0, 200.0, 250.0],
        "is_prosumer_flags": [True, False, False],
    }
    fair_before = copy.deepcopy(fair_payload)
    compute_distributional_fairness(fair_payload)
    assert fair_payload == fair_before

    coop_payload: dict[str, Any] = {
        "player_ids": ["A", "B", "C"],
        "characteristic_costs": {
            0: 0.0,
            1: 10.0,
            2: 12.0,
            4: 15.0,
            3: 18.0,
            5: 20.0,
            6: 22.0,
            7: 25.0,
        },
    }
    coop_before = copy.deepcopy(coop_payload)
    solve_cooperative_cost_allocation(coop_payload)
    assert coop_payload == coop_before

    core_payload: dict[str, Any] = {
        "player_ids": ["A", "B", "C"],
        "characteristic_costs": coop_payload["characteristic_costs"],
        "allocation": {"A": 7.0, "B": 8.0, "C": 10.0},
    }
    core_before = copy.deepcopy(core_payload)
    evaluate_core_stability(core_payload)
    assert core_payload == core_before


# ---------------------------------------------------------------------------
# 2. Pillar 1: Network Tariff Simulator & Cross-Subsidy Tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "tariff_type",
    [
        "volumetric_net",
        "volumetric_gross",
        "non_coincident_capacity",
        "coincident_peak_capacity",
        "two_part",
        "ramsey",
    ],
)
def test_all_six_tariffs_exact_revenue_adequacy(tariff_type: str) -> None:
    """Every tariff structure must recover R_DSO to within < 1e-9 EUR."""
    r_dso = 4321.987654
    res = simulate_network_tariff(
        {
            "customers": _make_sample_community(),
            "dso_revenue_requirement_eur": r_dso,
            "tariff_type": tariff_type,
            "coincident_peak_top_k": 2,
            "dt_hours": 0.5,
        }
    )
    assert res["revenue_adequate"] is True
    assert res["revenue_residual_eur"] < 1e-9
    assert abs(math.fsum(res["bills_by_customer_id"].values()) - r_dso) < 1e-9
    assert all(b >= 0.0 for b in res["bills_by_customer_id"].values())


def test_volumetric_net_cross_subsidizes_pv_prosumers_vs_coincident_peak() -> None:
    """Pure volumetric net-import shifts fixed grid costs from PV prosumers to non-prosumers."""
    comp = simulate_tariff_fairness_comparison(
        {
            "customers": _make_sample_community(),
            "dso_revenue_requirement_eur": 1000.0,
            "benchmark_tariff": "coincident_peak_capacity",
            "coincident_peak_top_k": 2,
        }
    )
    assert comp["all_revenue_adequate"] is True

    vol_net_cs = comp["tariffs"]["volumetric_net"]["cross_subsidy"]
    cp_cs = comp["tariffs"]["coincident_peak_capacity"]["cross_subsidy"]

    # Benchmark compared against itself has zero cross-subsidy
    assert abs(cp_cs["cross_subsidy_to_prosumers_eur"]) < 1e-12
    # Volumetric net gives PV prosumers lower bills than their evening-peak cost share
    assert vol_net_cs["cross_subsidy_to_prosumers_eur"] > 0.0
    assert (
        abs(
            vol_net_cs["cross_subsidy_to_prosumers_eur"]
            - vol_net_cs["non_prosumer_excess_burden_eur"]
        )
        < 1e-9
    )
    assert vol_net_cs["non_prosumer_bill_shift_pct"] > 0.0
    assert vol_net_cs["prosumer_bill_shift_pct"] < 0.0


def test_two_part_tariff_fixed_charge_override_and_all_residual_bases() -> None:
    """Verify two_part with explicit fixed_charge_per_customer_eur across residual bases."""
    customers = _make_sample_community()
    for basis in (
        "volumetric_net",
        "volumetric_gross",
        "non_coincident_capacity",
        "coincident_peak_capacity",
    ):
        res = simulate_network_tariff(
            {
                "customers": customers,
                "dso_revenue_requirement_eur": 1200.0,
                "tariff_type": "two_part",
                "fixed_charge_per_customer_eur": 100.0,
                "two_part_residual_basis": basis,
            }
        )
        assert res["revenue_adequate"] is True
        assert res["revenue_residual_eur"] < 1e-9
        assert res["fixed_charge_per_customer_eur"] == pytest.approx(100.0)
        assert all(b >= 100.0 - 1e-9 for b in res["bills_by_customer_id"].values())


def test_ramsey_harberger_and_lerner_modes_exact_kkt_and_dwl_dominance() -> None:
    """Verify Ramsey KKT optimality, bisection agreement, and DWL <= uniform volumetric DWL."""
    customers = _make_sample_community()

    # 1. Harberger mode (R_DSO >= mc_revenue): closed-form KKT matches safeguarded bisection
    res_h = simulate_network_tariff(
        {
            "customers": customers,
            "dso_revenue_requirement_eur": 500.0,
            "tariff_type": "ramsey",
            "ramsey_mode": "harberger",
        }
    )
    rd_h = res_h["ramsey_details"]
    assert res_h["revenue_adequate"] is True
    assert rd_h["kkt_residual"] < 1e-11
    assert rd_h["bisection_lambda_diff"] < 1e-10
    assert res_h["deadweight_loss_eur"] < rd_h["uniform_volumetric_dwl_eur"]
    assert rd_h["dwl_reduction_pct"] > 0.0

    # Inverse-elasticity check: lower elasticity pays higher markup (p_i - c_i)
    prices_h = rd_h["unit_prices_eur_per_kwh"]
    assert (
        prices_h["non_prosumer_2"]
        > prices_h["non_prosumer_1"]
        > prices_h["prosumer_pv_1"]
    )

    # 2. Harberger mode when R_DSO < total marginal cost revenue (active p_i >= 0 KKT bound)
    high_mc_customers = copy.deepcopy(customers)
    for idx, c in enumerate(high_mc_customers):
        c["marginal_cost_eur_per_kwh"] = 10.0 + idx * 5.0
    res_low = simulate_network_tariff(
        {
            "customers": high_mc_customers,
            "dso_revenue_requirement_eur": 50.0,
            "tariff_type": "ramsey",
            "ramsey_mode": "harberger",
        }
    )
    assert res_low["revenue_adequate"] is True
    assert res_low["revenue_residual_eur"] < 1e-9
    assert res_low["ramsey_details"]["kkt_residual"] < 1e-9
    assert all(b >= 0.0 for b in res_low["bills_by_customer_id"].values())

    # 3. Lerner mode: exact Boiteux-Ramsey (p_i - c_i) / p_i == lambda / eps_i
    res_l = simulate_network_tariff(
        {
            "customers": customers,
            "dso_revenue_requirement_eur": 500.0,
            "tariff_type": "ramsey",
            "ramsey_mode": "lerner",
            "ramsey_volume_basis": "volumetric_gross",
            "reference_price_eur_per_kwh": 0.25,
        }
    )
    rd_l = res_l["ramsey_details"]
    assert res_l["revenue_adequate"] is True
    assert res_l["revenue_residual_eur"] < 1e-9
    assert rd_l["kkt_residual"] < 1e-11
    assert 0.0 < rd_l["ramsey_multiplier_lambda"] < 0.2  # strictly below min elasticity

    # 4. Lerner mode at exact marginal cost revenue (lambda == 0)
    gross_kwh_total = math.fsum(math.fsum(c["load_kw"]) for c in customers)
    res_l_zero_markup = simulate_network_tariff(
        {
            "customers": customers,
            "dso_revenue_requirement_eur": gross_kwh_total * 0.02,
            "tariff_type": "ramsey",
            "ramsey_mode": "lerner",
            "ramsey_volume_basis": "volumetric_gross",
        }
    )
    assert res_l_zero_markup["revenue_adequate"] is True
    assert abs(res_l_zero_markup["ramsey_details"]["ramsey_multiplier_lambda"]) < 1e-12


def test_direct_net_import_and_bidirectional_peak_and_contracted_capacity() -> None:
    """Support direct net_import_kw, bidirectional peak, and contracted_capacity_kw."""
    customers: list[dict[str, Any]] = [
        {
            "customer_id": "exporter",
            "is_prosumer": True,
            "net_import_kw": [-6.0, -4.0, -2.0],
        },
        {
            "customer_id": "importer",
            "is_prosumer": False,
            "net_import_kw": [1.0, 2.0, 3.0],
            "contracted_capacity_kw": 5.0,
        },
    ]
    res = simulate_network_tariff(
        {
            "customers": customers,
            "dso_revenue_requirement_eur": 110.0,
            "tariff_type": "non_coincident_capacity",
            "use_bidirectional_peak": True,
        }
    )
    # exporter bidirectional peak = 6 kW, importer contracted = 5 kW -> 60 EUR / 50 EUR
    assert res["bills_by_customer_id"]["exporter"] == pytest.approx(60.0, abs=1e-9)
    assert res["bills_by_customer_id"]["importer"] == pytest.approx(50.0, abs=1e-9)
    assert res["revenue_adequate"] is True


# ---------------------------------------------------------------------------
# 3. Pillar 2: Shapley Axioms, Brute-Force N!, Core, Least-Core & Nucleolus
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("n_players", [2, 3, 4, 5, 6])
def test_shapley_matches_brute_force_n_factorial_permutations(n_players: int) -> None:
    """Verify exact Shapley matches brute-force N! permutation enumeration to < 1e-12."""
    rng = random.Random(1000 + n_players)
    costs = [0.0] + [rng.uniform(-50.0, 200.0) for _ in range((1 << n_players) - 1)]
    pids = [f"P{i}" for i in range(n_players)]

    res = solve_cooperative_cost_allocation(
        {
            "player_ids": pids,
            "characteristic_costs": costs,
            "compute_nucleolus": False,
        }
    )
    got = res["shapley"]["allocation_vector"]
    expected = _brute_force_shapley(n_players, costs)
    for g, e in zip(got, expected):
        assert abs(g - e) < 1e-12
    # Efficiency axiom
    assert abs(math.fsum(got) - costs[(1 << n_players) - 1]) < 1e-12


def test_shapley_axioms_symmetry_dummy_null_additivity() -> None:
    """Verify Shapley efficiency, symmetry, dummy, null-player, and additivity to < 1e-12."""
    pids = ["A", "B", "C", "D"]
    # A and B are symmetric; D is a dummy player adding constant cost 7.5 to every coalition
    base_3: dict[int, float] = {
        0: 0.0,
        1: 10.0,  # {A}
        2: 10.0,  # {B}
        4: 16.0,  # {C}
        3: 15.0,  # {A, B}
        5: 21.0,  # {A, C}
        6: 21.0,  # {B, C}
        7: 24.0,  # {A, B, C}
    }
    costs_1: list[float] = [0.0] * 16
    for mask in range(16):
        c_abc = base_3[mask & 7]
        costs_1[mask] = c_abc + (7.5 if (mask & 8) else 0.0)

    res1 = solve_cooperative_cost_allocation(
        {"player_ids": pids, "characteristic_costs": costs_1}
    )
    phi1 = res1["shapley"]["allocation_eur"]
    # Efficiency
    assert abs(math.fsum(phi1.values()) - costs_1[15]) < 1e-12
    # Symmetry: A and B identical
    assert abs(phi1["A"] - phi1["B"]) < 1e-12
    # Dummy axiom: D receives exact standalone marginal cost 7.5
    assert abs(phi1["D"] - 7.5) < 1e-12
    # Nucleolus also preserves symmetry and dummy axioms
    nuc1 = res1["nucleolus"]["allocation_eur"]
    assert abs(nuc1["A"] - nuc1["B"]) < 1e-9
    assert abs(nuc1["D"] - 7.5) < 1e-9

    # Null player (adds 0) & Additivity: phi(c1 + c2) == phi(c1) + phi(c2)
    rng = random.Random(42)
    costs_2 = [0.0] + [rng.uniform(0.0, 40.0) for _ in range(15)]
    # Make player D a null player in game 2
    for mask in range(8):
        costs_2[mask | 8] = costs_2[mask]
    costs_sum = [a + b for a, b in zip(costs_1, costs_2)]

    res2 = solve_cooperative_cost_allocation(
        {
            "player_ids": pids,
            "characteristic_costs": costs_2,
            "compute_nucleolus": False,
        }
    )
    res_sum = solve_cooperative_cost_allocation(
        {
            "player_ids": pids,
            "characteristic_costs": costs_sum,
            "compute_nucleolus": False,
        }
    )
    assert abs(res2["shapley"]["allocation_eur"]["D"]) < 1e-12
    for pid in pids:
        lhs = res_sum["shapley"]["allocation_eur"][pid]
        rhs = (
            res1["shapley"]["allocation_eur"][pid]
            + res2["shapley"]["allocation_eur"][pid]
        )
        assert abs(lhs - rhs) < 1e-12


def test_least_core_and_nucleolus_cross_checked_against_scipy_highs_120_games() -> None:
    """Cross-check >= 100 randomized coalitions against scipy.optimize.linprog(highs) (< 1e-9 EUR)."""
    rng = random.Random(20260337)
    num_trials = 120

    for trial in range(num_trials):
        n = rng.choice([2, 3, 4, 5, 6, 7])
        pids = [f"m{i}" for i in range(n)]
        full_mask = (1 << n) - 1

        if trial % 4 == 0:
            # Subadditive energy-community-like profile game
            horizon = rng.randint(4, 10)
            customers: list[dict[str, Any]] = []
            for i in range(n):
                load = [rng.uniform(0.5, 6.0) for _ in range(horizon)]
                pv = [
                    rng.uniform(0.0, 5.0) if (i % 2 == 0) else 0.0
                    for _ in range(horizon)
                ]
                customers.append(
                    {
                        "customer_id": pids[i],
                        "load_kw": load,
                        "pv_generation_kw": pv,
                    }
                )
            res = solve_cooperative_cost_allocation(
                {
                    "customers": customers,
                    "capacity_rate_eur_per_kw": rng.uniform(10.0, 80.0),
                    "import_rate_eur_per_kwh": rng.uniform(0.10, 0.35),
                    "export_credit_eur_per_kwh": rng.uniform(0.0, 0.08),
                    "compute_nucleolus": True,
                }
            )
            costs = [res["characteristic_costs_by_mask"][m] for m in range(1 << n)]
        elif trial % 4 == 1:
            # Empty-core / superadditive stress game
            costs = [0.0]
            for mask in range(1, 1 << n):
                k = mask.bit_count()
                if mask == full_mask:
                    costs.append(rng.uniform(50.0, 120.0))
                else:
                    costs.append(rng.uniform(0.0, 15.0 * k))
            res = solve_cooperative_cost_allocation(
                {
                    "player_ids": pids,
                    "characteristic_costs": costs,
                    "compute_nucleolus": True,
                }
            )
        elif trial % 4 == 2:
            # Degenerate symmetric/tied game (triggers multiple optimal bases / Bland rule)
            costs = [0.0]
            base_by_size = {
                k: rng.uniform(5.0, 20.0) * math.sqrt(k) for k in range(1, n + 1)
            }
            for mask in range(1, 1 << n):
                costs.append(base_by_size[mask.bit_count()])
            res = solve_cooperative_cost_allocation(
                {
                    "player_ids": pids,
                    "characteristic_costs": costs,
                    "compute_nucleolus": True,
                }
            )
        else:
            # Arbitrary signed cost game (positive and negative costs)
            scale = rng.choice([1.0, 100.0, 10000.0])
            costs = [0.0] + [
                rng.uniform(-scale, 2.0 * scale) for _ in range((1 << n) - 1)
            ]
            res = solve_cooperative_cost_allocation(
                {
                    "player_ids": pids,
                    "characteristic_costs": costs,
                    "compute_nucleolus": True,
                }
            )

        scipy_eps, _ = _scipy_least_core(n, costs)
        got_eps = res["least_core"]["epsilon_eur"]
        lc_vec = res["least_core"]["allocation_vector"]
        nuc_vec = res["nucleolus"]["allocation_vector"]

        # 1. Exact agreement with SciPy HiGHS (< 1e-9 EUR)
        assert abs(got_eps - scipy_eps) < 1e-9, (
            f"Trial {trial} (N={n}): got eps={got_eps}, scipy={scipy_eps}"
        )
        # 2. Least-core primal feasibility & efficiency
        assert res["least_core"]["core_stability"]["efficiency_error_eur"] < 1e-9
        assert (
            abs(res["least_core"]["core_stability"]["max_excess_eur"] - scipy_eps)
            < 1e-9
        )
        # 3. Nucleolus lies in least-core and lexicographically dominates least-core & Shapley
        assert res["nucleolus"]["core_stability"]["efficiency_error_eur"] < 1e-9
        assert (
            abs(res["nucleolus"]["core_stability"]["max_excess_eur"] - scipy_eps) < 1e-9
        )
        assert res["core_is_nonempty"] == (scipy_eps <= 1e-9)

        theta_nuc = _sorted_excess_vector(n, costs, nuc_vec)
        theta_lc = _sorted_excess_vector(n, costs, lc_vec)
        theta_sh = _sorted_excess_vector(n, costs, res["shapley"]["allocation_vector"])

        for cmp_theta in (theta_lc, theta_sh):
            for a, b in zip(theta_nuc, cmp_theta):
                if abs(a - b) > 1e-7:
                    assert a < b, (
                        f"Trial {trial}: nucleolus failed lex optimality ({a} > {b})"
                    )
                    break


def test_cooperative_allocation_n12_scale_and_scipy_verification() -> None:
    """Verify exact Shapley, least-core, and nucleolus at max community size N=12 (4096 coalitions)."""
    rng = random.Random(33712)
    n = 12
    horizon = 6
    customers: list[dict[str, Any]] = []
    for i in range(n):
        load = [rng.uniform(1.0, 5.0) for _ in range(horizon)]
        pv = [rng.uniform(0.0, 4.0) if i < 5 else 0.0 for _ in range(horizon)]
        customers.append(
            {
                "customer_id": f"c{i}",
                "is_prosumer": i < 5,
                "load_kw": load,
                "pv_generation_kw": pv,
            }
        )

    res = solve_cooperative_cost_allocation(
        {
            "customers": customers,
            "capacity_rate_eur_per_kw": 40.0,
            "import_rate_eur_per_kwh": 0.25,
            "export_credit_eur_per_kwh": 0.05,
            "scale_to_revenue_requirement_eur": 10000.0,
            "compute_nucleolus": True,
        }
    )
    assert res["player_count"] == 12
    assert res["coalition_count"] == 4096
    assert res["grand_coalition_cost_eur"] == pytest.approx(10000.0, abs=1e-9)
    assert res["cooperation_savings_eur"] >= -1e-9
    assert res["core_is_nonempty"] is True
    assert res["least_core"]["core_stability"]["is_in_core"] is True
    assert res["nucleolus"]["core_stability"]["is_in_core"] is True

    costs = [res["characteristic_costs_by_mask"][m] for m in range(4096)]
    scipy_eps, _ = _scipy_least_core(12, costs)
    assert abs(res["least_core"]["epsilon_eur"] - scipy_eps) < 1e-9


def test_coalition_key_formats_and_evaluate_core_stability() -> None:
    """Verify frozenset, tuple, CSV string, and bitmask coalition keys work identically."""
    pids = ["A", "B", "C"]
    costs_mixed: dict[Any, float] = {
        "": 0.0,
        "A": 10.0,
        frozenset({"B"}): 10.0,
        ("C",): 10.0,
        "A, B": 12.0,
        ("A", "C"): 20.0,
        frozenset({"B", "C"}): 20.0,
        "A,B,C": 20.0,
    }
    res = solve_cooperative_cost_allocation(
        {
            "player_ids": pids,
            "characteristic_costs": costs_mixed,
            "evaluate_allocations": {
                "nucleolus_exact": {"A": 5.5, "B": 5.5, "C": 9.0},
                "unstable": [8.0, 8.0, 4.0],
            },
        }
    )
    # Analytical nucleolus for this textbook game is exactly (5.5, 5.5, 9.0)
    assert res["least_core"]["epsilon_eur"] == pytest.approx(-1.0, abs=1e-11)
    assert res["nucleolus"]["allocation_eur"]["A"] == pytest.approx(5.5, abs=1e-11)
    assert res["nucleolus"]["allocation_eur"]["B"] == pytest.approx(5.5, abs=1e-11)
    assert res["nucleolus"]["allocation_eur"]["C"] == pytest.approx(9.0, abs=1e-11)
    assert res["evaluated_allocations"]["nucleolus_exact"]["is_in_core"] is True
    assert res["evaluated_allocations"]["unstable"]["is_in_core"] is False
    assert res["evaluated_allocations"]["unstable"]["blocking_coalitions_count"] >= 1

    direct_core = evaluate_core_stability(
        {
            "player_ids": pids,
            "characteristic_costs": costs_mixed,
            "allocation": [5.5, 5.5, 9.0],
        }
    )
    assert direct_core["is_in_core"] is True
    assert direct_core["max_excess_eur"] == pytest.approx(-1.0, abs=1e-11)


def test_revised_simplex_direct_edge_cases_infeasible_unbounded_redundant() -> None:
    """Exercise LP solver edge cases: infeasible, unbounded, negative RHS, redundant row."""
    # Infeasible LP: x1 + x2 = 1 and x1 + x2 = 2, x >= 0
    inf_res = _solve_lp_revised_simplex(
        columns=[[1.0, 1.0], [1.0, 1.0]],
        costs=[1.0, 1.0],
        rhs=[1.0, 2.0],
    )
    assert inf_res["status"] == "infeasible"

    # Unbounded LP: min -x1 s.t. x1 - x2 = 1, x1, x2 >= 0
    unb_res = _solve_lp_revised_simplex(
        columns=[[1.0], [-1.0]],
        costs=[-1.0, 0.0],
        rhs=[1.0],
    )
    assert unb_res["status"] == "unbounded"

    # Redundant equality rows + negative RHS:
    # -x1 - x2 = -4 (i.e. x1 + x2 = 4) duplicated twice, min 2*x1 + 5*x2 -> x=(4, 0), obj=8
    red_res = _solve_lp_revised_simplex(
        columns=[[-1.0, 2.0, 1.0], [-1.0, 2.0, 1.0]],
        costs=[2.0, 5.0],
        rhs=[-4.0, 8.0, 4.0],
    )
    assert red_res["status"] == "optimal"
    assert red_res["objective"] == pytest.approx(8.0, abs=1e-11)
    assert red_res["x"][0] == pytest.approx(4.0, abs=1e-11)
    assert red_res["x"][1] == pytest.approx(0.0, abs=1e-11)


# ---------------------------------------------------------------------------
# 4. Pillar 3: Distributional Fairness, Progressivity & Pareto Comparison
# ---------------------------------------------------------------------------
def test_fairness_indices_exact_analytical_values() -> None:
    """Verify exact Gini, Jain, Theil T, Atkinson, Kakwani, and Suits formulas."""
    # Equal bills -> perfectly fair
    eq = compute_distributional_fairness(
        {"bills_eur": [250.0, 250.0, 250.0, 250.0], "atkinson_epsilon": 1.0}
    )
    assert eq["gini_coefficient"] == pytest.approx(0.0, abs=1e-12)
    assert eq["jains_fairness_index"] == pytest.approx(1.0, abs=1e-12)
    assert eq["theil_t_index"] == pytest.approx(0.0, abs=1e-12)
    assert eq["atkinson_index"] == pytest.approx(0.0, abs=1e-12)

    # Single payer takes entire bill [0, 0, 0, 100]: Gini = 3/4, Jain = 1/4, Theil = ln(4)
    conc = compute_distributional_fairness(
        {"bills_eur": [0.0, 0.0, 0.0, 100.0], "atkinson_epsilon": 1.0}
    )
    assert conc["gini_coefficient"] == pytest.approx(0.75, abs=1e-12)
    assert conc["jains_fairness_index"] == pytest.approx(0.25, abs=1e-12)
    assert conc["theil_t_index"] == pytest.approx(math.log(4.0), abs=1e-12)
    assert conc["atkinson_index"] == pytest.approx(1.0, abs=1e-12)

    # Atkinson with eps > 1 and zero bill -> 1.0; with eps = 0.5 on [10, 20, 30, 40] -> exact
    a_gt1 = compute_distributional_fairness(
        {"bills_eur": [0.0, 100.0], "atkinson_epsilon": 2.0}
    )
    assert a_gt1["atkinson_index"] == pytest.approx(1.0, abs=1e-12)

    bills = [10.0, 20.0, 30.0, 40.0]
    res = compute_distributional_fairness({"bills_eur": bills, "atkinson_epsilon": 0.5})
    # Exact pairwise Gini for [10, 20, 30, 40]: sum|bi-bj| / (2*4*100) = 200/800 = 0.25
    assert res["gini_coefficient"] == pytest.approx(0.25, abs=1e-12)
    # Exact Jain: 100^2 / (4 * 3000) = 10000 / 12000 = 5/6
    assert res["jains_fairness_index"] == pytest.approx(5.0 / 6.0, abs=1e-12)
    # Exact Atkinson(0.5): 1 - (mean(sqrt(b)))^2 / mean(b)
    mean_sqrt = math.fsum(math.sqrt(b) for b in bills) / 4.0
    expected_atk = 1.0 - (mean_sqrt * mean_sqrt) / 25.0
    assert res["atkinson_index"] == pytest.approx(expected_atk, abs=1e-12)


def test_kakwani_and_suits_progressivity_identities_and_tie_invariance() -> None:
    """Verify proportional=0, flat=-G_Y, progressive>0, and invariance to tied incomes."""
    incomes = [20000.0, 30000.0, 50000.0, 100000.0]

    # 1. Strictly proportional bills: B_i = 0.01 * Y_i => K = 0, S = 0
    prop = compute_distributional_fairness(
        {"bills_eur": [0.01 * y for y in incomes], "incomes_eur": incomes}
    )
    assert prop["kakwani_progressivity_index"] == pytest.approx(0.0, abs=1e-12)
    assert prop["suits_progressivity_index"] == pytest.approx(0.0, abs=1e-12)

    # 2. Flat standing charge: B_i = 250 => K = -G_Y < 0 and S = -G_Y < 0
    flat = compute_distributional_fairness(
        {"bills_eur": [250.0] * 4, "incomes_eur": incomes}
    )
    g_y = flat["income_gini"]
    assert g_y > 0.0
    assert flat["kakwani_progressivity_index"] == pytest.approx(-g_y, abs=1e-12)
    assert flat["suits_progressivity_index"] == pytest.approx(-g_y, abs=1e-12)

    # 3. Progressive bills: B_i proportional to Y_i^2 => K > 0 and S > 0
    prog = compute_distributional_fairness(
        {"bills_eur": [(y / 10000.0) ** 2 for y in incomes], "incomes_eur": incomes}
    )
    assert prog["kakwani_progressivity_index"] > 0.0
    assert prog["suits_progressivity_index"] > 0.0

    # 4. Exact order-invariance when two households share the exact same income
    tied_a = compute_distributional_fairness(
        {
            "bills_eur": [100.0, 300.0, 500.0],
            "incomes_eur": [30000.0, 30000.0, 60000.0],
        }
    )
    tied_b = compute_distributional_fairness(
        {
            "bills_eur": [300.0, 100.0, 500.0],
            "incomes_eur": [30000.0, 30000.0, 60000.0],
        }
    )
    assert tied_a["kakwani_progressivity_index"] == pytest.approx(
        tied_b["kakwani_progressivity_index"], abs=1e-12
    )
    assert tied_a["suits_progressivity_index"] == pytest.approx(
        tied_b["suits_progressivity_index"], abs=1e-12
    )


def test_multi_tariff_pareto_comparison_with_cooperative_overlay() -> None:
    """Verify full multi-tariff comparison, Pareto dominance invariants, and cooperative link."""
    comp = simulate_tariff_fairness_comparison(
        {
            "customers": _make_sample_community(),
            "dso_revenue_requirement_eur": 3000.0,
            "benchmark_tariff": "coincident_peak_capacity",
            "include_cooperative_allocation": True,
            "cooperative_params": {
                "capacity_rate_eur_per_kw": 60.0,
                "import_rate_eur_per_kwh": 0.20,
                "export_credit_eur_per_kwh": 0.04,
                "compute_nucleolus": True,
            },
        }
    )
    assert comp["all_revenue_adequate"] is True
    assert len(comp["scorecard"]) == 6
    assert len(comp["pareto_frontier"]) >= 1
    assert set(comp["pareto_frontier"]) | set(comp["dominated_tariffs"]) == {
        row["tariff_type"] for row in comp["scorecard"]
    }
    assert set(comp["pareto_frontier"]).isdisjoint(set(comp["dominated_tariffs"]))

    # Verify exact Pareto dominance property on every scorecard entry
    objectives = comp["pareto_objectives"]
    by_name = {row["tariff_type"]: row for row in comp["scorecard"]}
    for dom_name in comp["dominated_tariffs"]:
        dom_row = by_name[dom_name]
        assert any(
            all(by_name[f][k] <= dom_row[k] + 1e-12 for k in objectives)
            and any(by_name[f][k] < dom_row[k] - 1e-12 for k in objectives)
            for f in comp["pareto_frontier"]
        )

    # Subset tariff_types where benchmark_tariff is not in tariff_types still works
    sub_comp = simulate_tariff_fairness_comparison(
        {
            "customers": _make_sample_community(),
            "dso_revenue_requirement_eur": 1000.0,
            "tariff_types": ["volumetric_net", "ramsey"],
            "benchmark_tariff": "coincident_peak_capacity",
        }
    )
    assert set(sub_comp["tariffs"].keys()) == {"volumetric_net", "ramsey"}
    assert sub_comp["all_revenue_adequate"] is True


# ---------------------------------------------------------------------------
# 5. >= 200 Fuzz & Edge-Case Trials + Strict Validation
# ---------------------------------------------------------------------------
def test_fuzz_220_randomized_and_edge_case_trials() -> None:
    """Run 220 randomized & degenerate edge-case trials verifying invariants."""
    rng = random.Random(337220)
    all_tariffs = (
        "volumetric_net",
        "volumetric_gross",
        "non_coincident_capacity",
        "coincident_peak_capacity",
        "two_part",
        "ramsey",
    )

    for trial in range(220):
        mode = trial % 10
        horizon = rng.randint(1, 24)
        dt_hours = rng.choice([0.25, 0.5, 1.0])
        top_k = rng.randint(1, min(4, horizon))
        r_dso = 0.0 if mode == 0 else rng.uniform(1.0, 50000.0)

        if mode == 1:
            # Single customer
            n_cust = 1
            customers = [
                {
                    "customer_id": "solo",
                    "is_prosumer": rng.choice([True, False]),
                    "load_kw": [rng.uniform(0.0, 10.0) for _ in range(horizon)],
                    "pv_generation_kw": [
                        rng.uniform(0.0, 12.0) for _ in range(horizon)
                    ],
                    "price_elasticity": rng.uniform(0.1, 2.0),
                    "annual_income_eur": rng.uniform(15000.0, 100000.0),
                }
            ]
        elif mode == 2:
            # Pure net exporters (zero net import for all customers) -> fallback triggers
            n_cust = rng.randint(2, 6)
            customers = [
                {
                    "customer_id": f"exp_{i}",
                    "is_prosumer": True,
                    "load_kw": [rng.uniform(0.0, 2.0) for _ in range(horizon)],
                    "pv_generation_kw": [
                        rng.uniform(5.0, 12.0) for _ in range(horizon)
                    ],
                    "price_elasticity": rng.uniform(0.2, 1.5),
                }
                for i in range(n_cust)
            ]
        elif mode == 3:
            # Identical customers -> exact symmetry across every tariff
            n_cust = rng.randint(2, 6)
            base_load = [rng.uniform(0.5, 8.0) for _ in range(horizon)]
            base_pv = [rng.uniform(0.0, 3.0) for _ in range(horizon)]
            base_eps = rng.uniform(0.2, 1.2)
            base_inc = rng.uniform(25000.0, 80000.0)
            customers = [
                {
                    "customer_id": f"twin_{i}",
                    "is_prosumer": False,
                    "load_kw": base_load[:],
                    "pv_generation_kw": base_pv[:],
                    "price_elasticity": base_eps,
                    "annual_income_eur": base_inc,
                }
                for i in range(n_cust)
            ]
        elif mode == 4:
            # All-zero load & zero PV
            n_cust = rng.randint(2, 5)
            customers = [
                {
                    "customer_id": f"zero_{i}",
                    "load_kw": [0.0] * horizon,
                }
                for i in range(n_cust)
            ]
        else:
            # General heterogeneous community (mix of net exporters, BESS, non-prosumers)
            n_cust = rng.randint(2, 8)
            customers = []
            for i in range(n_cust):
                is_pros = rng.choice([True, False])
                load = [rng.uniform(0.0, 10.0) for _ in range(horizon)]
                pv = [
                    rng.uniform(0.0, 12.0) if is_pros else 0.0 for _ in range(horizon)
                ]
                bess = [
                    rng.uniform(-2.0, 2.0) if is_pros else 0.0 for _ in range(horizon)
                ]
                cust: dict[str, Any] = {
                    "customer_id": f"u_{i}",
                    "is_prosumer": is_pros,
                    "load_kw": load,
                    "pv_generation_kw": pv,
                    "bess_net_kw": bess,
                    "price_elasticity": rng.uniform(0.1, 3.0),
                    "marginal_cost_eur_per_kwh": rng.uniform(0.0, 0.1),
                }
                if mode >= 7:
                    cust["annual_income_eur"] = rng.uniform(15000.0, 150000.0)
                customers.append(cust)

        tariff_type = all_tariffs[trial % len(all_tariffs)]
        res = simulate_network_tariff(
            {
                "customers": customers,
                "dso_revenue_requirement_eur": r_dso,
                "tariff_type": tariff_type,
                "dt_hours": dt_hours,
                "coincident_peak_top_k": top_k,
                "two_part_fixed_share": rng.uniform(0.0, 1.0),
            }
        )

        # Invariant 1: exact revenue adequacy (< 1e-9 EUR)
        assert res["revenue_adequate"] is True
        assert res["revenue_residual_eur"] < 1e-9
        bills = list(res["bills_by_customer_id"].values())
        assert all(math.isfinite(b) and b >= -1e-12 for b in bills)

        # Invariant 2: fairness bounds
        fair = res["fairness"]
        assert 0.0 <= fair["gini_coefficient"] <= 1.0
        assert (
            (1.0 / len(customers)) - 1e-9 <= fair["jains_fairness_index"] <= 1.0 + 1e-9
        )
        assert fair["theil_t_index"] >= -1e-12
        assert 0.0 <= fair["atkinson_index"] <= 1.0

        # Invariant 3: identical customers always get identical bills & zero Gini
        if mode == 3:
            expected_bill = r_dso / len(customers)
            for b in bills:
                assert abs(b - expected_bill) < 1e-9
            assert fair["gini_coefficient"] == pytest.approx(0.0, abs=1e-12)
            assert fair["jains_fairness_index"] == pytest.approx(1.0, abs=1e-12)

        # Invariant 4: pure net exporters under volumetric_net / ramsey trigger fallback when R_DSO > 0
        if mode == 2 and r_dso > 0.0 and tariff_type in ("volumetric_net", "ramsey"):
            assert res["fallback_applied"] is True
            for b in bills:
                assert abs(b - r_dso / len(customers)) < 1e-9

        # Invariant 5: single customer pays R_DSO and has Gini=0, Jain=1
        if mode == 1:
            assert abs(bills[0] - r_dso) < 1e-9
            assert fair["gini_coefficient"] == 0.0
            assert fair["jains_fairness_index"] == 1.0


def test_cooperative_edge_cases_single_player_and_all_zero_game() -> None:
    """Verify N=1 cooperative game and all-zero characteristic game."""
    single = solve_cooperative_cost_allocation(
        {"player_ids": ["only"], "characteristic_costs": [0.0, 42.5]}
    )
    assert single["shapley"]["allocation_eur"]["only"] == pytest.approx(42.5)
    assert single["least_core"]["allocation_eur"]["only"] == pytest.approx(42.5)
    assert single["least_core"]["epsilon_eur"] == 0.0
    assert single["nucleolus"]["allocation_eur"]["only"] == pytest.approx(42.5)
    assert single["core_is_nonempty"] is True

    zeros = solve_cooperative_cost_allocation(
        {"player_ids": ["a", "b", "c"], "characteristic_costs": [0.0] * 8}
    )
    assert zeros["shapley"]["allocation_vector"] == [0.0, 0.0, 0.0]
    assert zeros["least_core"]["epsilon_eur"] == pytest.approx(0.0, abs=1e-12)
    assert zeros["core_is_nonempty"] is True
    for val in zeros["nucleolus"]["allocation_vector"]:
        assert abs(val) < 1e-12


@pytest.mark.parametrize("bad_num", [math.nan, math.inf, -math.inf, True, False, "10"])
def test_strict_rejection_of_nan_inf_bool_and_non_numeric(bad_num: Any) -> None:
    """Reject NaN, +/-Inf, bool, and strings in every numeric input field."""
    base_cust: dict[str, Any] = {"customer_id": "c1", "load_kw": [1.0, 2.0]}

    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": [base_cust],
                "dso_revenue_requirement_eur": bad_num,
                "tariff_type": "volumetric_net",
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": [{"customer_id": "c1", "load_kw": [1.0, bad_num]}],
                "dso_revenue_requirement_eur": 100.0,
                "tariff_type": "volumetric_net",
            }
        )
    with pytest.raises(ValueError):
        compute_distributional_fairness({"bills_eur": [10.0, bad_num]})

    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {"player_ids": ["A", "B"], "characteristic_costs": [0.0, 1.0, 2.0, bad_num]}
        )


def test_validation_errors_across_invalid_configs_and_bounds() -> None:
    """Verify clear ValueError messages for invalid inputs across all public functions."""
    valid_customers = _make_sample_community()

    # Invalid payload type
    with pytest.raises(ValueError):
        simulate_network_tariff("not_a_dict")  # type: ignore[arg-type]

    # Unsupported tariff type
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "tariff_type": "magic_tariff",
            }
        )

    # Negative DSO revenue & non-positive dt_hours & invalid top_k
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": -1.0,
                "tariff_type": "volumetric_net",
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "tariff_type": "volumetric_net",
                "dt_hours": 0.0,
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "tariff_type": "coincident_peak_capacity",
                "coincident_peak_top_k": 99,
            }
        )

    # Bool rejected for int parameter
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "tariff_type": "coincident_peak_capacity",
                "coincident_peak_top_k": True,
            }
        )

    # Duplicate customer_id, mismatched series lengths, missing load/net_import
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": [
                    {"customer_id": "dup", "load_kw": [1.0]},
                    {"customer_id": "dup", "load_kw": [2.0]},
                ],
                "dso_revenue_requirement_eur": 10.0,
                "tariff_type": "volumetric_net",
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": [
                    {"customer_id": "a", "load_kw": [1.0, 2.0]},
                    {"customer_id": "b", "load_kw": [1.0]},
                ],
                "dso_revenue_requirement_eur": 10.0,
                "tariff_type": "volumetric_net",
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": [{"customer_id": "a"}],
                "dso_revenue_requirement_eur": 10.0,
                "tariff_type": "volumetric_net",
            }
        )

    # Two-part fixed charge exceeding R_DSO & invalid residual basis
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "tariff_type": "two_part",
                "fixed_charge_per_customer_eur": 50.0,  # 4 * 50 = 200 > 100
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "tariff_type": "two_part",
                "two_part_residual_basis": "invalid",
            }
        )

    # Ramsey invalid mode, volume basis, and lerner preconditions
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "tariff_type": "ramsey",
                "ramsey_mode": "unknown",
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "tariff_type": "ramsey",
                "ramsey_volume_basis": "invalid",
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": [
                    {
                        "customer_id": "a",
                        "load_kw": [10.0],
                        "marginal_cost_eur_per_kwh": 0.0,
                    }
                ],
                "dso_revenue_requirement_eur": 100.0,
                "tariff_type": "ramsey",
                "ramsey_mode": "lerner",
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": [
                    {
                        "customer_id": "a",
                        "load_kw": [10.0],
                        "marginal_cost_eur_per_kwh": 5.0,
                    }
                ],
                "dso_revenue_requirement_eur": 10.0,  # < 50 EUR marginal cost
                "tariff_type": "ramsey",
                "ramsey_mode": "lerner",
            }
        )

    # Fairness: benchmark without flags, mismatched lengths
    with pytest.raises(ValueError):
        compute_distributional_fairness(
            {"bills_eur": [10.0, 20.0], "benchmark_bills_eur": [15.0, 15.0]}
        )
    with pytest.raises(ValueError):
        compute_distributional_fairness(
            {
                "bills_eur": [10.0, 20.0],
                "benchmark_bills_eur": [15.0, 15.0],
                "is_prosumer_flags": [True],
            }
        )

    # Cooperative game: N > 12, non-zero c(empty), missing coalition, both inputs, neither input
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {
                "player_ids": [f"p{i}" for i in range(13)],
                "characteristic_costs": [0.0] * (1 << 13),
            }
        )
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {"player_ids": ["a", "b"], "characteristic_costs": [1.0, 2.0, 3.0, 4.0]}
        )
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {"player_ids": ["a", "b"], "characteristic_costs": {0: 0.0, 1: 1.0}}
        )
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation({})
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {
                "customers": valid_customers,
                "player_ids": ["a"],
                "characteristic_costs": [0.0, 1.0],
            }
        )
    with pytest.raises(ValueError):
        simulate_tariff_fairness_comparison(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "benchmark_tariff": "bad_bench",
            }
        )
    with pytest.raises(ValueError):
        simulate_tariff_fairness_comparison(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "tariff_types": [],
            }
        )
    with pytest.raises(ValueError):
        simulate_tariff_fairness_comparison(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "tariff_types": ["unknown_tariff"],
            }
        )

    # Extra boundary checks: bool validation, empty strings, max bounds, coalition key errors
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": [{"customer_id": "a", "load_kw": [1.0], "is_prosumer": 1}],
                "dso_revenue_requirement_eur": 10.0,
                "tariff_type": "volumetric_net",
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": [{"customer_id": "  ", "load_kw": [1.0]}],
                "dso_revenue_requirement_eur": 10.0,
                "tariff_type": "volumetric_net",
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": [],
                "dso_revenue_requirement_eur": 10.0,
                "tariff_type": "volumetric_net",
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "tariff_type": "two_part",
                "two_part_fixed_share": 1.5,
            }
        )
    with pytest.raises(ValueError):
        simulate_network_tariff(
            {
                "customers": valid_customers,
                "dso_revenue_requirement_eur": 100.0,
                "tariff_type": "coincident_peak_capacity",
                "coincident_peak_top_k": 0,
            }
        )
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {"player_ids": ["a", "b"], "characteristic_costs": [0.0, 1.0]}
        )
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {"player_ids": ["a", "b"], "characteristic_costs": "bad"}
        )
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {"player_ids": ["a", "b"], "characteristic_costs": {99: 1.0}}
        )
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {"player_ids": ["a", "b"], "characteristic_costs": {("z",): 1.0}}
        )
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {"player_ids": ["a", "b"], "characteristic_costs": {"a, z": 1.0}}
        )
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {"player_ids": ["a", "b"], "characteristic_costs": {object(): 1.0}}
        )
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {"player_ids": [], "characteristic_costs": {}}
        )
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {"player_ids": ["a", "a"], "characteristic_costs": [0.0, 1.0, 2.0, 3.0]}
        )
    with pytest.raises(ValueError):
        evaluate_core_stability(
            {"player_ids": [], "characteristic_costs": [], "allocation": []}
        )
    with pytest.raises(ValueError):
        evaluate_core_stability(
            {
                "player_ids": ["a", "a"],
                "characteristic_costs": [0.0, 1.0, 2.0, 3.0],
                "allocation": [1.0, 2.0],
            }
        )
    with pytest.raises(ValueError):
        solve_cooperative_cost_allocation(
            {
                "customers": valid_customers,
                "coincident_peak_top_k": 99,
            }
        )


def test_randomized_110_ramsey_and_tariff_revenue_adequacy_verification() -> None:
    """Verify >= 100 randomized Ramsey (Harberger & Lerner) and multi-tariff adequacy checks."""
    rng = random.Random(337110)

    for trial in range(110):
        n_cust = rng.randint(2, 7)
        horizon = rng.randint(2, 8)
        customers: list[dict[str, Any]] = []
        for i in range(n_cust):
            net_kw = [rng.uniform(-3.0, 8.0) for _ in range(horizon)]
            load_kw = [max(0.0, v) + rng.uniform(0.0, 2.0) for v in net_kw]
            customers.append(
                {
                    "customer_id": f"r_{i}",
                    "is_prosumer": i % 2 == 0,
                    "net_import_kw": net_kw,
                    "load_kw": load_kw,
                    "price_elasticity": rng.uniform(0.15, 2.5),
                    "marginal_cost_eur_per_kwh": rng.uniform(0.01, 0.15),
                }
            )

        gross_vols = [math.fsum(c["load_kw"]) for c in customers]
        mc_rev = math.fsum(
            c["marginal_cost_eur_per_kwh"] * q for c, q in zip(customers, gross_vols)
        )
        r_dso = mc_rev + rng.uniform(10.0, 5000.0)

        # Harberger Ramsey verification against exact analytical formula
        res_h = simulate_network_tariff(
            {
                "customers": customers,
                "dso_revenue_requirement_eur": r_dso,
                "tariff_type": "ramsey",
                "ramsey_mode": "harberger",
                "ramsey_volume_basis": "volumetric_gross",
            }
        )
        assert res_h["revenue_adequate"] is True
        assert res_h["revenue_residual_eur"] < 1e-9
        assert res_h["ramsey_details"]["kkt_residual"] < 1e-10
        assert res_h["ramsey_details"]["bisection_lambda_diff"] < 1e-9
        assert (
            res_h["deadweight_loss_eur"]
            <= res_h["ramsey_details"]["uniform_volumetric_dwl_eur"] + 1e-9
        )

        # Lerner Ramsey verification: exact inverse-elasticity ratio (p_i - c_i)/p_i * eps_i == lam
        res_l = simulate_network_tariff(
            {
                "customers": customers,
                "dso_revenue_requirement_eur": r_dso,
                "tariff_type": "ramsey",
                "ramsey_mode": "lerner",
                "ramsey_volume_basis": "volumetric_gross",
            }
        )
        assert res_l["revenue_adequate"] is True
        assert res_l["revenue_residual_eur"] < 1e-9
        assert res_l["ramsey_details"]["kkt_residual"] < 1e-10

    # Also exercise cooperative game with coincident_peak_top_k > 1 and zero revenue Ramsey
    coop_topk = solve_cooperative_cost_allocation(
        {
            "customers": _make_sample_community(),
            "coincident_peak_top_k": 3,
            "compute_nucleolus": False,
        }
    )
    assert coop_topk["core_is_nonempty"] is True
    zero_ramsey = simulate_network_tariff(
        {
            "customers": _make_sample_community(),
            "dso_revenue_requirement_eur": 0.0,
            "tariff_type": "ramsey",
        }
    )
    assert zero_ramsey["revenue_adequate"] is True
    assert zero_ramsey["total_collected_eur"] == 0.0


@pytest.mark.parametrize(
    "r_dso",
    [12345.67, 1.0, 999.99, 100000.0 / 3.0, 777777.77, 1e6 + 0.13],
)
@pytest.mark.parametrize(
    "zero_fixed_cfg",
    [
        {"two_part_fixed_share": 0.0},
        {"fixed_charge_per_customer_eur": 0.0},
    ],
)
def test_two_part_zero_fixed_charge_with_pure_exporter_never_produces_negative_bill(
    r_dso: float,
    zero_fixed_cfg: dict[str, float],
) -> None:
    """Regression: 1-ULP rounding overshoot must never drive a zero-bill exporter negative."""
    customers: list[dict[str, Any]] = [
        {
            "customer_id": "exporter",
            "is_prosumer": True,
            "load_kw": [0.0],
            "pv_generation_kw": [5.0],
        },
        {"customer_id": "c1", "load_kw": [1.0]},
        {"customer_id": "c2", "load_kw": [10.0]},
    ]
    payload: dict[str, Any] = {
        "customers": customers,
        "dso_revenue_requirement_eur": r_dso,
        "tariff_type": "two_part",
        **zero_fixed_cfg,
    }
    res = simulate_network_tariff(payload)
    bills = [row["bill_eur"] for row in res["customer_bills"]]

    assert bills[0] == 0.0
    assert all(b >= 0.0 for b in bills)
    assert res["revenue_adequate"] is True
    assert abs(math.fsum(bills) - r_dso) < 1e-9
    assert res["fairness"]["gini_coefficient"] >= 0.0


@pytest.mark.parametrize(
    "tariff_type",
    [
        "volumetric_net",
        "volumetric_gross",
        "non_coincident_capacity",
        "coincident_peak_capacity",
        "two_part",
        "ramsey",
    ],
)
def test_revenue_adequacy_holds_at_dso_scale_revenue(tariff_type: str) -> None:
    """Regression: at R = 2.5e8 EUR one ulp is ~3e-8 EUR, above an absolute 1e-9 tolerance.

    Bills that recover R to within float precision must still be revenue adequate.
    """
    r_dso = 2.5e8
    rng = random.Random(3)
    for _ in range(20):
        n = rng.randint(3, 40)
        customers = [
            {
                "customer_id": f"c{i}",
                "load_kw": [rng.uniform(0.2, 8.0) for _ in range(24)],
                "pv_generation_kw": [
                    rng.uniform(0.0, 6.0) if i % 3 == 0 else 0.0 for _ in range(24)
                ],
            }
            for i in range(n)
        ]
        res = simulate_network_tariff(
            {
                "customers": customers,
                "dso_revenue_requirement_eur": r_dso,
                "tariff_type": tariff_type,
            }
        )
        assert res["revenue_adequate"] is True
        assert res["revenue_residual_eur"] <= 4.0 * math.ulp(r_dso)


def test_two_part_fixed_charge_equal_to_revenue_at_dso_scale_is_accepted() -> None:
    """Regression: fixed charges summing to R up to rounding must not be rejected as excess."""
    r_dso = 250000000.9
    n = 3
    fixed_charge = r_dso / n
    assert fixed_charge * n > r_dso + 1e-9  # the product rounds above R by > 1e-9
    res = simulate_network_tariff(
        {
            "customers": [
                {"customer_id": f"c{i}", "load_kw": [1.0 + i]} for i in range(n)
            ],
            "dso_revenue_requirement_eur": r_dso,
            "tariff_type": "two_part",
            "fixed_charge_per_customer_eur": fixed_charge,
        }
    )
    assert res["revenue_adequate"] is True
