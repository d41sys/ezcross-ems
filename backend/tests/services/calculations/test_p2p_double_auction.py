"""Comprehensive unit, property, DSIC, HiGHS cross-check, and fuzz tests for
app.services.calculations.p2p_double_auction.
"""

from __future__ import annotations

import ast
import copy
import math
import random
from pathlib import Path
from typing import Any

import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import p2p_double_auction as mod
from app.services.calculations.p2p_double_auction import (
    clear_mcafee_double_auction,
    clear_pay_as_bid_double_auction,
    clear_ptdf_lmp_market,
    clear_uniform_double_auction,
    compute_fairness_indices,
    compute_ptdf_matrix,
    simulate_p2p_community_market,
)

_MODULE_PATH = Path(mod.__file__).resolve()
_ALLOWED_IMPORTS = frozenset(
    {"__future__", "collections.abc", "dataclasses", "math", "typing"}
)


# ---------------------------------------------------------------------------
# 1. AST purity & zero bare sum() enforcement
# ---------------------------------------------------------------------------


def test_module_ast_purity_stdlib_only_and_zero_bare_sum() -> None:
    source = _MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(_MODULE_PATH))

    imported_modules: set[str] = set()
    bare_sum_calls: list[int] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module is not None:
                imported_modules.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                bare_sum_calls.append(node.lineno)

    assert imported_modules <= _ALLOWED_IMPORTS, (
        f"Disallowed imports found: {imported_modules - _ALLOWED_IMPORTS}"
    )
    assert bare_sum_calls == [], f"Bare sum() calls found on lines: {bare_sum_calls}"

    # Verify all public symbols in __all__ are fully typed functions
    public_names = set(mod.__all__)
    func_defs = {
        node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)
    }
    for name in public_names:
        assert name in func_defs
        fn = func_defs[name]
        assert fn.returns is not None
        for arg in fn.args.args:
            assert arg.annotation is not None


# ---------------------------------------------------------------------------
# 2. Uniform-Price k-Double Auction
# ---------------------------------------------------------------------------


def test_uniform_double_auction_k_parameter_exact_price_interval() -> None:
    # Bids: b1=0.40 (5), b2=0.30 (5), b3=0.18 (5)
    # Asks: a1=0.10 (5), a2=0.20 (5), a3=0.35 (5)
    # Crossing at Q* = 10 kWh: b_k = 0.30, a_k = 0.20, b_{k+1} = 0.18, a_{k+1} = 0.35
    # Exact Walrasian interval: [max(0.20, 0.18), min(0.30, 0.35)] = [0.20, 0.30]
    bids = [
        {
            "order_id": "b1",
            "agent_id": "B1",
            "price_eur_per_kwh": 0.40,
            "quantity_kwh": 5.0,
        },
        {
            "order_id": "b2",
            "agent_id": "B2",
            "price_eur_per_kwh": 0.30,
            "quantity_kwh": 5.0,
        },
        {
            "order_id": "b3",
            "agent_id": "B3",
            "price_eur_per_kwh": 0.18,
            "quantity_kwh": 5.0,
        },
    ]
    asks = [
        {
            "order_id": "a1",
            "agent_id": "S1",
            "price_eur_per_kwh": 0.10,
            "quantity_kwh": 5.0,
        },
        {
            "order_id": "a2",
            "agent_id": "S2",
            "price_eur_per_kwh": 0.20,
            "quantity_kwh": 5.0,
        },
        {
            "order_id": "a3",
            "agent_id": "S3",
            "price_eur_per_kwh": 0.35,
            "quantity_kwh": 5.0,
        },
    ]

    for k in (0.0, 0.25, 0.5, 0.75, 1.0):
        res = clear_uniform_double_auction({"bids": bids, "asks": asks, "k_factor": k})
        expected_p = 0.20 + k * (0.30 - 0.20)
        assert res["cleared_volume_kwh"] == pytest.approx(10.0, abs=1e-12)
        assert res["cleared_buy_kwh"] == pytest.approx(
            res["cleared_sell_kwh"], abs=1e-12
        )
        assert res["price_interval_eur_per_kwh"] == pytest.approx(
            [0.20, 0.30], abs=1e-12
        )
        assert res["clearing_price_eur_per_kwh"] == pytest.approx(expected_p, abs=1e-12)
        # Total welfare = 5*(0.40-0.10) + 5*(0.30-0.20) = 1.50 + 0.50 = 2.00 EUR
        assert res["social_welfare_eur"] == pytest.approx(2.0, abs=1e-12)
        assert res["platform_budget_surplus_eur"] == pytest.approx(0.0, abs=1e-12)
        assert res["buyer_surplus_eur"] >= 0.0
        assert res["seller_surplus_eur"] >= 0.0
        assert res["invariants"]["volume_balanced"] is True
        assert res["invariants"]["individually_rational"] is True
        assert res["invariants"]["zero_budget_deficit"] is True
        assert res["invariants"]["dsic_mechanism"] is False


def test_uniform_double_auction_tie_breaking_pro_rata_and_priority() -> None:
    # Total supply at 0.10 is 6 kWh; 3 tied buyers at 0.25 request 2, 4, 6 kWh (total 12)
    bids = [
        {
            "order_id": "b_c",
            "agent_id": "BC",
            "price_eur_per_kwh": 0.25,
            "quantity_kwh": 6.0,
            "priority": 2,
        },
        {
            "order_id": "b_a",
            "agent_id": "BA",
            "price_eur_per_kwh": 0.25,
            "quantity_kwh": 2.0,
            "priority": 1,
        },
        {
            "order_id": "b_b",
            "agent_id": "BB",
            "price_eur_per_kwh": 0.25,
            "quantity_kwh": 4.0,
            "priority": 1,
        },
    ]
    asks = [
        {
            "order_id": "a1",
            "agent_id": "S1",
            "price_eur_per_kwh": 0.10,
            "quantity_kwh": 6.0,
        },
    ]

    res_pr = clear_uniform_double_auction(
        {"bids": bids, "asks": asks, "tie_breaking": "pro_rata"}
    )
    alloc_pr = {b["order_id"]: b["cleared_kwh"] for b in res_pr["cleared_bids"]}
    assert res_pr["clearing_price_eur_per_kwh"] == pytest.approx(0.25, abs=1e-12)
    assert alloc_pr["b_a"] == pytest.approx(1.0, abs=1e-12)
    assert alloc_pr["b_b"] == pytest.approx(2.0, abs=1e-12)
    assert alloc_pr["b_c"] == pytest.approx(3.0, abs=1e-12)

    res_dp = clear_uniform_double_auction(
        {"bids": bids, "asks": asks, "tie_breaking": "deterministic_priority"}
    )
    alloc_dp = {b["order_id"]: b["cleared_kwh"] for b in res_dp["cleared_bids"]}
    # Priority 1 orders ("b_a" then "b_b") fill 2 + 4 = 6 kWh; priority 2 ("b_c") gets 0
    assert alloc_dp["b_a"] == pytest.approx(2.0, abs=1e-12)
    assert alloc_dp["b_b"] == pytest.approx(4.0, abs=1e-12)
    assert alloc_dp["b_c"] == pytest.approx(0.0, abs=1e-12)


def test_uniform_double_auction_no_trade_empty_and_negative_prices() -> None:
    empty_res = clear_uniform_double_auction({"bids": [], "asks": []})
    assert empty_res["cleared_volume_kwh"] == 0.0
    assert empty_res["clearing_price_eur_per_kwh"] is None

    no_cross = clear_uniform_double_auction(
        {
            "bids": [
                {"order_id": "b1", "price_eur_per_kwh": 0.10, "quantity_kwh": 5.0}
            ],
            "asks": [
                {"order_id": "a1", "price_eur_per_kwh": 0.20, "quantity_kwh": 5.0}
            ],
        }
    )
    assert no_cross["cleared_volume_kwh"] == 0.0
    assert no_cross["clearing_price_eur_per_kwh"] is None
    assert no_cross["invariants"]["individually_rational"] is True

    # Negative renewable curtailment prices: buyer pays -0.02, seller accepts -0.05
    neg = clear_uniform_double_auction(
        {
            "bids": [
                {"order_id": "b1", "price_eur_per_kwh": -0.02, "quantity_kwh": 4.0}
            ],
            "asks": [
                {"order_id": "a1", "price_eur_per_kwh": -0.05, "quantity_kwh": 4.0}
            ],
            "k_factor": 0.5,
        }
    )
    assert neg["cleared_volume_kwh"] == pytest.approx(4.0, abs=1e-12)
    assert neg["clearing_price_eur_per_kwh"] == pytest.approx(-0.035, abs=1e-12)
    assert neg["social_welfare_eur"] == pytest.approx(4.0 * 0.03, abs=1e-12)
    assert neg["invariants"]["individually_rational"] is True


# ---------------------------------------------------------------------------
# 3. Pay-as-Bid (Discriminatory) Double Auction
# ---------------------------------------------------------------------------


def test_pay_as_bid_matched_pairs_and_settlement_rules() -> None:
    bids = [
        {
            "order_id": "b1",
            "agent_id": "B1",
            "price_eur_per_kwh": 0.40,
            "quantity_kwh": 6.0,
        },
        {
            "order_id": "b2",
            "agent_id": "B2",
            "price_eur_per_kwh": 0.26,
            "quantity_kwh": 4.0,
        },
        {
            "order_id": "b3",
            "agent_id": "B3",
            "price_eur_per_kwh": 0.12,
            "quantity_kwh": 5.0,
        },
    ]
    asks = [
        {
            "order_id": "a1",
            "agent_id": "S1",
            "price_eur_per_kwh": 0.10,
            "quantity_kwh": 4.0,
        },
        {
            "order_id": "a2",
            "agent_id": "S2",
            "price_eur_per_kwh": 0.20,
            "quantity_kwh": 6.0,
        },
        {
            "order_id": "a3",
            "agent_id": "S3",
            "price_eur_per_kwh": 0.30,
            "quantity_kwh": 5.0,
        },
    ]

    # Bilateral midpoint (k=0.5): pairs (b1,a1)=4, (b1,a2)=2, (b2,a2)=4 => Q*=10
    res_mid = clear_pay_as_bid_double_auction(
        {"bids": bids, "asks": asks, "settlement_rule": "bilateral_k", "k_factor": 0.5}
    )
    assert res_mid["cleared_volume_kwh"] == pytest.approx(10.0, abs=1e-12)
    assert len(res_mid["matched_pairs"]) == 3
    # Expected spread = 4*(0.40-0.10) + 2*(0.40-0.20) + 4*(0.26-0.20) = 1.20 + 0.40 + 0.24 = 1.84
    assert res_mid["total_bid_ask_spread_eur"] == pytest.approx(1.84, abs=1e-12)
    assert res_mid["social_welfare_eur"] == pytest.approx(1.84, abs=1e-12)
    assert res_mid["buyer_surplus_eur"] == pytest.approx(0.92, abs=1e-12)
    assert res_mid["seller_surplus_eur"] == pytest.approx(0.92, abs=1e-12)
    assert res_mid["platform_budget_surplus_eur"] == pytest.approx(0.0, abs=1e-12)

    # Pure bid-ask spread settlement: buyers pay bid, sellers receive ask, platform keeps spread
    res_spread = clear_pay_as_bid_double_auction(
        {"bids": bids, "asks": asks, "settlement_rule": "bid_ask_spread"}
    )
    assert res_spread["cleared_volume_kwh"] == pytest.approx(10.0, abs=1e-12)
    assert res_spread["buyer_surplus_eur"] == pytest.approx(0.0, abs=1e-12)
    assert res_spread["seller_surplus_eur"] == pytest.approx(0.0, abs=1e-12)
    assert res_spread["platform_budget_surplus_eur"] == pytest.approx(1.84, abs=1e-12)
    assert res_spread["social_welfare_eur"] == pytest.approx(1.84, abs=1e-12)
    assert res_spread["volume_weighted_buy_price_eur_per_kwh"] == pytest.approx(
        (6.0 * 0.40 + 4.0 * 0.26) / 10.0, abs=1e-12
    )
    assert res_spread["volume_weighted_sell_price_eur_per_kwh"] == pytest.approx(
        (4.0 * 0.10 + 6.0 * 0.20) / 10.0, abs=1e-12
    )

    # Matches uniform-price social welfare & volume exactly
    res_uni = clear_uniform_double_auction({"bids": bids, "asks": asks})
    assert res_mid["social_welfare_eur"] == pytest.approx(
        res_uni["social_welfare_eur"], abs=1e-12
    )

    # No-trade Pay-as-Bid
    no_trade = clear_pay_as_bid_double_auction(
        {
            "bids": [
                {"order_id": "b1", "price_eur_per_kwh": 0.05, "quantity_kwh": 2.0}
            ],
            "asks": [
                {"order_id": "a1", "price_eur_per_kwh": 0.20, "quantity_kwh": 2.0}
            ],
        }
    )
    assert no_trade["cleared_volume_kwh"] == 0.0
    assert no_trade["matched_pairs"] == []
    assert no_trade["volume_weighted_buy_price_eur_per_kwh"] is None


@pytest.mark.parametrize(
    ("bid_quantities", "supply"),
    [([1.0] * 10, 5e-12), ([100.0] + [0.001] * 5_000, 1e-7)],
)
def test_pay_as_bid_settles_all_positive_pro_rata_shares(
    bid_quantities: list[float], supply: float
) -> None:
    result = clear_pay_as_bid_double_auction(
        {
            "bids": [
                {"order_id": f"b{i}", "price_eur_per_kwh": 0.25, "quantity_kwh": q}
                for i, q in enumerate(bid_quantities)
            ],
            "asks": [
                {"order_id": "a", "price_eur_per_kwh": 0.10, "quantity_kwh": supply}
            ],
        }
    )

    assert result["cleared_volume_kwh"] == pytest.approx(supply, rel=1e-12, abs=0)
    demand = math.fsum(bid_quantities)
    for cleared, requested in zip(result["cleared_bids"], bid_quantities, strict=True):
        assert cleared["cleared_kwh"] == pytest.approx(
            supply * (requested / demand), rel=1e-10, abs=0
        )
        assert cleared["effective_price_eur_per_kwh"] == pytest.approx(0.175)


# ---------------------------------------------------------------------------
# 4. McAfee (1992) DSIC Double Auction & Truthfulness Verification
# ---------------------------------------------------------------------------


def test_mcafee_double_auction_full_efficiency_and_trade_reduction_cases() -> None:
    # Case A: p0 in [a_k, b_k] -> all k=2 pairs trade at p0, zero platform surplus, eff=1.0
    bids_a = [
        {"order_id": "b1", "price_eur_per_kwh": 0.50, "quantity_kwh": 1.0},
        {"order_id": "b2", "price_eur_per_kwh": 0.40, "quantity_kwh": 1.0},
        {"order_id": "b3", "price_eur_per_kwh": 0.25, "quantity_kwh": 1.0},
    ]
    asks_a = [
        {"order_id": "a1", "price_eur_per_kwh": 0.10, "quantity_kwh": 1.0},
        {"order_id": "a2", "price_eur_per_kwh": 0.20, "quantity_kwh": 1.0},
        {"order_id": "a3", "price_eur_per_kwh": 0.35, "quantity_kwh": 1.0},
    ]
    res_a = clear_mcafee_double_auction({"bids": bids_a, "asks": asks_a})
    assert res_a["trade_reduced"] is False
    assert res_a["p0_eur_per_kwh"] == pytest.approx(0.30, abs=1e-12)
    assert res_a["buyer_price_eur_per_kwh"] == pytest.approx(0.30, abs=1e-12)
    assert res_a["seller_price_eur_per_kwh"] == pytest.approx(0.30, abs=1e-12)
    assert res_a["cleared_volume_kwh"] == pytest.approx(2.0, abs=1e-12)
    assert res_a["platform_budget_surplus_eur"] == pytest.approx(0.0, abs=1e-12)
    assert res_a["efficiency_ratio"] == pytest.approx(1.0, abs=1e-12)
    assert res_a["invariants"]["dsic_mechanism"] is True

    # Case B: p0 = (0.25 + 0.65)/2 = 0.45 > b_2 = 0.40 -> trade reduction!
    # Only k-1 = 1 pair trades: buyer pays b_2 = 0.40, seller receives a_2 = 0.20,
    # platform budget surplus = 1.0 * (0.40 - 0.20) = 0.20 EUR.
    asks_b = [
        {"order_id": "a1", "price_eur_per_kwh": 0.10, "quantity_kwh": 1.0},
        {"order_id": "a2", "price_eur_per_kwh": 0.20, "quantity_kwh": 1.0},
        {"order_id": "a3", "price_eur_per_kwh": 0.65, "quantity_kwh": 1.0},
    ]
    res_b = clear_mcafee_double_auction({"bids": bids_a, "asks": asks_b})
    assert res_b["trade_reduced"] is True
    assert res_b["p0_eur_per_kwh"] == pytest.approx(0.45, abs=1e-12)
    assert res_b["buyer_price_eur_per_kwh"] == pytest.approx(0.40, abs=1e-12)
    assert res_b["seller_price_eur_per_kwh"] == pytest.approx(0.20, abs=1e-12)
    assert res_b["cleared_volume_kwh"] == pytest.approx(1.0, abs=1e-12)
    assert res_b["platform_budget_surplus_eur"] == pytest.approx(0.20, abs=1e-12)
    assert res_b["walrasian_welfare_eur"] == pytest.approx(0.60, abs=1e-12)
    assert res_b["social_welfare_eur"] == pytest.approx(0.40, abs=1e-12)
    assert res_b["efficiency_ratio"] == pytest.approx(0.40 / 0.60, abs=1e-12)
    assert res_b["invariants"]["weakly_budget_balanced"] is True
    assert res_b["invariants"]["individually_rational"] is True

    # Case C: k = 1 and no (k+1) pair -> trade reduction leaves 0 volume
    res_c = clear_mcafee_double_auction(
        {
            "bids": [
                {"order_id": "b1", "price_eur_per_kwh": 0.50, "quantity_kwh": 2.0}
            ],
            "asks": [
                {"order_id": "a1", "price_eur_per_kwh": 0.10, "quantity_kwh": 2.0}
            ],
        }
    )
    assert res_c["trade_reduced"] is True
    assert res_c["cleared_volume_kwh"] == 0.0
    assert res_c["walrasian_welfare_eur"] == pytest.approx(0.80, abs=1e-12)
    assert res_c["efficiency_ratio"] == pytest.approx(0.0, abs=1e-12)


@pytest.mark.parametrize(
    ("bid_quantities", "ask_quantities", "trade_reduced", "volume"),
    [
        ([1.0] * 4_000, [1.0 + 9e-13] * 4_000, True, 3_999.0),
        ([1.0, 1.0], [0.6, 1.4], False, 2.0),
        # 0.1 + 0.2 != 0.3 in binary; rounding noise must not force a reduction.
        ([0.1, 0.2], [0.3], False, 0.3),
        ([0.7, 0.1], [0.8], False, 0.8),
        ([1.1, 2.2], [3.3], False, 3.3),
    ],
)
def test_mcafee_full_clear_requires_equal_total_volume(
    bid_quantities: list[float],
    ask_quantities: list[float],
    trade_reduced: bool,
    volume: float,
) -> None:
    bids = [
        {"order_id": f"b{i}", "price_eur_per_kwh": 0.50, "quantity_kwh": q}
        for i, q in enumerate(bid_quantities)
    ]
    asks = [
        {"order_id": f"a{i}", "price_eur_per_kwh": 0.10, "quantity_kwh": q}
        for i, q in enumerate(ask_quantities)
    ]
    bids.append(
        {"order_id": "outside_bid", "price_eur_per_kwh": 0.05, "quantity_kwh": 1.0}
    )
    asks.append(
        {"order_id": "outside_ask", "price_eur_per_kwh": 0.55, "quantity_kwh": 1.0}
    )

    result = clear_mcafee_double_auction({"bids": bids, "asks": asks})

    assert result["trade_reduced"] is trade_reduced
    assert result["cleared_buy_kwh"] == pytest.approx(volume, rel=0, abs=1e-12)
    assert result["cleared_sell_kwh"] == pytest.approx(volume, rel=0, abs=1e-12)
    assert result["invariants"]["volume_balanced"]
    assert result["invariants"]["weakly_budget_balanced"]


def test_mcafee_dsic_truthfulness_120_randomized_unilateral_deviation_trials() -> None:
    """Verify DSIC across 120 randomized trials (60 equal-lot + 60 heterogeneous divisible):
    no buyer or seller can strictly increase utility by misreporting price.
    """
    rng = random.Random(313_1992)

    for trial in range(120):
        equal_lots = trial < 60
        nb = rng.randint(2, 6)
        ns = rng.randint(2, 6)
        lot = float(rng.randint(1, 5))

        bids: list[dict[str, Any]] = [
            {
                "order_id": f"b{i}",
                "agent_id": f"B{i}",
                "price_eur_per_kwh": round(rng.uniform(0.05, 0.80), 3),
                "quantity_kwh": lot if equal_lots else float(rng.randint(1, 6)),
            }
            for i in range(nb)
        ]
        asks: list[dict[str, Any]] = [
            {
                "order_id": f"a{j}",
                "agent_id": f"S{j}",
                "price_eur_per_kwh": round(rng.uniform(0.05, 0.80), 3),
                "quantity_kwh": lot if equal_lots else float(rng.randint(1, 6)),
            }
            for j in range(ns)
        ]

        truth_res = clear_mcafee_double_auction({"bids": bids, "asks": asks})
        assert truth_res["invariants"]["volume_balanced"] is True
        assert truth_res["invariants"]["individually_rational"] is True
        assert truth_res["invariants"]["weakly_budget_balanced"] is True

        truth_bid_map = {b["order_id"]: b for b in truth_res["cleared_bids"]}
        truth_ask_map = {a["order_id"]: a for a in truth_res["cleared_asks"]}

        all_prices = sorted(
            {
                *(float(b["price_eur_per_kwh"]) for b in bids),
                *(float(a["price_eur_per_kwh"]) for a in asks),
            }
        )
        candidate_devs = [
            all_prices[0] - 0.10,
            all_prices[-1] + 0.10,
            *(p - 0.005 for p in all_prices),
            *all_prices,
            *(p + 0.005 for p in all_prices),
        ]

        # Test every buyer's unilateral deviations
        for idx, bid in enumerate(bids):
            oid = str(bid["order_id"])
            true_val = float(bid["price_eur_per_kwh"])
            truth_u = float(truth_bid_map[oid]["surplus_eur"])
            assert truth_u >= -1e-11
            for dev_p in candidate_devs:
                mut_bids = [dict(b) for b in bids]
                mut_bids[idx]["price_eur_per_kwh"] = dev_p
                dev_res = clear_mcafee_double_auction({"bids": mut_bids, "asks": asks})
                dev_entry = next(
                    b for b in dev_res["cleared_bids"] if b["order_id"] == oid
                )
                q_dev = float(dev_entry["cleared_kwh"])
                pay_dev = float(dev_entry["payment_eur"])
                true_u_after_dev = q_dev * true_val - pay_dev
                assert true_u_after_dev <= truth_u + 1e-9, (
                    f"Buyer DSIC violation trial={trial} oid={oid} "
                    f"true={true_val} dev={dev_p} u0={truth_u} u1={true_u_after_dev}"
                )

        # Test every seller's unilateral deviations
        for idx, ask in enumerate(asks):
            oid = str(ask["order_id"])
            true_cost = float(ask["price_eur_per_kwh"])
            truth_u = float(truth_ask_map[oid]["surplus_eur"])
            assert truth_u >= -1e-11
            for dev_p in candidate_devs:
                mut_asks = [dict(a) for a in asks]
                mut_asks[idx]["price_eur_per_kwh"] = dev_p
                dev_res = clear_mcafee_double_auction({"bids": bids, "asks": mut_asks})
                dev_entry = next(
                    a for a in dev_res["cleared_asks"] if a["order_id"] == oid
                )
                q_dev = float(dev_entry["cleared_kwh"])
                rev_dev = float(dev_entry["revenue_eur"])
                true_u_after_dev = rev_dev - q_dev * true_cost
                assert true_u_after_dev <= truth_u + 1e-9, (
                    f"Seller DSIC violation trial={trial} oid={oid} "
                    f"true={true_cost} dev={dev_p} u0={truth_u} u1={true_u_after_dev}"
                )


# ---------------------------------------------------------------------------
# 5. PTDF Matrix Builder & PTDF LMP Network-Constrained Clearing
# ---------------------------------------------------------------------------


def test_ptdf_matrix_radial_and_meshed_kirchhoff_exactness() -> None:
    # Radial 3-bus feeder: B0 --L01-- B1 --L12-- B2 (slack=B0)
    radial = compute_ptdf_matrix(
        {
            "buses": ["B0", "B1", "B2"],
            "slack_bus": "B0",
            "lines": [
                {
                    "line_id": "L01",
                    "from_bus": "B0",
                    "to_bus": "B1",
                    "reactance_pu": 0.1,
                },
                {
                    "line_id": "L12",
                    "from_bus": "B1",
                    "to_bus": "B2",
                    "reactance_pu": 0.2,
                },
            ],
        }
    )
    # Injecting +1 at B1 withdraws -1 at slack B0 => flow on L01 (B0->B1) = -1, L12 = 0
    # Injecting +1 at B2 withdraws -1 at slack B0 => flow on L01 = -1, L12 = -1
    assert radial["ptdf_by_line"]["L01"]["B0"] == pytest.approx(0.0, abs=1e-12)
    assert radial["ptdf_by_line"]["L01"]["B1"] == pytest.approx(-1.0, abs=1e-12)
    assert radial["ptdf_by_line"]["L01"]["B2"] == pytest.approx(-1.0, abs=1e-12)
    assert radial["ptdf_by_line"]["L12"]["B1"] == pytest.approx(0.0, abs=1e-12)
    assert radial["ptdf_by_line"]["L12"]["B2"] == pytest.approx(-1.0, abs=1e-12)

    # Meshed 3-bus triangle with equal reactances x=0.1 => current splits 2/3 direct, 1/3 indirect
    meshed = compute_ptdf_matrix(
        {
            "buses": ["B0", "B1", "B2"],
            "slack_bus": "B0",
            "lines": [
                {
                    "line_id": "L01",
                    "from_bus": "B0",
                    "to_bus": "B1",
                    "reactance_pu": 0.1,
                },
                {
                    "line_id": "L12",
                    "from_bus": "B1",
                    "to_bus": "B2",
                    "susceptance_pu": 10.0,
                },
                {
                    "line_id": "L02",
                    "from_bus": "B0",
                    "to_bus": "B2",
                    "reactance_pu": 0.1,
                    "susceptance_pu": 10.0,
                },
            ],
        }
    )
    assert meshed["ptdf_by_line"]["L01"]["B1"] == pytest.approx(-2.0 / 3.0, abs=1e-12)
    assert meshed["ptdf_by_line"]["L02"]["B1"] == pytest.approx(-1.0 / 3.0, abs=1e-12)
    assert meshed["ptdf_by_line"]["L12"]["B1"] == pytest.approx(1.0 / 3.0, abs=1e-12)

    # Parallel lines between B0 and B1 with b1=10, b2=30 => flow splits 25% / 75%
    parallel = compute_ptdf_matrix(
        {
            "buses": ["B0", "B1"],
            "lines": [
                {
                    "line_id": "P1",
                    "from_bus": "B0",
                    "to_bus": "B1",
                    "susceptance_pu": 10.0,
                },
                {
                    "line_id": "P2",
                    "from_bus": "B0",
                    "to_bus": "B1",
                    "susceptance_pu": 30.0,
                },
            ],
        }
    )
    assert parallel["ptdf_by_line"]["P1"]["B1"] == pytest.approx(-0.25, abs=1e-12)
    assert parallel["ptdf_by_line"]["P2"]["B1"] == pytest.approx(-0.75, abs=1e-12)


def test_ptdf_lmp_analytical_two_bus_congestion_and_explicit_ptdf() -> None:
    # Seller at B0 (cost 0.10, 10 kWh), Buyer at B1 (bid 0.50, 10 kWh), line limit 5 kWh
    topo = {
        "buses": ["B0", "B1"],
        "slack_bus": "B0",
        "lines": [
            {
                "line_id": "F1",
                "from_bus": "B0",
                "to_bus": "B1",
                "reactance_pu": 0.1,
                "limit_kwh": 5.0,
            }
        ],
    }
    bids = [
        {
            "order_id": "b1",
            "agent_id": "B1",
            "bus_id": "B1",
            "price_eur_per_kwh": 0.50,
            "quantity_kwh": 10.0,
        }
    ]
    asks = [
        {
            "order_id": "a1",
            "agent_id": "S1",
            "bus_id": "B0",
            "price_eur_per_kwh": 0.10,
            "quantity_kwh": 10.0,
        }
    ]
    res = clear_ptdf_lmp_market({"bids": bids, "asks": asks, "network": topo})

    assert res["cleared_volume_kwh"] == pytest.approx(5.0, abs=1e-12)
    assert res["lambda_eur_per_kwh"] == pytest.approx(0.10, abs=1e-12)
    assert res["nodal_lmp_eur_per_kwh"]["B0"] == pytest.approx(0.10, abs=1e-12)
    assert res["nodal_lmp_eur_per_kwh"]["B1"] == pytest.approx(0.50, abs=1e-12)
    assert res["line_results"][0]["flow_kwh"] == pytest.approx(5.0, abs=1e-12)
    assert res["line_results"][0]["mu_pos_eur_per_kwh"] == pytest.approx(
        0.40, abs=1e-12
    )
    assert res["line_results"][0]["mu_neg_eur_per_kwh"] == pytest.approx(0.0, abs=1e-12)
    assert res["line_results"][0]["congested"] is True
    assert res["congestion_rent_eur"] == pytest.approx(2.0, abs=1e-12)
    assert res["social_welfare_eur"] == pytest.approx(2.0, abs=1e-12)
    assert res["invariants"]["kkt_optimal"] is True
    assert res["invariants"]["zero_thermal_violations"] is True
    assert res["invariants"]["congestion_rent_identity_gap_eur"] < 1e-12

    # Same market via explicit PTDF matrix and limit_kw with dt_hours=0.25 (20 kW * 0.25 h = 5 kWh)
    res_explicit = clear_ptdf_lmp_market(
        {
            "bids": bids,
            "asks": asks,
            "dt_hours": 0.25,
            "network": {
                "buses": ["B0", "B1"],
                "slack_bus": "B0",
                "lines": [{"line_id": "F1", "limit_kw": 20.0}],
                "ptdf_matrix": [[0.0, -1.0]],
            },
        }
    )
    assert res_explicit["social_welfare_eur"] == pytest.approx(2.0, abs=1e-12)
    assert res_explicit["nodal_lmp_eur_per_kwh"]["B1"] == pytest.approx(0.50, abs=1e-12)


@pytest.mark.parametrize(
    ("ask_price", "expected_price", "expected_volume"),
    [(0.90, 0.50, 0.0), (0.10, 0.10, 5e-13)],
)
def test_ptdf_lmp_preserves_feasibility_and_prices_for_tiny_bids(
    ask_price: float, expected_price: float, expected_volume: float
) -> None:
    result = clear_ptdf_lmp_market(
        {
            "bids": [
                {
                    "order_id": "b",
                    "bus_id": "B1",
                    "price_eur_per_kwh": 0.50,
                    "quantity_kwh": 5e-13,
                }
            ],
            "asks": [
                {
                    "order_id": "a",
                    "bus_id": "B0",
                    "price_eur_per_kwh": ask_price,
                    "quantity_kwh": 10.0,
                }
            ],
            "network": {
                "buses": ["B0", "B1"],
                "slack_bus": "B0",
                "lines": [{"line_id": "L", "limit_kwh": 5.0}],
                "ptdf_matrix": [[0.0, -1.0]],
            },
        }
    )

    assert result["nodal_lmp_eur_per_kwh"] == pytest.approx(
        {"B0": expected_price, "B1": expected_price}
    )
    assert result["cleared_buy_kwh"] == pytest.approx(expected_volume, rel=1e-12, abs=0)
    assert result["cleared_sell_kwh"] == pytest.approx(
        expected_volume, rel=1e-12, abs=0
    )
    assert result["invariants"]["volume_balanced"]
    assert result["invariants"]["kkt_optimal"]


def test_ptdf_lmp_phase1_asymmetric_bounds_zero_limit_and_degenerate_cases() -> None:
    # Feasible asymmetric line flow bound where 0 is NOT in [min_flow, max_flow]: [2.0, 5.0]
    res_asym = clear_ptdf_lmp_market(
        {
            "bids": [
                {
                    "order_id": "b1",
                    "bus_id": "B1",
                    "price_eur_per_kwh": 0.40,
                    "quantity_kwh": 6.0,
                },
            ],
            "asks": [
                {
                    "order_id": "a1",
                    "bus_id": "B0",
                    "price_eur_per_kwh": 0.10,
                    "quantity_kwh": 6.0,
                },
            ],
            "network": {
                "buses": ["B0", "B1"],
                "lines": [
                    {
                        "line_id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "reactance_pu": 0.1,
                        "min_flow_kwh": 2.0,
                        "max_flow_kwh": 5.0,
                    }
                ],
            },
        }
    )
    assert res_asym["cleared_volume_kwh"] == pytest.approx(5.0, abs=1e-12)
    assert res_asym["invariants"]["kkt_optimal"] is True

    # Feasible negative asymmetric line flow bound: [-4.0, -1.0] (forces flow from B1 -> B0)
    res_neg_asym = clear_ptdf_lmp_market(
        {
            "bids": [
                {
                    "order_id": "b0",
                    "bus_id": "B0",
                    "price_eur_per_kwh": 0.30,
                    "quantity_kwh": 5.0,
                },
            ],
            "asks": [
                {
                    "order_id": "a1",
                    "bus_id": "B1",
                    "price_eur_per_kwh": 0.10,
                    "quantity_kwh": 5.0,
                },
            ],
            "network": {
                "buses": ["B0", "B1"],
                "lines": [
                    {
                        "line_id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "reactance_pu": 0.1,
                        "min_flow_kw": -4.0,
                        "max_flow_kw": -1.0,
                    }
                ],
            },
        }
    )
    assert res_neg_asym["line_results"][0]["flow_kwh"] == pytest.approx(-4.0, abs=1e-12)
    assert res_neg_asym["line_results"][0]["mu_neg_eur_per_kwh"] == pytest.approx(
        0.20, abs=1e-12
    )
    assert res_neg_asym["invariants"]["kkt_optimal"] is True

    # Infeasible asymmetric line flow bound (line requires >= 8 kWh, only 3 kWh available)
    with pytest.raises(ValueError, match="infeasible"):
        clear_ptdf_lmp_market(
            {
                "bids": [
                    {
                        "order_id": "b1",
                        "bus_id": "B1",
                        "price_eur_per_kwh": 0.40,
                        "quantity_kwh": 3.0,
                    }
                ],
                "asks": [
                    {
                        "order_id": "a1",
                        "bus_id": "B0",
                        "price_eur_per_kwh": 0.10,
                        "quantity_kwh": 3.0,
                    }
                ],
                "network": {
                    "buses": ["B0", "B1"],
                    "lines": [
                        {
                            "line_id": "L1",
                            "from_bus": "B0",
                            "to_bus": "B1",
                            "reactance_pu": 0.1,
                            "min_flow_kwh": 8.0,
                            "max_flow_kwh": 10.0,
                        }
                    ],
                },
            }
        )

    # Zero-limit out-of-service line between B0 and B1 (only local B0 trade permitted)
    res_zero_lim = clear_ptdf_lmp_market(
        {
            "bids": [
                {
                    "order_id": "b0",
                    "bus_id": "B0",
                    "price_eur_per_kwh": 0.30,
                    "quantity_kwh": 4.0,
                },
                {
                    "order_id": "b1",
                    "bus_id": "B1",
                    "price_eur_per_kwh": 0.90,
                    "quantity_kwh": 4.0,
                },
            ],
            "asks": [
                {
                    "order_id": "a0",
                    "bus_id": "B0",
                    "price_eur_per_kwh": 0.10,
                    "quantity_kwh": 6.0,
                },
            ],
            "network": {
                "buses": ["B0", "B1"],
                "lines": [
                    {
                        "line_id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "reactance_pu": 0.1,
                        "limit_kwh": 0.0,
                    }
                ],
            },
        }
    )
    assert res_zero_lim["cleared_volume_kwh"] == pytest.approx(4.0, abs=1e-12)
    assert res_zero_lim["line_results"][0]["flow_kwh"] == pytest.approx(0.0, abs=1e-12)
    assert res_zero_lim["invariants"]["kkt_optimal"] is True

    # Empty bids & no-trade negative-price edge cases
    res_empty = clear_ptdf_lmp_market(
        {
            "bids": [],
            "asks": [
                {
                    "order_id": "a0",
                    "bus_id": "B0",
                    "price_eur_per_kwh": 0.10,
                    "quantity_kwh": 5.0,
                }
            ],
            "network": {
                "buses": ["B0", "B1"],
                "lines": [
                    {
                        "line_id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "reactance_pu": 0.1,
                        "limit_kwh": 5.0,
                    }
                ],
            },
        }
    )
    assert res_empty["cleared_volume_kwh"] == 0.0
    assert res_empty["invariants"]["kkt_optimal"] is True

    with pytest.raises(ValueError, match="infeasible"):
        clear_ptdf_lmp_market(
            {
                "bids": [],
                "asks": [],
                "network": {
                    "buses": ["B0", "B1"],
                    "lines": [
                        {
                            "line_id": "L1",
                            "from_bus": "B0",
                            "to_bus": "B1",
                            "reactance_pu": 0.1,
                            "min_flow_kwh": 1.0,
                            "max_flow_kwh": 5.0,
                        }
                    ],
                },
            }
        )

    # Highly degenerate identical bids/asks to exercise Bland's anti-cycling path
    deg_bids = [
        {
            "order_id": f"b{i}",
            "bus_id": f"B{i % 3}",
            "price_eur_per_kwh": 0.30,
            "quantity_kwh": 2.0,
        }
        for i in range(15)
    ]
    deg_asks = [
        {
            "order_id": f"a{j}",
            "bus_id": f"B{j % 3}",
            "price_eur_per_kwh": 0.10,
            "quantity_kwh": 2.0,
        }
        for j in range(15)
    ]
    res_deg = clear_ptdf_lmp_market(
        {
            "bids": deg_bids,
            "asks": deg_asks,
            "network": {
                "buses": ["B0", "B1", "B2"],
                "lines": [
                    {
                        "line_id": "L01",
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "reactance_pu": 0.1,
                        "limit_kwh": 3.0,
                    },
                    {
                        "line_id": "L12",
                        "from_bus": "B1",
                        "to_bus": "B2",
                        "reactance_pu": 0.1,
                        "limit_kwh": 3.0,
                    },
                    {
                        "line_id": "L02",
                        "from_bus": "B0",
                        "to_bus": "B2",
                        "reactance_pu": 0.1,
                        "limit_kwh": 3.0,
                    },
                ],
            },
        }
    )
    assert res_deg["invariants"]["kkt_optimal"] is True
    assert res_deg["invariants"]["zero_thermal_violations"] is True

    # Larger 16-bus meshed feeder with many orders to exercise periodic basis refactorization
    rng_big = random.Random(313_16)
    big_buses = [f"N{i}" for i in range(16)]
    big_lines: list[dict[str, Any]] = [
        {
            "line_id": f"T{i}",
            "from_bus": big_buses[i - 1],
            "to_bus": big_buses[i],
            "reactance_pu": round(rng_big.uniform(0.05, 0.25), 4),
            "limit_kwh": round(rng_big.uniform(4.0, 12.0), 3),
        }
        for i in range(1, 16)
    ]
    for k_extra in range(10):
        u, v = rng_big.sample(range(16), 2)
        big_lines.append(
            {
                "line_id": f"M{k_extra}",
                "from_bus": big_buses[u],
                "to_bus": big_buses[v],
                "reactance_pu": round(rng_big.uniform(0.05, 0.25), 4),
                "limit_kwh": round(rng_big.uniform(4.0, 12.0), 3),
            }
        )
    big_bids: list[dict[str, Any]] = [
        {
            "order_id": f"bb{i}",
            "bus_id": big_buses[i % 16],
            "price_eur_per_kwh": round(rng_big.uniform(0.10, 0.60), 5),
            "quantity_kwh": round(rng_big.uniform(2.0, 10.0), 3),
        }
        for i in range(32)
    ]
    big_asks: list[dict[str, Any]] = [
        {
            "order_id": f"ba{j}",
            "bus_id": big_buses[(j * 3) % 16],
            "price_eur_per_kwh": round(rng_big.uniform(0.02, 0.40), 5),
            "quantity_kwh": round(rng_big.uniform(2.0, 10.0), 3),
        }
        for j in range(32)
    ]
    res_big = clear_ptdf_lmp_market(
        {
            "bids": big_bids,
            "asks": big_asks,
            "network": {"buses": big_buses, "lines": big_lines},
        }
    )
    assert res_big["invariants"]["kkt_optimal"] is True
    assert res_big["invariants"]["zero_thermal_violations"] is True
    assert res_big["invariants"]["strong_duality_gap_eur"] < 1e-9


def test_ptdf_lmp_cross_check_against_scipy_highs_100_random_networks() -> None:
    """Cross-check pure stdlib Bounded-Variable Revised Simplex against independent
    dense scipy.optimize.linprog(method='highs') across 100 randomized multi-bus
    multi-line congested networks to < 1e-9 EUR on social welfare, nodal LMPs,
    and line flows.
    """
    rng = random.Random(313_2026)
    congested_trials = 0
    unique_lmp_checked = 0

    for trial in range(100):
        n_buses = rng.randint(3, 8)
        buses = [f"B{i}" for i in range(n_buses)]
        lines: list[dict[str, Any]] = []
        lid = 0
        # Spanning tree guarantees connectivity
        for i in range(1, n_buses):
            parent = rng.randint(0, i - 1)
            lines.append(
                {
                    "line_id": f"L{lid}",
                    "from_bus": buses[parent],
                    "to_bus": buses[i],
                    "reactance_pu": round(rng.uniform(0.04, 0.45), 4),
                    "limit_kwh": round(rng.uniform(1.5, 18.0), 4),
                }
            )
            lid += 1
        # Add meshed/parallel lines
        for _ in range(rng.randint(0, 4)):
            u, v = rng.sample(range(n_buses), 2)
            lines.append(
                {
                    "line_id": f"L{lid}",
                    "from_bus": buses[u],
                    "to_bus": buses[v],
                    "reactance_pu": round(rng.uniform(0.04, 0.45), 4),
                    "limit_kwh": round(rng.uniform(1.5, 18.0), 4),
                }
            )
            lid += 1

        slack = buses[trial % n_buses]
        network = {"buses": buses, "lines": lines, "slack_bus": slack}
        ptdf_info = compute_ptdf_matrix(network)
        h_mat: list[list[float]] = ptdf_info["ptdf_matrix"]

        nb = rng.randint(3, 12)
        ns = rng.randint(3, 12)
        bids: list[dict[str, Any]] = [
            {
                "order_id": f"b{i}",
                "agent_id": f"buyer{i}",
                "bus_id": rng.choice(buses),
                "price_eur_per_kwh": round(rng.uniform(0.05, 0.70), 6),
                "quantity_kwh": round(rng.uniform(0.8, 14.0), 4),
            }
            for i in range(nb)
        ]
        asks: list[dict[str, Any]] = [
            {
                "order_id": f"s{j}",
                "agent_id": f"seller{j}",
                "bus_id": rng.choice(buses),
                "price_eur_per_kwh": round(rng.uniform(0.01, 0.50), 6),
                "quantity_kwh": round(rng.uniform(0.8, 14.0), 4),
            }
            for j in range(ns)
        ]

        res = clear_ptdf_lmp_market({"bids": bids, "asks": asks, "network": network})
        inv = res["invariants"]
        assert inv["volume_balanced"] is True
        assert inv["individually_rational"] is True
        assert inv["weakly_budget_balanced"] is True
        assert inv["zero_thermal_violations"] is True
        assert inv["kkt_optimal"] is True
        assert inv["strong_duality_gap_eur"] < 1e-9
        assert inv["congestion_rent_identity_gap_eur"] < 1e-9
        assert res["congestion_rent_eur"] >= -1e-12

        if any(lr["congested"] for lr in res["line_results"]):
            congested_trials += 1

        # Independent dense HiGHS LP reference
        bus_idx = {b: idx for idx, b in enumerate(buses)}
        c = [-float(b["price_eur_per_kwh"]) for b in bids] + [
            float(a["price_eur_per_kwh"]) for a in asks
        ]
        a_eq = [[1.0] * nb + [-1.0] * ns]
        b_eq = [0.0]
        a_ub: list[list[float]] = []
        b_ub: list[float] = []
        for l_i, line in enumerate(lines):
            row_pos = [-h_mat[l_i][bus_idx[str(b["bus_id"])]] for b in bids] + [
                h_mat[l_i][bus_idx[str(a["bus_id"])]] for a in asks
            ]
            row_neg = [-val for val in row_pos]
            lim = float(line["limit_kwh"])
            a_ub.append(row_pos)
            b_ub.append(lim)
            a_ub.append(row_neg)
            b_ub.append(lim)
        bounds = [(0.0, float(b["quantity_kwh"])) for b in bids] + [
            (0.0, float(a["quantity_kwh"])) for a in asks
        ]
        lp = linprog(
            c,
            A_ub=a_ub,
            b_ub=b_ub,
            A_eq=a_eq,
            b_eq=b_eq,
            bounds=bounds,
            method="highs",
        )
        assert lp.success

        # Social welfare exact to < 1e-9 EUR
        assert abs(res["social_welfare_eur"] - (-float(lp.fun))) < 1e-9

        # Line flows exact to < 1e-9 kWh
        x_ref = [float(v) for v in lp.x]
        inj_ref = [0.0] * n_buses
        for i, b in enumerate(bids):
            inj_ref[bus_idx[str(b["bus_id"])]] -= x_ref[i]
        for j, a in enumerate(asks):
            inj_ref[bus_idx[str(a["bus_id"])]] += x_ref[nb + j]
        for l_i in range(len(lines)):
            f_ref = math.fsum(h_mat[l_i][n] * inj_ref[n] for n in range(n_buses))
            assert abs(res["line_results"][l_i]["flow_kwh"] - f_ref) < 1e-9

        # Nodal LMPs from HiGHS dual marginals exact to < 1e-9 EUR/kWh
        lam_ref = -float(lp.eqlin.marginals[0])
        m_ub = [float(v) for v in lp.ineqlin.marginals]
        lmp_ref: dict[str, float] = {}
        for n, bus in enumerate(buses):
            cong = math.fsum(
                (-m_ub[2 * l_i] - (-m_ub[2 * l_i + 1])) * h_mat[l_i][n]
                for l_i in range(len(lines))
            )
            lmp_ref[bus] = lam_ref - cong

        # Verify unique-dual LMP match to < 1e-9
        # Check non-degeneracy: when cleared volume > 0 and continuous random prices
        max_lmp_diff = max(
            abs(res["nodal_lmp_eur_per_kwh"][bus] - lmp_ref[bus]) for bus in buses
        )
        if res["cleared_volume_kwh"] > 1e-9:
            assert max_lmp_diff < 1e-9, f"trial={trial} max_lmp_diff={max_lmp_diff}"
            unique_lmp_checked += 1

    assert congested_trials >= 40
    assert unique_lmp_checked >= 80


# ---------------------------------------------------------------------------
# 6. Fairness Indices & Multi-Period Community Settlement (incl. 8,760h & 35,040)
# ---------------------------------------------------------------------------


def test_fairness_indices_analytical_properties() -> None:
    equal = compute_fairness_indices({"values": [10.0, 10.0, 10.0, 10.0]})
    assert equal["gini_index"] == pytest.approx(0.0, abs=1e-12)
    assert equal["jain_fairness_index"] == pytest.approx(1.0, abs=1e-12)

    concentrated = compute_fairness_indices({"values": [100.0, 0.0, 0.0, 0.0]})
    assert concentrated["gini_index"] == pytest.approx(0.75, abs=1e-12)
    assert concentrated["jain_fairness_index"] == pytest.approx(0.25, abs=1e-12)

    empty = compute_fairness_indices({"values": []})
    assert empty == {"gini_index": 0.0, "jain_fairness_index": 1.0}

    zeros = compute_fairness_indices({"values": [0.0, 0.0]})
    assert zeros == {"gini_index": 0.0, "jain_fairness_index": 1.0}

    neg_only = compute_fairness_indices({"values": [-5.0, -5.0]})
    assert neg_only["gini_index"] == pytest.approx(0.0, abs=1e-12)


@pytest.mark.parametrize("scale", [1e-300, 1e-6, 1e300])
def test_fairness_indices_are_scale_invariant(scale: float) -> None:
    result = compute_fairness_indices({"values": [scale, 0.0, 0.0, 0.0]})
    assert result["jain_fairness_index"] == pytest.approx(0.25)
    assert result["gini_index"] == pytest.approx(0.75)


def test_gini_clips_negative_values_before_checking_for_zero_total() -> None:
    result = compute_fairness_indices({"values": [100.0, -100.0]})
    assert result["gini_index"] == pytest.approx(0.5)
    assert result["jain_fairness_index"] == 0.0


@pytest.mark.parametrize("mechanism", ["uniform", "pay_as_bid", "mcafee", "ptdf_lmp"])
def test_simulate_community_market_all_mechanisms_baseline_delta_identity(
    mechanism: str,
) -> None:
    network = {
        "buses": ["B0", "B1", "B2"],
        "slack_bus": "B0",
        "lines": [
            {
                "line_id": "L01",
                "from_bus": "B0",
                "to_bus": "B1",
                "reactance_pu": 0.1,
                "limit_kw": 3.0,
            },
            {
                "line_id": "L12",
                "from_bus": "B1",
                "to_bus": "B2",
                "reactance_pu": 0.1,
                "limit_kw": 2.5,
            },
        ],
    }
    agents = [
        {
            "agent_id": "prosumer_1",
            "bus_id": "B0",
            "load_kwh": [1.0, 2.0, 1.0, 5.0],
            "generation_kwh": [6.0, 5.0, 0.0, 0.0],
            "bid_price_eur_per_kwh": 0.28,
            "ask_price_eur_per_kwh": 0.10,
        },
        {
            "agent_id": "prosumer_2",
            "bus_id": "B1",
            "load_kwh": [5.0, 4.0, 2.0, 1.0],
            "generation_kwh": [0.0, 1.0, 4.0, 5.0],
            "bid_price_eur_per_kwh": [0.30, 0.29, 0.27, 0.26],
            "ask_price_eur_per_kwh": [0.09, 0.09, 0.08, 0.08],
        },
        {
            "agent_id": "prosumer_3",
            "bus_id": "B2",
            "load_kwh": [4.0, 3.0, 5.0, 2.0],
            "generation_kwh": [0.5, 0.0, 0.0, 4.0],
        },
    ]
    retail = [0.32, 0.30, 0.30, 0.28]
    fit = [0.08, 0.08, 0.06, 0.06]

    params: dict[str, Any] = {
        "agents": agents,
        "retail_price_eur_per_kwh": retail,
        "feed_in_tariff_eur_per_kwh": fit,
        "mechanism": mechanism,
        "k_factor": 0.5,
        "include_period_results": True,
    }
    if mechanism == "ptdf_lmp":
        params["network"] = network

    res = simulate_p2p_community_market(params)
    assert res["horizon_periods"] == 4
    assert len(res["period_results"]) == 4

    # Exact identity: community_bill_savings + platform_surplus == sum_t Q_t * (retail_t - fit_t)
    expected_total_value = math.fsum(
        res["period_results"][t]["cleared_volume_kwh"] * (retail[t] - fit[t])
        for t in range(4)
    )
    assert res["community_net_savings_including_platform_surplus_eur"] == pytest.approx(
        expected_total_value, abs=1e-10
    )
    assert res["community_bill_savings_eur"] >= -1e-12
    assert (
        res["p2p_self_sufficiency_pct"] >= res["baseline_self_sufficiency_pct"] - 1e-12
    )
    assert 0.0 <= res["savings_gini_index"] <= 1.0
    assert 0.0 <= res["savings_jain_fairness_index"] <= 1.0
    assert 0.0 <= res["surplus_gini_index"] <= 1.0
    assert 0.0 <= res["surplus_jain_fairness_index"] <= 1.0

    inv = res["invariants"]
    assert inv["all_periods_volume_balanced"] is True
    assert inv["all_periods_individually_rational"] is True
    assert inv["all_periods_weakly_budget_balanced"] is True
    assert inv["all_periods_zero_thermal_violations"] is True
    assert inv["mechanism_is_dsic"] is (mechanism == "mcafee")
    if mechanism == "ptdf_lmp":
        assert res["total_congestion_rent_eur"] > 0.0
        assert res["congested_periods"] >= 1


def test_simulate_community_ptdf_rejects_idle_period_when_zero_flow_is_infeasible() -> (
    None
):
    with pytest.raises(ValueError, match="bounds exclude zero flow"):
        simulate_p2p_community_market(
            {
                "mechanism": "ptdf_lmp",
                "agents": [
                    {
                        "agent_id": "seller",
                        "bus_id": "B0",
                        "load_kwh": [0.0, 0.0],
                        "generation_kwh": [0.0, 4.0],
                    },
                    {
                        "agent_id": "buyer",
                        "bus_id": "B1",
                        "load_kwh": [0.0, 4.0],
                        "generation_kwh": [0.0, 0.0],
                    },
                ],
                "retail_price_eur_per_kwh": 0.50,
                "feed_in_tariff_eur_per_kwh": 0.10,
                "network": {
                    "buses": ["B0", "B1"],
                    "slack_bus": "B0",
                    "lines": [
                        {"line_id": "L", "min_flow_kwh": 2.0, "max_flow_kwh": 5.0}
                    ],
                    "ptdf_matrix": [[0.0, -1.0]],
                },
            }
        )


def test_simulate_community_market_8760h_and_35040_15min_mtu_horizons() -> None:
    # Full-year 8,760h hourly horizon (McAfee)
    h_8760 = 8_760
    agents_8760 = [
        {
            "agent_id": f"home_{i}",
            "load_kwh": [
                (1.5 if i % 2 == 0 else 0.4) + 0.1 * (t % 3) for t in range(h_8760)
            ],
            "generation_kwh": [
                (0.2 if i % 2 == 0 else 2.2) if 7 <= (t % 24) <= 17 else 0.0
                for t in range(h_8760)
            ],
            "bid_price_eur_per_kwh": 0.28 - 0.01 * i,
            "ask_price_eur_per_kwh": 0.08 + 0.005 * i,
        }
        for i in range(6)
    ]
    res_8760 = simulate_p2p_community_market(
        {
            "agents": agents_8760,
            "retail_price_eur_per_kwh": 0.30,
            "feed_in_tariff_eur_per_kwh": 0.07,
            "mechanism": "mcafee",
            "dt_hours": 1.0,
        }
    )
    assert res_8760["horizon_periods"] == 8_760
    assert res_8760["total_p2p_traded_kwh"] > 0.0
    assert res_8760["community_bill_savings_eur"] > 0.0
    assert res_8760["total_platform_budget_surplus_eur"] >= 0.0
    assert res_8760["invariants"]["all_periods_volume_balanced"] is True
    assert res_8760["invariants"]["all_periods_individually_rational"] is True
    assert res_8760["invariants"]["all_periods_weakly_budget_balanced"] is True
    assert res_8760["invariants"]["mechanism_is_dsic"] is True
    assert "period_results" not in res_8760

    # Full-year 35,040-step 15-min MTU horizon (Uniform)
    h_35040 = 35_040
    agents_35040 = [
        {
            "agent_id": f"mtu_{i}",
            "load_kwh": [0.5 if i < 2 else 0.1 for _ in range(h_35040)],
            "generation_kwh": [
                (0.05 if i < 2 else 0.6) if (t % 96) >= 32 and (t % 96) < 64 else 0.0
                for t in range(h_35040)
            ],
        }
        for i in range(4)
    ]
    res_35040 = simulate_p2p_community_market(
        {
            "agents": agents_35040,
            "retail_price_eur_per_kwh": 0.32,
            "feed_in_tariff_eur_per_kwh": 0.08,
            "mechanism": "uniform",
            "dt_hours": 0.25,
        }
    )
    assert res_35040["horizon_periods"] == 35_040
    assert res_35040["dt_hours"] == 0.25
    assert res_35040["total_p2p_traded_kwh"] == pytest.approx(
        res_35040["baseline_grid_import_kwh"] - res_35040["p2p_grid_import_kwh"],
        abs=1e-7,
    )
    assert res_35040["community_bill_savings_eur"] == pytest.approx(
        res_35040["total_p2p_traded_kwh"] * (0.32 - 0.08), abs=1e-7
    )
    assert res_35040["invariants"]["all_periods_volume_balanced"] is True
    assert res_35040["invariants"]["all_periods_individually_rational"] is True


# ---------------------------------------------------------------------------
# 7. >= 200 Randomized Fuzz Trials Across All Mechanisms
# ---------------------------------------------------------------------------


def test_randomized_fuzz_220_trials_all_mechanisms_and_invariants() -> None:
    rng = random.Random(313_999)

    for trial in range(220):
        nb = rng.randint(0, 10)
        ns = rng.randint(0, 10)
        n_buses = rng.randint(2, 5)
        buses = [f"B{i}" for i in range(n_buses)]
        lines = [
            {
                "line_id": f"L{i}",
                "from_bus": buses[rng.randint(0, i - 1)],
                "to_bus": buses[i],
                "reactance_pu": round(rng.uniform(0.05, 0.5), 4),
                "limit_kwh": round(rng.uniform(0.5, 25.0), 3),
            }
            for i in range(1, n_buses)
        ]
        bids = [
            {
                "order_id": f"b{i}",
                "agent_id": f"B{i}",
                "bus_id": rng.choice(buses),
                "price_eur_per_kwh": round(rng.uniform(-0.10, 0.90), 4),
                "quantity_kwh": round(rng.uniform(0.1, 12.0), 3),
                "priority": rng.randint(0, 3),
            }
            for i in range(nb)
        ]
        asks = [
            {
                "order_id": f"a{j}",
                "agent_id": f"S{j}",
                "bus_id": rng.choice(buses),
                "price_eur_per_kwh": round(rng.uniform(-0.10, 0.90), 4),
                "quantity_kwh": round(rng.uniform(0.1, 12.0), 3),
                "priority": rng.randint(0, 3),
            }
            for j in range(ns)
        ]

        k = round(rng.uniform(0.0, 1.0), 3)
        tb = "pro_rata" if trial % 2 == 0 else "deterministic_priority"
        pab_rule = "bilateral_k" if trial % 2 == 0 else "bid_ask_spread"

        u_res = clear_uniform_double_auction(
            {"bids": bids, "asks": asks, "k_factor": k, "tie_breaking": tb}
        )
        p_res = clear_pay_as_bid_double_auction(
            {
                "bids": bids,
                "asks": asks,
                "k_factor": k,
                "tie_breaking": tb,
                "settlement_rule": pab_rule,
            }
        )
        m_res = clear_mcafee_double_auction({"bids": bids, "asks": asks})
        n_res = clear_ptdf_lmp_market(
            {"bids": bids, "asks": asks, "network": {"buses": buses, "lines": lines}}
        )

        # Common mechanism invariants
        for res in (u_res, p_res, m_res, n_res):
            inv = res["invariants"]
            assert inv["volume_balanced"] is True
            assert inv["individually_rational"] is True
            assert inv["weakly_budget_balanced"] is True
            assert inv["zero_budget_deficit"] is True
            assert res["social_welfare_eur"] >= -1e-9
            assert res["platform_budget_surplus_eur"] >= -1e-9
            assert abs(res["cleared_buy_kwh"] - res["cleared_sell_kwh"]) <= 1e-9

        # Uniform & Pay-as-Bid achieve identical Walrasian social welfare & volume
        assert u_res["cleared_volume_kwh"] == pytest.approx(
            p_res["cleared_volume_kwh"], abs=1e-9
        )
        assert u_res["social_welfare_eur"] == pytest.approx(
            p_res["social_welfare_eur"], abs=1e-9
        )
        # McAfee & PTDF welfare <= unconstrained Walrasian welfare
        assert m_res["social_welfare_eur"] <= u_res["social_welfare_eur"] + 1e-9
        assert 0.0 <= m_res["efficiency_ratio"] <= 1.0 + 1e-9
        assert n_res["social_welfare_eur"] <= u_res["social_welfare_eur"] + 1e-9
        assert n_res["invariants"]["zero_thermal_violations"] is True
        assert n_res["invariants"]["kkt_optimal"] is True


# ---------------------------------------------------------------------------
# 8. Caller Immutability & Exhaustive Input Validation
# ---------------------------------------------------------------------------


def test_caller_immutability_across_all_public_functions() -> None:
    topo = {
        "buses": ["B0", "B1"],
        "slack_bus": "B0",
        "lines": [
            {
                "line_id": "L1",
                "from_bus": "B0",
                "to_bus": "B1",
                "reactance_pu": 0.1,
                "limit_kwh": 5.0,
            }
        ],
    }
    bids = [
        {
            "order_id": "b1",
            "agent_id": "B1",
            "bus_id": "B1",
            "price_eur_per_kwh": 0.4,
            "quantity_kwh": 6.0,
        }
    ]
    asks = [
        {
            "order_id": "a1",
            "agent_id": "S1",
            "bus_id": "B0",
            "price_eur_per_kwh": 0.1,
            "quantity_kwh": 6.0,
        }
    ]
    fair_in = {"values": [3.0, 1.0, 2.0]}
    sim_in = {
        "agents": [
            {
                "agent_id": "A1",
                "bus_id": "B0",
                "load_kwh": [1.0, 2.0],
                "generation_kwh": [5.0, 0.0],
            },
            {
                "agent_id": "A2",
                "bus_id": "B1",
                "load_kwh": [4.0, 1.0],
                "generation_kwh": [0.0, 3.0],
            },
        ],
        "retail_price_eur_per_kwh": 0.30,
        "feed_in_tariff_eur_per_kwh": 0.08,
        "mechanism": "ptdf_lmp",
        "network": topo,
    }

    p_ptdf = copy.deepcopy(topo)
    p_uni = {"bids": copy.deepcopy(bids), "asks": copy.deepcopy(asks)}
    p_pab = {"bids": copy.deepcopy(bids), "asks": copy.deepcopy(asks)}
    p_mc = {"bids": copy.deepcopy(bids), "asks": copy.deepcopy(asks)}
    p_lmp = {
        "bids": copy.deepcopy(bids),
        "asks": copy.deepcopy(asks),
        "network": copy.deepcopy(topo),
    }
    p_fair = copy.deepcopy(fair_in)
    p_sim = copy.deepcopy(sim_in)

    compute_ptdf_matrix(p_ptdf)
    clear_uniform_double_auction(p_uni)
    clear_pay_as_bid_double_auction(p_pab)
    clear_mcafee_double_auction(p_mc)
    clear_ptdf_lmp_market(p_lmp)
    compute_fairness_indices(p_fair)
    simulate_p2p_community_market(p_sim)

    assert p_ptdf == topo
    assert p_uni == {"bids": bids, "asks": asks}
    assert p_pab == {"bids": bids, "asks": asks}
    assert p_mc == {"bids": bids, "asks": asks}
    assert p_lmp == {"bids": bids, "asks": asks, "network": topo}
    assert p_fair == fair_in
    assert p_sim == sim_in


@pytest.mark.parametrize(
    "bad_val",
    [math.nan, math.inf, -math.inf, True, False, "0.5", None],
)
def test_validation_rejects_nan_inf_bool_and_non_numeric(bad_val: Any) -> None:
    with pytest.raises(ValueError):
        clear_uniform_double_auction(
            {
                "bids": [
                    {
                        "order_id": "b1",
                        "price_eur_per_kwh": bad_val,
                        "quantity_kwh": 1.0,
                    }
                ],
                "asks": [],
            }
        )
    with pytest.raises(ValueError):
        clear_uniform_double_auction(
            {
                "bids": [
                    {
                        "order_id": "b1",
                        "price_eur_per_kwh": 0.2,
                        "quantity_kwh": bad_val,
                    }
                ],
                "asks": [],
            }
        )
    with pytest.raises(ValueError):
        clear_uniform_double_auction({"bids": [], "asks": [], "k_factor": bad_val})
    with pytest.raises(ValueError):
        compute_fairness_indices({"values": [1.0, bad_val]})
    with pytest.raises(ValueError):
        compute_ptdf_matrix(
            {
                "buses": ["B0", "B1"],
                "lines": [
                    {
                        "line_id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "reactance_pu": bad_val,
                    }
                ],
            }
        )


def test_validation_rejects_domain_range_and_topology_errors() -> None:
    # Non-mapping params
    with pytest.raises(ValueError):
        clear_uniform_double_auction("invalid")  # type: ignore[arg-type]

    # k_factor out of [0, 1]
    with pytest.raises(ValueError):
        clear_uniform_double_auction({"bids": [], "asks": [], "k_factor": -0.01})
    with pytest.raises(ValueError):
        clear_uniform_double_auction({"bids": [], "asks": [], "k_factor": 1.01})

    # Invalid tie_breaking / settlement_rule / mechanism
    with pytest.raises(ValueError):
        clear_uniform_double_auction({"bids": [], "asks": [], "tie_breaking": "random"})
    with pytest.raises(ValueError):
        clear_pay_as_bid_double_auction(
            {"bids": [], "asks": [], "settlement_rule": "bogus"}
        )
    with pytest.raises(ValueError):
        simulate_p2p_community_market({"mechanism": "bogus", "agents": []})

    # Duplicate order_id, non-positive quantity, bad priority, bad orders container
    with pytest.raises(ValueError):
        clear_uniform_double_auction({"bids": "not_a_seq", "asks": []})
    with pytest.raises(ValueError):
        clear_uniform_double_auction(
            {
                "bids": [
                    {"order_id": "b1", "price_eur_per_kwh": 0.2, "quantity_kwh": 1.0},
                    {"order_id": "b1", "price_eur_per_kwh": 0.3, "quantity_kwh": 1.0},
                ],
                "asks": [],
            }
        )
    with pytest.raises(ValueError):
        clear_uniform_double_auction(
            {
                "bids": [
                    {"order_id": "b1", "price_eur_per_kwh": 0.2, "quantity_kwh": 0.0}
                ],
                "asks": [],
            }
        )
    with pytest.raises(ValueError):
        clear_uniform_double_auction(
            {
                "bids": [
                    {
                        "order_id": "b1",
                        "price_eur_per_kwh": 0.2,
                        "quantity_kwh": 1.0,
                        "priority": True,
                    }
                ],
                "asks": [],
            }
        )
    with pytest.raises(ValueError):
        clear_uniform_double_auction(
            {
                "bids": [
                    {"order_id": "   ", "price_eur_per_kwh": 0.2, "quantity_kwh": 1.0}
                ],
                "asks": [],
            }
        )

    # Disconnected network, empty buses, duplicate buses, bad slack, self-loop, bad reactance/susceptance
    with pytest.raises(ValueError, match="disconnected"):
        compute_ptdf_matrix(
            {
                "buses": ["B0", "B1", "B2"],
                "lines": [
                    {
                        "line_id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "reactance_pu": 0.1,
                    }
                ],
            }
        )
    with pytest.raises(ValueError, match="disconnected"):
        compute_ptdf_matrix({"buses": ["B0", "B1"], "lines": []})
    with pytest.raises(ValueError):
        compute_ptdf_matrix({"buses": [], "lines": []})
    with pytest.raises(ValueError):
        compute_ptdf_matrix({"buses": "B0", "lines": []})
    with pytest.raises(ValueError):
        compute_ptdf_matrix({"buses": ["B0", "B0"], "lines": []})
    with pytest.raises(ValueError):
        compute_ptdf_matrix({"buses": ["B0"], "slack_bus": "B9", "lines": []})
    with pytest.raises(ValueError):
        compute_ptdf_matrix({"buses": ["B0"], "lines": "bad"})
    with pytest.raises(ValueError):
        compute_ptdf_matrix(
            {
                "buses": ["B0", "B1"],
                "lines": [
                    {
                        "line_id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B0",
                        "reactance_pu": 0.1,
                    }
                ],
            }
        )
    with pytest.raises(ValueError):
        compute_ptdf_matrix(
            {
                "buses": ["B0", "B1"],
                "lines": [
                    {
                        "line_id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "reactance_pu": 0.1,
                        "susceptance_pu": 5.0,
                    }
                ],
            }
        )
    with pytest.raises(ValueError):
        compute_ptdf_matrix(
            {
                "buses": ["B0", "B1"],
                "lines": [{"line_id": "L1", "from_bus": "B0", "to_bus": "B1"}],
            }
        )
    with pytest.raises(ValueError):
        compute_ptdf_matrix(
            {
                "buses": ["B0", "B1"],
                "lines": [
                    {
                        "line_id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "reactance_pu": 0.1,
                    },
                    {
                        "line_id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B1",
                        "reactance_pu": 0.2,
                    },
                ],
            }
        )
    with pytest.raises(ValueError):
        compute_ptdf_matrix(
            {
                "buses": ["B0", "B1"],
                "lines": [
                    {
                        "line_id": "L1",
                        "from_bus": "B9",
                        "to_bus": "B1",
                        "reactance_pu": 0.1,
                    }
                ],
            }
        )
    with pytest.raises(ValueError):
        compute_ptdf_matrix(
            {
                "buses": ["B0", "B1"],
                "lines": [
                    {
                        "line_id": "L1",
                        "from_bus": "B0",
                        "to_bus": "B9",
                        "reactance_pu": 0.1,
                    }
                ],
            }
        )

    # Line limits validation & explicit PTDF errors
    with pytest.raises(ValueError):
        clear_ptdf_lmp_market(
            {
                "bids": [],
                "asks": [],
                "network": {
                    "buses": ["B0", "B1"],
                    "lines": [
                        {
                            "line_id": "L1",
                            "from_bus": "B0",
                            "to_bus": "B1",
                            "reactance_pu": 0.1,
                        }
                    ],
                },
            }
        )
    with pytest.raises(ValueError):
        clear_ptdf_lmp_market(
            {
                "bids": [],
                "asks": [],
                "network": {
                    "buses": ["B0", "B1"],
                    "lines": [
                        {
                            "line_id": "L1",
                            "from_bus": "B0",
                            "to_bus": "B1",
                            "reactance_pu": 0.1,
                            "min_flow_kwh": 5.0,
                            "max_flow_kwh": 2.0,
                        }
                    ],
                },
            }
        )
    with pytest.raises(ValueError):
        clear_ptdf_lmp_market(
            {
                "bids": [],
                "asks": [],
                "network": {
                    "buses": ["B0", "B1"],
                    "lines": [
                        {
                            "line_id": "L1",
                            "from_bus": "B0",
                            "to_bus": "B1",
                            "reactance_pu": 0.1,
                            "min_flow_kwh": -1.0,
                        }
                    ],
                },
            }
        )
    with pytest.raises(ValueError):
        clear_ptdf_lmp_market(
            {
                "bids": [],
                "asks": [],
                "network": {
                    "buses": ["B0", "B1"],
                    "lines": [
                        {
                            "line_id": "L1",
                            "from_bus": "B0",
                            "to_bus": "B1",
                            "reactance_pu": 0.1,
                            "min_flow_kw": -1.0,
                        }
                    ],
                },
            }
        )
    with pytest.raises(ValueError):
        clear_ptdf_lmp_market(
            {
                "bids": [],
                "asks": [],
                "network": {
                    "buses": ["B0", "B1"],
                    "lines": [{"line_id": "L1", "limit_kwh": 5.0}],
                    "ptdf_matrix": [[0.0, -1.0, 0.0]],
                },
            }
        )
    with pytest.raises(ValueError):
        clear_ptdf_lmp_market(
            {
                "bids": [],
                "asks": [],
                "network": {
                    "buses": ["B0", "B1"],
                    "lines": [{"line_id": "L1", "limit_kwh": 5.0}],
                    "ptdf_matrix": [],
                },
            }
        )
    with pytest.raises(ValueError):
        clear_ptdf_lmp_market(
            {
                "bids": [
                    {
                        "order_id": "b1",
                        "bus_id": "UNKNOWN",
                        "price_eur_per_kwh": 0.3,
                        "quantity_kwh": 1.0,
                    }
                ],
                "asks": [],
                "network": {
                    "buses": ["B0", "B1"],
                    "lines": [{"line_id": "L1", "limit_kwh": 5.0}],
                    "ptdf_matrix": [[0.0, -1.0]],
                },
            }
        )
    with pytest.raises(ValueError):
        clear_ptdf_lmp_market(
            {
                "bids": [],
                "asks": [
                    {
                        "order_id": "a1",
                        "bus_id": "UNKNOWN",
                        "price_eur_per_kwh": 0.1,
                        "quantity_kwh": 1.0,
                    }
                ],
                "network": {
                    "buses": ["B0", "B1"],
                    "lines": [{"line_id": "L1", "limit_kwh": 5.0}],
                    "ptdf_matrix": [[0.0, -1.0]],
                },
            }
        )

    # Multi-period settlement validation errors
    with pytest.raises(ValueError):
        simulate_p2p_community_market(
            {
                "agents": [
                    {"agent_id": "A1", "load_kwh": [1.0], "generation_kwh": [0.0]}
                ],
                "retail_price_eur_per_kwh": 0.05,
                "feed_in_tariff_eur_per_kwh": 0.10,
            }
        )
    with pytest.raises(ValueError):
        simulate_p2p_community_market(
            {
                "agents": [
                    {"agent_id": "A1", "load_kwh": [-1.0], "generation_kwh": [0.0]}
                ],
                "retail_price_eur_per_kwh": 0.30,
                "feed_in_tariff_eur_per_kwh": 0.08,
            }
        )
    with pytest.raises(ValueError):
        simulate_p2p_community_market(
            {
                "agents": [
                    {"agent_id": "A1", "load_kwh": [1.0, 2.0], "generation_kwh": [0.0]}
                ],
                "retail_price_eur_per_kwh": 0.30,
                "feed_in_tariff_eur_per_kwh": 0.08,
            }
        )
    with pytest.raises(ValueError):
        simulate_p2p_community_market(
            {
                "agents": [
                    {"agent_id": "A1", "load_kwh": [1.0], "generation_kwh": [0.0]},
                    {"agent_id": "A1", "load_kwh": [1.0], "generation_kwh": [0.0]},
                ],
                "retail_price_eur_per_kwh": 0.30,
                "feed_in_tariff_eur_per_kwh": 0.08,
            }
        )
    with pytest.raises(ValueError):
        simulate_p2p_community_market(
            {
                "agents": [{"agent_id": "A1", "load_kwh": [], "generation_kwh": []}],
                "retail_price_eur_per_kwh": 0.30,
                "feed_in_tariff_eur_per_kwh": 0.08,
            }
        )
    with pytest.raises(ValueError):
        simulate_p2p_community_market(
            {
                "agents": [
                    {"agent_id": "A1", "load_kwh": [1.0], "generation_kwh": [0.0]}
                ],
                "retail_price_eur_per_kwh": 0.30,
                "feed_in_tariff_eur_per_kwh": 0.08,
                "include_period_results": "yes",
            }
        )
    with pytest.raises(ValueError):
        compute_fairness_indices({"values": "not_a_sequence"})
