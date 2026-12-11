"""Tests for EU RED II / EMD 2024/1711 energy sharing allocation & settlement."""

from __future__ import annotations

import ast
import math
import sys
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.energy_sharing_allocation import (
    _allocate_proportional_capped,
    allocate_shared_energy,
    compute_fairness_metrics,
    compute_shapley_allocation,
    evaluate_energy_sharing,
    settle_community_bills,
)

_MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "energy_sharing_allocation.py"
)


# ---------------------------------------------------------------------------
# AST stdlib purity verification
# ---------------------------------------------------------------------------


def test_module_ast_stdlib_purity() -> None:
    """Verify energy_sharing_allocation.py imports only allowed Python stdlib."""
    allowed_roots = {"__future__", "math", "random", "collections", "typing"}
    source = _MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(_MODULE_PATH))

    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports are forbidden in pure calc module"
            assert node.module is not None
            imported_roots.add(node.module.split(".")[0])

    assert imported_roots <= allowed_roots
    assert imported_roots <= (sys.stdlib_module_names | {"__future__"})


# ---------------------------------------------------------------------------
# 1. Allocation keys: static, dynamic_proportional, priority_weighted
# ---------------------------------------------------------------------------


def test_allocate_static_key_capping_and_conservation() -> None:
    """Static shares cap each member at net demand and export unused pool."""
    payload: dict[str, Any] = {
        "key_type": "static",
        "community_generation_kwh": [100.0, 20.0],
        "members": [
            {
                "member_id": "m1",
                "demand_kwh": [10.0, 30.0],
                "generation_kwh": [0.0, 0.0],
                "static_share": 0.6,
            },
            {
                "member_id": "m2",
                "demand_kwh": [80.0, 10.0],
                "generation_kwh": [0.0, 0.0],
                "static_share": 0.4,
            },
        ],
    }
    res = allocate_shared_energy(payload)

    assert res["key_type"] == "static"
    assert res["energy_balance"]["conserved"] is True

    m1, m2 = res["members"]
    # t=0: pool=100 -> static entitlements 60 & 40; m1 capped at 10, m2 gets 40; 50 exported
    # t=1: pool=20 -> static entitlements 12 & 8; both below net demand -> 12 & 8; 0 exported
    assert m1["allocated_kwh"] == pytest.approx([10.0, 12.0], abs=1e-12)
    assert m2["allocated_kwh"] == pytest.approx([40.0, 8.0], abs=1e-12)
    assert res["community"]["grid_export_kwh"] == pytest.approx([50.0, 0.0], abs=1e-12)
    assert m1["grid_import_kwh"] == pytest.approx([0.0, 18.0], abs=1e-12)
    assert m2["grid_import_kwh"] == pytest.approx([40.0, 2.0], abs=1e-12)


def test_allocate_dynamic_proportional_with_own_self_consumption() -> None:
    """Dynamic proportional deducts own self-consumption first and allocates pool."""
    payload: dict[str, Any] = {
        "key_type": "dynamic_proportional",
        "community_generation_kwh": [5.0, 50.0],
        "members": [
            # t=0: own SC=5, surplus=15; t=1: own SC=2, net_dem=8
            {
                "member_id": "prosumer",
                "demand_kwh": [5.0, 10.0],
                "generation_kwh": [20.0, 2.0],
            },
            # t=0: net_dem=10; t=1: net_dem=12
            {
                "member_id": "consumer_a",
                "demand_kwh": [10.0, 12.0],
            },
            # t=0: net_dem=30; t=1: net_dem=20
            {
                "member_id": "consumer_b",
                "demand_kwh": [30.0, 20.0],
            },
        ],
    }
    res = allocate_shared_energy(payload)
    assert res["energy_balance"]["conserved"] is True

    # t=0: pool = 5 (comm) + 15 (prosumer surplus) = 20; net_dem = [0, 10, 30] -> sum 40
    #      alloc = [0, 5, 15], export = 0
    # t=1: pool = 50; net_dem = [8, 12, 20] -> sum 40 <= 50 -> everyone fully served, export = 10
    m_pro, m_a, m_b = res["members"]
    assert m_pro["own_self_consumption_kwh"] == pytest.approx([5.0, 2.0], abs=1e-12)
    assert m_pro["member_surplus_kwh"] == pytest.approx([15.0, 0.0], abs=1e-12)
    assert m_pro["allocated_kwh"] == pytest.approx([0.0, 8.0], abs=1e-12)
    assert m_a["allocated_kwh"] == pytest.approx([5.0, 12.0], abs=1e-12)
    assert m_b["allocated_kwh"] == pytest.approx([15.0, 20.0], abs=1e-12)
    assert res["community"]["grid_export_kwh"] == pytest.approx([0.0, 10.0], abs=1e-12)
    assert res["community"]["total_allocated_kwh"] == pytest.approx(
        [20.0, 40.0], abs=1e-12
    )


def test_allocate_priority_weighted_tiers() -> None:
    """Lower priority_tier receives full demand before spilling to higher tiers."""
    payload: dict[str, Any] = {
        "key_type": "priority_weighted",
        "community_generation_kwh": [15.0, 35.0, 100.0],
        "members": [
            {
                "member_id": "vuln_1",
                "demand_kwh": [10.0, 10.0, 10.0],
                "priority_tier": 1,
            },
            {
                "member_id": "vuln_2",
                "demand_kwh": [20.0, 10.0, 10.0],
                "priority_tier": 1,
            },
            {
                "member_id": "std_1",
                "demand_kwh": [20.0, 20.0, 20.0],
                "priority_tier": 2,
            },
            {
                "member_id": "std_2",
                "demand_kwh": [40.0, 10.0, 20.0],
                "priority_tier": 2,
            },
            {
                "member_id": "ev_flex",
                "demand_kwh": [50.0, 50.0, 20.0],
                "priority_tier": 3,
            },
        ],
    }
    res = allocate_shared_energy(payload)
    assert res["energy_balance"]["conserved"] is True

    by_id = {m["member_id"]: m for m in res["members"]}
    # t=0: pool=15 < tier1_dem=30 -> proportional in tier 1: vuln_1=5, vuln_2=10; tiers 2 & 3 get 0
    assert by_id["vuln_1"]["allocated_kwh"][0] == pytest.approx(5.0, abs=1e-12)
    assert by_id["vuln_2"]["allocated_kwh"][0] == pytest.approx(10.0, abs=1e-12)
    assert by_id["std_1"]["allocated_kwh"][0] == 0.0
    assert by_id["std_2"]["allocated_kwh"][0] == 0.0
    assert by_id["ev_flex"]["allocated_kwh"][0] == 0.0

    # t=1: pool=35 -> tier1 gets 10+10=20; remaining 15 split in tier2 (20:10) -> 10 & 5; tier3=0
    assert by_id["vuln_1"]["allocated_kwh"][1] == pytest.approx(10.0, abs=1e-12)
    assert by_id["vuln_2"]["allocated_kwh"][1] == pytest.approx(10.0, abs=1e-12)
    assert by_id["std_1"]["allocated_kwh"][1] == pytest.approx(10.0, abs=1e-12)
    assert by_id["std_2"]["allocated_kwh"][1] == pytest.approx(5.0, abs=1e-12)
    assert by_id["ev_flex"]["allocated_kwh"][1] == 0.0

    # t=2: pool=100 >= total_dem=80 -> everyone fully supplied, 20 exported
    for mid, expected in [
        ("vuln_1", 10.0),
        ("vuln_2", 10.0),
        ("std_1", 20.0),
        ("std_2", 20.0),
        ("ev_flex", 20.0),
    ]:
        assert by_id[mid]["allocated_kwh"][2] == pytest.approx(expected, abs=1e-12)
    assert res["community"]["grid_export_kwh"][2] == pytest.approx(20.0, abs=1e-12)


def test_allocate_zero_pool_zero_demand_and_single_member() -> None:
    """Zero-pool, zero-demand, and single-member cases reconcile cleanly."""
    # Zero pool
    res_zero_pool = allocate_shared_energy(
        {
            "key_type": "dynamic_proportional",
            "members": [
                {"member_id": "a", "demand_kwh": [10.0, 20.0]},
                {"member_id": "b", "demand_kwh": [5.0, 15.0]},
            ],
        }
    )
    assert res_zero_pool["energy_balance"]["conserved"] is True
    assert res_zero_pool["community"]["total_allocated_kwh_sum"] == 0.0
    assert res_zero_pool["community"]["pool_utilization_ratio"] == 0.0

    # Zero demand
    res_zero_dem = allocate_shared_energy(
        {
            "key_type": "dynamic_proportional",
            "community_generation_kwh": [12.0, 8.0],
            "members": [
                {"member_id": "a", "demand_kwh": [0.0, 0.0]},
                {"member_id": "b", "demand_kwh": [0.0, 0.0]},
            ],
        }
    )
    assert res_zero_dem["energy_balance"]["conserved"] is True
    assert res_zero_dem["community"]["total_grid_export_kwh_sum"] == pytest.approx(20.0)
    assert res_zero_dem["community"]["self_sufficiency_ratio"] == 0.0

    # Single member with shared community asset
    res_single = allocate_shared_energy(
        {
            "key_type": "static",
            "community_generation_kwh": [10.0, 4.0],
            "members": [
                {"member_id": "solo", "demand_kwh": [6.0, 8.0], "static_share": 1.0}
            ],
        }
    )
    assert res_single["energy_balance"]["conserved"] is True
    assert res_single["members"][0]["allocated_kwh"] == pytest.approx([6.0, 4.0])
    assert res_single["community"]["grid_export_kwh"] == pytest.approx([4.0, 0.0])

    # Direct edge cases of helper
    assert _allocate_proportional_capped(0.0, [10.0]) == [0.0]
    assert _allocate_proportional_capped(10.0, []) == []
    assert _allocate_proportional_capped(10.0, [0.0, 0.0]) == [0.0, 0.0]


# ---------------------------------------------------------------------------
# 2. Community bill settlement & annual horizons (8,760 and 35,040 steps)
# ---------------------------------------------------------------------------


def test_settlement_individual_rationality_and_price_bounds() -> None:
    """Settlement is individually rational inside [feed_in, retail] and flags violations."""
    base_payload: dict[str, Any] = {
        "key_type": "dynamic_proportional",
        "members": [
            {
                "member_id": "pv_owner",
                "demand_kwh": [2.0, 2.0],
                "generation_kwh": [12.0, 0.0],
            },
            {
                "member_id": "buyer",
                "demand_kwh": [10.0, 5.0],
                "generation_kwh": [0.0, 0.0],
            },
        ],
        "retail_import_eur_per_kwh": 0.30,
        "feed_in_eur_per_kwh": 0.08,
        "local_grid_fee_discount_eur_per_kwh": 0.02,
    }
    # Default midpoint: 0.19 EUR/kWh
    settled = settle_community_bills(base_payload)
    assert settled["reconciliation"]["conserved"] is True
    assert settled["individually_rational"] is True
    # 10 kWh shared at spread (0.30 - 0.08 + 0.02) = 0.24 EUR/kWh -> 2.40 EUR total savings
    assert settled["total_community_savings_eur"] == pytest.approx(2.40, abs=1e-12)
    assert settled["sum_member_savings_eur"] == pytest.approx(2.40, abs=1e-12)

    # Community price above retail + discount -> buyer harmed -> not individually rational
    bad_high = dict(base_payload, community_sharing_eur_per_kwh=0.35)
    settled_high = settle_community_bills(bad_high)
    assert settled_high["reconciliation"]["conserved"] is True
    assert settled_high["individually_rational"] is False

    # Community price below feed-in -> seller harmed -> not individually rational
    bad_low = dict(base_payload, community_sharing_eur_per_kwh=0.05)
    settled_low = settle_community_bills(bad_low)
    assert settled_low["reconciliation"]["conserved"] is True
    assert settled_low["individually_rational"] is False


def test_settlement_with_community_asset_static_and_dynamic() -> None:
    """Community PV asset margin rebates cleanly so savings sum identically."""
    for key_type in ("static", "dynamic_proportional"):
        payload: dict[str, Any] = {
            "key_type": key_type,
            "community_generation_kwh": [10.0, 20.0, 5.0],
            "members": [
                {
                    "member_id": "m1",
                    "demand_kwh": [8.0, 12.0, 4.0],
                    "generation_kwh": [2.0, 0.0, 6.0],
                    "static_share": 0.5,
                },
                {
                    "member_id": "m2",
                    "demand_kwh": [12.0, 15.0, 10.0],
                    "generation_kwh": [0.0, 5.0, 0.0],
                    "static_share": 0.5,
                },
            ],
            "retail_import_eur_per_kwh": [0.28, 0.34, 0.25],
            "feed_in_eur_per_kwh": [0.07, 0.09, 0.06],
            "community_sharing_eur_per_kwh": [0.18, 0.20, 0.15],
            "local_grid_fee_discount_eur_per_kwh": [0.02, 0.02, 0.01],
        }
        settled = settle_community_bills(payload)
        assert settled["reconciliation"]["conserved"] is True
        assert settled["individually_rational"] is True
        assert settled["total_community_asset_dividend_eur"] > 0.0
        assert math.isclose(
            settled["sum_member_savings_eur"],
            settled["total_community_savings_eur"],
            rel_tol=1e-9,
            abs_tol=1e-12,
        )


@pytest.mark.parametrize("horizon", [8_760, 35_040])
@pytest.mark.parametrize(
    "key_type", ["static", "dynamic_proportional", "priority_weighted"]
)
def test_annual_horizon_conservation_and_individual_rationality(
    horizon: int,
    key_type: str,
) -> None:
    """8,760-step hourly and 35,040-step 15-min horizons reconcile cleanly."""
    steps_per_day = horizon // 365
    d1: list[float] = []
    g1: list[float] = []
    d2: list[float] = []
    g2: list[float] = []
    d3: list[float] = []
    comm_pv: list[float] = []
    retail: list[float] = []
    feed_in: list[float] = []

    for t in range(horizon):
        hour_of_day = (t % steps_per_day) * (24.0 / steps_per_day)
        day_of_year = t // steps_per_day
        seasonal = 0.6 + 0.4 * math.sin(2.0 * math.pi * (day_of_year - 80) / 365.0)
        solar_shape = max(0.0, math.sin(math.pi * (hour_of_day - 6.0) / 12.0))
        dt_hours = 24.0 / steps_per_day

        d1.append((0.8 + 0.4 * math.sin(2.0 * math.pi * hour_of_day / 24.0)) * dt_hours)
        g1.append(4.5 * seasonal * solar_shape * dt_hours)
        d2.append(
            (1.4 + 0.6 * math.cos(2.0 * math.pi * (hour_of_day - 18.0) / 24.0))
            * dt_hours
        )
        g2.append(1.2 * seasonal * solar_shape * dt_hours)
        d3.append((2.1 + 0.3 * math.sin(2.0 * math.pi * hour_of_day / 12.0)) * dt_hours)
        comm_pv.append(3.0 * seasonal * solar_shape * dt_hours)

        is_peak = 17.0 <= hour_of_day < 21.0
        retail.append(0.36 if is_peak else 0.24)
        feed_in.append(0.07)

    result = evaluate_energy_sharing(
        {
            "key_type": key_type,
            "community_generation_kwh": comm_pv,
            "members": [
                {
                    "member_id": "m1",
                    "demand_kwh": d1,
                    "generation_kwh": g1,
                    "static_share": 0.25,
                    "priority_tier": 1,
                },
                {
                    "member_id": "m2",
                    "demand_kwh": d2,
                    "generation_kwh": g2,
                    "static_share": 0.35,
                    "priority_tier": 2,
                },
                {
                    "member_id": "m3",
                    "demand_kwh": d3,
                    "static_share": 0.40,
                    "priority_tier": 2,
                },
            ],
            "retail_import_eur_per_kwh": retail,
            "feed_in_eur_per_kwh": feed_in,
            "local_grid_fee_discount_eur_per_kwh": 0.02,
            "include_shapley": False,
        }
    )

    assert result["horizon_steps"] == horizon
    assert result["allocation"]["energy_balance"]["conserved"] is True
    assert result["settlement"]["reconciliation"]["conserved"] is True
    assert result["settlement"]["individually_rational"] is True
    assert result["conservation_receipt"]["all_conservation_checks_passed"] is True
    assert result["settlement"]["total_community_savings_eur"] > 0.0
    assert result["shapley"] is None
    assert result["shapley_comparison"] is None


# ---------------------------------------------------------------------------
# 3. Cooperative game-theory Shapley allocation & axioms
# ---------------------------------------------------------------------------


def test_shapley_exact_axioms_efficiency_symmetry_dummy_core() -> None:
    """Exact Shapley satisfies Efficiency, Symmetry, Dummy player, and Core stability."""
    # Two identical prosumers + one dummy player (zero demand & zero gen)
    # Morning: p1 has surplus 10, p2 has demand 10; Afternoon: reversed -> symmetric & convex!
    payload: dict[str, Any] = {
        "members": [
            {
                "member_id": "p1",
                "demand_kwh": [0.0, 10.0],
                "generation_kwh": [10.0, 0.0],
            },
            {
                "member_id": "p2",
                "demand_kwh": [10.0, 0.0],
                "generation_kwh": [0.0, 10.0],
            },
            {
                "member_id": "dummy",
                "demand_kwh": [0.0, 0.0],
                "generation_kwh": [0.0, 0.0],
            },
        ],
        "retail_import_eur_per_kwh": 0.30,
        "feed_in_eur_per_kwh": 0.10,
        "local_grid_fee_discount_eur_per_kwh": 0.05,
    }
    res = compute_shapley_allocation(payload)

    assert res["method"] == "exact"
    assert res["seed"] is None
    assert res["samples"] is None

    # Total shared = 20 kWh * 0.25 EUR/kWh = 5.00 EUR
    assert res["grand_coalition_surplus_eur"] == pytest.approx(5.0, abs=1e-12)
    phi = res["shapley_values_eur"]
    # Symmetry: p1 == p2 == 2.50; Dummy: 0.0
    assert phi["p1"] == pytest.approx(2.5, abs=1e-12)
    assert phi["p2"] == pytest.approx(2.5, abs=1e-12)
    assert phi["dummy"] == 0.0

    axioms = res["axioms"]
    assert axioms["efficiency_satisfied"] is True
    assert axioms["individually_rational"] is True
    assert axioms["core_stable"] is True
    assert axioms["max_core_violation_eur"] == 0.0
    assert axioms["most_blocking_coalition"] is None


def test_shapley_glove_game_detects_core_instability() -> None:
    """1 producer + 2 consumers (Glove Game) gives exact (20/3, 5/3, 5/3) and detects core violation."""
    payload: dict[str, Any] = {
        "members": [
            {"member_id": "seller", "demand_kwh": [0.0], "generation_kwh": [10.0]},
            {"member_id": "buyer_1", "demand_kwh": [10.0], "generation_kwh": [0.0]},
            {"member_id": "buyer_2", "demand_kwh": [10.0], "generation_kwh": [0.0]},
        ],
        "retail_import_eur_per_kwh": 1.10,
        "feed_in_eur_per_kwh": 0.10,
    }
    res = compute_shapley_allocation(payload)
    phi = res["shapley_values_eur"]

    # Unit spread = 1.0 EUR/kWh; v(N) = 10.0 EUR
    assert res["grand_coalition_surplus_eur"] == pytest.approx(10.0, abs=1e-12)
    assert phi["seller"] == pytest.approx(20.0 / 3.0, abs=1e-12)
    assert phi["buyer_1"] == pytest.approx(5.0 / 3.0, abs=1e-12)
    assert phi["buyer_2"] == pytest.approx(5.0 / 3.0, abs=1e-12)

    axioms = res["axioms"]
    assert axioms["efficiency_satisfied"] is True
    assert axioms["individually_rational"] is True
    # Coalition {seller, buyer_1} gets 25/3 < 10 -> core violation = 5/3
    assert axioms["core_stable"] is False
    assert axioms["max_core_violation_eur"] == pytest.approx(5.0 / 3.0, abs=1e-12)
    assert axioms["most_blocking_coalition"] is not None
    assert "seller" in axioms["most_blocking_coalition"]
    assert len(axioms["most_blocking_coalition"]) == 2


def test_shapley_with_shared_community_asset_and_zero_spread() -> None:
    """Shapley handles shared community PV co-ownership and zero-spread horizons."""
    payload: dict[str, Any] = {
        "community_generation_kwh": [10.0],
        "members": [
            {"member_id": "m1", "demand_kwh": [10.0], "static_share": 0.5},
            {"member_id": "m2", "demand_kwh": [0.0], "static_share": 0.5},
        ],
        "retail_import_eur_per_kwh": 0.30,
        "feed_in_eur_per_kwh": 0.10,
    }
    res = compute_shapley_allocation(payload)
    # v({m1}) = 5*0.2 = 1.0, v({m2}) = 0.0, v({m1,m2}) = 10*0.2 = 2.0
    # phi_m1 = 1.5, phi_m2 = 0.5
    assert res["shapley_values_eur"]["m1"] == pytest.approx(1.5, abs=1e-12)
    assert res["shapley_values_eur"]["m2"] == pytest.approx(0.5, abs=1e-12)
    assert res["axioms"]["core_stable"] is True

    # Zero-spread (feed_in >= retail) -> v(N) == 0
    zero_spread = compute_shapley_allocation(
        {
            "members": [
                {"member_id": "a", "demand_kwh": [10.0], "generation_kwh": [0.0]},
                {"member_id": "b", "demand_kwh": [0.0], "generation_kwh": [10.0]},
            ],
            "retail_import_eur_per_kwh": 0.10,
            "feed_in_eur_per_kwh": 0.15,
        }
    )
    assert zero_spread["grand_coalition_surplus_eur"] == 0.0
    assert zero_spread["shapley_values_eur"] == {"a": 0.0, "b": 0.0}
    assert zero_spread["axioms"]["efficiency_satisfied"] is True
    assert zero_spread["axioms"]["core_stable"] is True


def test_shapley_exact_boundary_12_members() -> None:
    """N == 12 still runs exact O(N * 2^N) enumeration cleanly."""
    members: list[dict[str, Any]] = []
    for idx in range(12):
        if idx < 6:
            members.append(
                {
                    "member_id": f"prod_{idx}",
                    "demand_kwh": [0.0],
                    "generation_kwh": [5.0],
                }
            )
        else:
            members.append(
                {
                    "member_id": f"cons_{idx}",
                    "demand_kwh": [5.0],
                    "generation_kwh": [0.0],
                }
            )
    res = compute_shapley_allocation(
        {
            "members": members,
            "retail_import_eur_per_kwh": 0.30,
            "feed_in_eur_per_kwh": 0.10,
        }
    )
    assert res["method"] == "exact"
    assert res["member_count"] == 12
    # v(N) = 30 * 0.20 = 6.0 EUR; completely symmetric 6 producers & 6 consumers -> 0.50 each
    assert res["grand_coalition_surplus_eur"] == pytest.approx(6.0, abs=1e-12)
    for val in res["shapley_values_eur"].values():
        assert val == pytest.approx(0.5, abs=1e-12)
    assert res["axioms"]["efficiency_satisfied"] is True
    assert res["axioms"]["individually_rational"] is True
    assert res["axioms"]["core_stable"] is True


def test_shapley_monte_carlo_15_members_deterministic() -> None:
    """N = 15 triggers seeded Monte-Carlo Shapley with exact efficiency and determinism."""
    members: list[dict[str, Any]] = []
    for idx in range(7):
        members.append(
            {
                "member_id": f"p_{idx}",
                "demand_kwh": [1.0, 4.0],
                "generation_kwh": [6.0, 0.0],
            }
        )
    for idx in range(7):
        members.append(
            {
                "member_id": f"c_{idx}",
                "demand_kwh": [5.0, 1.0],
                "generation_kwh": [0.0, 4.0],
            }
        )
    members.append(
        {
            "member_id": "dummy_15",
            "demand_kwh": [0.0, 0.0],
            "generation_kwh": [0.0, 0.0],
        }
    )

    payload: dict[str, Any] = {
        "members": members,
        "retail_import_eur_per_kwh": 0.32,
        "feed_in_eur_per_kwh": 0.08,
        "seed": 42,
        "samples": 2000,
    }
    res_1 = compute_shapley_allocation(payload)
    res_2 = compute_shapley_allocation(payload)
    res_other_seed = compute_shapley_allocation(dict(payload, seed=99))

    assert res_1["method"] == "monte_carlo"
    assert res_1["seed"] == 42
    assert res_1["samples"] == 2000
    assert res_1["shapley_values_eur"] == res_2["shapley_values_eur"]
    assert res_1["shapley_values_eur"] != res_other_seed["shapley_values_eur"]
    assert res_1["shapley_values_eur"]["dummy_15"] == 0.0
    assert res_1["axioms"]["efficiency_satisfied"] is True
    assert res_1["axioms"]["individually_rational"] is True
    assert res_1["axioms"]["core_stable"] is None

    # Zero-pool Monte Carlo early exit
    zero_mc = compute_shapley_allocation(
        {
            "members": [
                {"member_id": f"m_{i}", "demand_kwh": [1.0]} for i in range(15)
            ],
            "retail_import_eur_per_kwh": 0.30,
            "feed_in_eur_per_kwh": 0.10,
        }
    )
    assert zero_mc["method"] == "monte_carlo"
    assert zero_mc["grand_coalition_surplus_eur"] == 0.0
    assert all(v == 0.0 for v in zero_mc["shapley_values_eur"].values())


# ---------------------------------------------------------------------------
# 4. Fairness metrics: Jain's index & Gini coefficient
# ---------------------------------------------------------------------------


def test_fairness_metrics_jain_and_gini_identities() -> None:
    """Verify exact analytical Jain and Gini values on canonical distributions."""
    # Equal shares -> Jain = 1.0, Gini = 0.0
    eq = compute_fairness_metrics(
        {"savings_eur": [25.0, 25.0, 25.0, 25.0], "allocated_kwh": [100.0] * 4}
    )
    assert eq["jain_index_savings"] == pytest.approx(1.0, abs=1e-12)
    assert eq["gini_savings"] == pytest.approx(0.0, abs=1e-12)
    assert eq["jain_index_savings_per_kwh"] == pytest.approx(1.0, abs=1e-12)
    assert eq["gini_savings_per_kwh"] == pytest.approx(0.0, abs=1e-12)

    # Single winner among 4 -> Jain = 1/4 = 0.25, Gini = (n-1)/n = 0.75
    winner = compute_fairness_metrics({"savings_eur": [100.0, 0.0, 0.0, 0.0]})
    assert winner["jain_index_savings"] == pytest.approx(0.25, abs=1e-12)
    assert winner["gini_savings"] == pytest.approx(0.75, abs=1e-12)
    assert winner["jain_index_savings_per_kwh"] is None
    assert winner["gini_savings_per_kwh"] is None

    # All zeros -> Jain = 1.0 (safe handling), Gini = 0.0
    zeros = compute_fairness_metrics(
        {"savings_eur": [0.0, 0.0, 0.0], "savings_per_kwh_eur": [0.0, 0.0, 0.0]}
    )
    assert zeros["jain_index_savings"] == 1.0
    assert zeros["gini_savings"] == 0.0
    assert zeros["jain_index_savings_per_kwh"] == 1.0
    assert zeros["gini_savings_per_kwh"] == 0.0

    # Single member -> Jain = 1.0, Gini = 0.0
    single = compute_fairness_metrics(
        {"members": [{"savings_eur": 42.0, "energy_kwh": 210.0}]}
    )
    assert single["jain_index_savings"] == 1.0
    assert single["gini_savings"] == 0.0
    assert single["savings_per_kwh_eur"] == pytest.approx([0.2], abs=1e-12)

    # Member dicts without energy basis
    no_energy = compute_fairness_metrics(
        {"members": [{"savings_eur": 10.0}, {"savings_eur": 30.0}]}
    )
    assert no_energy["jain_index_savings_per_kwh"] is None
    assert no_energy["gini_savings_per_kwh"] is None


# ---------------------------------------------------------------------------
# 5. Unified orchestrator: evaluate_energy_sharing
# ---------------------------------------------------------------------------


def test_evaluate_energy_sharing_end_to_end() -> None:
    """Unified orchestrator runs allocation, settlement, Shapley, fairness, and receipt."""
    payload: dict[str, Any] = {
        "key_type": "dynamic_proportional",
        "community_generation_kwh": [4.0, 8.0, 2.0, 0.0],
        "members": [
            {
                "member_id": "house_1",
                "demand_kwh": [2.0, 3.0, 4.0, 5.0],
                "generation_kwh": [8.0, 6.0, 1.0, 0.0],
            },
            {
                "member_id": "house_2",
                "demand_kwh": [6.0, 7.0, 3.0, 4.0],
                "generation_kwh": [0.0, 1.0, 0.0, 0.0],
            },
            {
                "member_id": "house_3",
                "demand_kwh": [4.0, 5.0, 6.0, 3.0],
                "generation_kwh": [0.0, 0.0, 0.0, 0.0],
            },
        ],
        "retail_import_eur_per_kwh": 0.30,
        "feed_in_eur_per_kwh": 0.08,
        "community_sharing_eur_per_kwh": 0.19,
        "local_grid_fee_discount_eur_per_kwh": 0.02,
    }
    report = evaluate_energy_sharing(payload)

    receipt = report["conservation_receipt"]
    assert receipt["energy_conserved"] is True
    assert receipt["financial_conserved"] is True
    assert receipt["individually_rational"] is True
    assert receipt["shapley_efficiency_satisfied"] is True
    assert receipt["shapley_individually_rational"] is True
    assert receipt["all_conservation_checks_passed"] is True

    assert report["shapley"] is not None
    assert report["shapley_comparison"] is not None
    assert report["fairness"]["jain_index_savings"] > 0.0
    assert 0.0 <= report["fairness"]["gini_savings"] <= 1.0
    # Total savings of dynamic settlement matches grand coalition surplus v(N)
    assert report["settlement"]["total_community_savings_eur"] == pytest.approx(
        report["shapley"]["grand_coalition_surplus_eur"], abs=1e-12
    )


# ---------------------------------------------------------------------------
# 6. Strict NaN / Inf / bool / negative / domain validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_val", [math.nan, math.inf, -math.inf, True, False, -1.0, "10"]
)
def test_validation_rejects_bad_numeric_values(bad_val: Any) -> None:
    """Reject NaN, Inf, bool, negative numbers, and strings in numeric inputs."""
    with pytest.raises(ValueError):
        allocate_shared_energy(
            {
                "key_type": "dynamic_proportional",
                "members": [{"member_id": "a", "demand_kwh": [bad_val]}],
            }
        )

    with pytest.raises(ValueError):
        settle_community_bills(
            {
                "members": [{"member_id": "a", "demand_kwh": [5.0]}],
                "retail_import_eur_per_kwh": bad_val,
                "feed_in_eur_per_kwh": 0.05,
            }
        )


def test_validation_domain_and_structure_errors() -> None:
    """Comprehensive structural & domain validation checks across all 5 functions."""
    # Non-dict payloads
    with pytest.raises(ValueError):
        allocate_shared_energy("not a dict")  # type: ignore[arg-type]

    # Invalid key_type
    with pytest.raises(ValueError):
        allocate_shared_energy(
            {
                "key_type": "unknown",
                "members": [{"member_id": "a", "demand_kwh": [1.0]}],
            }
        )

    # Empty or invalid members
    with pytest.raises(ValueError):
        allocate_shared_energy({"members": []})
    with pytest.raises(ValueError):
        allocate_shared_energy({"members": "bad"})
    with pytest.raises(ValueError):
        allocate_shared_energy({"members": ["not_a_dict"]})

    # Invalid / duplicate member_id
    with pytest.raises(ValueError):
        allocate_shared_energy({"members": [{"member_id": " ", "demand_kwh": [1.0]}]})
    with pytest.raises(ValueError):
        allocate_shared_energy(
            {
                "members": [
                    {"member_id": "dup", "demand_kwh": [1.0]},
                    {"member_id": "dup", "demand_kwh": [2.0]},
                ]
            }
        )

    # Missing / empty / mismatched demand_kwh and generation_kwh
    with pytest.raises(ValueError):
        allocate_shared_energy({"members": [{"member_id": "a"}]})
    with pytest.raises(ValueError):
        allocate_shared_energy({"members": [{"member_id": "a", "demand_kwh": []}]})
    with pytest.raises(ValueError):
        allocate_shared_energy({"members": [{"member_id": "a", "demand_kwh": "123"}]})
    with pytest.raises(ValueError):
        allocate_shared_energy(
            {
                "members": [
                    {"member_id": "a", "demand_kwh": [1.0, 2.0]},
                    {"member_id": "b", "demand_kwh": [1.0]},
                ]
            }
        )
    with pytest.raises(ValueError):
        allocate_shared_energy(
            {
                "members": [
                    {
                        "member_id": "a",
                        "demand_kwh": [1.0, 2.0],
                        "generation_kwh": [0.5],
                    }
                ]
            }
        )

    # Static share missing or not summing to 1.0
    with pytest.raises(ValueError):
        allocate_shared_energy(
            {
                "key_type": "static",
                "members": [{"member_id": "a", "demand_kwh": [1.0]}],
            }
        )
    with pytest.raises(ValueError):
        allocate_shared_energy(
            {
                "key_type": "static",
                "members": [
                    {"member_id": "a", "demand_kwh": [1.0], "static_share": 0.4},
                    {"member_id": "b", "demand_kwh": [1.0], "static_share": 0.4},
                ],
            }
        )

    # Invalid priority_tier (bool, float, negative)
    for bad_tier in (True, 1.5, -1):
        with pytest.raises(ValueError):
            allocate_shared_energy(
                {
                    "key_type": "priority_weighted",
                    "members": [
                        {
                            "member_id": "a",
                            "demand_kwh": [1.0],
                            "priority_tier": bad_tier,
                        }
                    ],
                }
            )

    # Settlement missing tariffs, bad allocation, bad tariff sequence
    with pytest.raises(ValueError):
        settle_community_bills({"allocation": "bad"})
    with pytest.raises(ValueError):
        settle_community_bills(
            {
                "members": [{"member_id": "a", "demand_kwh": [1.0]}],
                "feed_in_eur_per_kwh": 0.05,
            }
        )
    with pytest.raises(ValueError):
        settle_community_bills(
            {
                "members": [{"member_id": "a", "demand_kwh": [1.0]}],
                "retail_import_eur_per_kwh": 0.25,
            }
        )
    with pytest.raises(ValueError):
        settle_community_bills(
            {
                "members": [{"member_id": "a", "demand_kwh": [1.0, 2.0]}],
                "retail_import_eur_per_kwh": [0.25],
                "feed_in_eur_per_kwh": 0.05,
            }
        )
    with pytest.raises(ValueError):
        settle_community_bills(
            {
                "members": [{"member_id": "a", "demand_kwh": [1.0]}],
                "retail_import_eur_per_kwh": "0.25",
                "feed_in_eur_per_kwh": 0.05,
            }
        )

    # Shapley missing tariffs / bad seed or samples
    with pytest.raises(ValueError):
        compute_shapley_allocation(
            {"members": [{"member_id": "a", "demand_kwh": [1.0]}]}
        )
    with pytest.raises(ValueError):
        compute_shapley_allocation(
            {
                "members": [{"member_id": "a", "demand_kwh": [1.0]}],
                "retail_import_eur_per_kwh": 0.30,
            }
        )
    with pytest.raises(ValueError):
        compute_shapley_allocation(
            {
                "members": [{"member_id": "a", "demand_kwh": [1.0]}],
                "retail_import_eur_per_kwh": 0.30,
                "feed_in_eur_per_kwh": 0.10,
                "samples": 0,
            }
        )

    # Fairness validation errors
    with pytest.raises(ValueError):
        compute_fairness_metrics({})
    with pytest.raises(ValueError):
        compute_fairness_metrics({"members": []})
    with pytest.raises(ValueError):
        compute_fairness_metrics({"members": "bad"})
    with pytest.raises(ValueError):
        compute_fairness_metrics({"members": ["bad"]})
    with pytest.raises(ValueError):
        compute_fairness_metrics({"members": [{}]})

    # Orchestrator include_shapley must be bool
    with pytest.raises(ValueError):
        evaluate_energy_sharing(
            {
                "members": [{"member_id": "a", "demand_kwh": [1.0]}],
                "retail_import_eur_per_kwh": 0.30,
                "feed_in_eur_per_kwh": 0.10,
                "include_shapley": "yes",
            }
        )
